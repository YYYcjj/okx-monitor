#!/usr/bin/env python3
"""
TrendWatch 走势图数据生成（2026-09-22 更新为**统一策略**口径）

用途：为 gh-pages 上的走势图页面（charts.html）生成 charts_data.json。
要点：
  1. 指标一律复用 tw_calc / tw_conf（与推送口径同源，避免两套逻辑分叉）。
  2. 判定口径 = 2026-09-22 起生效的**单一策略**（与 tw_calc.classify 一一对应，仅拆开展示）：
       固定门：ADX(1h)>20 ｜ ATR/价 0.5-2% ｜ 目标空间 >10%（目标取日线最近 swing 高/低）
       ① 1小时不与日线反向（1h 横盘或同向放行）  ② 日线在关键位置（±2.5% 贴日线 swing 低/高）
       ③ 日线 SRSI 超买超卖位（多<25 / 空>75）   ④ 4小时 SRSI 不在反向极值（多≤80 / 空≥20）
  3. 页面**不发任何外部请求**：K 线、SRSI、当日已推送列表全部内嵌，
     所以手机/受限网络下也能打开（这是它和浏览器直连版的根本区别）。
  4. 输出做数值压缩（5 位有效数字 + 精简分隔符），100 币约 1.5-2 MB。

每个币输出：
  - 1D / 4H / 1H K 线（最近 90 根，升序，[ts_sec, o, h, l, c]）
  - SRSI 1d / 1h 序列（需右对齐到对应 K 线末端）
  - ADX(1h)、ATR/价、SRSI 三周期末值（1d/1h/4h）、四周期结构方向（1d/4h/1h/15m）
  - 日线 swing 高/低点（价位 + 时间）
  - 七道门的逐门通过情况 + 方向 / 目标位 / 空间

币种范围：OKX USDT 永续加密币，24h USDT 成交额前 50（剔除代币化股票/商品/法币）。
"""

import json
import os
import time
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation

import requests

from tw_conf import (OKX, SWING_P, ADX_THRESHOLD, ATR_MIN_RATIO, ATR_MAX_RATIO,
                     SRSI_LOW, SRSI_HIGH, SRSI1D_LOW, SRSI1D_HIGH,
                     NEAR_LEVEL_PCT, MIN_SPACE_PCT,
                     MIN_SWING_PCT_1H, MIN_SWING_PCT_1D, MIN_SWING_PCT_4H,
                     MIN_SWING_PCT_15M, STATE_FILE)
from tw_calc import (calc_stoch_rsi_series, srsi_last, calc_atr, calc_adx,
                     structure_dir, find_swings, near_key_level)
from v2_metrics import evaluate_v2

# 注：`s4h`（4h SRSI）现在是**统一策略的第四道门（反向极值保险）**，因此随本文件输出；
# 4h 结构方向（d4h）只用 MIN_SWING_PCT_4H 算出来做展示，不参与判定。


FIXED = ["ORDI", "PUMP", "HUMA", "WLD", "APR", "BTC", "APT"]   # 固定监控币
SCAN_TOP = 50           # 热门币种：24h USDT 成交额前 N（仅 instCategory=1 加密币）
MAX_PRICE_DECIMALS = 6   # 价格小数位超过6位的币不选（如 PEPE 0.0000038783）
BARS = 90               # 每个周期取多少根（够指标预热 + 看图）
EXCL = ("BRL", "EUR", "TRY", "DAI", "USDC", "RUB")
LIM = {"1D": BARS, "4H": BARS, "1H": BARS, "15m": BARS}


def r5(x):
    """5 位有效数字，压缩 JSON 体积（价格精度足够看图与算指标）。

    注意：OKX 接口返回的 OHLC 是**字符串**，必须先 float() 再格式化，
    否则 f"{'123.4':.5g}" 会抛异常 → 被 fetch 的 except 吞掉 → 整轮空跑。
    （2026-09-20 实战踩坑：100 币每币重试 4 次 ×0.5s，正好把 15 分钟作业撑爆）
    """
    if x is None:
        return None
    return float(f"{float(x):.5g}")


def fetch(inst, bar, limit=LIM["1D"]):
    """取 K 线，返回 [[ts_sec, o, h, l, c], ...] 升序；失败返回 None。

    OKX /market/candles 单次最多 300 根；超过300用 after 游标向前翻页。
    目前只有 4H 要 500 根（v2 的4h区域回看500），1D/1H/15m 仍90根。
    """
    limit = int(limit)
    for attempt in range(4):
        try:
            by_ts = {}
            cursor = None
            while len(by_ts) < limit:
                n = min(300, limit - len(by_ts))
                params = {"instId": inst, "bar": bar, "limit": str(n)}
                if cursor is not None:
                    params["after"] = cursor
                r = requests.get(f"{OKX}/api/v5/market/candles", params=params, timeout=12)
                if r.status_code == 429:
                    time.sleep(2.0)
                    continue
                d = r.json()
                if d.get("code") != "0":
                    break
                data = d.get("data") or []
                if not data:
                    break
                for c in data:
                    ts = int(c[0]) // 1000
                    by_ts[ts] = [ts, r5(c[1]), r5(c[2]), r5(c[3]), r5(c[4])]
                oldest = min(int(c[0]) for c in data)
                if cursor is not None and oldest >= int(cursor):
                    break  # 没再拿到更旧的数据，避免死循环
                cursor = str(oldest)
                if len(data) < n:
                    break
                time.sleep(0.06)
            if by_ts:
                rows = [by_ts[k] for k in sorted(by_ts)][-limit:]
                return rows
        except Exception as e:
            # 打出异常：否则字段/类型问题会被静默重试吞掉（2026-09-20 空跑 15 分钟就是栽这）
            print(f"    fetch {inst} {bar} 第{attempt + 1}次失败: {type(e).__name__}: {e}", flush=True)
            time.sleep(0.5)
        time.sleep(0.06)
    return None

def today_pushed():
    """当日已推送的信号键（形如 SPACE|趋势多），用于页面标注与排序。"""
    try:
        if os.path.exists(STATE_FILE):
            st = json.load(open(STATE_FILE))
            today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
            return sorted(st.get(today, []))
    except Exception as e:
        print("read pushed_state failed:", e)
    return []


def pick_coins():
    """热门币种前 SCAN_TOP：OKX USDT 永续加密币，按 24h USDT 成交额排序。

    严格不加入固定监控/当日已推送的场外币；只从这 N 个里面选。
    instCategory=1 是加密币；3=代币化股票，4=大宗商品，排除。
    成交额 = volCcy24h（币本位成交量） * last（USDT 价）。
    再剔除当前 last 价小数位 > MAX_PRICE_DECIMALS 的币。
    """
    try:
        r = requests.get(f"{OKX}/api/v5/market/tickers",
                         params={"instType": "SWAP"}, timeout=20)
        tickers = r.json().get("data") or []
        if not tickers:
            raise RuntimeError("tickers empty")
        ir = None
        for _ in range(3):
            try:
                ir = requests.get(f"{OKX}/api/v5/public/instruments",
                                  params={"instType": "SWAP"}, timeout=20)
                if ir.json().get("data"):
                    break
            except Exception as e:
                print("instruments retry:", type(e).__name__, e)
                time.sleep(1)
        cat = {x["instId"]: str(x.get("instCategory", "")) for x in (ir.json().get("data") or [])} if ir else {}
        if not cat:
            raise RuntimeError("instruments empty; refuse to guess crypto vs tokenized stock")
        items = []
        decimal_excluded = []
        for t in tickers:
            iid = t.get("instId", "")
            if not iid.endswith("-USDT-SWAP") or cat.get(iid) != "1" or any(x in iid for x in EXCL):
                continue
            try:
                q = float(t.get("volCcy24h", 0)) * float(t.get("last", 0))
                d = Decimal(str(t.get("last", "0"))).normalize()
                places = max(0, -d.as_tuple().exponent)
            except (Exception, InvalidOperation):
                q = 0.0
                places = 99
            items.append((iid, q, places, str(t.get("last", ""))))
        items.sort(key=lambda x: -x[1])
        # 先取成交额前50，再剔除其中价格小数位>6的币；不向后补位。
        top = items[:SCAN_TOP]
        order = []
        for inst, _, places, last in top:
            if places > MAX_PRICE_DECIMALS:
                decimal_excluded.append((inst.replace("-USDT-SWAP", ""), places, last))
            else:
                order.append(inst.replace("-USDT-SWAP", ""))
        if decimal_excluded:
            print("excluded from hot top50: price decimals >", MAX_PRICE_DECIMALS, ":", decimal_excluded, flush=True)
        print("hot top", SCAN_TOP, "by 24h USDT turnover, price decimals <=", MAX_PRICE_DECIMALS, ":",
              ", ".join(order[:12]), "...", flush=True)
        return order
    except Exception as e:
        print("pick_coins failed:", type(e).__name__, e)
        raise


def build_coin(name):
    inst = f"{name}-USDT-SWAP"
    d1 = fetch(inst, "1D")
    h4 = fetch(inst, "4H", 500)   # v2 4h区域回看500
    h1 = fetch(inst, "1H")
    m15 = fetch(inst, "15m")
    if not d1 or not h1:
        return None

    closes1 = [c[4] for c in d1]
    closes1h = [c[4] for c in h1]
    highs1h = [c[2] for c in h1]; lows1h = [c[3] for c in h1]
    highs4h = [c[2] for c in (h4 or [])]; lows4h = [c[3] for c in (h4 or [])]
    highs1d = [c[2] for c in d1]; lows1d = [c[3] for c in d1]

    kv1 = calc_stoch_rsi_series(closes1)
    kv1h = calc_stoch_rsi_series(closes1h)
    atr1h = calc_atr(highs1h, lows1h, closes1h)
    adx1h = calc_adx(highs1h, lows1h, closes1h)
    if not kv1 or not kv1h or atr1h is None or adx1h is None:
        return None

    s1, s1h = srsi_last(kv1), srsi_last(kv1h)
    atr_ratio = atr1h / closes1h[-1] if closes1h[-1] > 0 else 0.0
    d1h = structure_dir(highs1h, lows1h, min_pct=MIN_SWING_PCT_1H)
    d4h = (structure_dir(highs4h, lows4h, min_pct=MIN_SWING_PCT_4H) if h4 else 0)
    d1d = structure_dir(highs1d, lows1d, min_pct=MIN_SWING_PCT_1D)
    d15m = (structure_dir([c[2] for c in m15], [c[3] for c in m15], min_pct=MIN_SWING_PCT_15M)
            if m15 else 0)
    sh1d, sl1d = find_swings(highs1d, lows1d, p=SWING_P)
    # 4h SRSI 末值（统一策略第四道门「不在反向极值」用；2026-09-22 起参与判定）
    kv4 = calc_stoch_rsi_series([c[4] for c in h4]) if h4 else None
    s4h = srsi_last(kv4) if kv4 else None
    price = closes1[-1]

    # ---- 逐门判定（与 tw_calc.classify 的**统一策略**口径完全一致，仅拆开展示）----
    # 固定门：ADX>20 ｜ ATR 区间 ｜ 目标空间 >10%（目标取日线最近 swing 高/低）
    adx_ok = adx1h >= ADX_THRESHOLD
    atr_ok = ATR_MIN_RATIO < atr_ratio < ATR_MAX_RATIO
    # ① 1小时不与日线反向（日线非横盘，且 1h 为横盘或与日线同向）
    dir1h_ok = (d1d != 0 and d1h in (0, d1d))
    # ② 日线在关键位置（多贴日线 swing low，空贴日线 swing high，±2.5%）
    if dir1h_ok:
        levels = [p for _, p in (sl1d[-2:] if d1d == 1 else sh1d[-2:])]
        level_ok = near_key_level(price, levels)
    else:
        level_ok = False
    # ③ 日线 SRSI 超买超卖位（多 <25 / 空 >75；2026-09-22 由 20/80 放宽）
    srsi1d_ok = bool(dir1h_ok and ((s1 < SRSI1D_LOW) if d1d == 1 else (s1 > SRSI1D_HIGH)))
    # ④ 4小时 SRSI 不在反向极值（多 ≤80 / 空 ≥20；反向极值判据仍是 SRSI_LOW/HIGH）
    not_rev4h_ok = bool(dir1h_ok and s4h is not None and
                        (s4h <= SRSI_HIGH if d1d == 1 else s4h >= SRSI_LOW))

    # 目标位与空间（按日线方向取）
    target = None
    if d1d == 1 and sh1d:
        target = sh1d[-1][1]
    elif d1d == -1 and sl1d:
        target = sl1d[-1][1]
    space_pct = None
    if target and price > 0:
        sp = (target - price) / price if d1d == 1 else (price - target) / price
        space_pct = sp * 100.0
    space_ok = space_pct is not None and space_pct > MIN_SPACE_PCT

    dir_cn = {1: "多", -1: "空"}.get(d1d)
    signal = bool(adx_ok and atr_ok and dir1h_ok and level_ok
                  and srsi1d_ok and not_rev4h_ok and space_ok)

    # ---- v2 技术面快照（Top5 页面用）----
    v2 = evaluate_v2(d1, h4, h1)

    # SRSI 序列右对齐到对应 K 线末端（长度短于 K 线，页面按下标偏移对齐）
    return {
        "name": name, "inst": inst, "price": r5(price),
        "d1": d1, "h4": (h4 or [])[-BARS:], "h1": h1, "v2": v2,
        "srsi1d": [round(v, 1) for v in kv1[-BARS:]],
        "srsi1h": [round(v, 1) for v in kv1h[-BARS:]],
        "adx1h": round(adx1h, 1), "atr_pct": round(atr_ratio * 100, 2),
        "s1": round(s1, 1), "s1h": round(s1h, 1),
        "s4h": None if s4h is None else round(s4h, 1),
        "d1d": d1d, "d4h": d4h, "d1h": d1h, "d15m": d15m,
        "sh1d": [[d1[i][0], r5(p)] for i, p in sh1d[-4:]],
        "sl1d": [[d1[i][0], r5(p)] for i, p in sl1d[-4:]],
        "target": r5(target) if target else None,
        "space_pct": None if space_pct is None else round(space_pct, 1),
        "signal": signal, "kind": "日线", "dir": dir_cn,
        # 七道门：前四道 = 策略四条件（①②③④），后三道 = 固定门（页面里设为必选）
        "gates": {"dir1h": dir1h_ok, "level": level_ok,
                  "srsi1d": srsi1d_ok, "not_rev4h": not_rev4h_ok,
                  "space": space_ok, "adx": adx_ok, "atr": atr_ok},
    }


def main():
    pushed = today_pushed()
    names = pick_coins()
    print(f"coins: {len(names)}  ({', '.join(names[:12])} ...)", flush=True)
    print(f"pushed today: {pushed}", flush=True)

    coins = []
    fails = 0
    for i, nm in enumerate(names):
        c = build_coin(nm)
        if c:
            coins.append(c)
            print(f"  {nm}: SRSI {c['s1']}/{c['s1h']}/{c['s4h']} ADX {c['adx1h']} "
                  f"ATR {c['atr_pct']}% 结构 {c['d1d']}/{c['d1h']}/{c['d4h']} "
                  f"空间 {c['space_pct']} 信号 {'★' if c['signal'] else '-'}", flush=True)
        else:
            fails += 1
            print(f"  {nm}: 数据不足，跳过", flush=True)
            # 快速失败：前 5 个全部取数失败，基本是接口/字段异常，别空跑到超时
            if fails == i + 1 and fails >= 5:
                raise SystemExit("前 5 个币全部取数失败，疑似接口或字段异常，提前终止")
        time.sleep(0.05)

    # 排序：新的 v2 分数优先，其次信号/固定监控。
    def key(c):
        return (-c.get("v2", {}).get("score", 0),
                0 if c["signal"] else 1,
                0 if c["name"] in FIXED else 1)
    coins.sort(key=key)

    out = {
        "generated_at": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M CST"),
        "pushed_today": pushed,
        "fixed": FIXED,
        "universe": {"label": "OKX USDT永续加密币 · 24h USDT成交额热门前50", "scan_top": SCAN_TOP, "category": "instCategory=1", "max_price_decimals": MAX_PRICE_DECIMALS, "manually_added": False},
        "params": {"ADX": ADX_THRESHOLD,
                   "ATR": [ATR_MIN_RATIO * 100, ATR_MAX_RATIO * 100],
                   "SRSI": [SRSI_LOW, SRSI_HIGH],          # ④ 反向极值判据（图上 20/80 虚线也是它）
                   "SRSI1D": [SRSI1D_LOW, SRSI1D_HIGH],    # ③ 日线触发门槛
                   "LEVEL_PCT": round(NEAR_LEVEL_PCT * 100, 1),
                   "SPACE_MIN": MIN_SPACE_PCT},
        "coins": coins,
    }
    with open("charts_data.json", "w") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))

    kb = os.path.getsize("charts_data.json") / 1024
    sigs = sum(1 for c in coins if c["signal"])
    print(f"\nwrote charts_data.json: {len(coins)} coins, {kb:.0f} KB, 统一策略命中 {sigs} 个")
    if kb > 8192:
        raise SystemExit("charts_data.json 超过 8 MB，需下调 BARS 或 SCAN_TOP")


if __name__ == "__main__":
    main()
