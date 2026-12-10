"""
Score raw trends against Crash Out Personas themes.
Drops hard-news / celebrity / non-suburban noise.
Also enforces US-trending relevance (reject India/foreign-only culture headlines).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

# Strong non-US geography / culture markers — Trend Research is US-only.
_NON_US_GEO_RE = re.compile(
    r"(?i)\b("
    r"india|indian|mumbai|delhi|bengaluru|bangalore|hyderabad|chennai|kolkata|"
    r"bollywood|rupee|bjp|lok\s*sabha|anupamaa?|hindi\s+serial|soap\s+opera|"
    r"pakistan|karachi|lahore|bangladesh|dhaka|sri\s+lanka|nepal|"
    r"nigeria|lagos|kenya|nairobi|ghana|"
    r"philippines|manila|indonesia|jakarta|vietnam|hanoi|thailand|bangkok|"
    r"saudi\s+arabia|riyadh|uae|dubai|qatar|doha|"
    r"china|beijing|shanghai|chinese\s+communist|ccp|"
    r"north\s+korea|pyongyang|iran|tehran|"
    r"ukraine\s+war\s+update|moscow\s+mayor|"
    r"uk\s+only|britain\s+only|england\s+only|"
    r"toronto\s+only|ontario\s+politics|australian\s+politics|"
    r"bbc\s+india|times\s+of\s+india|ndtv|hindustan\s+times|indian\s+express|"
    r"open\s+magazine|the\s+hindu|deccan\s+herald"
    r")\b"
)

# Explicit US anchors that can keep a story even if a foreign place is mentioned
# (e.g. "US F-16 near Strait of Hormuz", "Indian-American in Texas").
_US_ANCHOR_RE = re.compile(
    r"(?i)\b("
    r"united\s+states|\bu\.?s\.?a\.?\b|\bu\.s\.\b|\bus\b|america|american|"
    r"white\s+house|congress|capitol\s+hill|pentagon|fbi|cia|nasa|"
    r"new\s+york|nyc|los\s+angeles|\bla\b|chicago|houston|dallas|miami|"
    r"san\s+francisco|seattle|boston|atlanta|denver|phoenix|detroit|"
    r"california|texas|florida|ohio|pennsylvania|georgia|arizona|michigan|"
    r"washington\s+d\.?c\.?|brooklyn|manhattan|hollywood|queens|"
    r"nba|nfl|mlb|nhl|ncaa|march\s+madness|"
    r"tiktok\s+usa|gen\s+z\s+america|hoa|nextdoor|suburb"
    r")\b"
)

_NON_US_OUTLET_RE = re.compile(
    r"(?i)\b("
    r"times\s+of\s+india|ndtv|hindustan\s+times|indian\s+express|the\s+hindu|"
    r"deccan\s+herald|open\s+magazine|india\s+today|news18|zee\s+news|"
    r"geo\s+news|dawn\.com|al\s+jazeera\s+india"
    r")\b"
)


def is_us_relevant_trend(item: Dict[str, Any] | str) -> bool:
    """
    True when a headline looks like a US-trending topic for Crash Out.

    Foreign places can appear when the story is US-framed (US military, diaspora
    in a US city). Clear India/Bollywood/foreign-outlet culture pieces are out.
    """
    if isinstance(item, str):
        title = item
        snippet = ""
        outlet = ""
        source = ""
    else:
        title = str(item.get("title") or "")
        snippet = str(item.get("snippet") or "")
        outlet = str(item.get("outlet") or "")
        source = str(item.get("source") or "")

    blob = f"{title} {snippet} {outlet} {source}".strip()
    if not blob:
        return False

    if _NON_US_OUTLET_RE.search(blob):
        # India/foreign entertainment wires only keep if US-framed in the title.
        if not _US_ANCHOR_RE.search(title):
            return False

    non_us = _NON_US_GEO_RE.search(f"{title} {snippet}")
    if non_us and not _US_ANCHOR_RE.search(title):
        return False

    return True


# Word-ish tokens; matched with word boundaries where short (avoid "tip" in random words).
FIT_KEYWORDS = [
    "hoa",
    "nextdoor",
    "suburb",
    "suburban",
    "pta",
    "parent",
    "parents",
    "parenting",
    "dad",
    "mom",
    "family",
    "grocery",
    "groceries",
    "inflation",
    "rent",
    "mortgage",
    "cost of living",
    "tipping",
    "no tip",
    "stanley",
    "tumbler",
    "wellness",
    "goop",
    "gentle parenting",
    "tiktok",
    "influencer",
    "brainrot",
    "gen z",
    "genz",
    "gen alpha",
    "aura",
    "rizz",
    "cooked",
    "capitalism",
    "antiwork",
    "wage",
    "debt",
    "crypto",
    "doomer",
    "neighbor",
    "neighbours",
    "lawn",
    "driveway",
    "school",
    "teacher",
    "teenager",
    "screen time",
    "iphone",
    "smart home",
    "thermostat",
    "hoa fine",
    "cul-de-sac",
]

REJECT_KEYWORDS = [
    "war in",
    "missile",
    "earthquake",
    "stock market close",
    "earnings report",
    "nba finals",
    "nfl ",
    "mlb ",
    "nascar",
    "oscar",
    "grammy",
    "box office",
    "celebrity divorce",
    "acceptable discourse",
    "purpose of this sub",
    "megathread",
    "daily discussion",
    "u.s. senate",
    "senate majority",
    "majority leader",
    "legislature",
    "finalizes divorce",
    "shot,",
    "shot ",
    "killed",
    "shooting",
    "murder",
    "homicide",
    "mass shooting",
]

# News wires need a stronger suburban/culture hit than a single weak token.
STRONG_KEYWORDS = [
    "hoa",
    "nextdoor",
    "suburb",
    "suburban",
    "tipping",
    "no tip",
    "stanley",
    "tumbler",
    "tiktok",
    "gen z",
    "genz",
    "parenting",
    "gentle parenting",
    "cost of living",
    "grocery",
    "groceries",
    "wellness",
    "brainrot",
    "antiwork",
    "influencer",
]


def _title_text(item: Dict[str, Any]) -> str:
    """Title-only — snippets/HTML often false-positive on short keywords."""
    return (item.get("title") or "").lower()


def _keyword_hits(text: str) -> int:
    hits = 0
    for kw in FIT_KEYWORDS:
        if " " in kw or len(kw) >= 5:
            if kw in text:
                hits += 1
        else:
            # Short tokens: word-boundary match (dad/mom/hoa/rent/wage…)
            if re.search(rf"(?<![a-z]){re.escape(kw)}(?![a-z])", text):
                hits += 1
    return hits


def score_fit(item: Dict[str, Any]) -> float:
    text = _title_text(item)
    if not text.strip():
        return 0.0
    if not is_us_relevant_trend(item):
        return 0.0
    for bad in REJECT_KEYWORDS:
        if bad in text:
            return 0.0
    hits = _keyword_hits(text)
    source = str(item.get("source") or "").lower()
    base = float(item.get("score") or 0)
    source_boost = 15.0 if source == "web_search" else (
        25.0 if source.startswith("reddit/") else (10.0 if source in {"gdelt", "newsapi"} else 0.0)
    )
    # Normalize reddit scores a bit; boost keyword hits hard.
    return hits * 40.0 + min(base, 500.0) * 0.05 + source_boost + (5.0 if hits else 0.0)


def filter_trends(
    items: List[Dict[str, Any]],
    *,
    min_score: float = 40.0,
    limit: int = 24,
) -> List[Dict[str, Any]]:
    ranked: List[Tuple[float, Dict[str, Any]]] = []
    soft: List[Tuple[float, Dict[str, Any]]] = []
    for item in items:
        fit = score_fit(item)
        if fit <= 0:
            continue
        enriched = dict(item)
        enriched["fit_score"] = fit
        text = _title_text(item)
        hits = _keyword_hits(text)
        if hits < 1:
            continue
        strong = sum(1 for kw in STRONG_KEYWORDS if kw in text)
        source = str(item.get("source") or "").lower()
        # Web-search hits: accept strong theme tokens; soft-pass title keyword hits.
        if source == "web_search":
            if strong < 1 and hits < 1:
                continue
        elif strong < 1:
            continue
        if fit >= min_score or (source == "web_search" and strong >= 1):
            ranked.append((fit, enriched))
        else:
            soft.append((fit, enriched))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    if ranked:
        return [item for _, item in ranked[:limit]]
    soft.sort(key=lambda pair: pair[0], reverse=True)
    if soft:
        return [item for _, item in soft[:limit]]
    return []


def summarize_for_prompt(items: List[Dict[str, Any]], max_items: int = 18) -> str:
    lines = []
    for i, item in enumerate(items[:max_items], 1):
        title = re.sub(r"\s+", " ", item.get("title") or "").strip()
        src = item.get("source") or "web"
        snip = re.sub(r"\s+", " ", item.get("snippet") or "").strip()[:160]
        lines.append(f"{i}. [{src}] {title}" + (f" — {snip}" if snip else ""))
    return "\n".join(lines)
