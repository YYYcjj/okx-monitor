#!/usr/bin/env python3
"""消息面雷达数据：近期新闻 + 恐惧贪婪指数 + 本周宏观日历 -> intel_data.json

给 gh-pages 的 intel.html 用。与本地 mtf-replay/server.py 的 /api/intel 输出同一套结构。
只依赖 requests（GitHub Actions 的 trend-watch.yml 已安装）。
"""
from __future__ import annotations

import html
import gzip
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

from news_scoring import analyze_news

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
OUT = Path(__file__).resolve().parent / "intel_data.json"

NEWS_FEEDS = {
    "Cointelegraph": "https://cointelegraph.com/rss",
    "Decrypt": "https://decrypt.co/feed",
    "TheBlock": "https://www.theblock.co/rss.xml",
    "BitcoinMagazine": "https://bitcoinmagazine.com/feed",
    "BeInCrypto": "https://beincrypto.com/feed/",
    "UToday": "https://u.today/rss",
}


def clean(v, n=240):
    v = html.unescape(str(v or "")).replace("\xa0", " ")
    v = re.sub(r"<[^>]+>", " ", v)
    v = re.sub(r"\s+", " ", v).strip()
    return v[:n]


def parse_feed(raw: bytes):
    root = ET.fromstring(raw)
    ns = "{http://www.w3.org/2005/Atom}"
    entries = root.findall(".//item")
    if not entries:
        entries = root.findall(".//" + ns + "entry")
    out = []
    for it in entries:
        atom = it.tag.endswith("entry")
        title = clean(it.findtext(ns + "title") if atom else it.findtext("title"))
        if atom:
            le = it.find(ns + "link")
            link = (le.get("href") if le is not None else "") or ""
            date_text = it.findtext(ns + "published") or it.findtext(ns + "updated")
        else:
            link = (it.findtext("link") or "").strip()
            date_text = it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date")
        if not title or not date_text:
            continue
        try:
            dt = parsedate_to_datetime(date_text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            ts = int(dt.astimezone(timezone.utc).timestamp())
        except (TypeError, ValueError, OverflowError):
            continue
        out.append({"time": ts, "title": title, "url": link})
    return out


def fetch_feed(url, source):
    r = requests.get(url, headers={"User-Agent": UA}, timeout=18)
    r.raise_for_status()
    items = parse_feed(r.content)
    for it in items:
        it["source"] = source
    return items


CATS = (
    ("macro", re.compile(
        r"\b(fed|fomc|federal reserve|central bank|rate cut|rate hike|interest rate|inflation|"
        r"cpi|ppi|gdp|payrolls?|nonfarm|jobs report|unemployment|treasury|yield|dollar|dxy|"
        r"ecb|boj|bank of japan|recession|tariff|stimulus|liquidity|debt ceiling|government shutdown)\b",
        re.I)),
    ("etf", re.compile(
        r"\b(etf|etfs|grayscale|blackrock|fidelity|bitwise|vaneck|spot bitcoin|inflow|outflow)\b", re.I)),
    ("regulation", re.compile(
        r"\b(sec|cftc|doj|regulat\w*|lawsuit|court|ban|bans|banned|policy|congress|senate|"
        r"white house|tax|sanction\w*|license|mica)\b", re.I)),
    ("exchange", re.compile(
        r"\b(binance|coinbase|kraken|okx|bybit|upbit|bithumb|exchange|listing|listings|delist\w*)\b",
        re.I)),
    ("risk", re.compile(
        r"\b(hack\w*|exploit\w*|stolen|breach|rug pull|bankrupt\w*|insolven\w*|"
        r"liquidation\w*|fraud|ponzi|depeg\w*)\b", re.I)),
    ("project", re.compile(
        r"\b(mainnet|testnet|upgrade|fork|partnership|integrat\w*|acquir\w*|buyback|burn|"
        r"token unlock|unlock|launch\w*|release\w*)\b", re.I)),
    ("market", re.compile(
        r"\b(price|rally|surge|crash|plunge|bull|bear|resistance|support|breakout|"
        r"record high|all-time high|ath|correction)\b", re.I)),
)
POS = re.compile(
    r"\b(surge\w*|jump\w*|rally\w*|soar\w*|gain\w*|ris(?:e|es|ing)|rose|climb\w*|rebound\w*|"
    r"breakout|record high|all-time high|approv\w*|adopt\w*|inflow\w*|bullish|bull run|"
    r"partnership|upgrade\w*|buyback|burn\w*)\b", re.I)
NEG = re.compile(
    r"\b(crash\w*|plunge\w*|drop\w*|fall\w*|fell|slide\w*|slump\w*|loss\w*|hack\w*|exploit\w*|"
    r"stolen|breach|lawsuit|sue\w*|ban\w*|reject\w*|outflow\w*|bearish|delist\w*|"
    r"liquidat\w*|bankrupt\w*|fraud|scam|depeg\w*|warning)\b", re.I)
TICKERS = {
    "BTC": re.compile(r"\b(BTC|Bitcoin)\b"),
    "ETH": re.compile(r"\b(ETH|Ethereum)\b", re.I),
    "SOL": re.compile(r"\b(SOL|Solana)\b", re.I),
    "XRP": re.compile(r"\b(XRP|Ripple)\b", re.I),
    "BNB": re.compile(r"\b(BNB|Binance Coin)\b", re.I),
    "DOGE": re.compile(r"\b(DOGE|Dogecoin)\b", re.I),
    "TRX": re.compile(r"\b(TRX|Tron|TRON)\b"),
    "ADA": re.compile(r"\b(ADA|Cardano)\b", re.I),
    "AVAX": re.compile(r"\b(AVAX|Avalanche)\b", re.I),
    "LTC": re.compile(r"\b(LTC|Litecoin)\b", re.I),
    "LINK": re.compile(r"\b(LINK|Chainlink)\b", re.I),
    "SHIB": re.compile(r"\b(SHIB|Shiba Inu)\b", re.I),
    "PEPE": re.compile(r"\b(PEPE|Pepe)\b", re.I),
    "NEAR": re.compile(r"\bNEAR\b|Near Protocol|NEARUSDT"),
    "SUI": re.compile(r"\b(SUI|Sui)\b"),
    "APT": re.compile(r"\b(APT|Aptos)\b", re.I),
    "ARB": re.compile(r"\b(ARB|Arbitrum)\b", re.I),
    "UNI": re.compile(r"\b(UNI|Uniswap)\b", re.I),
    "AAVE": re.compile(r"\b(AAVE|Aave)\b", re.I),
    "ZEC": re.compile(r"\b(ZEC|Zcash)\b", re.I),
    "HYPE": re.compile(r"\b(HYPE|Hyperliquid)\b", re.I),
    "TON": re.compile(r"\b(TON|Toncoin)\b"),
}


def annotate(it):
    title = it.get("title") or ""
    cats = [name for name, rx in CATS if rx.search(title)]
    p, n = len(POS.findall(title)), len(NEG.findall(title))
    r = dict(it)
    r.update({
        "cats": cats,
        "bias": "positive" if p > n else ("negative" if n > p else "neutral"),
        "tickers": [s for s, rx in TICKERS.items() if rx.search(title)],
        "hot": bool(set(cats) & {"macro", "etf", "regulation", "exchange", "risk"}),
    })
    return r


def build_news(now):
    cutoff = int(now.timestamp()) - 48 * 3600
    jobs = dict(NEWS_FEEDS)
    # NewsBTC 的通用 feed 只有10条；补当天/昨天归档，尽量覆盖48小时。
    for days in (0, 1):
        d = (now - timedelta(days=days)).date()
        jobs["NewsBTC" if days == 0 else "NewsBTC_old"] = (
            f"https://www.newsbtc.com/{d.year}/{d.month:02d}/{d.day:02d}/feed/"
        )
    items, errors = [], []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(fetch_feed, url, src): src for src, url in jobs.items()}
        for fut in as_completed(futs):
            src = futs[fut]
            try:
                items.extend(fut.result())
            except Exception as exc:  # noqa: BLE001
                errors.append(src + ": " + str(exc)[:120])
    # 归并两个 NewsBTC 归档来源名
    normalized, seen_links, seen_titles = [], set(), set()
    for it in items:
        if it.get("source", "").startswith("NewsBTC"):
            it["source"] = "NewsBTC"
        if not (cutoff <= it.get("time", 0) <= int(now.timestamp()) + 300):
            continue
        link = it.get("url") or ""
        tk = re.sub(r"\W+", "", (it.get("title") or "").lower())[:90]
        if (link and link in seen_links) or (tk and tk in seen_titles):
            continue
        if link:
            seen_links.add(link)
        if tk:
            seen_titles.add(tk)
        normalized.append(it)
    normalized.sort(key=lambda x: x.get("time", 0), reverse=True)
    return [annotate(x) for x in normalized[:140]], errors


def build_fng():
    r = requests.get("https://api.alternative.me/fng/?limit=30&format=json",
                     headers={"User-Agent": UA}, timeout=16)
    r.raise_for_status()
    d = r.json()
    rows = []
    for row in d.get("data") or []:
        try:
            rows.append({"time": int(row["timestamp"]), "value": int(row["value"]),
                         "classification": str(row.get("value_classification") or "")})
        except (KeyError, TypeError, ValueError):
            pass
    if not rows:
        raise RuntimeError("恐惧与贪婪指数没有数据")
    return {"ok": True, "name": d.get("name") or "Fear and Greed Index",
            "now": rows[0], "history": list(reversed(rows[:30]))}


def build_calendar():
    r = requests.get("https://nfs.faireconomy.media/ff_calendar_thisweek.json",
                     headers={"User-Agent": UA}, timeout=16)
    r.raise_for_status()
    out = []
    for row in r.json():
        try:
            ts = int(datetime.fromisoformat(row["date"]).timestamp())
        except (KeyError, TypeError, ValueError):
            continue
        if str(row.get("impact") or "") not in ("High", "Medium"):
            continue
        out.append({"time": ts, "country": clean(row.get("country"), 20),
                    "title": clean(row.get("title"), 160), "impact": str(row.get("impact") or ""),
                    "forecast": clean(row.get("forecast"), 40),
                    "previous": clean(row.get("previous"), 40)})
    out.sort(key=lambda x: x["time"])
    return out


def save_daily_snapshot(data):
    """Keep one news snapshot per CST day for later forward validation."""
    if os.environ.get("NEWS_ARCHIVE", "1") == "0":
        return None
    cst = timezone(timedelta(hours=8))
    day = datetime.fromtimestamp(int(data["generatedAt"]), cst).strftime("%Y-%m-%d")
    history = Path(__file__).resolve().parent / "news_history"
    history.mkdir(exist_ok=True)
    out = history / f"{day}.json.gz"
    if out.exists():
        return out
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_bytes(gzip.compress(raw, mtime=0))
    tmp.replace(out)
    return out


def main():
    now = datetime.now(timezone.utc)
    items, errors = build_news(now)
    if not items:
        print("没有抓取到近48小时新闻；不覆盖旧 intel_data.json", file=sys.stderr)
        sys.exit(1)

    summary = {"total": len(items), "bias": {"positive": 0, "negative": 0, "neutral": 0},
               "categories": {}, "tickers": {}, "sources": {}}
    for it in items:
        summary["bias"][it["bias"]] += 1
        for cat in it["cats"]:
            summary["categories"][cat] = summary["categories"].get(cat, 0) + 1
        for tick in it["tickers"]:
            summary["tickers"][tick] = summary["tickers"].get(tick, 0) + 1
        summary["sources"][it.get("source") or ""] = summary["sources"].get(it.get("source") or "", 0) + 1
    summary["tickers"] = sorted(summary["tickers"].items(), key=lambda x: (-x[1], x[0]))[:20]
    summary["sources"] = sorted(summary["sources"].items(), key=lambda x: (-x[1], x[0]))
    summary["sourceCount"] = len(summary["sources"])

    def soft(fn):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            print("optional block failed:", repr(exc), file=sys.stderr)
            return {"ok": False, "error": str(exc)[:240]}

    data = {"ok": True, "generatedAt": int(time.time()), "windowHours": 48,
            "news": {"ok": True, "items": items, "errors": errors},
            "summary": summary, "fearGreed": soft(build_fng),
            "calendar": soft(build_calendar)}
    data["analysis"] = analyze_news(items, data["generatedAt"])
    snapshot = save_daily_snapshot(data)
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(OUT)
    print(f"intel_data.json: {len(items)} news, {len(summary['sources'])} sources, "
          f"{summary['sources']} , fng={data['fearGreed'].get('ok')}, calendar="
          f"{'ok' if isinstance(data['calendar'], list) else data['calendar'].get('error')}, "
          f"candidates={[(c['sym'], c['direction'], c['strength']) for c in data['analysis']['candidates']]}, "
          f"archive={snapshot}, errors={errors}")


if __name__ == "__main__":
    main()
