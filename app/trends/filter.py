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
    r"(?i)(?:"
    r"\b(?:"
    r"india|indian|mumbai|delhi|bengaluru|bangalore|hyderabad|chennai|kolkata|"
    r"bollywood|rupee|bjp|lok\s*sabha|anupamaa?|hindi\s+serial|"
    r"pakistan|karachi|lahore|bangladesh|dhaka|sri\s+lanka|nepal|"
    r"nigeria|lagos|kenya|nairobi|ghana|mozambique|south\s+africa|"
    r"philippines|manila|indonesia|jakarta|vietnam|hanoi|thailand|bangkok|"
    r"saudi\s+arabia|riyadh|uae|dubai|qatar|doha|"
    r"china|beijing|shanghai|chinese\s+communist|ccp|"
    r"japan|tokyo|south\s+korea|seoul|north\s+korea|pyongyang|"
    r"iran|tehran|iraq|syria|yemen|gaza|israel|israeli|palestine|palestinian|lebanon|"
    r"russia|russian|moscow|ukraine|ukrainian|kyiv|kiev|kazakhstan|"
    r"turkish|ankara|"
    r"united\s+kingdom|nhs|britain|british|england|scotland|wales|"
    r"london|manchester|edinburgh|downing\s+street|westminster|brexit|"
    r"house\s+of\s+commons|house\s+of\s+lords|"
    r"canada|canadian|toronto|vancouver|montreal|ottawa|ontario|quebec|"
    r"australia|australian|sydney|melbourne|brisbane|"
    r"new\s+zealand|auckland|ireland|irish|dublin|"
    r"france|french|paris|germany|german|berlin|"
    r"italy|italian|spain|spanish|madrid|"
    r"greece|greek|athens|venezuela|venezuelan|"
    r"brazil|argentina|cuba|havana|"
    r"shropshire|shrewsbury|cairns|"
    r"bbc|cbc|"
    r"times\s+of\s+india|ndtv|hindustan\s+times|indian\s+express|"
    r"the\s+hindu|deccan\s+herald|bollywood\s+hungama|"
    r"kusha\s+kapila"
    r")\b|"
    r"(?<!new\s)mexico\b|"
    r"\buk\b|"
    r"turkey\s+says\b|turkey's\b"
    r")"
)

# Explicit US anchors that can keep a story even if a foreign place is mentioned
# (e.g. "US F-16 near Strait of Hormuz", "Indian-American in Texas").
_US_ANCHOR_RE = re.compile(
    r"(?i)(?:"
    r"\bunited\s+states\b|\bu\.s\.a?\.?|\busa\b|\bus\b|"
    r"\bamerica\b|(?<!latin\s)\bamerican\b|"
    r"\b(?:white\s+house|congress|capitol\s+hill|pentagon|fbi|cia|nasa|"
    r"federal\s+reserve|treasury|irs|fda|cdc|usda|"
    r"republican|democrat|democratic|gop|trump|biden|harris|"
    r"new\s+york|nyc|los\s+angeles|chicago|houston|dallas|miami|"
    r"san\s+francisco|seattle|boston|atlanta|denver|phoenix|detroit|"
    r"california|texas|florida|ohio|pennsylvania|georgia|arizona|michigan|"
    r"washington\s+d\.?c\.?|brooklyn|manhattan|hollywood|queens|"
    r"nba|nfl|mlb|nhl|ncaa|wnba|march\s+madness|"
    r"hoa|nextdoor|suburb)\b|"
    r"\bla\b"
    r")"
)

_NON_US_OUTLET_RE = re.compile(
    r"(?i)\b("
    r"times\s+of\s+india|ndtv|hindustan\s+times|indian\s+express|the\s+hindu|"
    r"deccan\s+herald|open\s+magazine|india\s+today|news18|zee\s+news|"
    r"geo\s+news|dawn\.com|al\s+jazeera\s+india|"
    r"storyboard18|bbc|cbc|sky\s+news|abc\.net\.au|"
    r"shropshire\s+star|cairns\s+post|bollywood\s+hungama"
    r")\b"
)

_NON_US_URL_RE = re.compile(
    r"(?i)("
    r"\.co\.uk\b|\.uk/|\.ca/|\.com\.au\b|\.co\.nz\b|\.ie/|"
    r"\.co\.in\b|\.in/|bbc\.co|cbc\.ca|abc\.net\.au"
    r")"
)


def is_us_relevant_trend(item: Dict[str, Any] | str) -> bool:
    """
    True when a headline looks like a US-trending topic for Crash Out.

    Foreign places can appear when the story is US-framed (US military, diaspora
    in a US city). Stories about other countries, and foreign outlets covering
    those stories, stay out.
    """
    if isinstance(item, str):
        title = item
        snippet = ""
        outlet = ""
        source = ""
        url = ""
    else:
        title = str(item.get("title") or "")
        snippet = str(item.get("snippet") or "")
        outlet = str(item.get("outlet") or "")
        source = str(item.get("source") or "")
        url = str(item.get("url") or "")

    blob = f"{title} {snippet} {outlet} {source}".strip()
    if not blob:
        return False

    title_us = bool(_US_ANCHOR_RE.search(title))
    snippet_us = bool(_US_ANCHOR_RE.search(snippet))
    if _NON_US_OUTLET_RE.search(f"{outlet} {source} {url}"):
        # Foreign wires stay only when the headline itself is US-framed.
        if not title_us:
            return False
    if url and _NON_US_URL_RE.search(url) and not (title_us or snippet_us):
        return False

    if _NON_US_GEO_RE.search(title) and not title_us:
        return False
    # Title has no country. Drop it only when the rest of the item is foreign
    # and neither the title nor the snippet ties the story to the US.
    if not title_us and not snippet_us:
        extra = f"{snippet} {outlet} {source}"
        if _NON_US_GEO_RE.search(extra) or _NON_US_OUTLET_RE.search(extra):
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
    "smart home",
    "thermostat",
    "hoa fine",
    "cul-de-sac",
    "viral",
    "backlash",
    "banned",
    "fired",
    "layoff",
    "dating",
    "marriage",
    "roommate",
    "coworker",
    "customer",
    "checkout",
    "doordash",
    "uber",
    "amazon",
    "target",
    "costco",
    "school board",
    "daycare",
    "allowance",
    "job market",
    "laid off",
    "landlord",
]

# Heat words can boost a Crash Out story, but they are not a story by themselves.
_HEAT_KEYWORDS = {"viral", "backlash", "banned", "trend", "tiktok"}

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
    "airstrike",
    "air strike",
    "air strikes",
    "military strike",
    "military strikes",
    "drone strike",
    "naval shipyard",
    "invasion",
    "troops",
    "warship",
    "ceasefire",
    "combat",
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
    "viral",
    "fired",
    "backlash",
    "marriage",
    "dating",
    "amazon",
    "costco",
    "school board",
]


_HARD_NEWS_RE = re.compile(
    r"(?i)\b("
    r"airstrikes?|air\s+strikes?|military\s+strikes?|drone\s+strikes?|"
    r"precision\s+strikes?|strikes?\s+on\s+(cuba|iran|syria|yemen|gaza|ukraine)|"
    r"attacking\s+cuba|attacks?\s+on\s+cuba|cuba\s+strikes?|"
    r"bombs?\s+cuba|cuba\s+bomb(?:s|ing|ed)?|bombing|"
    r"invasion|troops|warship|naval\s+shipyard|missile|ceasefire|"
    r"killed|shooting|murder|homicide|mass\s+shooting"
    r")\b"
)

_CLIPBAIT_RE = re.compile(
    r"(?i)("
    r"#shorts\b|#fyp\b|#foryou\b|#movie\b|"
    r"\b(full match|gameplay|walkthrough|speedrun)\b|"
    r"\b(wasn't even acting|get up and hit her)\b"
    r")"
)

_SPORTS_RECAP_RE = re.compile(
    r"(?i)\b("
    r"nfl|nba|mlb|nhl|nascar|mma|ufc|"
    r"no-call|comeback bid|primetime|"
    r"nba finals|box office|pregame"
    r")\b"
)

_COMMERCE_RE = re.compile(
    r"(?i)("
    r"beauty buys|gift guide|shop now|promo code|amazon finds|"
    r"viral-for-a-reason|shopping challenge|miss out on these|"
    r"how to find your|intro song|best .{0,24} buys"
    r")"
)

_THIN_SOCIAL_RE = re.compile(
    r"(?i)^("
    r"how accurate is this\??|"
    r"is this (actually )?real[\W]*|"
    r".{0,40}story told in photos.{0,20}|"
    r"what'?s the deal with r/\w+.*"
    r")$"
)

_CONTROVERSY_RE = re.compile(
    r"(?i)\b("
    r"viral|backlash|banned|fired|outrage|debate|controversy|"
    r"trend|tiktok|hoa|parent|mom|dad|school|customer|tipping"
    r")\b"
)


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


def is_hard_news_trend(item: Dict[str, Any] | str) -> bool:
    """True for war, strikes, and violent hard-news headlines."""
    if isinstance(item, str):
        blob = item
    else:
        blob = f"{item.get('title') or ''} {item.get('snippet') or ''}"
    return bool(_HARD_NEWS_RE.search(blob or ""))


def is_commerce_listicle(title: str) -> bool:
    """True for shopping roundups and other non-story viral commerce posts."""
    return bool(_COMMERCE_RE.search(title or ""))


def is_thin_social_title(title: str) -> bool:
    """True for Reddit/social prompts that are not a usable trending story."""
    text = re.sub(r"\s*-\s*Reddit$", "", title or "", flags=re.IGNORECASE).strip()
    text = re.sub(r"\s+Reddit$", "", text, flags=re.IGNORECASE).strip()
    if not text:
        return True
    if _THIN_SOCIAL_RE.search(text):
        return True
    words = re.findall(r"[A-Za-z0-9']+", text)
    return len(words) < 4


def is_clipbait_title(title: str) -> bool:
    """True for YouTube Shorts / clip titles that are not a story."""
    text = title or ""
    if _CLIPBAIT_RE.search(text):
        return True
    if _SPORTS_RECAP_RE.search(text):
        return True
    if is_commerce_listicle(text):
        return True
    emoji_count = sum(1 for ch in text if ord(ch) > 10000)
    words = re.findall(r"[A-Za-z0-9']+", text)
    if emoji_count >= 2 and len(words) <= 10:
        return True
    return False


def satire_fit_score(item: Dict[str, Any] | str) -> int:
    """
    0–100 Crash Out fit: suburban / family / work / youth-culture debate.
    Hard news, clipbait, sports recaps, and non-US stories score 0.
    """
    if isinstance(item, str):
        payload = {"title": item, "snippet": ""}
        title = item
    else:
        payload = item
        title = str(item.get("title") or "")
    text = f"{title} {payload.get('snippet') or ''}".lower()
    if not title.strip():
        return 0
    if not is_us_relevant_trend(payload):
        return 0
    if is_hard_news_trend(payload) or is_clipbait_title(title) or is_thin_social_title(title):
        return 0
    for bad in REJECT_KEYWORDS:
        if bad in title.lower():
            return 0

    title_l = title.lower()
    hits = _keyword_hits(title_l)
    strong = sum(1 for kw in STRONG_KEYWORDS if kw in title_l)
    lane_hits = sum(
        1
        for kw in FIT_KEYWORDS
        if kw not in _HEAT_KEYWORDS
        and (
            (kw in title_l)
            if (" " in kw or len(kw) >= 5)
            else bool(re.search(rf"(?<![a-z]){re.escape(kw)}(?![a-z])", title_l))
        )
    )
    controversy = 1 if _CONTROVERSY_RE.search(text) else 0
    # "Viral TikTok" alone is heat, not a Crash Out story.
    if lane_hits == 0:
        return 14 if controversy or hits or strong else 10
    score = 18 + lane_hits * 12 + strong * 8 + controversy * 8
    return max(0, min(100, int(score)))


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
