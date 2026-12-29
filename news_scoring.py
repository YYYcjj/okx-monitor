#!/usr/bin/env python3
"""Trading-oriented scoring for the news radar.

This is deliberately narrower than the ``bias`` shown for each headline:

* only the last 36 hours count;
* only explicitly positive/negative headlines count;
* pure price recaps / price predictions are ignored;
* one prolific source is capped at 2 items per symbol;
* recency has an 18-hour half-life and hard catalysts outrank price talk.

The resulting net directional score is shared by the news page ordering,
the technical page's news adjustment, and the PushPlus summary.  It is still
an unvalidated heuristic: the weights are not claimed to be predictive.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any, Iterable

BACKTEST_POSITIVE = ("BTC", "ETH", "NEAR", "SOL", "TRX", "XRP", "ZEC")

MAX_AGE_HOURS = 36
HALF_LIFE_HOURS = 18
MAX_PER_SOURCE = 2
STRONG_MIN = 0.9
MODERATE_MIN = 0.28
STRONG_SOURCES = 2

CATEGORY_IMPORTANCE = {
    "etf": 1.0,
    "risk": 1.0,
    "regulation": 0.8,
    "macro": 0.7,
    "exchange": 0.6,
    "project": 0.5,
    "market": 0.0,
}
EMPTY_CATEGORY_IMPORTANCE = 0.4
MIN_ITEM_IMPORTANCE = 0.3

# Price recaps, weekly roundups and "could hit X" pieces restate the chart;
# they are not fresh catalysts for a 1d/4h swing decision.
PRICE_TALK_RE = re.compile(
    r"\b("
    r"price (?:analysis|prediction|forecast|outlook|targets?|levels?)"
    r"|price (?:could|may|might|will|to|is|are|keeps?|slides?|rises?|falls?|drops?|jumps?)"
    r"|could (?:hit|reach|rise|drop|fall|test|break)"
    r"|might (?:hit|reach|rise|drop|fall|test|break)"
    r"|bulls? want|bears? (?:want|target|eye)"
    r"|technical analysis|support and resistance"
    r"|weekly (?:crypto )?news|main crypto news|news this morning"
    r"|daily (?:digest|brief)|news recap|market recap|top (?:crypto )?news"
    r"|this week in crypto|price analysis for|market direction"
    r"|how (?:high|low) can"
    r")\b",
    re.I,
)


def _round(v: float, n: int = 3) -> float:
    return round(float(v), n)


def _age_hours(item: dict[str, Any], now: int) -> float:
    return max(0.0, float(now) - float(item.get("time") or now)) / 3600.0


def is_price_talk(item: dict[str, Any]) -> bool:
    cats = set(item.get("cats") or [])
    if cats and cats <= {"market"}:
        return True
    return bool(PRICE_TALK_RE.search(item.get("title") or ""))


def _importance(item: dict[str, Any]) -> float:
    cats = set(item.get("cats") or [])
    vals = [CATEGORY_IMPORTANCE.get(c, 0.0) for c in cats]
    weights = [v for v in vals if v > 0]
    if weights:
        return max(weights)
    return EMPTY_CATEGORY_IMPORTANCE


def item_contribution(item: dict[str, Any], now: int) -> float:
    """Signed contribution of a fresh, directional, non-price headline."""
    bias = item.get("bias")
    if bias not in ("positive", "negative"):
        return 0.0
    age = _age_hours(item, now)
    if age > MAX_AGE_HOURS:
        return 0.0
    if is_price_talk(item):
        return 0.0
    recency = 0.5 ** (age / HALF_LIFE_HOURS)
    imp = max(MIN_ITEM_IMPORTANCE, _importance(item))
    sign = 1.0 if bias == "positive" else -1.0
    return sign * recency * imp


def _driver(item: dict[str, Any], contribution: float, now: int) -> dict[str, Any]:
    return {
        "time": int(item.get("time") or 0),
        "title": item.get("title") or "",
        "url": item.get("url") or "",
        "source": item.get("source") or "",
        "bias": item.get("bias") or "neutral",
        "cats": list(item.get("cats") or []),
        "contribution": _round(contribution),
        "ageHours": _round(_age_hours(item, now), 1),
    }


def _symbol_score(
    sym: str, items: list[dict[str, Any]], now: int
) -> dict[str, Any]:
    articles = [it for it in items if sym in (it.get("tickers") or [])]
    sources = {it.get("source") or "" for it in articles}
    price_talk_ignored = 0
    stale_ignored = 0
    per_source: dict[str, list[tuple[float, dict[str, Any]]]] = defaultdict(list)

    for it in sorted(articles, key=lambda x: -int(x.get("time") or 0)):
        if it.get("bias") not in ("positive", "negative"):
            continue
        age = _age_hours(it, now)
        if age > MAX_AGE_HOURS:
            stale_ignored += 1
            continue
        if is_price_talk(it):
            price_talk_ignored += 1
            continue
        c = item_contribution(it, now)
        if c:
            per_source[it.get("source") or ""].append((c, it))

    eligible = sum(len(v) for v in per_source.values())
    used: list[tuple[float, dict[str, Any]]] = []
    for source_items in per_source.values():
        used.extend(source_items[:MAX_PER_SOURCE])

    directional = sum(c for c, _ in used)
    direction_sources = len({it.get("source") or "" for _, it in used})
    strength = abs(directional)
    direction = 0
    level = "none"
    adjust = 0
    if strength >= MODERATE_MIN:
        direction = 1 if directional > 0 else -1
        if strength >= STRONG_MIN and direction_sources >= STRONG_SOURCES:
            level, adjust = "strong", 20
        else:
            level, adjust = "moderate", 10

    drivers: list[dict[str, Any]] = []
    if direction:
        ordered = sorted(
            used,
            key=lambda pair: (
                0 if (pair[0] > 0) == (direction > 0) else 1,
                -abs(pair[0]),
            ),
        )
        drivers = [_driver(it, c, now) for c, it in ordered[:4]]

    return {
        "sym": sym,
        "direction": direction,
        "bias": "positive" if direction > 0 else ("negative" if direction < 0 else "neutral"),
        "strength": _round(strength),
        "level": level,
        "adjustAbs": adjust,
        "articles": len(articles),
        "sources": len(sources),
        "eligibleArticles": eligible,
        "usedArticles": len(used),
        "directionSources": direction_sources,
        "priceTalkIgnored": price_talk_ignored,
        "staleIgnored": stale_ignored,
        "drivers": drivers,
    }


def analyze_news(
    items: Iterable[dict[str, Any]],
    now: int,
    symbols: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Return per-symbol news direction plus the news-page candidates/attention."""
    items = list(items or [])
    universe = list(symbols or BACKTEST_POSITIVE)
    seen = set()
    for it in items:
        for sym in it.get("tickers") or []:
            if sym not in seen:
                seen.add(sym)
                universe.append(sym)

    scores = {sym: _symbol_score(sym, items, now) for sym in universe}
    whitelist = [s for s in BACKTEST_POSITIVE if s in scores]
    candidates = [
        scores[s] for s in whitelist if scores[s]["direction"] and scores[s]["adjustAbs"] > 0
    ]
    candidates.sort(
        key=lambda z: (-z["strength"], -z["directionSources"], -z["usedArticles"], z["sym"])
    )
    attention = sorted(
        (
            {
                "sym": s,
                "articles": scores[s]["articles"],
                "sources": scores[s]["sources"],
            }
            for s in whitelist
            if scores[s]["articles"]
        ),
        key=lambda z: (-z["articles"], z["sym"]),
    )
    return {
        "version": 1,
        "rules": {
            "maxAgeHours": MAX_AGE_HOURS,
            "halfLifeHours": HALF_LIFE_HOURS,
            "maxPerSource": MAX_PER_SOURCE,
            "strongMin": STRONG_MIN,
            "moderateMin": MODERATE_MIN,
            "strongSources": STRONG_SOURCES,
            "categoryImportance": CATEGORY_IMPORTANCE,
            "emptyCategoryImportance": EMPTY_CATEGORY_IMPORTANCE,
        },
        "symbols": scores,
        "candidates": candidates[:3],
        "attention": attention[:5],
    }


def adjustment_for(analysis: dict[str, Any] | None, name: str, v2_dir: int | None) -> int:
    """Signed news adjustment (+/-10 or +/-20) for a technical direction."""
    if not analysis or not v2_dir:
        return 0
    z = (analysis.get("symbols") or {}).get(name)
    if not z or not z.get("direction") or not z.get("adjustAbs"):
        return 0
    return z["adjustAbs"] if z["direction"] == v2_dir else -z["adjustAbs"]


def relation_priority(analysis: dict[str, Any] | None, name: str, v2_dir: int | None) -> int:
    """1 = same direction, -1 = opposite, 0 = neutral/unknown."""
    adj = adjustment_for(analysis, name, v2_dir)
    if not v2_dir:
        return 0
    if adj > 0:
        return 1
    if adj < 0:
        return -1
    return 0
