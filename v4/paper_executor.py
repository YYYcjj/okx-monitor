#!/usr/bin/env python3
"""v4 纸面执行器 · 云端单文件版（GitHub Actions 用；只记录，不下单，不需要 API key）。

规则（与回测 v4 + 风险<=5% + 3x 上限逐笔一致）：
  方向门：1d HH/HL + 1d 收盘>MA50 + 4h HH/HL 同向（wing=2 分形，确认后 wing 根才记账）
  位置：4h 多触及区（回看 500 根、tol 0.75×ATR14(4h)、>=2 端点、间隔>=8、缓冲 0.25×ATR）
  时机：1h HH/HL + 回踩不破前低(<=20根) + 确认K(收盘破H、实体>=40%、收盘在边 1/3)
        过滤1：回踩深度 1.2–2.4 × ATR14(1h)
        过滤2：确认K量能 >= 0.9 × 前 20 根 1h 均量
        入场：下一根 1h 开盘
  仓位：名义 = min(3×子账户权益, 5%×子账户权益/止损距离%)，手续费 0.04%/边
  止损：2×ATR14(1h)；离场：连续 2 根 1h 收盘破 结构位∓1.5×ATR14(1h)（空头对称）
数据：OKX 公共行情 7 币永续 1H/4H/1D；状态存同目录 paper_v4/。

用法：python3 v4/paper_executor.py step [--late-ok]
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent
STATE_DIR = ROOT / "paper_v4"
STATE_FILE = STATE_DIR / "state.json"
EVENTS_FILE = STATE_DIR / "events.jsonl"
EVAL_FILE = STATE_DIR / "last_eval.json"

OKX = "https://www.okx.com"
SYMS = {"BTC": "BTC-USDT-SWAP", "ETH": "ETH-USDT-SWAP", "SOL": "SOL-USDT-SWAP",
        "ZEC": "ZEC-USDT-SWAP", "XRP": "XRP-USDT-SWAP", "NEAR": "NEAR-USDT-SWAP", "TRX": "TRX-USDT-SWAP"}
WANT = {"1H": 1200, "4H": 800, "1D": 300}
PROXIES = [None, "http://127.0.0.1:7897", "http://127.0.0.1:60837", "http://127.0.0.1:7890"]
INIT_EQUITY = 10000.0
LEVERAGE = 3.0
RISK_PCT = 5.0
FEE = 0.0004
DEPTH_MIN, DEPTH_MAX, VOL_MULT = 1.2, 2.4, 0.9
STOP_ATR, EXIT_BUF, EXIT_CONFIRM = 2.0, 1.5, 2
_proxy = None


def _iso(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _utc(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(ts))


# ── OKX 行情 ──────────────────────────────────────────────────────────────────
def _request(path, params, timeout=15, rounds=4):
    """直连（云端）优先，失败/限流时整轮重试；本机测试失败时回退本地代理。"""
    global _proxy
    order = ([_proxy] if _proxy is not None else []) + [p for p in PROXIES if p != _proxy]
    errs = []
    for attempt in range(rounds):
        for px in order:
            try:
                s = requests.Session()
                s.trust_env = False
                if px:
                    s.proxies = {"http": px, "https": px}
                r = s.get(OKX + path, params=params, timeout=timeout)
                if r.status_code == 429:
                    errs.append(f"{px or 'direct'}: HTTP 429")
                    continue
                d = r.json()
                if str(d.get("code")) != "0":
                    errs.append(f"{px or 'direct'}: code={d.get('code')} msg={d.get('msg')}")
                    if str(d.get("code")) in ("50011", "50013"):
                        time.sleep(2.0)
                    continue
                _proxy = px
                return d.get("data") or []
            except Exception as e:  # noqa: BLE001
                errs.append(f"{px or 'direct'}: {type(e).__name__}: {str(e)[:100]}")
        time.sleep(1.5 + attempt * 1.5)
    raise RuntimeError(f"OKX {path} failed after {rounds} tries: " + " | ".join(errs[-10:]))


def fetch_candles(inst, bar, want):
    by_ts, cursor = {}, None
    while len(by_ts) < want:
        n = min(300, want - len(by_ts))
        params = {"instId": inst, "bar": bar, "limit": str(n)}
        if cursor is not None:
            params["after"] = cursor
        data = _request("/api/v5/market/candles", params)
        if not data:
            break
        for c in data:
            ts = int(c[0]) // 1000
            by_ts[ts] = (ts, float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[6]))
        oldest = min(int(c[0]) for c in data)
        if cursor is not None and oldest >= int(cursor):
            break
        cursor = str(oldest)
        if len(data) < n:
            break
        time.sleep(0.04)
    return [by_ts[k] for k in sorted(by_ts)]


def _arr(rows):
    a = np.asarray(rows, dtype=float)
    return {"t": a[:, 0].astype(np.int64), "o": a[:, 1], "h": a[:, 2], "l": a[:, 3], "c": a[:, 4], "v": a[:, 5]}


def build_data(inst, now):
    r1 = fetch_candles(inst, "1H", WANT["1H"])
    r4 = fetch_candles(inst, "4H", WANT["4H"])
    rd = fetch_candles(inst, "1D", WANT["1D"])
    out, forming_open, forming_ts = {}, None, None
    for key, rows, sec in (("1h", r1, 3600), ("4h", r4, 14400), ("1d", rd, 86400)):
        closed, forming = [], []
        for r in rows:
            if r[0] + sec <= now - 5:
                closed.append(r)
            else:
                forming.append(r)
        if not closed:
            raise RuntimeError(f"no closed {key} bars for {inst}")
        out[key] = _arr(closed)
        if key == "1h" and forming:
            forming.sort(key=lambda r: r[0])
            forming_open, forming_ts = forming[0][1], int(forming[0][0])
    return out, {"forming_open": forming_open, "forming_ts": forming_ts}


# ── 指标与 v4 状态（与回测引擎同一套逻辑）─────────────────────────────────────
def pivot_events(highs, lows, wing=2):
    n = len(highs)
    hi = np.full(n, np.nan)
    lo = np.full(n, np.nan)
    for i in range(wing, n - wing):
        is_h = is_l = True
        for k in range(1, wing + 1):
            if highs[i - k] >= highs[i] or highs[i + k] >= highs[i]:
                is_h = False
            if lows[i - k] <= lows[i] or lows[i + k] <= lows[i]:
                is_l = False
            if not is_h and not is_l:
                break
        if is_h:
            hi[i + wing] = highs[i]
        if is_l:
            lo[i + wing] = lows[i]
    return hi, lo


def dir_raw(hi, lo):
    n = len(hi)
    d = np.zeros(n, dtype=np.int8)
    lh = ph = ll = pl = np.nan
    for j in range(n):
        if np.isfinite(hi[j]):
            ph, lh = lh, hi[j]
        if np.isfinite(lo[j]):
            pl, ll = ll, lo[j]
        if np.isfinite(lh) and np.isfinite(ph) and np.isfinite(ll) and np.isfinite(pl):
            if lh > ph and ll > pl:
                d[j] = 1
            elif lh < ph and ll < pl:
                d[j] = -1
    return d


def persist(x):
    out = np.zeros(len(x), dtype=np.int8)
    s = 0
    for i in range(len(x)):
        if x[i]:
            s = x[i]
        out[i] = s
    return out


def atr(bars, n=14):
    h, l, c = bars["h"], bars["l"], bars["c"]
    m = len(h)
    out = np.full(m, np.nan)
    s = 0.0
    for i in range(m):
        tr = h[i] - l[i] if i == 0 else max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        if i < n:
            s += tr
        if i == n - 1:
            out[i] = s / n
        elif i >= n:
            out[i] = (out[i - 1] * (n - 1) + tr) / n
    return out


def zones_at(e_hi, e_lo, atr4, p, win=500, tol=0.75, min_touch=2, min_span=8):
    if p < 0 or not np.isfinite(atr4[p]):
        return []
    piv = []
    for i in range(max(0, p - win), min(p + 1, len(e_hi))):
        if np.isfinite(e_hi[i]):
            piv.append((float(e_hi[i]), i))
        if np.isfinite(e_lo[i]):
            piv.append((float(e_lo[i]), i))
    piv.sort()
    t = float(atr4[p]) * tol
    out, st = [], 0
    for i in range(1, len(piv) + 1):
        if i == len(piv) or piv[i][0] - piv[st][0] > t:
            grp = piv[st:i]
            if len(grp) >= min_touch:
                idxs = [g[1] for g in grp]
                if max(idxs) - min(idxs) >= min_span:
                    prices = [g[0] for g in grp]
                    out.append((min(prices), max(prices)))
            st = i
    return out


def evaluate(data):
    """在最后一根已收盘 1h K 线上评估 v4 状态。"""
    h1, h4, d1 = data["1h"], data["4h"], data["1d"]
    n1, n4, nd = len(h1["t"]), len(h4["t"]), len(d1["t"])
    e1h, e1l = pivot_events(h1["h"], h1["l"], 2)
    e4h, e4l = pivot_events(h4["h"], h4["l"], 2)
    edh, edl = pivot_events(d1["h"], d1["l"], 2)
    dir4 = persist(dir_raw(e4h, e4l))
    mhh = persist(dir_raw(edh, edl))
    atr1, atr4 = atr(h1), atr(h4)
    cd = d1["c"]
    sma = np.full(nd, np.nan)
    s = 0.0
    for i in range(nd):
        s += cd[i]
        if i >= 50:
            s -= cd[i - 50]
        if i >= 49:
            sma[i] = s / 50
    ma = np.zeros(nd, dtype=np.int8)
    for i in range(nd):
        if np.isfinite(sma[i]):
            ma[i] = 1 if cd[i] > sma[i] else -1

    p4_at = np.zeros(n1, dtype=np.int32)
    gate_at = np.zeros(n1, dtype=np.int8)
    p4 = pd_ = -1
    for j in range(n1):
        ct = int(h1["t"][j]) + 3600
        while p4 + 1 < n4 and int(h4["t"][p4 + 1]) + 14400 <= ct:
            p4 += 1
        while pd_ + 1 < nd and int(d1["t"][pd_ + 1]) + 86400 <= ct:
            pd_ += 1
        p4_at[j] = p4
        d4 = int(dir4[p4]) if p4 >= 0 else 0
        hh = int(mhh[pd_]) if pd_ >= 0 else 0
        mm = int(ma[pd_]) if pd_ >= 0 else 0
        dd, ok = d4, True
        if dd == 0:
            ok = False
        if hh == 0 or (dd != 0 and hh != dd):
            ok = False
        if dd == 0:
            dd = hh
        if mm == 0 or (dd != 0 and mm != dd):
            ok = False
        if dd == 0:
            dd = mm
        gate_at[j] = dd if ok else 0

    # 1h 结构（与回测引擎逐行一致）
    c, o, h, l, v = h1["c"], h1["o"], h1["h"], h1["l"], h1["v"]
    s_l = np.zeros(n1, dtype=np.int8)
    s_s = np.zeros(n1, dtype=np.int8)
    p_low = np.full(n1, np.nan)
    p_high = np.full(n1, np.nan)
    sig_hi = np.full(n1, np.nan)
    sig_lo = np.full(n1, np.nan)
    last_lo = np.full(n1, np.nan)
    last_hi = np.full(n1, np.nan)
    lh = ph = ll = pl = np.nan
    hi_pos = lo_pos = -1
    low_list, high_list = [], []
    h_setup = l_setup = None
    min_since_h, max_since_l = np.inf, -np.inf
    used_l = used_s = -1
    for j in range(n1):
        new_h = new_l = False
        if np.isfinite(e1h[j]):
            ph, lh = lh, e1h[j]
            hi_pos = j - 2
            new_h = True
            high_list.append((lh, hi_pos))
        if np.isfinite(e1l[j]):
            pl, ll = ll, e1l[j]
            lo_pos = j - 2
            new_l = True
            low_list.append((ll, lo_pos))
        if new_h:
            ref = None
            for k in range(len(low_list) - 1, -1, -1):
                if low_list[k][1] < hi_pos:
                    ref = low_list[k]
                    break
            h_setup = (lh, hi_pos, ref[0]) if ref else None
            min_since_h = np.inf
            for k in range(max(0, hi_pos), j + 1):
                if l[k] < min_since_h:
                    min_since_h = l[k]
        if new_l:
            ref = None
            for k in range(len(high_list) - 1, -1, -1):
                if high_list[k][1] < lo_pos:
                    ref = high_list[k]
                    break
            l_setup = (ll, lo_pos, ref[0]) if ref else None
            max_since_l = -np.inf
            for k in range(max(0, lo_pos), j + 1):
                if h[k] > max_since_l:
                    max_since_l = h[k]
        if not new_h and np.isfinite(min_since_h) and l[j] < min_since_h:
            min_since_h = l[j]
        if not new_l and np.isfinite(max_since_l) and h[j] > max_since_l:
            max_since_l = h[j]
        last_lo[j] = ll
        last_hi[j] = lh
        up = np.isfinite(lh) and np.isfinite(ph) and np.isfinite(ll) and np.isfinite(pl) and lh > ph and ll > pl
        dn = np.isfinite(lh) and np.isfinite(ph) and np.isfinite(ll) and np.isfinite(pl) and lh < ph and ll < pl
        rng = h[j] - l[j]
        body = abs(c[j] - o[j])
        if up and h_setup and h_setup[0] == lh and used_l != h_setup[1]:
            dur = j - h_setup[1]
            if (1 <= dur <= 20 and min_since_h > h_setup[2] and c[j] > h_setup[0] and c[j - 1] <= h_setup[0]
                    and rng > 0 and body / rng >= 0.40 and (h[j] - c[j]) / rng <= 1 / 3):
                s_l[j] = 1
                p_low[j] = min_since_h
                sig_hi[j] = h_setup[0]
                sig_lo[j] = h_setup[2]
                used_l = h_setup[1]
        if dn and l_setup and l_setup[0] == ll and used_s != l_setup[1]:
            dur = j - l_setup[1]
            if (1 <= dur <= 20 and max_since_l < l_setup[2] and c[j] < l_setup[0] and c[j - 1] >= l_setup[0]
                    and rng > 0 and body / rng >= 0.40 and (c[j] - l[j]) / rng <= 1 / 3):
                s_s[j] = -1
                p_high[j] = max_since_l
                sig_hi[j] = l_setup[2]
                sig_lo[j] = l_setup[0]
                used_s = l_setup[1]

    j = n1 - 1
    gate = int(gate_at[j])
    p4j = int(p4_at[j])
    zs = zones_at(e4h, e4l, atr4, p4j) if p4j >= 0 else []
    buf = float(atr4[p4j]) * 0.25 if p4j >= 0 else 0.0
    out = {"bar_ts": int(h1["t"][j]), "price": float(c[j]), "open": float(o[j]), "high": float(h[j]),
           "low": float(l[j]), "gate": gate, "atr1": float(atr1[j]), "zone": None, "sides": {}}
    if zs:
        z = min(zs, key=lambda q: 0.0 if q[0] <= c[j] <= q[1] else min(abs(c[j] - q[0]), abs(c[j] - q[1])))
        out["zone"] = [float(z[0]), float(z[1])]
    for side, tag in ((1, "long"), (-1, "short")):
        sval = int(s_l[j]) if side == 1 else int(s_s[j])
        pv = float(p_low[j]) if side == 1 else float(p_high[j])
        loc = False
        for zl, zh in zs:
            if np.isfinite(pv) and pv >= zl - buf and pv <= zh + buf and (c[j] > zh if side == 1 else c[j] < zl):
                loc = True
                break
        dp = (float(sig_hi[j]) - float(p_low[j])) if side == 1 else (float(p_high[j]) - float(sig_lo[j]))
        datr = dp / atr1[j] if (np.isfinite(dp) and np.isfinite(atr1[j]) and atr1[j] > 0) else None
        vr = None
        if j >= 20:
            base = float(v[j - 20:j].mean())
            if base > 0:
                vr = float(v[j] / base)
        structure_ok = (gate == side) and (sval == side)
        pass_d = datr is not None and DEPTH_MIN <= datr <= DEPTH_MAX
        pass_v = vr is not None and vr >= VOL_MULT
        signal = bool(structure_ok and loc and pass_d and pass_v)
        streak, k = 0, j
        while k >= 1:
            trig = (np.isfinite(last_lo[k]) and c[k] < last_lo[k] - EXIT_BUF * atr1[k]) if side == 1 else \
                   (np.isfinite(last_hi[k]) and c[k] > last_hi[k] + EXIT_BUF * atr1[k])
            if trig:
                streak += 1
                k -= 1
            else:
                break
        out["sides"][tag] = {"structure_ok": bool(structure_ok), "loc": bool(loc), "depth_atr": datr,
                             "vol_ratio": vr, "signal": signal, "exit_streak": int(streak),
                             "exit_now": bool(streak >= EXIT_CONFIRM)}
    return out


# ── 纸面账户 ──────────────────────────────────────────────────────────────────
def load_state():
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    st = {"created_at": _iso(time.time()), "updated_at": None, "last_processed_bar": None,
          "coins": {k: {"inst": inst, "equity": INIT_EQUITY, "position": None} for k, inst in SYMS.items()}}
    save_state(st)
    return st


def save_state(st):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    st["updated_at"] = _iso(time.time())
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1, default=float))
    os.replace(tmp, STATE_FILE)


def log_event(ev):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with EVENTS_FILE.open("a") as f:
        f.write(json.dumps(ev, ensure_ascii=False, default=float) + "\n")


def step(allow_entry=True, max_entry_delay_min=60.0):
    now = time.time()
    state = load_state()
    evals, metas = {}, {}
    for key, inst in SYMS.items():
        data, meta = build_data(inst, now)
        ev = evaluate(data)
        ev["inst"] = inst
        evals[key] = ev
        metas[key] = meta
    ts_list = [e["bar_ts"] for e in evals.values()]
    bar_ts = max(set(ts_list), key=ts_list.count)
    stale = [k for k, e in evals.items() if e["bar_ts"] != bar_ts]

    if state.get("last_processed_bar") == bar_ts:
        print(f"[{_iso(now)}] already processed bar {_utc(bar_ts)} UTC")
        return 0

    delay_min = (now - (bar_ts + 3600)) / 60.0
    entry_ok = allow_entry and delay_min <= max_entry_delay_min
    fresh = []
    for key, coin in state["coins"].items():
        if key in stale:
            fresh.append({"type": "stale_skip", "coin": key})
            continue
        ev = evals[key]
        pos = coin["position"]
        if pos:
            side = pos["side"]
            tag = "long" if side == 1 else "short"
            exit_price = reason = None
            if side == 1 and ev["low"] <= pos["stop"]:
                exit_price, reason = min(ev["open"], pos["stop"]), "stop"
            elif side == -1 and ev["high"] >= pos["stop"]:
                exit_price, reason = max(ev["open"], pos["stop"]), "stop"
            elif ev["sides"][tag]["exit_now"]:
                exit_price, reason = ev["price"], "exit_confirm2"
            if exit_price is not None:
                sign = 1 if side == 1 else -1
                exit_fee = pos["qty"] * exit_price * FEE
                pnl = sign * (exit_price - pos["entry_price"]) * pos["qty"] - pos["entry_fee"] - exit_fee
                coin["equity"] += pnl
                coin["position"] = None
                fresh.append({"type": "exit", "ts": _iso(now), "bar": _utc(ev["bar_ts"]), "coin": key,
                              "side": tag, "entry_price": pos["entry_price"], "exit_price": float(exit_price),
                              "reason": reason, "pnl": float(pnl), "equity_after": float(coin["equity"]),
                              "streak": ev["sides"][tag]["exit_streak"]})
        elif entry_ok:
            for side, tag in ((1, "long"), (-1, "short")):
                sr = ev["sides"][tag]
                if not sr["signal"]:
                    continue
                entry_price = metas[key]["forming_open"] if (metas[key]["forming_open"] and metas[key]["forming_ts"] == bar_ts + 3600) else ev["price"]
                if not entry_price or not (ev["atr1"] > 0):
                    continue
                stop = entry_price - STOP_ATR * ev["atr1"] if side == 1 else entry_price + STOP_ATR * ev["atr1"]
                sf = abs(entry_price - stop) / entry_price
                if sf <= 0:
                    continue
                eq = coin["equity"]
                notional = min(LEVERAGE * eq, (RISK_PCT / 100.0) * eq / sf)
                qty = notional / entry_price
                pos = {"side": side, "entry_bar_ts": bar_ts, "entry_time": _utc(bar_ts + 3600) + " UTC",
                       "entry_price": float(entry_price), "stop": float(stop), "qty": float(qty),
                       "notional": float(notional), "entry_fee": float(notional * FEE),
                       "leverage_used": float(notional / eq), "risk_pct_equity": float(sf * notional / eq * 100),
                       "atr": float(ev["atr1"]), "depth_atr": sr["depth_atr"], "vol_ratio": sr["vol_ratio"],
                       "opened_at": _iso(now), "delay_min": round(delay_min, 2)}
                coin["position"] = pos
                fresh.append({"type": "entry", "ts": _iso(now), "bar": _utc(bar_ts), "coin": key, "side": tag,
                              "entry_price": float(entry_price), "stop": float(stop), "notional": float(notional),
                              "leverage_used": pos["leverage_used"], "risk_pct_equity": pos["risk_pct_equity"],
                              "depth_atr": sr["depth_atr"], "vol_ratio": sr["vol_ratio"], "delay_min": round(delay_min, 2)})
                break

    state["last_processed_bar"] = bar_ts
    save_state(state)
    for e in fresh:
        log_event(e)
    total = sum(cc["equity"] for cc in state["coins"].values())
    unreal = 0.0
    for k, cc in state["coins"].items():
        p = cc["position"]
        if p:
            unreal += (1 if p["side"] == 1 else -1) * (evals[k]["price"] - p["entry_price"]) * p["qty"] - p["entry_fee"]
    summary = {k: {"bar_ts": evals[k]["bar_ts"], "price": evals[k]["price"], "gate": evals[k]["gate"],
                   "long": {kk: evals[k]["sides"]["long"][kk] for kk in ("signal", "loc", "depth_atr", "vol_ratio", "exit_streak")},
                   "short": {kk: evals[k]["sides"]["short"][kk] for kk in ("signal", "loc", "depth_atr", "vol_ratio", "exit_streak")}}
               for k in evals}
    EVAL_FILE.write_text(json.dumps({"ts": _iso(now), "bar_ts": bar_ts, "delay_min": round(delay_min, 2),
                                     "summary": summary, "events": fresh, "total_equity_mark": total + unreal,
                                     "unrealized": unreal,
                                     "positions": {k: cc["position"] for k, cc in state["coins"].items() if cc["position"]}},
                                    ensure_ascii=False, indent=1, default=float))
    log_event({"type": "run", "ts": _iso(now), "bar": _utc(bar_ts), "delay_min": round(delay_min, 2),
               "entry_window_ok": entry_ok, "events": [e["type"] + ":" + e["coin"] for e in fresh],
               "total_equity_mark": round(total + unreal, 2)})
    print(f"[{_iso(now)}] bar={_utc(bar_ts)} UTC delay={delay_min:.1f}min entry_window={'OK' if entry_ok else 'SKIP'}")
    for e in fresh:
        print("  EVENT", json.dumps(e, ensure_ascii=False))
    for k in SYMS:
        ev = evals[k]
        ls, ss = ev["sides"]["long"], ev["sides"]["short"]
        print(f"  {k:4s} gate={ev['gate']:+d} px={ev['price']:.6g} "
              f"L[loc={int(ls['loc'])} d={None if ls['depth_atr'] is None else round(ls['depth_atr'],2)} v={None if ls['vol_ratio'] is None else round(ls['vol_ratio'],2)} sig={int(ls['signal'])} st={ls['exit_streak']}] "
              f"S[loc={int(ss['loc'])} d={None if ss['depth_atr'] is None else round(ss['depth_atr'],2)} sig={int(ss['signal'])} st={ss['exit_streak']}]")
    print(f"  equity(total mark)={total + unreal:.1f} U")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "step"
    if cmd == "step":
        try:
            rc = step(max_entry_delay_min=60.0 if "--late-ok" in sys.argv else 10.0)
            ef = Path(__file__).resolve().parent / "paper_v4" / "last_error.log"
            if ef.exists():
                ef.unlink()
            sys.exit(rc)
        except Exception:  # noqa: BLE001
            import traceback
            tb = traceback.format_exc()
            d = Path(__file__).resolve().parent / "paper_v4"
            d.mkdir(parents=True, exist_ok=True)
            (d / "last_error.log").write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "\n" + tb)
            print(tb)
            sys.exit(1)
    print(__doc__)
