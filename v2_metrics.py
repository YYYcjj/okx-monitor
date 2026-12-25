#!/usr/bin/env python3
"""v2 技术面快照（给 charts.html 的 Top5 用）

按 v2 默认参数计算当前时点：
- 1d/4h/1h HH/HL（wing=2 的已确认摆动点）
- 1d 收盘 > MA50
- 4h 多 swing 区（回看500根4h，tol=0.75×ATR14(4h)，至少2端点、间隔>=8）
- 1h 回踩/确认（maxH=20、无固定深度、body>=40%、收盘靠近高/低端 1/3；2ATR止损、1h结构−1ATR离场是回测规则）
输出分数仅用于排序展示，不是收益预测。
"""
from __future__ import annotations

import math

def _pivot_events(highs, lows, wing=2):
    n = len(highs)
    hi = [math.nan] * n
    lo = [math.nan] * n
    for i in range(wing, n - wing):
        is_h = all(highs[i] > highs[i - k] and highs[i] > highs[i + k] for k in range(1, wing + 1))
        is_l = all(lows[i] < lows[i - k] and lows[i] < lows[i + k] for k in range(1, wing + 1))
        if is_h:
            hi[i + wing] = highs[i]
        if is_l:
            lo[i + wing] = lows[i]
    return hi, lo

def _dir_raw_persist(hi, lo):
    n = len(hi)
    raw = [0] * n
    lh = ph = ll = pl = math.nan
    for i in range(n):
        if not math.isnan(hi[i]):
            ph, lh = lh, hi[i]
        if not math.isnan(lo[i]):
            pl, ll = ll, lo[i]
        if math.isfinite(lh) and math.isfinite(ph) and math.isfinite(ll) and math.isfinite(pl):
            if lh > ph and ll > pl:
                raw[i] = 1
            elif lh < ph and ll < pl:
                raw[i] = -1
    out = []
    last = 0
    for v in raw:
        if v:
            last = v
        out.append(last)
    return out

def _atr(rows, n=14):
    """与 v2 strategyAtr 相同：Wilder ATR14；索引不足时为 NaN。"""
    high = [r[2] for r in rows]
    low = [r[3] for r in rows]
    close = [r[4] for r in rows]
    m = len(close)
    out = [math.nan] * m
    if m < n:
        return out
    tr = [high[0] - low[0]] + [
        max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
        for i in range(1, m)
    ]
    a = sum(tr[1:n + 1]) / n
    out[n - 1] = a
    for i in range(n, m):
        a = (a * (n - 1) + tr[i]) / n
        out[i] = a
    return out

def _zones(hi, lo, atr4, p, win=500, tol=.75, min_touch=2, min_span=8):
    if p < 0 or not math.isfinite(atr4[p]):
        return []
    a = [(v, i) for i, v in enumerate(hi) if math.isfinite(v) and p - win <= i <= p]
    a += [(v, i) for i, v in enumerate(lo) if math.isfinite(v) and p - win <= i <= p]
    a.sort()
    t = atr4[p] * tol
    out = []
    st = 0
    for i in range(1, len(a) + 1):
        if i == len(a) or a[i][0] - a[st][0] > t:
            prices = [q for q, _ in a[st:i]]
            idx = [j for _, j in a[st:i]]
            if len(prices) >= min_touch and max(idx) - min(idx) >= min_span:
                out.append({"lo": min(prices), "hi": max(prices), "n": len(prices),
                            "span": max(idx) - min(idx)})
            st = i
    return out

def _setup_state(rows, wing=2, max_h=20, body_pct=.40, edge_pct=1.0 / 3.0):
    """从 v2 的 1h 结构/回踩状态机取最新状态，仅保留展示所需的末态。"""
    n = len(rows)
    high = [r[2] for r in rows]
    low = [r[3] for r in rows]
    open_ = [r[1] for r in rows]
    close = [r[4] for r in rows]
    if n < 10:
        return {"up": False, "dn": False, "sL": 0, "sS": 0, "pLow": math.nan, "pHi": math.nan,
                "minSinceH": math.nan, "maxSinceL": math.nan, "hSetup": None, "lSetup": None}
    hi, lo = _pivot_events(high, low, wing)
    lh = ph = ll = pl = math.nan
    hi_pos = lo_pos = -1
    low_list, high_list = [], []
    h_setup = l_setup = None
    min_since_h = math.inf
    max_since_l = -math.inf
    used_l = used_s = -1
    up = dn = False
    sL = [0] * n
    sS = [0] * n
    p_low = [math.nan] * n
    p_high = [math.nan] * n
    for j in range(n):
        new_h = new_l = False
        if not math.isnan(hi[j]):
            ph, lh = lh, hi[j]
            hi_pos = j - wing
            new_h = True
            high_list.append((lh, hi_pos))
        if not math.isnan(lo[j]):
            pl, ll = ll, lo[j]
            lo_pos = j - wing
            new_l = True
            low_list.append((ll, lo_pos))
        if new_h:
            ref = None
            for v, p in reversed(low_list):
                if p < hi_pos:
                    ref = v
                    break
            h_setup = {"H": lh, "Hpos": hi_pos, "L": ref} if ref is not None else None
            min_since_h = min(low[hi_pos:j + 1]) if j >= hi_pos else math.inf
        if new_l:
            ref = None
            for v, p in reversed(high_list):
                if p < lo_pos:
                    ref = v
                    break
            l_setup = {"L": ll, "Lpos": lo_pos, "H": ref} if ref is not None else None
            max_since_l = max(high[lo_pos:j + 1]) if j >= lo_pos else -math.inf
        if not new_h:
            min_since_h = min(min_since_h, low[j])
        if not new_l:
            max_since_l = max(max_since_l, high[j])
        up = all(math.isfinite(v) for v in (lh, ph, ll, pl)) and lh > ph and ll > pl
        dn = all(math.isfinite(v) for v in (lh, ph, ll, pl)) and lh < ph and ll < pl
        rng = high[j] - low[j]
        body = abs(close[j] - open_[j])
        if up and h_setup and h_setup["H"] == lh and used_l != h_setup["Hpos"]:
            dur = j - h_setup["Hpos"]
            span = h_setup["H"] - h_setup["L"]
            depth = (h_setup["H"] - min_since_h) / span if span else 0
            if (1 <= dur <= max_h and 0 <= depth <= 1 and min_since_h > h_setup["L"]
                    and close[j] > h_setup["H"] and close[j - 1] <= h_setup["H"]
                    and rng > 0 and body / rng >= body_pct and (high[j] - close[j]) / rng <= edge_pct):
                sL[j] = 1
                p_low[j] = min_since_h
                used_l = h_setup["Hpos"]
        if dn and l_setup and l_setup["L"] == ll and used_s != l_setup["Lpos"]:
            dur = j - l_setup["Lpos"]
            span = l_setup["H"] - l_setup["L"]
            depth = (max_since_l - l_setup["L"]) / span if span else 0
            if (1 <= dur <= max_h and 0 <= depth <= 1 and max_since_l < l_setup["H"]
                    and close[j] < l_setup["L"] and close[j - 1] >= l_setup["L"]
                    and rng > 0 and body / rng >= body_pct and (close[j] - low[j]) / rng <= edge_pct):
                sS[j] = -1
                p_high[j] = max_since_l
                used_s = l_setup["Lpos"]
    return {"up": up, "dn": dn, "sL": sL[-1], "sS": sS[-1], "pLow": p_low[-1], "pHi": p_high[-1],
            "minSinceH": min_since_h, "maxSinceL": max_since_l, "hSetup": h_setup, "lSetup": l_setup}

def _latest_closed(bars, interval, close_ts):
    ix = -1
    for i, r in enumerate(bars):
        if r[0] + interval <= close_ts:
            ix = i
        else:
            break
    return ix

def _round_or_none(v, d=5):
    return None if v is None or not math.isfinite(v) else round(v, d)

def evaluate_v2(d1, h4, h1):
    """Return a small current-snapshot dict for one coin. Missing data => score 0."""
    if not d1 or not h4 or not h1:
        return {"score": 0, "dir": 0, "gate": 0, "same1h": False, "signal": False,
                "stage": "数据不足", "zoneGapPct": None, "zoneIn": False}
    n1, n4, nd = len(h1), len(h4), len(d1)
    evd_hi, evd_lo = _pivot_events([r[2] for r in d1], [r[3] for r in d1], 2)
    ev4_hi, ev4_lo = _pivot_events([r[2] for r in h4], [r[3] for r in h4], 2)
    ev1_hi, ev1_lo = _pivot_events([r[2] for r in h1], [r[3] for r in h1], 2)
    dd = _dir_raw_persist(evd_hi, evd_lo)[-1] if nd else 0
    d4 = _dir_raw_persist(ev4_hi, ev4_lo)[-1] if n4 else 0
    # MA50 daily, latest only (all rows are closed daily bars in chart_data)
    ma50 = sum(r[4] for r in d1[-50:]) / 50 if nd >= 50 else math.nan
    ma = 1 if math.isfinite(ma50) and d1[-1][4] > ma50 else (-1 if math.isfinite(ma50) else 0)
    gate = dd if dd and dd == d4 and ma == dd else 0
    close_ts = h1[-1][0] + 3600
    p4 = _latest_closed(h4, 14400, close_ts)
    atr4 = _atr(h4)
    zones = _zones(ev4_hi, ev4_lo, atr4, p4) if p4 >= 0 else []
    price = h1[-1][4]
    zone = None
    gap_pct = None
    zone_in = False
    if zones:
        def dist(z):
            if z["lo"] <= price <= z["hi"]:
                return 0.0
            return min(abs(price - z["lo"]), abs(price - z["hi"]))
        zone = min(zones, key=dist)
        zone_in = zone["lo"] <= price <= zone["hi"]
        gap_pct = 0.0 if zone_in else dist(zone) / price * 100 if price else None
    st = _setup_state(h1)
    d1h = 1 if st["up"] else (-1 if st["dn"] else 0)
    same1h = bool(gate and ((gate == 1 and st["up"]) or (gate == -1 and st["dn"])))
    atr1 = _atr(h1)
    atr_pct = atr1[-1] / price * 100 if math.isfinite(atr1[-1]) and price else None
    # full v2 entry confirmation (same gate+zone condition as strategyV2Backtest, defaults)
    loc = False
    if zones:
        for z in zones:
            buf = atr4[p4] * 0.25 if p4 >= 0 and math.isfinite(atr4[p4]) else 0
            pv = st["pLow"] if gate == 1 else st["pHi"]
            if not math.isfinite(pv):
                continue
            if pv >= z["lo"] - buf and pv <= z["hi"] + buf and ((gate == 1 and price > z["hi"]) or (gate == -1 and price < z["lo"])):
                loc = True
                break
    signal = bool(gate == 1 and st["sL"] == 1 and loc) or bool(gate == -1 and st["sS"] == -1 and loc)
    score = (50 if gate else 0) + (20 if same1h else 0) + (15 if gap_pct is not None and gap_pct <= 2.0 else 0) + (15 if signal else 0)
    if signal:
        stage = "已确认"
    elif gate and same1h and gap_pct is not None and gap_pct <= 2.0:
        stage = "等1h确认"
    elif gate and same1h:
        stage = "等回踩4h区"
    elif gate:
        stage = "等1h转强"
    else:
        stage = "方向未通过"
    return {
        "score": int(score), "dir": gate, "d1hh": dd, "ma50": ma, "d4": d4, "d1h": d1h,
        "gate": gate, "same1h": same1h, "signal": signal, "stage": stage,
        "atrPct": _round_or_none(atr_pct, 2), "zoneGapPct": _round_or_none(gap_pct, 2), "zoneIn": zone_in,
        "zone": None if zone is None else {"lo": round(zone["lo"], 8), "hi": round(zone["hi"], 8), "n": zone["n"], "span": zone["span"]},
        "pullback": {"sL": st["sL"], "sS": st["sS"], "pLow": _round_or_none(st["pLow"], 8), "pHi": _round_or_none(st["pHi"], 8)},
    }
