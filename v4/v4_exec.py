#!/usr/bin/env python3
"""v4 实盘执行器（OKX v5 REST；支持模拟盘 / 实盘）。

与纸面执行器同一套信号（复用 v4_cloud.build_data / evaluate）：
  入场：方向门+4h区+1h确认K+深度1.2–2.4×ATR+量能≥0.9×前20均量 → 下一根 1h 开盘市价入场（挂带条件止损）
  仓位：单笔止损 = 总账户权益的 1.5%；止损距离 = min(2×ATR14(1h), 3%×入场价)
        名义 = 1.5%×总权益 ÷ 止损距离%；逐仓杠杆 2–6x；每笔保证金 ≤ 总权益/5（尽量留 5 笔空间）
        同时持仓 ≤ 5 单（含交易所里已有的手动仓位）；双向持仓模式(long_short_mode)自动带 posSide
  离场：连续 2 根 1h 收盘破结构∓1.5×ATR → 市价平仓并撤挂单；交易所端条件止损兜底（断线也能止损）
  锁利：浮盈达 3.5R（已收盘 1h 收盘价判定）→ 撤旧条件止损、改挂入场价 +0.4R（只上调一次；前 20 笔实盘验证）
  币种：7 币 + 2026-12-30 新增 LINK / SUI / ENA / DOGE = 11 币
  速度：11 币并行拉数据、合约规格/行情一次拉全；入场价用实时 ticker last + 成交后回查 avgPx

用法：
  python3 v4_exec.py plan            # 只评估并打印"若触发将下的单"，不需要 key
  python3 v4_exec.py check           # 查账户余额/持仓/合约规格（需要 key）
  python3 v4_exec.py step            # 实盘：先只做对账与离场，再看入场
  python3 v4_exec.py step --demo     # 模拟盘（OKX 模拟盘 API）
  python3 v4_exec.py step --dry-run  # 只打印要发的请求，不发单

密钥：环境变量 OKX_API_KEY / OKX_API_SECRET / OKX_API_PASSPHRASE（或同目录 v4_keys.env，chmod 600，勿提交）
      OKX_DEMO=1 或 --demo 时带 x-simulated-trading: 1。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import v4_cloud as core  # noqa: E402

# 2026-12-30 用户确认扩容白名单：LINK / SUI / ENA / DOGE（同步修改 core.SYMS，影响本文件所有循环）
for _k, _v in {"LINK": "LINK-USDT-SWAP", "SUI": "SUI-USDT-SWAP",
               "ENA": "ENA-USDT-SWAP", "DOGE": "DOGE-USDT-SWAP"}.items():
    core.SYMS.setdefault(_k, _v)

OKX = "https://www.okx.com"
KEYS_FILE = HERE / "v4_keys.env"
LIVE_DIR = HERE / "live_v4"
STATE_FILE = LIVE_DIR / "state.json"
EVENTS_FILE = LIVE_DIR / "events.jsonl"
LEVERAGE = 3               # 默认（仅作参数缺省）
RISK_PCT_TOTAL = 1.5       # 单笔止损 = 总账户权益的 1.5%（2026-12-30 由 3% 下调，减少深回撤的复利损耗）
MAX_STOP_PCT = 0.03        # 止损距离 ≤ 3%（超过则收紧到 3%，不再按 2×ATR 放宽；1.5% 风险下回测优选）
MAX_POSITIONS = 5          # 同时持仓不超过 5 单（含账户里已有的手动仓位）
MARGIN_SLOTS = 5           # 保证金按 5 笔同时持仓分配：每笔保证金 ≤ 总权益/5
LEVERAGE_MIN, LEVERAGE_MAX = 2, 6   # 逐仓杠杆范围
FEE = 0.0004  # 记录用（真实手续费按账户等级，taker 约 0.05%）
MIN_NOTIONAL = 20.0  # 名义太小不值得（OKX 最小张数之外的保护）
LOCK_TRIGGER_R = 3.5  # 浮盈达 3.5R（已收盘 1h 收盘价）触发锁利
LOCK_PROFIT_R = 0.4   # 锁利后止损 = 入场价 ± 0.4R（只上调一次）


# ── 密钥 ──────────────────────────────────────────────────────────────────────
def load_keys():
    env = {}
    if KEYS_FILE.exists():
        for line in KEYS_FILE.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("OKX_API_KEY", "OKX_API_SECRET", "OKX_API_PASSPHRASE", "OKX_DEMO"):
        if os.environ.get(k) and k not in env:
            env[k] = os.environ[k]
    return env


def _iso_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{datetime.now(timezone.utc).microsecond // 1000:03d}Z"


class Okx:
    def __init__(self, key="", secret="", passphrase="", demo=False):
        self.key, self.secret, self.passphrase, self.demo = key, secret, passphrase, demo
        self._proxy = None
        self._inst = {}
        self._cfg = None

    def _http(self, method, path, params=None, body=None, auth=True, timeout=15):
        """带代理回退的 HTTP；返回 (status_code, json)。"""
        qs = ""
        if params:
            qs = "?" + "&".join(f"{k}={v}" for k, v in params.items())
        url = OKX + path + qs
        data = json.dumps(body, separators=(",", ":")) if body is not None else ""
        headers = {"Content-Type": "application/json"}
        if auth:
            ts = _iso_now()
            msg = ts + method.upper() + path + qs + data
            sign = base64.b64encode(hmac.new(self.secret.encode(), msg.encode(), hashlib.sha256).digest()).decode()
            headers.update({"OK-ACCESS-KEY": self.key, "OK-ACCESS-SIGN": sign, "OK-ACCESS-TIMESTAMP": ts,
                            "OK-ACCESS-PASSPHRASE": self.passphrase})
            if self.demo:
                headers["x-simulated-trading"] = "1"
        order = [self._proxy] + [p for p in core.PROXIES if p != self._proxy]
        errs = []
        for px in order:
            try:
                s = requests.Session()
                s.trust_env = False
                if px:
                    s.proxies = {"http": px, "https": px}
                r = s.request(method, url, headers=headers, data=(data.encode() if data else None), timeout=timeout)
                self._proxy = px
                return r.status_code, r.json()
            except Exception as e:  # noqa: BLE001
                errs.append(f"{px or 'direct'}: {type(e).__name__}: {str(e)[:80]}")
        raise RuntimeError("OKX http failed: " + " | ".join(errs))

    def public(self, path, params=None):
        st, d = self._http("GET", path, params=params, auth=False)
        if str(d.get("code")) != "0":
            raise RuntimeError(f"OKX {path}: {d.get('code')} {d.get('msg')}")
        return d.get("data") or []

    def private(self, method, path, params=None, body=None):
        if not self.key:
            raise RuntimeError("缺少 API key（OKX_API_KEY / OKX_API_SECRET / OKX_API_PASSPHRASE）")
        st, d = self._http(method, path, params=params, body=body, auth=True)
        if st == 401 or str(d.get("code")) in ("50111", "50113", "50101", "50104", "50105", "50106", "50107", "50108", "50109"):
            raise RuntimeError(f"OKX 认证/权限错误 [{st}] {d.get('code')} {d.get('msg')}")
        return d

    def config(self):
        if self._cfg is None:
            d = self.private("GET", "/api/v5/account/config")
            self._cfg = (d.get("data") or [{}])[0]
        return self._cfg

    def hedge_mode(self):
        try:
            return self.config().get("posMode") == "long_short_mode"
        except Exception:  # noqa: BLE001
            return False

    # 业务封装
    def instrument(self, inst):
        if inst not in self._inst:
            d = self.public("/api/v5/public/instruments", {"instType": "SWAP", "instId": inst})
            if not d:
                raise RuntimeError("instrument not found " + inst)
            self._inst[inst] = d[0]
        return self._inst[inst]

    def balance(self):
        d = self.private("GET", "/api/v5/account/balance")
        data = d.get("data") or []
        return data[0] if data else {}

    def positions(self):
        d = self.private("GET", "/api/v5/account/positions", {"instType": "SWAP"})
        return d.get("data") or []

    def set_leverage(self, inst, lever=LEVERAGE, mgn="isolated"):
        if self.hedge_mode():
            out = None
            for ps in ("long", "short"):
                out = self.private("POST", "/api/v5/account/set-leverage",
                                   body={"instId": inst, "lever": str(lever), "mgnMode": mgn, "posSide": ps})
            return out
        return self.private("POST", "/api/v5/account/set-leverage",
                            body={"instId": inst, "lever": str(lever), "mgnMode": mgn})

    def place_entry(self, inst, side, contracts, sl_trigger, cl_ord_id):
        # side: "buy" / "sell"；attachAlgoOrds 条件止损（触发后市价）。双向持仓模式要带 posSide
        tick = float(self.instrument(inst).get("tickSz", "0") or 0)
        sl_str = fmt_tick(round_tick(sl_trigger, tick), tick) if tick > 0 else f"{sl_trigger:.10g}"
        body = {"instId": inst, "tdMode": "isolated", "side": side, "ordType": "market",
                "sz": str(contracts), "clOrdId": cl_ord_id,
                "attachAlgoOrds": [{"slTriggerPx": sl_str, "slOrdPx": "-1"}]}
        if self.hedge_mode():
            body["posSide"] = "long" if side == "buy" else "short"
        return self.private("POST", "/api/v5/trade/order", body=body)

    def algo_pending(self, inst):
        d = self.private("GET", "/api/v5/trade/orders-algo-pending",
                         {"instType": "SWAP", "instId": inst, "ordType": "conditional"})
        return d.get("data") or []

    def cancel_algos(self, inst):
        items = self.algo_pending(inst)
        if not items:
            return None
        return self.private("POST", "/api/v5/trade/cancel-algos",
                            body=[{"instId": inst, "algoId": x["algoId"]} for x in items])

    def place_stop_algo(self, inst, contracts, sl_trigger, close_side, pos_side=None):
        """单独挂条件止损单（锁利时替换旧止损单）。close_side: 平多=sell / 平空=buy。"""
        tick = float(self.instrument(inst).get("tickSz", "0") or 0)
        sl_str = fmt_tick(round_tick(sl_trigger, tick), tick) if tick > 0 else f"{sl_trigger:.10g}"
        body = {"instId": inst, "tdMode": "isolated", "side": close_side, "ordType": "conditional",
                "sz": str(contracts), "slTriggerPx": sl_str, "slOrdPx": "-1"}
        if self.hedge_mode() and pos_side:
            body["posSide"] = pos_side
        return self.private("POST", "/api/v5/trade/order-algo", body=body)

    def close_position(self, inst, pos_side=None):
        body = {"instId": inst, "mgnMode": "isolated"}
        if self.hedge_mode() and pos_side:
            body["posSide"] = pos_side
        return self.private("POST", "/api/v5/trade/close-position", body=body)


# ── 仓位换算 ─────────────────────────────────────────────────────────────────
def contracts_for(inst_info, notional, price):
    """名义 → 张数（按 lotSz 向下取整，且 >= minSz）。"""
    ct_val = float(inst_info.get("ctVal", 0) or 0)
    lot = float(inst_info.get("lotSz", "1") or 1)
    min_sz = float(inst_info.get("minSz", lot) or lot)
    if ct_val <= 0 or price <= 0:
        return 0.0
    raw = notional / (ct_val * price)
    lots = math.floor(raw / lot + 1e-9)
    sz = lots * lot
    if sz < min_sz:
        return 0.0
    return round(sz, 8)


def round_tick(price, tick):
    if tick <= 0:
        return price
    return round(round(price / tick) * tick, 10)


def fmt_tick(price, tick):
    if tick <= 0:
        return f"{price:.10g}"
    dec = max(0, int(math.ceil(-math.log10(tick) - 1e-9)))
    return f"{price:.{dec}f}"


def stop_distance(atr, price):
    """止损距离：min(2×ATR, 3%×price) —— 每单固定止损不超过 3%。"""
    return min(2.0 * atr, price * MAX_STOP_PCT)


def plan_order(total_equity, avail_margin, price, atr, inst_info):
    """单笔止损 = 总权益 1.5%（按止损距离换算名义）；逐仓杠杆 2–6x；每笔保证金 ≤ 总权益/5（留 5 笔空间）。"""
    sd = stop_distance(atr, price)
    stop_frac = sd / price
    if stop_frac <= 0 or total_equity <= 0 or price <= 0:
        return None
    target = (RISK_PCT_TOTAL / 100.0) * total_equity / stop_frac   # 止损亏损 = 总权益 1.5% 所需名义
    margin_budget = total_equity / MARGIN_SLOTS
    if avail_margin is not None and avail_margin > 0:
        margin_budget = min(margin_budget, avail_margin * 0.95)
    if margin_budget <= 0:
        return None
    lev = int(math.ceil(target / margin_budget - 1e-9))
    lev = max(LEVERAGE_MIN, min(LEVERAGE_MAX, lev))
    notional = min(target, lev * margin_budget)
    contracts = contracts_for(inst_info, notional, price)
    if contracts <= 0:
        return None
    actual_notional = contracts * float(inst_info["ctVal"]) * price
    if actual_notional < MIN_NOTIONAL:
        return None
    return {"notional": actual_notional, "contracts": contracts, "stop_frac": stop_frac,
            "leverage": lev, "margin": actual_notional / lev,
            "risk_pct": stop_frac * actual_notional / total_equity * 100}


# ── 状态 ──────────────────────────────────────────────────────────────────────
def load_state():
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"created_at": core._iso(time.time()), "last_processed_bar": None, "coins": {}, "mode": None}


def save_state(st):
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    st["updated_at"] = core._iso(time.time())
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1, default=float))
    os.replace(tmp, STATE_FILE)


def log_event(ev):
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    with EVENTS_FILE.open("a") as f:
        f.write(json.dumps(ev, ensure_ascii=False, default=float) + "\n")


def cmd_plan():
    """只评估当前信号并打印若触发会下的单（不依赖 key）。"""
    now = time.time()
    for key, inst in core.SYMS.items():
        data, meta = core.build_data(inst, now)
        ev = core.evaluate(data)
        px = meta["forming_open"] or ev["price"]
        for side, tag in ((1, "long"), (-1, "short")):
            sr = ev["sides"][tag]
            if sr["signal"]:
                sd = stop_distance(ev["atr1"], px)
                stop = px - sd if side == 1 else px + sd
                print(f"{key} {tag} SIGNAL px={px:.6g} stop={stop:.6g} depth={sr['depth_atr']:.2f} vol={sr['vol_ratio']:.2f}")
        print(f"{key:4s} gate={ev['gate']:+d} px={ev['price']:.6g} "
              f"long[sig={int(ev['sides']['long']['signal'])} d={None if ev['sides']['long']['depth_atr'] is None else round(ev['sides']['long']['depth_atr'],2)}] "
              f"short[sig={int(ev['sides']['short']['signal'])}]")


def cmd_check(demo):
    k = load_keys()
    c = Okx(k.get("OKX_API_KEY", ""), k.get("OKX_API_SECRET", ""), k.get("OKX_API_PASSPHRASE", ""),
            demo or k.get("OKX_DEMO") == "1")
    if not c.key:
        print("未配置 key：在 v4_keys.env 或环境变量里设置 OKX_API_KEY / OKX_API_SECRET / OKX_API_PASSPHRASE"
              "（加 OKX_DEMO=1 走模拟盘）。")
        return
    b = c.balance()
    try:
        pm = c.config().get("posMode")
    except Exception as e:  # noqa: BLE001
        pm = f"unknown({e})"
    print("账户 totalEq(USD):", b.get("totalEq"), "| 模式:", "模拟盘" if c.demo else "实盘", "| posMode:", pm)
    pos = c.positions()
    print("当前持仓:", [(p.get("instId"), p.get("posSide"), p.get("pos"), p.get("avgPx"), p.get("upl")) for p in pos] or "无")
    for key, inst in core.SYMS.items():
        info = c.instrument(inst)
        print(f"  {inst:14s} ctVal={info['ctVal']} lotSz={info['lotSz']} minSz={info['minSz']} "
              f"mmr={info.get('mmr')} state={info['state']}")


def cmd_step(demo=False, dry_run=False):
    k = load_keys()
    c = Okx(k.get("OKX_API_KEY", ""), k.get("OKX_API_SECRET", ""), k.get("OKX_API_PASSPHRASE", ""),
            demo or k.get("OKX_DEMO") == "1")
    live = bool(c.key) and not dry_run
    if dry_run:
        print("[dry-run] 不下真实单；以下仅展示计划")
    now = time.time()
    t_start = time.time()
    state = load_state()
    # 实时评估：11 币并行拉数据（原来串行 88 个请求太慢）
    def _fetch(item):
        _k, _inst = item
        _data, _meta = core.build_data(_inst, now)
        return _k, _inst, core.evaluate(_data), _meta
    with ThreadPoolExecutor(max_workers=len(core.SYMS)) as _ex:
        _res = list(_ex.map(_fetch, list(core.SYMS.items())))
    evals, metas, infos = {}, {}, {}
    for _k, _inst, _ev, _meta in _res:
        evals[_k], metas[_k] = _ev, _meta
    # 合约规格一次拉全（原来每币 1 次）
    try:
        for _d in c.public("/api/v5/public/instruments", {"instType": "SWAP"}):
            if _d.get("instId") in core.SYMS.values():
                c._inst[_d["instId"]] = _d
    except Exception as e:  # noqa: BLE001
        print(f"[warn] instruments prefetch 失败: {e}")
    for key, inst in core.SYMS.items():
        try:
            infos[key] = c.instrument(inst)
        except Exception as e:  # noqa: BLE001
            print(f"[warn] instrument {inst} 获取失败: {e}")
    # 最新成交价快照（一次请求）：用于入场名义/止损，与实际下单价接近
    px_map = {}
    try:
        for _tk in c.public("/api/v5/market/tickers", {"instType": "SWAP"}):
            if _tk.get("instId") in core.SYMS.values():
                try:
                    px_map[_tk["instId"]] = float(_tk.get("last") or 0)
                except Exception:  # noqa: BLE001
                    pass
    except Exception as e:  # noqa: BLE001
        print(f"[warn] tickers 获取失败: {e}")
    fetch_sec = time.time() - t_start
    ts_list = [e["bar_ts"] for e in evals.values()]
    bar_ts = max(set(ts_list), key=ts_list.count)
    stale = [k for k, e in evals.items() if e["bar_ts"] != bar_ts]
    if stale:
        print(f"[warn] 行情滞后币 {stale}，本轮跳过其信号/离场")
    if state.get("last_processed_bar") == bar_ts:
        print(f"[{core._iso(now)}] already processed bar {core._utc(bar_ts)} UTC")
        return
    delay_min = (now - (bar_ts + 3600)) / 60.0
    if delay_min > 60:
        print(f"[warn] 当前距 K 线收盘 {delay_min:.1f} 分钟，超过 60 分钟不再新开仓（仍处理离场/对账）")

    # 账户与持仓对账
    bal = c.balance() if live else {}
    pos_list = c.positions() if live else []
    exch_pos = {}
    for p in pos_list:
        inst = p.get("instId")
        sz = float(p.get("pos", "0") or 0)
        if abs(sz) > 0:
            exch_pos[inst] = p
    total_eq = float(bal.get("totalEq") or 0) if live else 0.0
    total_equity = total_eq if live else 10000.0
    avail_margin = None
    if live:
        for _d in (bal.get("details") or []):
            if _d.get("ccy") == "USDT":
                try:
                    avail_margin = float(_d.get("availBal") or 0)
                except Exception:  # noqa: BLE001
                    avail_margin = None
                break
    open_count = len(exch_pos) if live else sum(1 for c in state["coins"].values() if c["position"])

    # 初始化/补齐币子账户权益（仅作记账；实盘仓位按总权益算）
    if not state["coins"]:
        per = (total_eq / len(core.SYMS)) if live else 10000.0
        state["coins"] = {k: {"inst": inst, "equity": per if per > 0 else 10000.0, "position": None}
                          for k, inst in core.SYMS.items()}
        if live:
            print(f"初始化虚拟子账户：totalEq={total_eq} / {len(core.SYMS)} = {per:.2f} U")
    else:
        missing = [k for k in core.SYMS if k not in state["coins"]]
        if missing:
            per = (total_eq / len(core.SYMS)) if live else 10000.0
            for k in missing:
                state["coins"][k] = {"inst": core.SYMS[k], "equity": per if per > 0 else 10000.0, "position": None}
            print(f"[info] 新增币种子账户 {missing}，每币 {per:.2f} U")

    for key, coin in state["coins"].items():
        if key in stale:
            continue
        inst = coin["inst"]
        ev, meta = evals[key], metas[key]
        pos = coin["position"]
        if pos:
            tag = "long" if pos["side"] == 1 else "short"
            # 交易所已无持仓（被条件止损打掉 / 手动平仓）
            if live and inst not in exch_pos:
                exit_px = pos["stop"]
                sign = 1 if pos["side"] == 1 else -1
                pnl = sign * (exit_px - pos["entry_price"]) * pos["qty"] - pos["entry_fee"] - pos["qty"] * exit_px * FEE
                coin["equity"] += pnl
                coin["position"] = None
                rec = {"type": "exit", "ts": core._iso(now), "bar": core._utc(bar_ts), "coin": key, "side": tag,
                       "reason": "exchange_sl_or_manual", "exit_price": exit_px, "pnl_est": float(pnl),
                       "equity_after": float(coin["equity"])}
                log_event(rec)
                print("EXIT(exchange)", json.dumps(rec, ensure_ascii=False))
                open_count = max(0, open_count - 1)
                continue
            # v4 离场条件（连续2根收盘确认）
            if ev["sides"][tag]["exit_now"]:
                px_now = ev["price"]
                if live:
                    try:
                        c.cancel_algos(inst)
                        c.close_position(inst, "long" if pos["side"] == 1 else "short")
                        sign = 1 if pos["side"] == 1 else -1
                        pnl = sign * (px_now - pos["entry_price"]) * pos["qty"] - pos["entry_fee"] - pos["qty"] * px_now * FEE
                        coin["equity"] += pnl
                        coin["position"] = None
                        rec = {"type": "exit", "ts": core._iso(now), "bar": core._utc(bar_ts), "coin": key, "side": tag,
                               "reason": "exit_confirm2", "exit_price": px_now, "pnl_est": float(pnl),
                               "equity_after": float(coin["equity"])}
                        log_event(rec)
                        print("EXIT", json.dumps(rec, ensure_ascii=False))
                        open_count = max(0, open_count - 1)
                    except Exception as e:  # noqa: BLE001
                        print(f"[ERROR] 平仓 {key} 失败: {e}")
                else:
                    print(f"[dry-run] 将平仓 {key} {tag} @ ~{px_now:.6g}")
            # 浮盈锁利：已收盘 1h 收盘价达 3.5R → 撤旧条件止损、改挂 +0.4R（只上调一次）
            init_dist = pos.get("init_dist") or abs(pos["entry_price"] - pos["stop"])
            sgn = 1 if pos["side"] == 1 else -1
            trig_px = pos["entry_price"] + sgn * LOCK_TRIGGER_R * init_dist
            new_stop_raw = pos["entry_price"] + sgn * LOCK_PROFIT_R * init_dist
            reached = (ev["price"] >= trig_px) if pos["side"] == 1 else (ev["price"] <= trig_px)
            improved = (new_stop_raw > pos["stop"]) if pos["side"] == 1 else (new_stop_raw < pos["stop"])
            if reached and improved and not pos.get("locked"):
                tick = float(infos[key].get("tickSz", "0") or 0) if key in infos else 0.0
                new_stop = round_tick(new_stop_raw, tick) if tick > 0 else new_stop_raw
                old_stop = pos["stop"]
                close_side = "sell" if pos["side"] == 1 else "buy"
                ps = "long" if pos["side"] == 1 else "short"
                if live:
                    try:
                        c.cancel_algos(inst)
                        resp = c.place_stop_algo(inst, pos["contracts"], new_stop, close_side, ps)
                        ok = str(resp.get("code")) == "0"
                        if ok:
                            pos["stop"] = new_stop
                            pos["locked"] = True
                            pos["locked_at"] = core._iso(now)
                            rec = {"type": "lock", "ts": core._iso(now), "bar": core._utc(bar_ts), "coin": key,
                                   "side": tag, "trigger_px": round(trig_px, 8), "close_px": ev["price"],
                                   "old_stop": old_stop, "new_stop": new_stop, "lock_r": LOCK_PROFIT_R,
                                   "resp_code": resp.get("code")}
                            log_event(rec)
                            print("LOCK", json.dumps(rec, ensure_ascii=False))
                        else:
                            print(f"[ERROR] 锁利挂单 {key} 失败: {json.dumps(resp, ensure_ascii=False)[:300]}")
                            log_event({"type": "lock_fail", "ts": core._iso(now), "coin": key, "resp": resp})
                            try:
                                c.place_stop_algo(inst, pos["contracts"], old_stop, close_side, ps)
                                print(f"[recover] {key} 已恢复原止损 {old_stop}")
                            except Exception as e2:  # noqa: BLE001
                                print(f"[ERROR] 恢复原止损 {key} 失败: {e2}")
                    except Exception as e:  # noqa: BLE001
                        print(f"[ERROR] 锁利 {key} 失败: {e}")
                        log_event({"type": "lock_error", "ts": core._iso(now), "coin": key, "error": str(e)[:300]})
                        try:
                            c.place_stop_algo(inst, pos["contracts"], old_stop, close_side, ps)
                            print(f"[recover] {key} 已恢复原止损 {old_stop}")
                        except Exception as e2:  # noqa: BLE001
                            print(f"[ERROR] 恢复原止损 {key} 失败: {e2}")
                else:
                    print(f"[dry-run] 将锁利 {key} {tag}: stop {old_stop} -> {new_stop:.6g} (触发价 {trig_px:.6g}, 收盘 {ev['price']:.6g})")
        else:
            # 新开仓
            if delay_min > 60 or total_equity <= 0:
                continue
            if live and inst in exch_pos:
                print(f"[warn] {key} 交易所有持仓但状态无记录，跳过开仓（请人工核对）")
                continue
            if open_count >= MAX_POSITIONS:
                print(f"[skip] 已有 {open_count} 单持仓，达到上限 {MAX_POSITIONS}，今日不开 {key}")
                continue
            for side, tag in ((1, "long"), (-1, "short")):
                sr = ev["sides"][tag]
                if not sr["signal"]:
                    continue
                px = px_map.get(inst) or ev["price"]
                if not px or not ev["atr1"] > 0 or key not in infos:
                    continue
                info = infos[key]
                pl = plan_order(total_equity, avail_margin, px, ev["atr1"], info)
                if not pl:
                    print(f"[warn] {key} {tag} 信号但名义/张数/保证金不足，跳过：totalEq={total_equity:.1f} avail={avail_margin} px={px} atr={ev['atr1']}")
                    continue
                sd = stop_distance(ev["atr1"], px)
                tick = float(info.get("tickSz", "0") or 0)
                stop = round_tick(px - sd if side == 1 else px + sd, tick) if tick > 0 else (px - sd if side == 1 else px + sd)
                nod = {"instId": inst, "side": "buy" if side == 1 else "sell", "contracts": pl["contracts"],
                       "entry_px": px, "stop": stop, "stop_pct": round(sd / px * 100, 2),
                       "notional": round(pl["notional"], 2), "leverage": pl["leverage"],
                       "margin": round(pl["margin"], 2), "risk_pct_total": round(pl["risk_pct"], 2)}
                if dry_run or not live:
                    print("[plan]", json.dumps(nod, ensure_ascii=False))
                    break
                try:
                    c.set_leverage(inst, pl["leverage"], "isolated")
                    cl = f"v4{int(time.time()*1000)}{key}"
                    resp = c.place_entry(inst, nod["side"], nod["contracts"], stop, cl)
                    ok = str(resp.get("code")) == "0"
                    print("ENTRY", "OK" if ok else "FAIL", json.dumps(resp, ensure_ascii=False)[:500])
                    if ok:
                        open_count += 1
                        fill = None
                        try:
                            time.sleep(0.6)
                            _od = c.private("GET", "/api/v5/trade/order", params={"instId": inst, "clOrdId": cl})
                            _o0 = (_od.get("data") or [{}])[0]
                            if float(_o0.get("avgPx") or 0) > 0:
                                fill = float(_o0["avgPx"])
                        except Exception:  # noqa: BLE001
                            pass
                        entry_used = fill or px
                        qty_coin = pl["contracts"] * float(info["ctVal"])
                        coin["position"] = {"side": side, "entry_bar_ts": bar_ts,
                                            "entry_price": entry_used, "stop": stop, "qty": qty_coin,
                                            "contracts": pl["contracts"], "notional": pl["notional"],
                                            "leverage": pl["leverage"], "margin": pl["margin"],
                                            "entry_fee": pl["notional"] * FEE, "clOrdId": cl,
                                            "init_dist": sd, "locked": False,
                                            "opened_at": core._iso(now)}
                        if avail_margin is not None:
                            avail_margin = max(0.0, avail_margin - pl["margin"])
                        log_event({"type": "entry", "ts": core._iso(now), "bar": core._utc(bar_ts), "coin": key,
                                   "side": tag, **nod, "clOrdId": cl, "fill_px": entry_used,
                                   "fetch_sec": round(fetch_sec, 2), "order_delay_sec": round(time.time() - (bar_ts + 3600), 1)})
                    else:
                        log_event({"type": "entry_fail", "ts": core._iso(now), "coin": key, "side": tag,
                                   "resp": resp})
                except Exception as e:  # noqa: BLE001
                    print(f"[ERROR] 开仓 {key} 失败: {e}")
                    log_event({"type": "entry_error", "ts": core._iso(now), "coin": key, "error": str(e)[:300]})
                break

    if live:
        state["last_processed_bar"] = bar_ts
        state["mode"] = "demo" if c.demo else "live"
        save_state(state)
    print("done. bar", core._utc(bar_ts), "state:", json.dumps(
        {k: {"eq": round(v["equity"], 1), "pos": (None if not v["position"] else (v["position"]["side"], v["position"]["contracts"]))}
         for k, v in state["coins"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "plan"
    demo = "--demo" in sys.argv
    if cmd == "plan":
        cmd_plan()
    elif cmd == "check":
        cmd_check(demo)
    elif cmd == "step":
        cmd_step(demo=demo, dry_run="--dry-run" in sys.argv)
    else:
        print(__doc__)
