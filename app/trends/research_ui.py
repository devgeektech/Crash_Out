"""
Agent 0 Trend Research UI helpers:
- Map raw Layer A/B items → signal cards + detail panels
- Single-select a topic from All signals → Create Pitch / View Pitch
"""
from __future__ import annotations

import hashlib
import logging
import math
import re
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from app.trends.cluster import cosine, embed_texts, jaccard
from app.trends.schema import normalize_pitch_run, pitches_to_concepts, today_run_date
from app.trends.store import (
    cleared_brief_urls,
    load_latest_pitch_run,
    load_raw_items,
    save_pitch_run,
)

logger = logging.getLogger(__name__)

# When True, skip live OpenAI embedding fetches (use cached vectors only; match=0 if missing).
# Used on request-path detail renders so Studio stays snappy; board rebuild may embed.
_FAST_BOARD_BUILD = False


@contextmanager
def _fast_board_build() -> Iterator[None]:
    global _FAST_BOARD_BUILD
    prev = _FAST_BOARD_BUILD
    _FAST_BOARD_BUILD = True
    try:
        yield
    finally:
        _FAST_BOARD_BUILD = prev


def _openai_embeddings_enabled() -> bool:
    """True when an API key is configured and the embed circuit is closed."""
    try:
        from app.config import config
        from app.trends.cluster import embeddings_available

        if not (config.openai_api_key or "").strip():
            return False
        return bool(embeddings_available())
    except Exception:
        return False

MAX_SELECTED_SIGNALS = 1
MAX_VIRAL_LIST = 10  # Trend Research list: top viral across media + youth social
# Legacy joint floor (kept for meta/compat); board now ranks by clean trending quality.
MIN_JOINT_BOARD_SCORE = 75
# Board policy (client test): prefer 2+ social platform families; social-only allowed.
MIN_CROSS_SOCIAL_FAMILIES = 2
MIN_SINGLE_SOCIAL_FILL = 38  # pad Top-10 with usable single-platform social
MIN_SATIRE_FIT = 28  # Crash Out fit floor for Top-10 fill
MAX_THEME_PER_BOARD = 1  # cleaner Top-10: one story per theme lane
BOARD_TITLE_DEDUP_JACCARD = 0.42  # drop near-duplicate headlines on final board
PRESENCE_JACCARD = 0.28  # post-scrape topic merge threshold
_STORY_STOP = {
    "the", "and", "for", "with", "from", "that", "this", "what", "when",
    "why", "how", "after", "over", "into", "about", "says", "said",
    "news", "today", "live", "video", "watch",
}

# Titles that look like feed noise rather than a pitched trending topic.
_JUNK_TITLE_RE = re.compile(
    r"(?i)\b("
    r"subscribe|follow for more|live stream|livestream|full match|gameplay|"
    r"walkthrough|speedrun|reaction only|asmr|nightcore|official audio|"
    r"lyrics video|hour loop|10 hour|compilation #?\d*"
    r")\b"
)
_GAMING_ONLY_RE = re.compile(
    r"(?i)\b("
    r"fortnite|minecraft|roblox|valorant|warzone|cod\b|call of duty|"
    r"gta\s*v|gta\s*6|elden ring|league of legends|pokemon go|"
    r"streamer|twitch highlights"
    r")\b"
)
SESSION_SELECTED_KEY = "agent0_selected_signal_ids"
SESSION_ACTIVE_KEY = "agent0_active_signal_id"
SESSION_VIEW_KEY = "agent0_research_view"
SESSION_FILTER_KEY = "agent0_research_filter"
SESSION_QUERY_KEY = "agent0_research_query"
SESSION_RESET_FOCUS_KEY = "agent0_reset_focus_pending"

# Per-user selection store so selection survives flaky cookie sessions (JWT auth).
_SELECTED_BY_USER: Dict[str, List[str]] = {}
# Created pitch cards keyed by "user|signal_id" so View Pitch follows the selection.
_PITCH_BY_SIGNAL: Dict[str, Dict[str, Any]] = {}

FILTER_LABELS = {
    "all": "All signals",
    "mainstream": "Mainstream (A)",
    "social": "Social Proof (B)",
}

# Trend Research uses Mainstream (A) + Social (B) only — Layer C removed.
RESEARCH_LAYERS = frozenset({"A", "B"})


def _research_feed_items(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep Layer A/B items that are US topics. Manual briefs stay."""
    try:
        from app.trends.filter import is_us_relevant_trend
    except Exception:
        is_us_relevant_trend = None  # type: ignore
    out: List[Dict[str, Any]] = []
    for it in items or []:
        layer = str(it.get("layer") or "").upper()
        if layer not in RESEARCH_LAYERS:
            continue
        if it.get("manual") or is_us_relevant_trend is None or is_us_relevant_trend(it):
            out.append(it)
    return out


def signal_id_for(item: Dict[str, Any], *, index: int = 0) -> str:
    """Stable id for a raw item. `index` is ignored (kept for call-site compat)."""
    del index
    seed = "|".join(
        [
            str(item.get("url") or ""),
            str(item.get("title") or ""),
            str(item.get("outlet") or item.get("source") or ""),
            str(item.get("layer") or ""),
        ]
    )
    return "sig_" + hashlib.sha1(seed.encode("utf-8", errors="ignore")).hexdigest()[:12]


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _relative_time(ts: Any) -> str:
    try:
        age = max(0, int(time.time() - float(ts)))
    except (TypeError, ValueError):
        return "—"
    if age < 60:
        return "just now"
    if age < 3600:
        return f"{age // 60} min ago"
    if age < 86400:
        hours = age // 3600
        return f"{hours} hr ago" if hours == 1 else f"{hours} hrs ago"
    days = age // 86400
    return f"{days} day ago" if days == 1 else f"{days} days ago"


def _score_100(raw_score: float, ceiling: float) -> int:
    if ceiling <= 0:
        return 50
    # Soft-log scale so Reddit/YouTube outliers don't flatten the rest.
    norm = math.log1p(max(0.0, raw_score)) / math.log1p(ceiling)
    return max(1, min(99, int(round(norm * 100))))


def _layer_bucket(layer: str) -> str:
    """UI filter buckets: A=mainstream, B=social."""
    layer = (layer or "").upper()
    if layer == "A":
        return "mainstream"
    if layer == "B":
        return "social"
    return "other"


def _layer_label(layer: str) -> str:
    layer = (layer or "").upper()
    if layer == "A":
        return "Mainstream (A)"
    if layer == "B":
        return "Social Proof (B)"
    return "Layer ?"


def _topic_id_for(members: Sequence[Dict[str, Any]]) -> str:
    seeds = sorted(signal_id_for(it) for it in members)
    return "topic_" + hashlib.sha1("|".join(seeds).encode("utf-8")).hexdigest()[:14]


def _finalize_presence_topic(members: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Build one presence topic dict from grouped members."""
    outlets: List[str] = []
    platforms: List[str] = []
    layers: List[str] = []
    seen_out, seen_plat, seen_layer = set(), set(), set()
    for it in sorted(members, key=lambda x: _as_float(x.get("score")), reverse=True):
        out = str(it.get("outlet") or it.get("source") or "").strip()
        plat = str(it.get("source") or it.get("outlet") or "").strip()
        layer = str(it.get("layer") or "").upper()
        if out and out.lower() not in seen_out:
            seen_out.add(out.lower())
            outlets.append(out)
        if plat and plat.lower() not in seen_plat:
            seen_plat.add(plat.lower())
            platforms.append(plat)
        if layer and layer not in seen_layer and layer != "?":
            seen_layer.add(layer)
            layers.append(layer)

    rep = max(members, key=lambda x: _as_float(x.get("score")))
    presence_count = len(outlets)
    layer_count = len(layers)
    platform_count = len(platforms)
    layer_set = {str(x).upper() for x in layers}
    has_cross = "A" in layer_set and "B" in layer_set
    title = str(rep.get("title") or "")
    theme = _theme_key(title)
    # Soft boost Crash Out lanes (suburban / youth / lifestyle) when overlap is decent.
    lifestyle_boost = 0.0
    if presence_count >= 2 and theme in {"suburban", "youth", "lifestyle", "work"}:
        lifestyle_boost = 10.0
    elif presence_count >= 2 and theme == "politics":
        lifestyle_boost = -2.0  # tiny nudge only — overlap still wins
    presence_rank = (
        presence_count * 18.0
        + platform_count * 8.0
        + layer_count * 14.0
        + (32.0 if has_cross else 0.0)  # Mainstream × Social cross-check
        + lifestyle_boost
        + math.log1p(sum(_as_float(m.get("score")) for m in members))
    )
    unanimous = presence_count >= 4 or layer_count >= 2
    return {
        "id": _topic_id_for(members),
        "members": list(members),
        "representative": rep,
        "outlets": outlets,
        "platforms": platforms,
        "layers": layers,
        "presence_count": presence_count,
        "platform_count": platform_count,
        "layer_count": layer_count,
        "presence_rank": presence_rank,
        "has_cross_layer": has_cross,
        "theme_key": theme,
        "unanimous": unanimous,
        "member_count": len(members),
    }


def _cross_attach_social_to_mainstream(topics: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Soft Mainstream↔Social attach: fold B-only topics into matching A topics
    when story/entity match is strong enough (same story, different wording).
    """
    if not topics:
        return topics

    a_topics: List[Dict[str, Any]] = []
    b_only: List[Dict[str, Any]] = []
    other: List[Dict[str, Any]] = []
    for topic in topics:
        layers = {str(x).upper() for x in (topic.get("layers") or [])}
        if "A" in layers:
            a_topics.append(topic)
        elif "B" in layers:
            b_only.append(topic)
        else:
            other.append(topic)
    if not a_topics or not b_only:
        return topics

    def _is_manual_topic(topic: Dict[str, Any]) -> bool:
        return any(bool(m.get("manual")) for m in (topic.get("members") or []) if isinstance(m, dict))

    manual_topics = [t for t in topics if _is_manual_topic(t)]
    if manual_topics:
        topics = [t for t in topics if not _is_manual_topic(t)]
        attached = _cross_attach_social_to_mainstream(topics)
        return manual_topics + attached

    # Embeddings-only soft A↔B attach (no lexical heuristic attach).
    if _openai_embeddings_enabled() and not _FAST_BOARD_BUILD:
        reps = [
            (t.get("representative") or {})
            for t in (a_topics + b_only)
            if isinstance(t.get("representative"), dict) or t.get("representative")
        ]
        ensure_item_embeddings([r for r in reps if isinstance(r, dict)])

    # Mutate member lists on A topics in place via id map.
    a_by_id = {str(t.get("id")): dict(t) for t in a_topics}
    attached_b_ids: set[str] = set()

    for b_topic in b_only:
        b_rep = b_topic.get("representative") or {}
        best_id = None
        best_score = 0.0
        for a_topic in a_by_id.values():
            a_rep = a_topic.get("representative") or {}
            match = story_match_confidence(a_rep, b_rep)
            total = float(match.get("score") or 0)
            factors = match.get("factors") or {}
            mode = str(factors.get("mode") or "")
            # Attach only when embedding cosine confidence clears the threshold.
            if mode != "embedding":
                continue
            attach = total >= _EMBED_ATTACH_THRESHOLD
            if attach and total > best_score:
                best_score = total
                best_id = str(a_topic.get("id"))
        if not best_id:
            continue
        host = a_by_id[best_id]
        merged = list(host.get("members") or []) + list(b_topic.get("members") or [])
        updated = _finalize_presence_topic(merged)
        updated["id"] = host.get("id") or updated["id"]
        a_by_id[best_id] = updated
        attached_b_ids.add(str(b_topic.get("id")))

    out = list(a_by_id.values())
    out.extend(t for t in b_only if str(t.get("id")) not in attached_b_ids)
    out.extend(other)
    out.sort(
        key=lambda t: (
            1 if t.get("has_cross_layer") else 0,
            float(t.get("presence_rank") or 0),
            int(t.get("presence_count") or 0),
            int(t.get("layer_count") or 0),
        ),
        reverse=True,
    )
    return out


def group_items_by_presence(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    After scrape (no dedupe): merge stories that appear across platforms/outlets.
    Ranking is driven by how widely a topic is present, with soft A×B attach.
    """
    rows = [it for it in items if str(it.get("title") or "").strip()]
    if not rows:
        return []

    parents = list(range(len(rows)))

    def find(i: int) -> int:
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parents[rj] = ri

    # Pre-tokenize once — O(n²) string jaccard was re-tokenizing every pair (~4s on cold board).
    token_sets = [
        {t for t in re.findall(r"[a-z0-9]+", str(it.get("title") or "").lower()) if len(t) > 2}
        for it in rows
    ]
    n = len(rows)
    for i in range(n):
        ti = token_sets[i]
        if not ti:
            continue
        for j in range(i + 1, n):
            tj = token_sets[j]
            if not tj:
                continue
            inter = len(ti & tj)
            if inter <= 0:
                continue
            # Pasted briefs stay as their own topic so the pitch follows that brief.
            if rows[i].get("manual") or rows[j].get("manual"):
                continue
            union_n = len(ti | tj)
            if union_n and (inter / union_n) >= PRESENCE_JACCARD:
                union(i, j)

    groups: Dict[int, List[Dict[str, Any]]] = {}
    for i, it in enumerate(rows):
        groups.setdefault(find(i), []).append(it)

    topics = [_finalize_presence_topic(members) for members in groups.values()]
    topics = _cross_attach_social_to_mainstream(topics)
    topics.sort(
        key=lambda t: (
            1 if t.get("has_cross_layer") else 0,
            float(t.get("presence_rank") or 0),
            int(t.get("presence_count") or 0),
            int(t.get("layer_count") or 0),
        ),
        reverse=True,
    )
    return topics


# Theme buckets for anti-clone diversity (Top list + pitch mix).
_THEME_RULES: List[tuple[str, tuple[str, ...]]] = [
    ("politics", ("trump", "biden", "congress", "senate", "white house", "gop", "democrat", "election", "maga", "president")),
    ("suburban", ("hoa", "neighbor", "suburb", "lawn", "homeowner", "zoning", "school board", "pta")),
    ("youth", ("tiktok", "gen z", "gen-z", "influencer", "viral", "meme", "discord", "reddit")),
    ("lifestyle", ("dating", "wedding", "parent", "mom", "dad", "family", "grocery", "costco", "target")),
    ("work", ("layoff", "boss", "office", "remote work", "salary", "hr ", "coworker")),
    ("tech", ("openai", "chatgpt", "ai ", "apple", "google", "meta", "nvidia", "iphone")),
    ("celebrity", ("kardashian", "swift", "beyonce", "celebrity", "oscar")),
]


def _theme_key(title: str) -> str:
    blob = f" {(title or '').lower()} "
    for key, needles in _THEME_RULES:
        if any(n in blob for n in needles):
            return key
    return "general"


def _apply_theme_diversity(cards: Sequence[Dict[str, Any]], *, max_per_theme: int = 2) -> List[Dict[str, Any]]:
    """
    Soft anti-clone: keep overlap order, but after max_per_theme hits for a theme,
    park further clones after the diverse head so Top isn't 5 Trump variants.
    Does not delete cards — only reorders.
    """
    head: List[Dict[str, Any]] = []
    deferred: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {}
    for card in cards:
        theme = str(card.get("theme_key") or _theme_key(str(card.get("title") or "")))
        n = counts.get(theme, 0)
        if n < max_per_theme:
            head.append(card)
            counts[theme] = n + 1
        else:
            deferred.append(card)
    return head + deferred


# Embedding Story Match: cosine ≥ this (×100) counts as same-story for soft A↔B attach.
_EMBED_ATTACH_THRESHOLD = 58
# Soft blend: embedding dominates; light time proximity keeps same-day hits ahead.
_EMBED_W_COSINE = 0.90
_EMBED_W_TIME = 0.10

# Process-local text → embedding cache (avoids re-hitting OpenAI across topics).
_EMBED_CACHE: Dict[str, List[float]] = {}
_EMBED_CACHE_MAX = 4096

_STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for", "of", "from",
    "by", "with", "as", "is", "are", "was", "were", "be", "been", "being", "it", "its",
    "this", "that", "these", "those", "into", "over", "after", "before", "about", "says",
    "said", "new", "just", "how", "why", "what", "when", "who", "will", "can", "has",
    "have", "had", "not", "no", "yes", "via", "amp",
}


def _item_text(item: Dict[str, Any]) -> str:
    title = str(item.get("title") or "").strip()
    snip = str(item.get("snippet") or "").strip()
    return f"{title}. {snip}".strip()


def _embedding_from_item(item: Dict[str, Any]) -> Optional[List[float]]:
    """Return a cached / attached 1536-d embedding if present."""
    for key in ("_embedding", "embedding"):
        vec = item.get(key)
        if isinstance(vec, (list, tuple)) and len(vec) == 1536:
            return [float(x) for x in vec]
    text = _item_text(item)
    if text and text in _EMBED_CACHE:
        return list(_EMBED_CACHE[text])
    return None


def _store_embedding(item: Dict[str, Any], vec: List[float]) -> None:
    if not vec or len(vec) != 1536:
        return
    item["_embedding"] = list(vec)
    text = _item_text(item)
    if not text:
        return
    if len(_EMBED_CACHE) >= _EMBED_CACHE_MAX and text not in _EMBED_CACHE:
        # Drop an arbitrary old entry to bound memory.
        try:
            _EMBED_CACHE.pop(next(iter(_EMBED_CACHE)))
        except StopIteration:
            pass
    _EMBED_CACHE[text] = list(vec)


def ensure_item_embeddings(items: Sequence[Dict[str, Any]]) -> bool:
    """
    Batch-embed title+snippet for items missing vectors.
    Returns True when every non-empty item has an embedding (or was empty).
    """
    if _FAST_BOARD_BUILD:
        # Request-path renders: reuse cached vectors / heuristic only.
        return False
    if not _openai_embeddings_enabled():
        return False
    pending: List[Tuple[Dict[str, Any], str]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        if _embedding_from_item(it) is not None:
            continue
        text = _item_text(it)
        if not text:
            continue
        pending.append((it, text))
    if not pending:
        return True
    vectors = embed_texts([t for _, t in pending])
    if not vectors or len(vectors) != len(pending):
        return False
    for (it, _text), vec in zip(pending, vectors):
        if isinstance(vec, list) and len(vec) == 1536:
            _store_embedding(it, vec)
    return all(_embedding_from_item(it) is not None for it, _ in pending)


def _embedding_match_score(
    anchor: Dict[str, Any],
    other: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Cosine Story Match (0–100). None when embeddings are unavailable."""
    a_vec = _embedding_from_item(anchor)
    b_vec = _embedding_from_item(other)
    if a_vec is None or b_vec is None:
        # Live fetch only when OpenAI is up and we're not on a request-fast path.
        if _FAST_BOARD_BUILD or not _openai_embeddings_enabled():
            return None
        if not ensure_item_embeddings([anchor, other]):
            return None
        a_vec = _embedding_from_item(anchor)
        b_vec = _embedding_from_item(other)
    if a_vec is None or b_vec is None:
        return None

    a_title = str(anchor.get("title") or "").strip()
    b_title = str(other.get("title") or "").strip()
    if other is anchor or (a_title and b_title and a_title.lower() == b_title.lower()):
        return {
            "score": 100,
            "factors": {
                "semantic": 100.0,
                "entity": 100.0,
                "context": 100.0,
                "time": 100.0,
                "cosine": 1.0,
                "mode": "embedding",
            },
        }

    sim = float(cosine(a_vec, b_vec))
    emb_pct = max(0.0, min(100.0, sim * 100.0))
    t = _time_score(anchor, other)
    raw = (_EMBED_W_COSINE * emb_pct) + (_EMBED_W_TIME * t)
    score = int(round(max(0.0, min(100.0, raw))))
    return {
        "score": score,
        "factors": {
            # Keep S/E/C keys for UI/call-site compat; all driven by embedding.
            "semantic": round(emb_pct, 1),
            "entity": round(emb_pct, 1),
            "context": round(emb_pct, 1),
            "time": round(t, 1),
            "cosine": round(sim, 4),
            "mode": "embedding",
        },
    }


def _content_tokens(text: str) -> set[str]:
    return {
        t
        for t in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(t) > 2 and t not in _STOPWORDS
    }


def _entity_tokens(text: str) -> set[str]:
    """Rough entities: Proper Case words, ALLCAPS, numbers, $amounts."""
    entities: set[str] = set()
    for m in re.finditer(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\b", text or ""):
        entities.add(m.group(1).lower())
    for m in re.finditer(r"\b([A-Z]{2,})\b", text or ""):
        entities.add(m.group(1).lower())
    for m in re.finditer(r"\$?\b\d+(?:\.\d+)?(?:k|m|b|%)?\b", (text or "").lower()):
        entities.add(m.group(0))
    return entities


def _overlap_score(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    if union <= 0:
        return 0.0
    # Blend Jaccard with coverage of the smaller set so partial entity hits score higher.
    j = inter / union
    cover = inter / max(1, min(len(a), len(b)))
    return max(0.0, min(100.0, (0.55 * j + 0.45 * cover) * 100.0))


def _semantic_score(anchor: Dict[str, Any], other: Dict[str, Any]) -> float:
    """Factor S (40%): title+snippet token similarity."""
    a_title = str(anchor.get("title") or "")
    b_title = str(other.get("title") or "")
    if a_title.strip().lower() == b_title.strip().lower() and a_title.strip():
        return 100.0
    title_j = jaccard(a_title, b_title) * 100.0
    body_j = jaccard(_item_text(anchor), _item_text(other)) * 100.0
    token_overlap = _overlap_score(_content_tokens(_item_text(anchor)), _content_tokens(_item_text(other)))
    return max(0.0, min(100.0, 0.45 * title_j + 0.25 * body_j + 0.30 * token_overlap))


def _entity_score(anchor: Dict[str, Any], other: Dict[str, Any]) -> float:
    """Factor E (25%): shared people / orgs / numbers."""
    a_ents = _entity_tokens(_item_text(anchor))
    b_ents = _entity_tokens(_item_text(other))
    if not a_ents and not b_ents:
        # Fall back to significant content tokens when casing is missing (social titles).
        return _overlap_score(_content_tokens(_item_text(anchor)), _content_tokens(_item_text(other)))
    base = _overlap_score(a_ents, b_ents)
    # Multi-word proper names ("Jensen Huang", "Brooklyn Bridge") are strong same-story signals
    # even when the rest of the headline wording diverges — closes the gap vs embeddings.
    shared_multi = {e for e in (a_ents & b_ents) if " " in e and len(e) >= 7}
    if shared_multi:
        base = max(base, min(92.0, 58.0 + 8.0 * min(3, len(shared_multi))))
    return base


def _context_score(anchor: Dict[str, Any], other: Dict[str, Any]) -> float:
    """Factor C (20%): shared event/context words beyond pure entities."""
    a_tok = _content_tokens(_item_text(anchor))
    b_tok = _content_tokens(_item_text(other))
    a_ent = _entity_tokens(_item_text(anchor))
    b_ent = _entity_tokens(_item_text(other))
    # Context = non-entity topical overlap (verbs / theme words).
    a_ctx = {t for t in a_tok if t not in a_ent}
    b_ctx = {t for t in b_tok if t not in b_ent}
    if len(a_ctx) < 2 and len(b_ctx) < 2:
        return _overlap_score(a_tok, b_tok)
    return _overlap_score(a_ctx, b_ctx)


def _time_score(anchor: Dict[str, Any], other: Dict[str, Any]) -> float:
    """Factor T (15%): publication/fetch time proximity (hours)."""
    ta = _as_float(anchor.get("fetched_at") or anchor.get("published_at"))
    tb = _as_float(other.get("fetched_at") or other.get("published_at"))
    if ta <= 0 or tb <= 0:
        return 70.0  # neutral when timestamps missing
    hours = abs(ta - tb) / 3600.0
    if hours <= 1:
        return 100.0
    if hours <= 6:
        return 92.0
    if hours <= 24:
        return 80.0
    if hours <= 72:
        return 65.0
    if hours <= 168:
        return 45.0
    return 25.0


def story_match_confidence(anchor: Dict[str, Any], other: Dict[str, Any]) -> Dict[str, Any]:
    """
    Story Match Confidence for one publisher article vs the selected trend.

    Embeddings-only: OpenAI embedding cosine when vectors are available.
    When embeddings are unavailable, return score 0 (no lexical heuristic attach/match).
    """
    embedded = _embedding_match_score(anchor, other)
    if embedded is not None:
        return embedded
    t = _time_score(anchor, other)
    return {
        "score": 0,
        "factors": {
            "semantic": 0.0,
            "entity": 0.0,
            "context": 0.0,
            "time": round(t, 1),
            "mode": "unavailable",
        },
    }


def _accumulate_platform_matches(
    members: Sequence[Dict[str, Any]],
    rep: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Per-publisher Story Match Confidence bars.

    1) Anchor topic is fetched first (representative).
    2) Embeddings-only cosine match (no lexical heuristic).
    3) Repeat hits on the same outlet keep the stronger match (not brand bias).
    """
    if not _FAST_BOARD_BUILD and _openai_embeddings_enabled():
        ensure_item_embeddings([rep, *list(members or [])])
    by_platform: Dict[str, Dict[str, Any]] = {}
    for it in members:
        name = str(it.get("outlet") or it.get("source") or "").strip()
        if not name:
            continue
        key = name.lower()
        match = story_match_confidence(rep, it)
        match_pct = float(match["score"])
        factors = match.get("factors") or {}
        url = str(it.get("url") or "").strip()

        prev = by_platform.get(key)
        if not prev or match_pct > float(prev.get("strength") or 0):
            by_platform[key] = {
                "name": name,
                "strength": match_pct,
                "layer": str(it.get("layer") or "").upper() or "A",
                "hits": int(prev.get("hits") or 0) + 1 if prev else 1,
                "factors": factors,
                "url": url,
            }
        elif prev:
            prev["hits"] = int(prev.get("hits") or 1) + 1
            # Keep a working link if the stronger match row had none.
            if not prev.get("url") and url:
                prev["url"] = url

    return sorted(
        (
            {
                "name": row["name"],
                "strength": int(round(min(100.0, float(row["strength"])))),
                "layer": row.get("layer") or "A",
                "hits": int(row.get("hits") or 1),
                "factors": row.get("factors") or {},
                "url": str(row.get("url") or "").strip(),
            }
            for row in by_platform.values()
        ),
        key=lambda r: int(r["strength"]),
        reverse=True,
    )


def _platform_overlap_and_confidence(topic: Dict[str, Any]) -> Dict[str, Any]:
    """
    Per-outlet Story Match bars + ring / list confidence.

    Client rule: more overlapping platforms/outlets → higher score.
    - Each bar = that outlet's embedding Story Match vs the anchor story (cosine only).
    - When embeddings are unavailable, match score is 0 (no lexical heuristic).
    - Ring score = mostly presence (how many outlets), blended with match quality
      so a 4-outlet story outranks a 1–2 outlet story even if avg match is lower.
    """
    members = list(topic.get("members") or [])
    rep = topic.get("representative") or (members[0] if members else {})
    all_rows = _accumulate_platform_matches(members, rep)[:8]
    mainstream_rows = [r for r in all_rows if str(r.get("layer") or "").upper() == "A"]
    layers_hit = {str(r.get("layer") or "").upper() for r in all_rows if r.get("layer")}

    if not all_rows:
        return {
            "bars": [],
            "outlet_names": [],
            "outlet_count": 0,
            "confidence": 0,
            "confidence_bar": 0,
            "avg_match_confidence": 0,
            "match_breakdown": "",
        }

    strengths = [int(r["strength"]) for r in all_rows]
    n = len(all_rows)
    avg_match = max(1, min(100, int(round(sum(strengths) / max(1, n)))))

    if n == 1:
        # One outlet only — no cross-platform confirmation yet.
        confidence = max(
            28,
            min(55, int(round(28 + math.log1p(_as_float(rep.get("score"))) * 4))),
        )
    else:
        # Presence-first base: 2→64, 3→76, 4→88, 5+→95
        presence_base = min(95, 40 + n * 12)
        # Cross-layer (Mainstream + Social) bonus — client critical cross-check.
        layer_bonus = 14 if ("A" in layers_hit and "B" in layers_hit) else 0
        # 75% how widely covered, 25% how tightly titles match.
        confidence = int(
            round(max(1.0, min(100.0, 0.75 * presence_base + 0.25 * avg_match + layer_bonus)))
        )

    parts = [f"{r['name']} {int(r['strength'])}%" for r in all_rows]
    if n == 1:
        breakdown = f"{parts[0]} (single outlet — early signal {confidence}/100)"
    else:
        breakdown = (
            f"{n} outlets · presence-first score {confidence}/100 "
            f"(avg match {avg_match}%)"
        )

    return {
        # Show every outlet that feeds the ring (not Layer A only).
        "bars": all_rows,
        "outlet_names": [b["name"] for b in all_rows],
        "outlet_count": n,
        "mainstream_count": len(mainstream_rows),
        "confidence": confidence,
        "confidence_bar": confidence,
        "platform_count": n,
        "avg_match_confidence": avg_match,
        "unique_outlets": n,
        "match_breakdown": breakdown,
    }


def _mainstream_overlap(topic: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Back-compat wrapper → platform bars only."""
    return list(_platform_overlap_and_confidence(topic).get("bars") or [])


def _format_signal_count(n: float) -> str:
    """Compact count for social chips: 2400 → 2.4k."""
    n = float(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}m".rstrip("0").rstrip(".")
    if n >= 1000:
        return f"{n / 1000:.1f}k".rstrip("0").rstrip(".")
    return str(int(round(n)))


def _social_platform_family(item: Dict[str, Any]) -> str:
    """Map a Layer B hit to a display family: Reddit / X / YouTube / TikTok / Other."""
    blob = " ".join(
        [
            str(item.get("source") or ""),
            str(item.get("outlet") or ""),
            str(item.get("platform") or ""),
            str(item.get("url") or ""),
        ]
    ).lower()
    if "reddit" in blob or blob.startswith("r/"):
        return "Reddit"
    if "youtube" in blob or "youtu.be" in blob:
        return "YouTube"
    if "tiktok" in blob:
        return "TikTok"
    if (
        "twitter" in blob
        or "x.com" in blob
        or blob.startswith("x/")
        or " / x" in blob
        or blob == "x"
    ):
        return "X"
    return ""


def _social_proof_from_topic(topic: Dict[str, Any]) -> Dict[str, Any]:
    """Dynamic Social proof chips from Layer B members in this presence group."""
    members = [
        m
        for m in (topic.get("members") or [])
        if str(m.get("layer") or "").upper() == "B"
    ]
    buckets: Dict[str, Dict[str, Any]] = {}
    for it in members:
        family = _social_platform_family(it) or "Social"
        row = buckets.setdefault(
            family,
            {"name": family, "hits": 0, "volume": 0.0, "url": ""},
        )
        row["hits"] += 1
        row["volume"] += max(_as_float(it.get("score")), 1.0)
        url = str(it.get("url") or "").strip()
        if url and not row.get("url"):
            row["url"] = url

    # Prefer the known families in a stable order for the UI.
    order = ["Reddit", "X", "YouTube", "TikTok", "Social"]
    chips: List[Dict[str, Any]] = []
    for name in order:
        row = buckets.get(name)
        if not row:
            continue
        volume = float(row["volume"])
        chips.append(
            {
                "name": name,
                "hits": int(row["hits"]),
                "volume": volume,
                "label": _format_signal_count(volume),
                "tone": name.lower().replace(" ", "-"),
                "url": str(row.get("url") or ""),
            }
        )
    total_volume = sum(float(c["volume"]) for c in chips)
    return {
        "chips": chips,
        "signal_count": len(members),
        "signal_volume": total_volume,
        "signal_label": _format_signal_count(total_volume) if chips else "0",
        "has_social": bool(chips),
    }


def _component_score_for_layer(topic: Dict[str, Any], layer: str) -> int:
    """
    0–100 score for one stream alone:
    - Layer A → cross-media (mainstream outlet presence + feed volume + story match)
    - Layer B → social-proof (youth platforms + volume + story match)
    """
    layer = str(layer or "").upper()
    members = [
        m
        for m in (topic.get("members") or [])
        if str(m.get("layer") or "").upper() == layer
    ]
    if not members:
        return 0

    rep = max(members, key=lambda x: _as_float(x.get("score")))
    outlets: set[str] = set()
    for m in members:
        name = str(m.get("outlet") or m.get("source") or "").strip().lower()
        if name:
            outlets.add(name)
    # Social: also count distinct platform families so Reddit+X beats two Reddit hits.
    if layer == "B":
        families = {
            _social_platform_family(m) or "Social"
            for m in members
        }
        n = max(len(outlets), len(families), 1)
    else:
        n = max(len(outlets), 1)

    rows = _accumulate_platform_matches(members, rep)
    strengths = [int(r.get("strength") or 0) for r in rows] or [48]
    avg_match = max(1.0, min(100.0, sum(strengths) / max(1, len(strengths))))
    feed_vol = sum(max(_as_float(m.get("score")), 0.0) for m in members)
    volume_part = min(40.0, math.log1p(feed_vol) * 6.0)

    if n == 1:
        # Single-outlet / single-platform: early signal only.
        base = 26.0 + volume_part * 0.55 + avg_match * 0.18
        return max(1, min(88, int(round(base))))

    # Presence-first within the layer: more outlets/platforms → stronger alone score.
    presence_base = min(94.0, 34.0 + n * 12.0)
    score = (
        0.62 * presence_base
        + 0.26 * avg_match
        + 0.12 * min(100.0, volume_part * 2.2)
    )
    return max(1, min(99, int(round(score))))


def joint_viral_scores(topic: Dict[str, Any]) -> Dict[str, int]:
    """
    Media alone, Social alone, and one unified Joint score.

    Joint == cross_social_score (same number everywhere — list, ring, ranking):
    - Media + Social → 0.5×Media + 0.5×Social + 8
    - Social only → Layer-B multi-platform heat (cross_social alone)
    - Media only → Media × 0.58
    """
    media = _component_score_for_layer(topic, "A")
    social = _component_score_for_layer(topic, "B")
    cross = cross_social_scores(topic)
    social_heat = int(cross.get("cross_social_score") or 0)

    if media > 0 and social > 0:
        # One combined score for Media × Social topics.
        joint = min(100, int(round(0.5 * media + 0.5 * social + 8)))
    elif social > 0 or social_heat > 0:
        # Social-only: use the stronger of alone-social vs multi-platform heat.
        joint = max(1, int(max(social, social_heat)))
    elif media > 0:
        joint = max(1, int(round(media * 0.58)))
    else:
        joint = 0

    return {
        "cross_media_score": int(media),
        "social_proof_score": int(social),
        # Keep both keys identical so UI/ranking never diverge.
        "joint_score": int(joint),
        "cross_social_score": int(joint),
        "social_family_count": int(cross.get("social_family_count") or 0),
        "is_cross_social": 1 if cross.get("is_cross_social") else 0,
    }


def cross_social_scores(topic: Dict[str, Any]) -> Dict[str, Any]:
    """
    Layer-B-only virality across social platform families.

    n_families == 1 → early social signal (capped lower)
    n_families >= 2 → presence-first cross-social heat (+ bonus for 3+)
    """
    members = [
        m
        for m in (topic.get("members") or [])
        if str(m.get("layer") or "").upper() == "B"
    ]
    if not members:
        return {
            "cross_social_score": 0,
            "social_family_count": 0,
            "is_cross_social": False,
        }

    families = {
        _social_platform_family(m) or "Social"
        for m in members
    }
    n_families = max(len(families), 1)
    rep = max(members, key=lambda x: _as_float(x.get("score")))
    rows = _accumulate_platform_matches(members, rep)
    strengths = [int(r.get("strength") or 0) for r in rows] or [48]
    avg_match = max(1.0, min(100.0, sum(strengths) / max(1, len(strengths))))
    feed_vol = sum(max(_as_float(m.get("score")), 0.0) for m in members)
    volume_part = min(40.0, math.log1p(feed_vol) * 6.0)
    volume_term = min(100.0, volume_part * 2.2)

    if n_families == 1:
        # Single-platform youth heat — visible but below true cross-social.
        base = 28.0 + volume_part * 0.50 + avg_match * 0.22
        score = max(1, min(72, int(round(base))))
    else:
        presence_base = min(96.0, 38.0 + n_families * 14.0)
        multi_bonus = 6.0 if n_families >= 3 else 0.0
        raw = (
            0.55 * presence_base
            + 0.30 * avg_match
            + 0.15 * volume_term
            + multi_bonus
        )
        score = max(1, min(99, int(round(raw))))

    return {
        "cross_social_score": int(score),
        "social_family_count": int(n_families),
        "is_cross_social": bool(n_families >= MIN_CROSS_SOCIAL_FAMILIES),
    }


def _card_is_media_x_social(card: Dict[str, Any]) -> bool:
    """True when the topic has both mainstream (A) and youth-social (B) presence."""
    if bool(card.get("has_cross_layer")):
        return True
    return int(card.get("cross_media_score") or 0) > 0 and int(card.get("social_proof_score") or 0) > 0


def _card_is_cross_social(card: Dict[str, Any]) -> bool:
    """True when 2+ social platform families are present on the topic."""
    if bool(card.get("is_cross_social")):
        return True
    return int(card.get("social_family_count") or 0) >= MIN_CROSS_SOCIAL_FAMILIES


def _story_tokens(title: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]+", (title or "").lower())
        if len(tok) >= 4 and tok not in _STORY_STOP
    }


def _same_board_story(left: str, right: str) -> bool:
    """True when two headlines are the same event with different wording."""
    if jaccard(left, right) >= BOARD_TITLE_DEDUP_JACCARD:
        return True
    left_tokens = _story_tokens(left)
    right_tokens = _story_tokens(right)
    shared = left_tokens & right_tokens
    if len(shared) >= 2:
        return True
    event_words = {"strike", "strikes", "attack", "attacks", "attacking", "airstrike", "airstrikes"}
    if shared and (left_tokens | right_tokens) & event_words:
        return True
    return False


def _card_payload(card: Dict[str, Any]) -> Dict[str, Any]:
    item = card.get("item") if isinstance(card.get("item"), dict) else {}
    return {
        "title": str(card.get("title") or item.get("title") or ""),
        "snippet": str(card.get("summary") or card.get("snippet") or item.get("snippet") or ""),
        "outlet": str(card.get("outlet") or item.get("outlet") or ""),
        "source": str(card.get("source") or item.get("source") or ""),
    }


def _card_satire_fit(card: Dict[str, Any]) -> int:
    if _card_is_manual(card):
        return 100
    try:
        from app.trends.filter import satire_fit_score
    except Exception:
        return 40
    return int(satire_fit_score(_card_payload(card)))


def _blend_viral_score(joint: int, satire_fit: int) -> int:
    """Keep one list/ring number: heat plus Crash Out episode fit."""
    blended = 0.48 * float(joint or 0) + 0.52 * float(satire_fit or 0)
    return max(1, min(99, int(round(blended))))


def _clean_trending_title(title: str) -> bool:
    """True when the headline is usable as a Top-10 trending topic."""
    text = re.sub(r"\s+", " ", (title or "").strip())
    if len(text) < 18:
        return False
    words = [w for w in re.findall(r"[A-Za-z0-9']+", text) if len(w) > 1]
    if len(words) < 4:
        return False
    if _JUNK_TITLE_RE.search(text):
        return False
    try:
        from app.trends.filter import (
            is_clipbait_title,
            is_hard_news_trend,
            is_thin_social_title,
        )

        if is_clipbait_title(text) or is_hard_news_trend(text) or is_thin_social_title(text):
            return False
    except Exception:
        pass
    # Reject all-caps spammy short banners.
    letters = [c for c in text if c.isalpha()]
    if letters and sum(1 for c in letters if c.isupper()) / max(1, len(letters)) > 0.85 and len(words) < 8:
        return False
    return True


def _card_is_gaming_only_noise(card: Dict[str, Any]) -> bool:
    """Gaming-only social with no mainstream attach — usually not a clean trend card."""
    title = str(card.get("title") or "")
    if not _GAMING_ONLY_RE.search(title):
        return False
    if _card_is_media_x_social(card):
        return False
    # Allow if Reddit/X/TikTok also carry it (real cultural moment).
    chips = card.get("social_proof") or []
    families = {str(c.get("name") or "") for c in chips}
    non_yt = families - {"YouTube", "Social", ""}
    return len(non_yt) == 0


def _card_has_news_entertainment_yt(card: Dict[str, Any]) -> bool:
    topic = card.get("topic") or {}
    for m in topic.get("members") or []:
        if str(m.get("source") or "") != "youtube_trending":
            continue
        cat = int((m.get("raw") or {}).get("category") or 0)
        if cat in (24, 25):
            return True
        outlet = str(m.get("outlet") or "").lower()
        if "news" in outlet or "entertainment" in outlet:
            return True
    return False


def _card_display_score(card: Dict[str, Any]) -> int:
    """Single board number: joint == cross_social (kept in sync by joint_viral_scores)."""
    return int(
        card.get("joint_score")
        or card.get("cross_social_score")
        or card.get("score")
        or 0
    )


def _card_is_manual(card: Dict[str, Any]) -> bool:
    if card.get("manual"):
        return True
    item = card.get("item")
    if isinstance(item, dict) and item.get("manual"):
        return True
    topic = card.get("topic") if isinstance(card.get("topic"), dict) else {}
    return any(
        isinstance(m, dict) and m.get("manual")
        for m in (topic.get("members") or [])
    )


def _card_is_us_relevant(card: Dict[str, Any]) -> bool:
    """Trend Research board is US-trending only — drop India/foreign-only culture hits."""
    if _card_is_manual(card):
        return True
    try:
        from app.trends.filter import is_us_relevant_trend
    except Exception:
        return True
    title = str(card.get("title") or "")
    snippet = str(card.get("summary") or card.get("snippet") or "")
    outlets: List[str] = []
    for key in ("mainstream_outlet_names", "outlet_names"):
        for name in card.get(key) or []:
            outlets.append(str(name))
    for chip in card.get("social_proof") or []:
        outlets.append(str(chip.get("name") or ""))
    topic = card.get("topic") or {}
    for m in topic.get("members") or []:
        outlets.append(str(m.get("outlet") or ""))
        if not snippet:
            snippet = str(m.get("snippet") or "")
    return bool(
        is_us_relevant_trend(
            {
                "title": title,
                "snippet": snippet,
                "outlet": " ".join(outlets),
                "source": str(card.get("bucket") or card.get("source") or ""),
            }
        )
    )


def trending_board_quality(card: Dict[str, Any]) -> float:
    """
    Selection gate for clean topics. Primary rank key is joint/display score;
    small bonuses only break ties so the list order matches the number shown.
    """
    title = str(card.get("title") or "")
    if _card_is_manual(card):
        return float(_card_display_score(card) or 1)
    if not _clean_trending_title(title):
        return -1000.0
    if not _card_is_us_relevant(card):
        return -1000.0
    if _card_is_gaming_only_noise(card):
        return -500.0
    try:
        from app.trends.filter import is_hard_news_trend

        if is_hard_news_trend(_card_payload(card)):
            return -1000.0
    except Exception:
        pass

    joint = float(_card_display_score(card))
    fit = float(card.get("satire_fit") or _card_satire_fit(card))
    if fit < MIN_SATIRE_FIT and not (_card_is_media_x_social(card) or _card_is_cross_social(card)):
        return -200.0
    # Tiny tie-breakers only — never outweigh a several-point joint gap.
    bonus = 0.0
    if _card_is_media_x_social(card):
        bonus += 0.4
    if _card_is_cross_social(card):
        bonus += 0.3
    if _card_has_news_entertainment_yt(card):
        bonus += 0.2
    theme = str(card.get("theme_key") or _theme_key(title))
    if theme in {"suburban", "youth", "lifestyle", "work", "tech"}:
        bonus += 0.1
    return joint + (fit * 0.05) + bonus


def finalize_clean_trending_board(
    cards: Sequence[Dict[str, Any]],
    *,
    limit: int = MAX_VIRAL_LIST,
) -> List[Dict[str, Any]]:
    """
    Last mile: whatever scrape/score path ran, emit a clean Top-N trending list.
    - Drop junk / gaming-only noise titles
    - Sort by trending_board_quality
    - Theme diversity + near-duplicate headline collapse
    """
    ranked = sorted(
        (c for c in cards if trending_board_quality(c) > -100),
        key=trending_board_quality,
        reverse=True,
    )
    out: List[Dict[str, Any]] = []
    theme_counts: Dict[str, int] = {}
    kept_titles: List[str] = []

    def too_similar(title: str) -> bool:
        for prev in kept_titles:
            if _same_board_story(title, prev):
                return True
        return False

    deferred: List[Dict[str, Any]] = []
    for card in ranked:
        if len(out) >= limit:
            break
        title = str(card.get("title") or "")
        if too_similar(title):
            continue
        theme = str(card.get("theme_key") or _theme_key(title))
        if theme_counts.get(theme, 0) >= MAX_THEME_PER_BOARD:
            deferred.append(card)
            continue
        out.append(card)
        kept_titles.append(title)
        theme_counts[theme] = theme_counts.get(theme, 0) + 1

    # If theme cap left holes, fill with next-best non-dupes (still clean).
    for card in deferred:
        if len(out) >= limit:
            break
        title = str(card.get("title") or "")
        if too_similar(title):
            continue
        out.append(card)
        kept_titles.append(title)

    # Last resort: if still thin, allow strong media×social even if title gate was harsh.
    if len(out) < limit:
        have = {str(c.get("id")) for c in out}
        for card in ranked:
            if len(out) >= limit:
                break
            cid = str(card.get("id") or "")
            if not cid or cid in have:
                continue
            if (
                not _card_is_media_x_social(card)
                and not _card_is_cross_social(card)
                and int(card.get("satire_fit") or _card_satire_fit(card)) < MIN_SATIRE_FIT
            ):
                continue
            title = str(card.get("title") or "")
            if too_similar(title):
                continue
            out.append(card)
            have.add(cid)
            kept_titles.append(title)

    # Always re-sort by the number the UI shows (joint == cross_social).
    out.sort(key=_card_display_score, reverse=True)
    return out[:limit]


def _append_with_theme_cap(
    pool: Sequence[Dict[str, Any]],
    *,
    out: List[Dict[str, Any]],
    theme_counts: Dict[str, int],
    limit: int,
    max_per_theme: int = MAX_THEME_PER_BOARD,
) -> None:
    """Walk a pre-sorted pool into out, respecting theme diversity and board size."""
    deferred: List[Dict[str, Any]] = []
    have = {str(c.get("id")) for c in out}
    for card in pool:
        if len(out) >= limit:
            return
        cid = str(card.get("id") or "")
        if not cid or cid in have:
            continue
        theme = str(card.get("theme_key") or _theme_key(str(card.get("title") or "")))
        if theme_counts.get(theme, 0) < max_per_theme:
            out.append(card)
            have.add(cid)
            theme_counts[theme] = theme_counts.get(theme, 0) + 1
        else:
            deferred.append(card)
    for card in deferred:
        if len(out) >= limit:
            return
        cid = str(card.get("id") or "")
        if not cid or cid in have:
            continue
        out.append(card)
        have.add(cid)


def select_top_viral_cards(
    cards: Sequence[Dict[str, Any]],
    *,
    limit: int = MAX_VIRAL_LIST,
    min_joint: int = MIN_JOINT_BOARD_SCORE,
) -> Dict[str, Any]:
    """
    Trend Research Top-N — final output is a clean trending topics list:

    1. Prefer Media×Social and cross-social viral topics
    2. Allow strong single-platform social as fill (not media-only / gaming junk)
    3. Finalize with title cleanup, theme diversity, near-dupe collapse

    `min_joint` kept for meta/compat only.
    """
    del min_joint
    preferred = [
        c
        for c in cards
        if (_card_is_cross_social(c) or _card_is_media_x_social(c))
        and trending_board_quality(c) > -100
    ]
    fill = [
        c
        for c in cards
        if c not in preferred
        and trending_board_quality(c) > -100
        and (
            int(c.get("satire_fit") or _card_satire_fit(c)) >= MIN_SATIRE_FIT
            or (
                int(c.get("social_proof_score") or 0) >= MIN_SINGLE_SOCIAL_FILL
                and int(c.get("social_family_count") or 0) >= 1
            )
        )
    ]
    preferred = sorted(preferred, key=trending_board_quality, reverse=True)
    fill = sorted(fill, key=trending_board_quality, reverse=True)

    pooled: List[Dict[str, Any]] = list(preferred)
    preferred_ids = {str(c.get("id")) for c in preferred}
    for c in fill:
        if str(c.get("id")) not in preferred_ids:
            pooled.append(c)

    selected = finalize_clean_trending_board(pooled, limit=limit)
    if not selected:
        selected = finalize_clean_trending_board(cards, limit=limit)

    filled_from_preferred = sum(
        1 for c in selected if _card_is_cross_social(c) or _card_is_media_x_social(c)
    )
    media_x_social = [c for c in cards if _card_is_media_x_social(c)]
    cross_social = [c for c in cards if _card_is_cross_social(c)]
    return {
        "cards": selected,
        "cross_layer_pool": len(media_x_social),
        "cross_social_pool": len(cross_social),
        "above_floor_count": filled_from_preferred,
        "board_filled_from_floor": filled_from_preferred,
        "min_joint": MIN_JOINT_BOARD_SCORE,
        "min_cross_social_families": MIN_CROSS_SOCIAL_FAMILIES,
        "used_below_floor": len(selected) > filled_from_preferred,
        "used_single_social_fill": len(selected) > filled_from_preferred,
        "clean_board": True,
    }


def _unanimous_copy(topic: Dict[str, Any], score: int) -> Dict[str, str]:
    """Dynamic status copy for the ring — plain language, no math formula."""
    presence = int(topic.get("presence_count") or 0)
    layers = {str(x).upper() for x in (topic.get("layers") or [])}
    has_ab = bool(topic.get("has_cross_layer")) or ("A" in layers and "B" in layers)
    social = _social_proof_from_topic(topic)
    family_count = len(social.get("chips") or [])
    is_cross_social = family_count >= MIN_CROSS_SOCIAL_FAMILIES or bool(
        topic.get("is_cross_social")
    )

    if is_cross_social and has_ab:
        headline = "Cross-social + media"
        detail = "Youth platforms agree, and mainstream has picked it up"
        badge = "Media × Social"
    elif is_cross_social:
        headline = "Cross-social heat"
        detail = "Discussed heavily across multiple youth/social platforms"
        badge = "Cross-social"
    elif has_ab and (score >= 70 or presence >= 2):
        headline = "Cross-checked signal"
        detail = "Mainstream coverage plus social proof from the target audience"
        badge = "Media × Social"
    elif score >= 85 or (topic.get("unanimous") and presence >= 3):
        headline = "Unanimous signal"
        detail = "High confidence across media outlets"
        badge = "High debate"
    elif presence >= 2 or score >= 60:
        headline = "Emerging consensus"
        detail = "Building across monitored outlets — social resonance still thin"
        badge = "Watch list" if score < 75 else "Rising debate"
    else:
        headline = "Single-source signal"
        detail = "Needs broader platform presence to climb the rank"
        badge = "Early signal"
    return {"headline": headline, "detail": detail, "badge": badge}


def _quality_bonus(item: Dict[str, Any]) -> float:
    """Down-rank empty meme titles / boost items with usable editorial text."""
    title = str(item.get("title") or "").strip()
    snippet = str(item.get("snippet") or "").strip()
    bonus = 0.0
    if len(title) >= 28:
        bonus += 6.0
    elif len(title) < 12:
        bonus -= 12.0
    if len(snippet) >= 80:
        bonus += 8.0
    elif len(snippet) < 20:
        bonus -= 6.0
    # Mainstream gets a slight editorial boost so social raw-score spikes
    # don't monopolize "strongest" ranking.
    layer = str(item.get("layer") or "").upper()
    if layer == "A":
        bonus += 4.0
    return bonus


def _rank_score(item: Dict[str, Any], layer_ceiling: float) -> float:
    """0-100 rank using per-layer normalization + quality bonus."""
    base = float(_score_100(_as_float(item.get("score")), layer_ceiling))
    return max(1.0, min(99.0, base + _quality_bonus(item)))


def _interleave_by_layer(cards: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Keep strong A/B/C signals visible near the top by round-robin merge
    of each layer's ranked list (instead of pure global raw-score sort).
    """
    buckets: Dict[str, List[Dict[str, Any]]] = {"A": [], "B": [], "?": []}
    for card in cards:
        layer = str(card.get("layer") or "?").upper()
        buckets.setdefault(layer if layer in buckets else "?", []).append(card)
    for layer_cards in buckets.values():
        layer_cards.sort(key=lambda c: float(c.get("rank_score") or c.get("score") or 0), reverse=True)

    order = ["A", "B", "?"]
    merged: List[Dict[str, Any]] = []
    indexes = {k: 0 for k in order}
    while True:
        progressed = False
        for key in order:
            idx = indexes[key]
            pile = buckets.get(key) or []
            if idx < len(pile):
                merged.append(pile[idx])
                indexes[key] = idx + 1
                progressed = True
        if not progressed:
            break
    return merged


# In-memory raw feed cache so checkbox toggles don't re-parse JSON every click.
_RAW_CACHE: Dict[str, Any] = {"key": "", "bundle": None, "built_at": 0.0}
_RAW_CACHE_TTL_SEC = 300.0

# Expensive presence-grouping + card scoring (~1–10s). Cache independently of
# selection/filter so Today's research / sidebar studio hops stay snappy.
_BOARD_CACHE: Dict[str, Any] = {
    "key": "",
    "cards": None,
    "viral_cards": None,
    "board": None,
    "items": None,
    "day": "",  # feed run_date (may lag calendar day when falling back)
    "built_at": 0.0,
    "refreshing": False,
    "refresh_started_at": 0.0,
}
_BOARD_CACHE_TTL_SEC = 300.0
_BOARD_CACHE_STALE_SEC = 1800.0  # serve stale up to 30m while rebuilding
_BOARD_CACHE_REFRESH_MAX_SEC = 120.0  # recover if a warmer thread stalls


def clear_raw_feed_cache() -> None:
    """Drop the in-memory raw feed cache (call after a fresh Agent 0 ingest)."""
    _RAW_CACHE["key"] = ""
    _RAW_CACHE["bundle"] = None
    _RAW_CACHE["built_at"] = 0.0
    _BOARD_CACHE["key"] = ""
    _BOARD_CACHE["cards"] = None
    _BOARD_CACHE["viral_cards"] = None
    _BOARD_CACHE["board"] = None
    _BOARD_CACHE["items"] = None
    _BOARD_CACHE["day"] = ""
    _BOARD_CACHE["built_at"] = 0.0
    _BOARD_CACHE["refreshing"] = False
    _BOARD_CACHE["refresh_started_at"] = 0.0


def _cached_raw_bundle(run_date: Optional[str] = None) -> Dict[str, Any]:
    day = (run_date or today_run_date()).strip()
    now = time.time()
    key = day
    if (
        _RAW_CACHE.get("key") == key
        and _RAW_CACHE.get("bundle") is not None
        and (now - float(_RAW_CACHE.get("built_at") or 0)) < _RAW_CACHE_TTL_SEC
    ):
        return dict(_RAW_CACHE["bundle"])
    bundle = load_raw_items(day)
    _RAW_CACHE["key"] = key
    _RAW_CACHE["bundle"] = bundle
    _RAW_CACHE["built_at"] = now
    # Do not wipe the scored board on raw TTL refresh — ingest calls clear_raw_feed_cache().
    return dict(bundle)


def _clone_board_cards(cards: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Shallow-clone cards for request overlay without expensive deepcopy trees."""
    return [dict(card) for card in (cards or [])]


def board_cache_ready(run_date: Optional[str] = None) -> bool:
    """True when a scored board is already in memory (fresh or usable-stale)."""
    day = (run_date or today_run_date()).strip()
    now = time.time()
    age = now - float(_BOARD_CACHE.get("built_at") or 0)
    return (
        _BOARD_CACHE.get("key") == day
        and _BOARD_CACHE.get("cards") is not None
        and _BOARD_CACHE.get("viral_cards") is not None
        and age < _BOARD_CACHE_STALE_SEC
    )


def _refresh_board_cache_background(run_date: Optional[str] = None) -> None:
    now = time.time()
    if _BOARD_CACHE.get("refreshing"):
        started = float(_BOARD_CACHE.get("refresh_started_at") or 0.0)
        # If a warmer is still within the budget, leave it alone.
        if started and (now - started) < _BOARD_CACHE_REFRESH_MAX_SEC:
            return
        logger.warning(
            "Trend Research board warmer lock stale (%.0fs); restarting",
            (now - started) if started else -1,
        )
    _BOARD_CACHE["refreshing"] = True
    _BOARD_CACHE["refresh_started_at"] = now
    day = (run_date or today_run_date()).strip()

    def _run() -> None:
        try:
            _cached_board_base(day, force=True)
        except Exception:
            logger.exception("Trend Research board warmer failed for %s", day)
        finally:
            _BOARD_CACHE["refreshing"] = False
            _BOARD_CACHE["refresh_started_at"] = 0.0

    try:
        import threading

        threading.Thread(target=_run, daemon=True, name="research-board-refresh").start()
    except Exception:
        _BOARD_CACHE["refreshing"] = False
        _BOARD_CACHE["refresh_started_at"] = 0.0


def _cached_board_base(run_date: Optional[str] = None, *, force: bool = False) -> Dict[str, Any]:
    """Selection-neutral presence board (topics → scored cards → top viral)."""
    # Cache key MUST stay the requested calendar day. load_raw_items may fall back
    # to an older scrape; rewriting the key to that feed date made board_cache_ready()
    # forever False on a new day → Trend Research deferred HTMX poll never stopped.
    requested_day = (run_date or today_run_date()).strip()
    now = time.time()
    age = now - float(_BOARD_CACHE.get("built_at") or 0)
    have_board = (
        _BOARD_CACHE.get("key") == requested_day
        and _BOARD_CACHE.get("cards") is not None
        and _BOARD_CACHE.get("viral_cards") is not None
    )
    if have_board and not force and age < _BOARD_CACHE_TTL_SEC:
        feed_day = str(_BOARD_CACHE.get("day") or requested_day)
        return {
            "day": feed_day,
            "items": list(_BOARD_CACHE["items"] or []),
            "cards": _clone_board_cards(_BOARD_CACHE["cards"]),
            "viral_cards": _clone_board_cards(_BOARD_CACHE["viral_cards"]),
            "board": dict(_BOARD_CACHE["board"] or {}),
        }
    if have_board and not force and age < _BOARD_CACHE_STALE_SEC:
        # Stale-while-revalidate: keep Studio navigations snappy.
        _refresh_board_cache_background(requested_day)
        feed_day = str(_BOARD_CACHE.get("day") or requested_day)
        return {
            "day": feed_day,
            "items": list(_BOARD_CACHE["items"] or []),
            "cards": _clone_board_cards(_BOARD_CACHE["cards"]),
            "viral_cards": _clone_board_cards(_BOARD_CACHE["viral_cards"]),
            "board": dict(_BOARD_CACHE["board"] or {}),
        }

    # Only load/parse raw feed when we actually need to rebuild the board.
    bundle = _cached_raw_bundle(requested_day)
    feed_day = str(bundle.get("run_date") or requested_day)
    items = _research_feed_items(bundle.get("items") or [])
    # Board rebuild runs off the critical request path (deferred/background).
    # Use OpenAI embeddings when available; circuit/heuristic covers outages.
    if _openai_embeddings_enabled():
        ensure_item_embeddings(items)
    topics = group_items_by_presence(items)
    cards = [
        build_signal_card(topic, index=i, selected_ids=[], active_id=None)
        for i, topic in enumerate(topics)
    ]
    cards.sort(key=trending_board_quality, reverse=True)
    board = select_top_viral_cards(cards, limit=MAX_VIRAL_LIST, min_joint=MIN_JOINT_BOARD_SCORE)
    viral_cards: List[Dict[str, Any]] = list(board.get("cards") or [])
    built_at = time.time()

    _BOARD_CACHE["key"] = requested_day
    _BOARD_CACHE["items"] = list(items)
    _BOARD_CACHE["cards"] = _clone_board_cards(cards)
    _BOARD_CACHE["viral_cards"] = _clone_board_cards(viral_cards)
    _BOARD_CACHE["board"] = dict(board)
    _BOARD_CACHE["day"] = feed_day
    _BOARD_CACHE["built_at"] = built_at

    return {
        "day": feed_day,
        "items": list(items),
        "cards": cards,
        "viral_cards": viral_cards,
        "board": dict(board),
    }


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) > 2}


def _real_feed_facts(item: Dict[str, Any]) -> List[Dict[str, str]]:
    """Only surface metrics that exist on the raw feed item."""
    facts: List[Dict[str, str]] = []
    outlet = str(item.get("outlet") or item.get("source") or "").strip()
    layer = str(item.get("layer") or "").upper()
    if outlet:
        facts.append({"label": "Source", "value": outlet})
    if layer:
        facts.append({"label": "Layer", "value": _layer_label(layer)})
    character = str(item.get("character") or "").strip()
    if character:
        facts.append({"label": "Character", "value": character.title()})
    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
    views = _as_float(raw.get("views"))
    if views > 0:
        if views >= 1_000_000:
            views_label = f"{views / 1_000_000:.1f}M"
        elif views >= 1_000:
            views_label = f"{views / 1_000:.1f}k"
        else:
            views_label = str(int(views))
        facts.append({"label": "Views", "value": views_label})
    score = _as_float(item.get("score"))
    if score > 0:
        facts.append({"label": "Feed score", "value": f"{score:g}"})
    return facts


def _related_sources(item: Dict[str, Any], pool: Sequence[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Other real outlets covering a similar title — names only, no invented strength %."""
    title = str(item.get("title") or "")
    own_tokens = _tokens(title)
    scored: List[tuple[float, Dict[str, Any]]] = []
    for other in pool:
        if signal_id_for(other) == signal_id_for(item):
            continue
        other_title = str(other.get("title") or "")
        sim = jaccard(title, other_title)
        if own_tokens:
            overlap = len(own_tokens & _tokens(other_title)) / max(1, len(own_tokens))
            sim = max(sim, overlap)
        if sim < 0.22:
            continue
        scored.append((sim, other))
    scored.sort(key=lambda pair: (pair[0], _as_float(pair[1].get("score"))), reverse=True)

    out: List[Dict[str, str]] = []
    seen = set()
    lead = str(item.get("outlet") or item.get("source") or "").strip()
    if lead:
        out.append(
            {
                "name": lead,
                "layer": str(item.get("layer") or "").upper(),
                "title": str(item.get("title") or ""),
            }
        )
        seen.add(lead.lower())
    for _sim, other in scored:
        name = str(other.get("outlet") or other.get("source") or "").strip()
        key = name.lower()
        if not name or key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "name": name,
                "layer": str(other.get("layer") or "").upper(),
                "title": str(other.get("title") or ""),
            }
        )
        if len(out) >= 5:
            break
    return out


def _pitch_run_take_for_item(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Reuse a pitch-run take only when it clearly matches THIS signal title."""
    run = load_latest_pitch_run() or {}
    pitches = list(run.get("pitches") or [])
    title = str(item.get("title") or "").strip()
    if not pitches or not title:
        return None

    best = None
    best_sim = 0.0
    for pitch in pitches:
        headline = str(pitch.get("headline") or "").strip()
        angle = str(pitch.get("crash_out_angle") or "")
        youth = str(pitch.get("youth_sentiment_summary") or "")
        sim = max(
            jaccard(title, headline),
            jaccard(title, f"{headline} {youth} {angle}"[:400]),
        )
        if sim > best_sim:
            best_sim = sim
            best = pitch

    # Strict match so unrelated left-list topics don't all inherit one pitch take.
    if not best or best_sim < 0.34:
        return None

    youth = str(best.get("youth_sentiment_summary") or "").strip()
    angle = str(best.get("crash_out_angle") or "").strip()
    take = youth or angle
    if not take:
        return None
    # Keep the take visibly tied to the selected research title.
    take = f"On “{title}”: {take}"
    try:
        consensus = float(best.get("consensus_score"))
    except (TypeError, ValueError):
        consensus = None
    return {
        "text": take,
        "pending": False,
        "headline": title,
        "consensus_score": consensus,
        "match_score": round(best_sim, 2),
        "source": "pitch_run",
    }


def _heuristic_show_take(topic: Dict[str, Any], item: Dict[str, Any], confidence: int) -> Dict[str, Any]:
    """
    Agent 0 / Agent M research opinion for Crash Out — always available offline.
    Explains why this signal fits the series (Gary, Linda, Chris, Chloe) using
    media overlap + social proof presence.
    """
    title = str(item.get("title") or topic.get("representative", {}).get("title") or "This story").strip()
    outlets = [str(o) for o in (topic.get("outlets") or []) if o]
    layers = {str(x).upper() for x in (topic.get("layers") or []) if x}
    presence = int(topic.get("presence_count") or len(outlets) or 1)
    social = _social_proof_from_topic(topic)
    social_names = [c["name"] for c in (social.get("chips") or [])]
    has_a = "A" in layers
    has_b = "B" in layers or bool(social.get("has_social"))

    # Character-fit hooks from series personas.
    if has_a and has_b:
        cast_line = (
            "Gary and Linda can argue the adult/media-anxiety side while Chris and Chloe "
            "bring the youth/social-feed reaction — classic Crash Out kitchen crossfire."
        )
    elif has_b:
        cast_line = (
            "Strong youth-signal lane for Chris and Chloe; Gary/Linda can crash out when "
            "the kids treat it as content instead of news."
        )
    else:
        cast_line = (
            "Mainstream headline gives Gary and Linda a status/optics argument; "
            "Chris and Chloe can undercut it with a colder internet take."
        )

    if presence >= 4 or (has_a and has_b and presence >= 2):
        strength = (
            f"Unanimous enough for tonight: already on {presence} monitored outlets"
            + (f" ({', '.join(outlets[:3])})" if outlets else "")
            + "."
        )
    elif presence >= 2:
        strength = (
            f"Cross-media overlap is forming across {presence} outlets"
            + (f" including {', '.join(outlets[:2])}" if outlets else "")
            + " — stronger than a one-off meme."
        )
    else:
        strength = (
            "Still an early / single-source read — usable if the family argument is sharp, "
            "but weaker than a multi-outlet unanimous item."
        )

    if social_names:
        social_line = (
            f"Social proof on {', '.join(social_names[:3])} "
            f"({social.get('signal_label') or 'live'} signals) strengthens that Gen-Z actually cares."
        )
    else:
        social_line = (
            "No Social Proof (B) match yet — treat youth heat as unconfirmed until Reddit/X/YouTube catches up."
        )

    conf_note = f"Story-match confidence is {int(confidence)}/100."
    text = f"On “{title}”: {strength} {social_line} {cast_line} {conf_note}".strip()
    return {
        "text": text,
        "pending": False,
        "headline": title,
        "consensus_score": round(max(1.0, min(10.0, confidence / 10.0)), 1),
        "match_score": None,
        "source": "heuristic",
    }


def _live_take_enabled() -> bool:
    """OpenAI live Agent M take is ON by default; set AGENT0_LIVE_TAKE=0 to disable."""
    try:
        from app.config import config

        raw = str(getattr(config, "agent0_live_take", None) or "").strip().lower()
    except Exception:
        import os

        raw = (os.getenv("AGENT0_LIVE_TAKE") or "true").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    return True


def _openai_chat_json(messages: List[Dict[str, str]], *, timeout: int = 60) -> Optional[Dict[str, Any]]:
    """
    Shared OpenAI chat → JSON object helper (luna-safe payload).
    Returns parsed dict or None on soft failure.
    """
    try:
        from app.config import config
    except Exception:
        return None
    api_key = (getattr(config, "openai_api_key", None) or "").strip()
    if not api_key:
        return None
    model = (getattr(config, "openai_model", None) or "gpt-4o-mini").strip()
    try:
        import json as _json
        import requests

        payload: Dict[str, Any] = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": messages,
        }
        # gpt-*-luna / reasoning models reject custom temperature + max_tokens
        is_reasoning = any(m in model.lower() for m in ("luna", "o1", "o3", "reasoning"))
        if is_reasoning:
            payload["max_completion_tokens"] = 2200
        else:
            payload["temperature"] = 0.55
            payload["max_tokens"] = 1800
        resp = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=timeout,
        )
        if resp.status_code != 200:
            return None
        body = resp.json() or {}
        try:
            from app.infra.openai_usage import record_openai_usage

            record_openai_usage(body.get("usage") or {}, source="research_enrichment", model=model)
        except Exception:
            pass
        text = (
            (((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        ).strip()
        if not text:
            return None
        cleaned = text
        if "```" in cleaned:
            cleaned = cleaned.split("```", 2)[1]
            if cleaned.lstrip().startswith("json"):
                cleaned = cleaned.lstrip()[4:]
        cleaned = cleaned.strip()
        data = _json.loads(cleaned)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _openai_enrich_topic(topic: Dict[str, Any], item: Dict[str, Any], confidence: int) -> Optional[Dict[str, Any]]:
    """
    OpenAI Agent M enrichment for a single squeezed viral topic:
    - editorial summary (why it trends across streams)
    - cast crash-out take for Gary/Linda/Chris/Chloe
    Falls soft to None when key/model/network fails.
    """
    title = str(item.get("title") or "").strip()
    snippet = str(item.get("snippet") or "").strip()
    outlets = [str(o) for o in (topic.get("outlets") or []) if o]
    layers = [str(x).upper() for x in (topic.get("layers") or []) if x]
    social = _social_proof_from_topic(topic)
    social_bits = ", ".join(
        f"{c.get('name')} {c.get('label')}" for c in (social.get("chips") or [])[:4]
    )
    prompt = (
        "You are Agent M for Crash Out — an adult satirical animated micro-drama "
        "(South Park x Arrested Development) about suburban family Gary, Linda, Chris, and Chloe.\n"
        "This topic already survived scrape → cross-stream matching → Top viral shortlist.\n"
        "Return STRICT JSON only with keys:\n"
        '  "summary": 1-2 sentences on why this is trending across media + youth social,\n'
        '  "agent_take": 2-3 sentences on Crash Out scene fit (which characters crash out + why),\n'
        '  "fit_score": number 1.0-10.0\n'
        f"Title: {title}\n"
        f"Feed snippet: {snippet[:280]}\n"
        f"Layers: {', '.join(layers) or 'n/a'}\n"
        f"Outlets/streams: {', '.join(outlets[:8]) or 'n/a'}\n"
        f"Social proof: {social_bits or 'none yet'}\n"
        f"Story-match confidence: {confidence}/100\n"
    )
    data = _openai_chat_json(
        [
            {
                "role": "system",
                "content": "You write Crash Out research briefs. Reply with JSON only.",
            },
            {"role": "user", "content": prompt},
        ],
        timeout=35,
    )
    if not data:
        return None
    take = str(data.get("agent_take") or data.get("take") or "").strip()
    summary = str(data.get("summary") or "").strip()
    try:
        fit = float(data.get("fit_score"))
    except (TypeError, ValueError):
        fit = round(max(1.0, min(10.0, confidence / 10.0)), 1)
    fit = round(max(1.0, min(10.0, fit)), 1)
    if len(take) < 40:
        return None
    return {
        "text": take,
        "summary": summary or snippet,
        "pending": False,
        "headline": title,
        "consensus_score": fit,
        "match_score": None,
        "source": "openai",
    }


def _openai_show_take(topic: Dict[str, Any], item: Dict[str, Any], confidence: int) -> Optional[Dict[str, Any]]:
    """Back-compat alias → live OpenAI enrichment."""
    return _openai_enrich_topic(topic, item, confidence)


# Cache Agent takes per topic+title so switching left-list topics never reuses
# another story's opinion.
_AGENT_TAKE_CACHE: Dict[str, Dict[str, Any]] = {}


def _take_cache_key(topic: Dict[str, Any], item: Dict[str, Any], confidence: int) -> str:
    title = str(item.get("title") or "").strip().lower()
    topic_id = str(topic.get("id") or signal_id_for(item) or "")
    return f"{topic_id}|{title}|{int(confidence)}"


def _ai_take_for_item(
    item: Dict[str, Any],
    *,
    topic: Optional[Dict[str, Any]] = None,
    confidence: int = 0,
) -> Dict[str, Any]:
    """
    Agent M opinion for why THIS research signal fits Crash Out.

    Live path (default): OpenAI summary + take when API key is present.
    Fallback-first: heuristic if OpenAI is disabled/unavailable.
    """
    topic = topic or {}
    cache_key = _take_cache_key(topic, item, confidence)
    if cache_key in _AGENT_TAKE_CACHE:
        return _AGENT_TAKE_CACHE[cache_key]

    pitched = _pitch_run_take_for_item(item)
    if pitched:
        _AGENT_TAKE_CACHE[cache_key] = pitched
        return pitched

    if _live_take_enabled():
        live = _openai_enrich_topic(topic, item, confidence)
        if live:
            _AGENT_TAKE_CACHE[cache_key] = live
            return live

    heuristic = _heuristic_show_take(topic, item, confidence)
    heuristic["summary"] = str(item.get("snippet") or "")
    _AGENT_TAKE_CACHE[cache_key] = heuristic
    return heuristic


def _openai_batch_enrich_cards(cards: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """
    One OpenAI call for the whole Top-N viral board after scrape→match→squeeze.
    Returns map of signal_id → {text, summary, consensus_score, source}.
    """
    briefs: List[str] = []
    id_order: List[str] = []
    for i, card in enumerate(cards, 1):
        topic = card.get("topic") or {}
        item = card.get("item") or topic.get("representative") or {}
        sid = str(topic.get("id") or card.get("id") or signal_id_for(item) or f"n{i}")
        id_order.append(sid)
        outlets = [str(o) for o in (topic.get("outlets") or []) if o][:6]
        layers = [str(x).upper() for x in (topic.get("layers") or []) if x]
        social = _social_proof_from_topic(topic)
        social_bits = ", ".join(
            f"{c.get('name')} {c.get('label')}" for c in (social.get("chips") or [])[:3]
        )
        confidence = int(card.get("confidence") or card.get("score") or 0)
        briefs.append(
            f"{i}. id={sid}\n"
            f"   title: {str(item.get('title') or '')[:160]}\n"
            f"   snippet: {str(item.get('snippet') or '')[:180]}\n"
            f"   layers: {', '.join(layers) or 'n/a'}\n"
            f"   streams: {', '.join(outlets) or 'n/a'}\n"
            f"   social: {social_bits or 'none'}\n"
            f"   confidence: {confidence}/100"
        )
    user = (
        "These topics already survived scrape → cross-stream matching → Top viral shortlist "
        "for Crash Out (adult satirical animated micro-drama; cast Gary, Linda, Chris, Chloe).\n"
        "For EACH topic return an editorial summary + Agent M cast crash-out take.\n"
        "Return STRICT JSON:\n"
        '{ "items": [ { "id": "...", "summary": "1-2 sentences why it trends across media+social", '
        '"agent_take": "2-3 sentences scene fit (which characters crash out + why)", '
        '"fit_score": 1.0-10.0 } ] }\n'
        "Keep the same id values. Cover every topic.\n\n"
        + "\n\n".join(briefs)
    )
    data = _openai_chat_json(
        [
            {
                "role": "system",
                "content": (
                    "You are Agent M for Crash Out research. "
                    "Reply with one JSON object only — no prose outside JSON."
                ),
            },
            {"role": "user", "content": user},
        ],
        timeout=75,
    )
    if not data:
        return {}
    rows = data.get("items") or data.get("topics") or data.get("results") or []
    if not isinstance(rows, list):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or "").strip()
        take = str(row.get("agent_take") or row.get("take") or "").strip()
        summary = str(row.get("summary") or "").strip()
        if not rid or len(take) < 30:
            continue
        try:
            fit = float(row.get("fit_score"))
        except (TypeError, ValueError):
            fit = 7.0
        out[rid] = {
            "text": take,
            "summary": summary,
            "pending": False,
            "headline": "",
            "consensus_score": round(max(1.0, min(10.0, fit)), 1),
            "match_score": None,
            "source": "openai",
        }
    # Index-order fallback if model dropped ids
    if not out and rows and len(rows) == len(id_order):
        for sid, row in zip(id_order, rows):
            if not isinstance(row, dict):
                continue
            take = str(row.get("agent_take") or row.get("take") or "").strip()
            summary = str(row.get("summary") or "").strip()
            if len(take) < 30:
                continue
            try:
                fit = float(row.get("fit_score"))
            except (TypeError, ValueError):
                fit = 7.0
            out[sid] = {
                "text": take,
                "summary": summary,
                "pending": False,
                "headline": "",
                "consensus_score": round(max(1.0, min(10.0, fit)), 1),
                "match_score": None,
                "source": "openai",
            }
    return out


def _enrich_viral_cards_with_openai(
    cards: List[Dict[str, Any]],
    *,
    allow_heuristic: bool = True,
) -> None:
    """
    After scrape → match → Top-N squeeze: attach OpenAI summary + Agent M take
    onto each viral card (in place). One batch OpenAI call.

    When allow_heuristic=False (Create Pitch), skip lexical/heuristic takes so
    pitch fields stay cluster-specific / OpenAI-grounded only.
    """
    if not cards:
        return
    if not _live_take_enabled():
        if not allow_heuristic:
            logger.warning("[enrich] OpenAI live take disabled — skipping heuristic for Create Pitch")
        return

    batch = _openai_batch_enrich_cards(cards) if cards else {}

    for card in cards:
        topic = card.get("topic") or {}
        item = card.get("item") or topic.get("representative") or {}
        confidence = int(card.get("confidence") or card.get("score") or 0)
        sid = str(topic.get("id") or card.get("id") or signal_id_for(item) or "")
        cache_key = _take_cache_key(topic, item, confidence)

        take: Optional[Dict[str, Any]] = None
        if sid and sid in batch:
            take = dict(batch[sid])
            take["headline"] = str(item.get("title") or "")
            _AGENT_TAKE_CACHE[cache_key] = take
        elif cache_key in _AGENT_TAKE_CACHE:
            cached = _AGENT_TAKE_CACHE[cache_key]
            # Never reuse a heuristic cache entry on the Create Pitch path.
            if allow_heuristic or str(cached.get("source") or "") != "heuristic":
                take = cached
        else:
            if allow_heuristic:
                take = _ai_take_for_item(item, topic=topic, confidence=confidence)
            else:
                # Single-topic OpenAI only — omit take if unavailable.
                take = _openai_enrich_topic(topic, item, confidence)
                if take:
                    _AGENT_TAKE_CACHE[cache_key] = take

        card["agent_take"] = (take or {}).get("text") or ""
        card["agent_take_source"] = (take or {}).get("source") or ""
        card["ai_summary"] = str((take or {}).get("summary") or card.get("summary") or "")
        card["ai_consensus_score"] = (take or {}).get("consensus_score")
        if card.get("ai_summary"):
            card["summary"] = card["ai_summary"]


def _pasted_label(topic: Dict[str, Any]) -> str:
    """Tag for a pasted topic ("Manual brief" or "Suggestion"), "" for scraped ones."""
    rep = topic.get("representative") or {}
    if not rep.get("manual"):
        return ""
    return "Suggestion" if rep.get("origin") == "suggestion" else "Manual brief"


def _relabel_pasted(card: Dict[str, Any], label: str) -> Dict[str, Any]:
    """Show the pasted-topic label wherever an outlet name would appear."""
    if not label:
        return card
    for key in ("outlet_bars", "outlet_links", "mainstream_outlet_links", "mainstream_overlap"):
        if card.get(key):
            card[key] = [{**row, "name": label} for row in card[key]]
    for key in ("tags", "outlets", "mainstream_outlet_names"):
        if card.get(key):
            card[key] = [label]
    card["outlet"] = label
    return card


def build_signal_card(
    topic: Dict[str, Any],
    *,
    index: int,
    selected_ids: Optional[Iterable[str]] = None,
    active_id: Optional[str] = None,
) -> Dict[str, Any]:
    """One list card = one post-scrape topic grouped by cross-platform presence."""
    selected = set(selected_ids or [])
    rep = topic.get("representative") or {}
    sid = str(topic.get("id") or signal_id_for(rep))
    layers = [str(x).upper() for x in (topic.get("layers") or []) if x]
    primary_layer = layers[0] if layers else str(rep.get("layer") or "").upper()
    presence = int(topic.get("presence_count") or 1)
    overlap_meta = _platform_overlap_and_confidence(topic)
    viral = joint_viral_scores(topic)
    cross_media_score = int(viral.get("cross_media_score") or 0)
    social_proof_score = int(viral.get("social_proof_score") or 0)
    joint_score = int(viral.get("joint_score") or 0)
    # Joint and cross_social are the same unified board score.
    cross_social_score = int(viral.get("cross_social_score") or joint_score)
    social_family_count = int(viral.get("social_family_count") or 0)
    is_cross_social = bool(viral.get("is_cross_social"))
    # List / ring / rank all use the same joint number.
    score = joint_score or cross_social_score
    if score <= 0:
        score = social_proof_score
    if score <= 0:
        # Fallback: presence confidence, then feed-rank soft score.
        score = int(overlap_meta.get("confidence") or 0)
        if score <= 0:
            score = max(1, min(99, int(round(40 + math.log1p(_as_float(rep.get("score"))) * 5))))
        joint_score = score
        cross_social_score = score
    outlet_bars = list(overlap_meta.get("bars") or [])
    outlets = [str(b.get("name") or "") for b in outlet_bars if b.get("name")]
    if not outlets:
        outlets = list(overlap_meta.get("outlet_names") or topic.get("outlets") or [])
    if not outlets:
        fallback = str(rep.get("outlet") or rep.get("platform") or "").strip()
        if fallback:
            outlets = [fallback]
    # All outlet tabs on the list row (name + source URL) — no +N truncation.
    outlet_links: List[Dict[str, str]] = []
    mainstream_outlet_links: List[Dict[str, str]] = []
    seen_names: set[str] = set()
    seen_mainstream: set[str] = set()
    for bar in outlet_bars:
        name = str(bar.get("name") or "").strip()
        if not name or name.lower() in seen_names:
            continue
        seen_names.add(name.lower())
        link = {
            "name": name,
            "url": str(bar.get("url") or "").strip(),
        }
        outlet_links.append(link)
        if str(bar.get("layer") or "").upper() == "A":
            if name.lower() not in seen_mainstream:
                seen_mainstream.add(name.lower())
                mainstream_outlet_links.append(link)
    if not outlet_links:
        for name in outlets:
            outlet_links.append({"name": name, "url": ""})
    if not mainstream_outlet_links:
        # Fall back only to Layer A members — never pull Reddit/X/YouTube into Mainstream tags.
        for it in topic.get("members") or []:
            if str(it.get("layer") or "").upper() != "A":
                continue
            text = str(it.get("outlet") or it.get("source") or "").strip()
            if not text or text.lower() in seen_mainstream:
                continue
            blob = text.lower()
            if blob.startswith("r/") or any(x in blob for x in ("reddit", "youtube", "tiktok", "twitter", "x.com")):
                continue
            seen_mainstream.add(text.lower())
            mainstream_outlet_links.append(
                {
                    "name": text,
                    "url": str(it.get("url") or "").strip(),
                }
            )
    tags = [o["name"] for o in outlet_links]
    snippet = re.sub(r"\s+", " ", str(rep.get("snippet") or "")).strip()
    buckets = {_layer_bucket(L) for L in layers} or {_layer_bucket(primary_layer)}
    if "mainstream" in buckets and "social" in buckets:
        bucket = "all"
    elif "mainstream" in buckets:
        bucket = "mainstream"
    elif "social" in buckets:
        bucket = "social"
    else:
        bucket = "other"
    ordered_layers = [L for L in ("A", "B") if L in {str(x).upper() for x in layers}]
    if not ordered_layers and primary_layer:
        ordered_layers = [primary_layer]
    layer_labels = [_layer_label(L) for L in ordered_layers]
    if len(layer_labels) >= 2:
        combined_layer_label = " · ".join(layer_labels)
    else:
        combined_layer_label = layer_labels[0] if layer_labels else _layer_label(primary_layer)
    title = str(rep.get("title") or "Untitled signal").strip()
    social = _social_proof_from_topic(topic)
    has_cross = bool(topic.get("has_cross_layer")) or (
        "mainstream" in buckets and "social" in buckets
    )
    # Pasted topics have their own tab instead of Mainstream / Social proof.
    pasted_label = _pasted_label(topic)
    if pasted_label:
        bucket, buckets = "manual", {"manual"}
    satire_fit = 100 if pasted_label else _card_satire_fit(
        {"title": title, "summary": snippet, "item": rep, "outlet": outlets[0] if outlets else ""}
    )
    if not pasted_label:
        score = _blend_viral_score(int(score), satire_fit)
        joint_score = score
        cross_social_score = score
    # Rank by unified joint score; presence_rank is a tiny tie-break only.
    rank_score = float(score) + float(topic.get("presence_rank") or 0) * 0.001
    card = {
        "id": sid,
        "index": index + 1,
        "index_label": f"{index + 1:02d}",
        "title": title,
        "summary": snippet or "No summary captured for this signal yet.",
        "layer": primary_layer,
        "layers": ordered_layers or layers,
        "layer_label": combined_layer_label,
        "layer_labels": layer_labels,
        "bucket": bucket,
        "buckets": sorted(buckets),
        "tags": tags,
        "outlet_links": outlet_links,
        "mainstream_outlet_links": mainstream_outlet_links,
        "social_proof": social.get("chips") or [],
        "social_signal_label": social.get("signal_label") or "0",
        "social_signal_count": int(social.get("signal_count") or 0),
        "has_social_proof": bool(social.get("has_social")),
        "has_cross_layer": has_cross,
        "theme_key": str(topic.get("theme_key") or _theme_key(title)),
        "score": score,
        "satire_fit": satire_fit,
        "cross_media_score": cross_media_score,
        "social_proof_score": social_proof_score,
        "joint_score": score,
        "cross_social_score": score,
        "social_family_count": social_family_count,
        "is_cross_social": is_cross_social,
        "rank_score": rank_score,
        "score_label": f"{score}/100",
        "time_ago": _relative_time(rep.get("fetched_at")),
        "outlet": outlets[0] if outlets else str(rep.get("outlet") or ""),
        "outlets": outlets,
        "url": str(rep.get("url") or ""),
        "selected": sid in selected,
        "active": sid == active_id,
        "item": rep,
        "topic": topic,
        "manual": bool(rep.get("manual")),
        "presence_count": presence,
        "unanimous": bool(topic.get("unanimous")),
        "confidence": score,
        "confidence_bar": score,
        "outlet_bars": list(overlap_meta.get("bars") or []),
        "outlet_count": int(overlap_meta.get("outlet_count") or 0),
        "mainstream_outlet_names": list(overlap_meta.get("outlet_names") or []),
        "match_breakdown": str(overlap_meta.get("match_breakdown") or ""),
        "pasted_label": pasted_label,
    }
    return _relabel_pasted(card, pasted_label)


def build_signal_detail(card: Dict[str, Any], pool_cards: Sequence[Dict[str, Any]] = ()) -> Dict[str, Any]:
    del pool_cards  # presence group already carries related outlets
    topic = card.get("topic") or {}
    overlap_meta = _platform_overlap_and_confidence(topic)
    # All streams (Mainstream A + Social B) use the same Story Match % bars.
    overlap = list(overlap_meta.get("bars") or card.get("outlet_bars") or [])
    outlet_names = [str(b.get("name") or "") for b in overlap if b.get("name")]
    if not outlet_names:
        outlet_names = list(overlap_meta.get("outlet_names") or card.get("mainstream_outlet_names") or [])
    presence_confidence = int(
        overlap_meta.get("confidence") or card.get("confidence") or card.get("score") or 0
    )
    viral = joint_viral_scores(topic) if topic else {
        "cross_media_score": int(card.get("cross_media_score") or 0),
        "social_proof_score": int(card.get("social_proof_score") or 0),
        "joint_score": int(card.get("joint_score") or presence_confidence or 0),
        "cross_social_score": int(card.get("cross_social_score") or 0),
        "social_family_count": int(card.get("social_family_count") or 0),
        "is_cross_social": 1 if card.get("is_cross_social") else 0,
    }
    cross_media_score = int(viral.get("cross_media_score") or card.get("cross_media_score") or 0)
    social_proof_score = int(viral.get("social_proof_score") or card.get("social_proof_score") or 0)
    joint_score = int(
        viral.get("joint_score")
        or card.get("joint_score")
        or presence_confidence
        or card.get("score")
        or 0
    )
    # Unified: cross_social_score mirrors joint_score for list/ring/ranking.
    cross_social_score = int(viral.get("cross_social_score") or joint_score)
    if joint_score and cross_social_score and joint_score != cross_social_score:
        cross_social_score = joint_score
    social_family_count = int(
        viral.get("social_family_count") or card.get("social_family_count") or 0
    )
    is_cross_social = bool(
        viral.get("is_cross_social") or card.get("is_cross_social") or social_family_count >= 2
    )
    if topic:
        topic = dict(topic)
        topic["is_cross_social"] = is_cross_social
    display_score = int(
        card.get("score")
        or card.get("joint_score")
        or joint_score
        or social_proof_score
        or presence_confidence
        or 0
    )
    unanimous = _unanimous_copy(topic, display_score)
    social = _social_proof_from_topic(topic)
    # Research page detail = presence / Story Match / social only.
    # OpenAI summary + Agent M take attach later on pitch handoff.
    base = {
        k: v
        for k, v in card.items()
        if k
        not in {
            "ai_summary",
            "agent_take",
            "agent_take_pending",
            "agent_take_headline",
            "agent_take_source",
            "ai_consensus_score",
        }
    }
    detail = {
        **base,
        "score": display_score,
        "score_label": f"{display_score}/100",
        "cross_media_score": cross_media_score,
        "social_proof_score": social_proof_score,
        "joint_score": display_score,
        "cross_social_score": display_score,
        "social_family_count": social_family_count,
        "is_cross_social": is_cross_social,
        "confidence": display_score,
        "confidence_bar": display_score,
        "detail_label": f"TREND SIGNAL {card.get('index_label') or '01'}",
        "unanimous": bool(topic.get("unanimous")) or display_score >= 85,
        "unanimous_headline": unanimous["headline"],
        "unanimous_detail": unanimous["detail"],
        "debate_badge": unanimous["badge"],
        "match_breakdown": "",
        "mainstream_overlap": overlap,
        "mainstream_outlet_names": outlet_names,
        "outlet_bars": overlap,
        "outlet_count": len(overlap) or int(overlap_meta.get("outlet_count") or 0),
        "related_sources": [
            {"name": o, "layer": "", "title": card.get("title") or ""}
            for o in outlet_names
        ],
        "related_source_count": len(outlet_names),
        "social_proof": social.get("chips") or [],
        "social_signal_label": social.get("signal_label") or "0",
        "social_signal_count": int(social.get("signal_count") or 0),
        "has_social_proof": bool(social.get("has_social")),
    }
    return _relabel_pasted(detail, str(card.get("pasted_label") or ""))


def build_research_context(
    *,
    selected_ids: Optional[Sequence[str]] = None,
    active_id: Optional[str] = None,
    filter_bucket: str = "all",
    query: str = "",
    run_date: Optional[str] = None,
    user_id: Optional[int] = None,
    pitched_ids: Optional[set] = None,
) -> Dict[str, Any]:
    selected = list(selected_ids or [])[:MAX_SELECTED_SIGNALS]
    selected_signal_id = selected[0] if selected else ""
    pitch_btn_mode = pitch_mode_for_selection(selected, user_id=user_id)
    has_pitch = pitch_btn_mode == "view"
    selected_set = set(selected)

    # Heavy grouping/scoring is cached; selection/filter applied cheaply below.
    base = _cached_board_base(run_date)
    items = _research_feed_items(base.get("items") or [])
    cards = list(base.get("cards") or [])
    viral_cards: List[Dict[str, Any]] = list(base.get("viral_cards") or [])
    board = dict(base.get("board") or {})
    day = str(base.get("day") or today_run_date())

    # US-only gate even on stale in-memory boards (e.g. India Gen Z culture hits).
    viral_cards = [c for c in viral_cards if _card_is_us_relevant(c)]
    cards = [c for c in cards if _card_is_us_relevant(c)]
    # The daily 06:00 EST run clears pasted topics from the board.
    cleared = cleared_brief_urls()
    if cleared:
        viral_cards = [c for c in viral_cards if str(c.get("url") or "") not in cleared]
        cards = [c for c in cards if str(c.get("url") or "") not in cleared]
    if len(viral_cards) < MAX_VIRAL_LIST:
        have = {str(c.get("id")) for c in viral_cards}
        extras = sorted(
            (c for c in cards if str(c.get("id") or "") not in have),
            key=trending_board_quality,
            reverse=True,
        )
        kept_titles = [str(c.get("title") or "") for c in viral_cards]
        for c in extras:
            if len(viral_cards) >= MAX_VIRAL_LIST:
                break
            if trending_board_quality(c) <= -100:
                continue
            title = str(c.get("title") or "")
            if any(_same_board_story(title, prev) for prev in kept_titles):
                continue
            viral_cards.append(c)
            have.add(str(c.get("id") or ""))
            kept_titles.append(title)

    # Manually pasted briefs always stay on the board so their pitch can be reopened.
    manual_cards = [c for c in cards if _card_is_manual(c)]
    if manual_cards:
        manual_ids = {str(c.get("id")) for c in manual_cards}
        viral_cards = manual_cards + [c for c in viral_cards if str(c.get("id")) not in manual_ids]

    # Keep any already-selected topics visible even if they fell outside Top 10.
    if selected_set:
        have = {str(c.get("id")) for c in viral_cards}
        for c in cards:
            cid = str(c.get("id"))
            if cid in selected_set and cid not in have:
                viral_cards.append(c)
                have.add(cid)

    # Overlay selection / active flags without rebuilding scores.
    for card in cards:
        cid = str(card.get("id") or "")
        card["selected"] = cid in selected_set
        card["active"] = bool(active_id) and cid == str(active_id)

    # Rank order must match the number shown in the list (unified joint score).
    viral_cards.sort(key=_card_display_score, reverse=True)
    for i, card in enumerate(viral_cards):
        cid = str(card.get("id") or "")
        card["selected"] = cid in selected_set
        card["active"] = bool(active_id) and cid == str(active_id)
        card["index"] = i + 1
        card["index_label"] = f"{i + 1:02d}"
        # Keep aliases identical on every card.
        shown = _card_display_score(card)
        card["score"] = shown
        card["joint_score"] = shown
        card["cross_social_score"] = shown
        card["confidence"] = shown
        card["confidence_bar"] = shown

    # Research UI stops at the thin Top-10 presence board (streams + social).
    # OpenAI summary / Agent M take run on pitch handoff, not on this page.

    bucket = (filter_bucket or "all").lower()
    if bucket not in {"all", "mainstream", "social", "manual"}:
        bucket = "all"
    q = (query or "").strip().lower()
    # Manual / Suggestions lists only pasted topics that already have a pitch.
    pasted_ids = {
        str(c.get("id"))
        for c in viral_cards
        if "manual" in (c.get("buckets") or [])
        and (pitched_ids is None or str(c.get("id")) in pitched_ids)
    }
    filtered = []
    for card in viral_cards:
        card_buckets = set(card.get("buckets") or [card.get("bucket")])
        if bucket == "mainstream" and "mainstream" not in card_buckets:
            continue
        if bucket == "social" and "social" not in card_buckets:
            continue
        if bucket == "manual" and str(card.get("id")) not in pasted_ids:
            continue
        hay = " ".join(
            [
                str(card.get("title") or ""),
                str(card.get("summary") or ""),
                " ".join(card.get("tags") or []),
                " ".join(card.get("outlets") or []),
                str(card.get("layer_label") or ""),
            ]
        ).lower()
        if q and q not in hay:
            continue
        filtered.append(card)

    for i, card in enumerate(filtered):
        card["index"] = i + 1
        card["index_label"] = f"{i + 1:02d}"

    id_map = {c["id"]: c for c in viral_cards}
    # Allow opening a selected/active id still present in the full ranked set.
    full_map = {c["id"]: c for c in cards}
    active = None
    if bucket == "manual":
        # This tab can create/view pitches, so the detail must be one of its rows.
        shown_ids = {c["id"]: c for c in filtered}
        active = shown_ids.get(selected_signal_id) or shown_ids.get(active_id) or (filtered[0] if filtered else None)
    elif active_id and active_id in id_map:
        active = id_map[active_id]
    elif active_id and active_id in full_map and active_id in selected_set:
        active = full_map[active_id]
    elif filtered:
        active = filtered[0]
    elif viral_cards:
        active = viral_cards[0]

    # Detail bars/confidence must not dial OpenAI on page render.
    with _fast_board_build():
        detail = build_signal_detail(active) if active else None
    if detail:
        for card in viral_cards:
            card["active"] = card["id"] == detail["id"]
        detail["index"] = active.get("index")
        detail["index_label"] = active.get("index_label")
        detail["detail_label"] = f"TREND SIGNAL {active.get('index_label') or '01'}"

    try:
        day_label = datetime.strptime(day, "%Y-%m-%d").strftime("%A, %B %d")
    except ValueError:
        day_label = day

    mainstream_n = sum(1 for c in viral_cards if "mainstream" in (c.get("buckets") or []))
    social_n = sum(1 for c in viral_cards if "social" in (c.get("buckets") or []))
    pasted_n = len(pasted_ids)
    raw_count = len(items)
    above_floor = int(board.get("above_floor_count") or 0)
    filled_from_floor = int(board.get("board_filled_from_floor") or 0)
    cross_pool = int(board.get("cross_layer_pool") or 0)
    cross_social_pool = int(board.get("cross_social_pool") or 0)
    used_below = bool(board.get("used_below_floor") or board.get("used_single_social_fill"))
    below_on_board = max(0, len(viral_cards) - filled_from_floor) if used_below else 0

    return {
        "run_date": day,
        "day_label": day_label,
        "total_count": len(viral_cards),
        "pool_count": len(cards),
        "viral_limit": MAX_VIRAL_LIST,
        "min_joint_score": MIN_JOINT_BOARD_SCORE,
        "min_cross_social_families": MIN_CROSS_SOCIAL_FAMILIES,
        "above_floor_count": above_floor,
        "cross_layer_pool": cross_pool,
        "cross_social_pool": cross_social_pool,
        "board_used_below_floor": used_below,
        "board_policy_label": (
            "Clean trending topics"
            + (
                f" · {filled_from_floor} cross-checked"
                if filled_from_floor
                else f" · {MIN_CROSS_SOCIAL_FAMILIES}+ social platforms"
            )
            + (f" (+{below_on_board} fill)" if below_on_board else "")
        ),
        "raw_item_count": raw_count,
        "filtered_count": len(filtered),
        "mainstream_count": mainstream_n,
        "social_count": social_n,
        "pasted_count": pasted_n,
        "character_count": 0,
        "filter_bucket": bucket,
        "filter_labels": FILTER_LABELS,
        "query": query or "",
        "signals": filtered,
        "all_signals": viral_cards,
        "active_signal": detail,
        "selected_ids": selected,
        "selected_count": len(selected),
        "selection_full": len(selected) >= MAX_SELECTED_SIGNALS,
        "can_create_pitches": pitch_btn_mode in {"create", "view"},
        "max_selected": MAX_SELECTED_SIGNALS,
        "selected_signal_id": selected_signal_id,
        "pitch_btn_mode": pitch_btn_mode,
        "has_pitch_for_selection": has_pitch,
        "sources_scanned": len({str(it.get("outlet") or it.get("source") or "") for it in items if it.get("outlet") or it.get("source")}),
    }


def _selection_user_key(session: Any, user_id: Optional[int] = None) -> Optional[str]:
    uid = user_id
    if uid is None:
        try:
            raw = session.get("user_id")
            uid = int(raw) if raw is not None else None
        except (TypeError, ValueError, AttributeError):
            uid = None
    if uid is None:
        return None
    return f"user:{int(uid)}"


def _clean_selected_ids(ids: Sequence[Any]) -> List[str]:
    cleaned: List[str] = []
    seen = set()
    for sid in ids:
        text = str(sid or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        cleaned.append(text)
        if len(cleaned) >= MAX_SELECTED_SIGNALS:
            break
    return cleaned


def get_selected_signal_ids(session: Any, user_id: Optional[int] = None) -> List[str]:
    key = _selection_user_key(session, user_id=user_id)
    raw: List[Any] = []
    if key and key in _SELECTED_BY_USER:
        raw = list(_SELECTED_BY_USER.get(key) or [])
    else:
        try:
            raw = list(session.get(SESSION_SELECTED_KEY) or [])
        except Exception:
            raw = []
    return _clean_selected_ids(raw)


def set_selected_signal_ids(
    session: Any,
    ids: Sequence[str],
    user_id: Optional[int] = None,
) -> List[str]:
    cleaned = _clean_selected_ids(ids)
    try:
        session[SESSION_SELECTED_KEY] = cleaned
    except Exception:
        pass
    key = _selection_user_key(session, user_id=user_id)
    if key:
        _SELECTED_BY_USER[key] = list(cleaned)
    return cleaned


def toggle_signal_selection(
    session: Any,
    signal_id: str,
    user_id: Optional[int] = None,
) -> List[str]:
    """Single-select toggle on All signals — does not change the active detail row."""
    current = get_selected_signal_ids(session, user_id=user_id)
    sid = str(signal_id or "").strip()
    if not sid:
        return current
    if sid in current:
        current = []
    else:
        current = [sid]
    return set_selected_signal_ids(session, current, user_id=user_id)


def apply_client_selection(
    session: Any,
    selected_ids: Sequence[str],
    user_id: Optional[int] = None,
) -> List[str]:
    """Trust the client’s intended selection list (post-click). Caps at MAX_SELECTED_SIGNALS."""
    return set_selected_signal_ids(session, selected_ids, user_id=user_id)


def _pitch_cache_key(user_id: Optional[int], signal_id: str) -> str:
    return f"{int(user_id) if user_id is not None else 'anon'}|{str(signal_id or '').strip()}"


def get_pitch_for_signal(signal_id: str, user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    key = _pitch_cache_key(user_id, signal_id)
    pitch = _PITCH_BY_SIGNAL.get(key)
    return dict(pitch) if isinstance(pitch, dict) and pitch else None


def set_pitch_for_signal(
    signal_id: str,
    pitch: Dict[str, Any],
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    key = _pitch_cache_key(user_id, signal_id)
    cleaned = dict(pitch or {})
    cleaned["source_signal_id"] = str(signal_id)
    _PITCH_BY_SIGNAL[key] = cleaned
    return cleaned


def clear_pitch_for_signal(signal_id: str, user_id: Optional[int] = None) -> bool:
    """Drop cached pitch for a signal (e.g. after episode delete). Returns True if removed."""
    key = _pitch_cache_key(user_id, signal_id)
    return _PITCH_BY_SIGNAL.pop(key, None) is not None


def pitch_mode_for_selection(
    selected_ids: Sequence[str],
    user_id: Optional[int] = None,
) -> str:
    """
    Cache-only create | view | disabled hint.

    Studio UI overrides this via ``_pitch_btn_mode_for_selection`` so that any
    existing episode for the topic forces View Pitch (Create Pitch only after
    Mockup/scheduler for topics that have never been pitched).
    """
    selected = [str(s).strip() for s in (selected_ids or []) if str(s).strip()]
    if not selected:
        return "disabled"
    return "view" if get_pitch_for_signal(selected[0], user_id=user_id) else "create"


def set_active_signal(session: Any, signal_id: str) -> str:
    sid = str(signal_id or "").strip()
    session[SESSION_ACTIVE_KEY] = sid
    return sid


def clear_active_signal(session: Any) -> None:
    try:
        session.pop(SESSION_ACTIVE_KEY, None)
    except Exception:
        try:
            session[SESSION_ACTIVE_KEY] = ""
        except Exception:
            pass


def get_active_signal_id(session: Any) -> Optional[str]:
    try:
        value = session.get(SESSION_ACTIVE_KEY)
    except Exception:
        return None
    return str(value) if value else None


def mark_research_focus_reset(session: Any) -> None:
    """Remember that the next research board paint should focus today's #1 topic."""
    try:
        session[SESSION_RESET_FOCUS_KEY] = "1"
    except Exception:
        pass
    clear_active_signal(session)


def consume_research_focus_reset(session: Any) -> bool:
    """True once if a Mockup/ingest asked to refocus the Trend Signal card."""
    try:
        pending = str(session.get(SESSION_RESET_FOCUS_KEY) or "").strip() in {
            "1",
            "true",
            "yes",
        }
        if pending:
            session.pop(SESSION_RESET_FOCUS_KEY, None)
        return pending
    except Exception:
        return False


def focus_research_on_top_signal(
    session: Any,
    *,
    user_id: Optional[int] = None,
    top_signal_id: Optional[str] = None,
) -> Optional[str]:
    """
    After Mockup / fresh ingest: point the Trend Signal detail card at today's #1
    and single-select it so list + detail + Create Pitch stay in sync.
    """
    clear_active_signal(session)
    sid = str(top_signal_id or "").strip()
    if sid:
        set_active_signal(session, sid)
        set_selected_signal_ids(session, [sid], user_id=user_id)
    else:
        set_selected_signal_ids(session, [], user_id=user_id)
    return sid or None


def remember_research_prefs(
    session: Any,
    *,
    view: Optional[str] = None,
    filter_bucket: Optional[str] = None,
    query: Optional[str] = None,
) -> None:
    if view is not None:
        session[SESSION_VIEW_KEY] = "history" if str(view).lower() in {"history", "trend-history", "28"} else "today"
    if filter_bucket is not None:
        bucket = str(filter_bucket or "all").lower()
        session[SESSION_FILTER_KEY] = (
            bucket if bucket in {"all", "mainstream", "social", "manual"} else "all"
        )
    if query is not None:
        session[SESSION_QUERY_KEY] = str(query or "")[:120]


def get_research_view(session: Any, fallback: str = "today") -> str:
    try:
        raw = session.get(SESSION_VIEW_KEY) or fallback
    except Exception:
        raw = fallback
    return "history" if str(raw).lower() in {"history", "trend-history", "28"} else "today"


def get_research_filter(session: Any, fallback: str = "all") -> str:
    try:
        raw = str(session.get(SESSION_FILTER_KEY) or fallback).lower()
    except Exception:
        raw = fallback
    return raw if raw in {"all", "mainstream", "social", "manual"} else "all"


def get_research_query(session: Any, fallback: str = "") -> str:
    try:
        return str(session.get(SESSION_QUERY_KEY) if session.get(SESSION_QUERY_KEY) is not None else fallback)
    except Exception:
        return fallback


def clusters_from_selected_topics(topics: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Build friction clusters from post-scrape presence topic groups."""
    clusters: List[Dict[str, Any]] = []
    for i, topic in enumerate(topics[:MAX_SELECTED_SIGNALS]):
        members = list(topic.get("members") or [])
        rep = topic.get("representative") or (members[0] if members else {})
        layers = [str(x).upper() for x in (topic.get("layers") or []) if x]
        outlets = list(topic.get("outlets") or [])
        characters = []
        seen_char = set()
        for it in members:
            ch = str(it.get("character") or "").strip()
            if ch and ch.lower() not in seen_char:
                seen_char.add(ch.lower())
                characters.append(ch)
        layer_hits = {
            "A": sum(1 for it in members if str(it.get("layer") or "").upper() == "A"),
            "B": sum(1 for it in members if str(it.get("layer") or "").upper() == "B"),
        }
        cluster: Dict[str, Any] = {
            "id": str(topic.get("id") or f"selected_{i + 1}"),
            "label": str(rep.get("title") or f"Signal {i + 1}"),
            "items": members or [rep],
            "layers": layers,
            "outlets": outlets,
            "characters": characters,
            "layer_hits": layer_hits,
            "cross_layer": len(layers) >= 2,
            "representative": rep,
            "member_count": len(members) or 1,
            "score_hint": float(topic.get("presence_rank") or _as_float(rep.get("score"))),
            "presence_count": int(topic.get("presence_count") or len(outlets) or 1),
            "unanimous": bool(topic.get("unanimous")),
        }
        if topic.get("ai_summary"):
            cluster["ai_summary"] = topic["ai_summary"]
        if topic.get("agent_take"):
            cluster["agent_take"] = topic["agent_take"]
            cluster["editorial"] = topic["agent_take"]
        if topic.get("ai_consensus_score") is not None:
            cluster["ai_consensus_score"] = topic["ai_consensus_score"]
        clusters.append(cluster)
    return clusters


def clusters_from_selected_items(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Legacy single-item clusters (fallback when topic lookup misses)."""
    clusters: List[Dict[str, Any]] = []
    for i, it in enumerate(items[:MAX_SELECTED_SIGNALS]):
        layer = str(it.get("layer") or "?").upper()
        outlet = str(it.get("outlet") or it.get("source") or "").strip()
        clusters.append(
            {
                "id": f"selected_{i + 1}",
                "label": str(it.get("title") or f"Signal {i + 1}"),
                "items": [it],
                "layers": [layer] if layer != "?" else [],
                "outlets": [outlet] if outlet else [],
                "characters": [str(it.get("character"))] if it.get("character") else [],
                "layer_hits": {
                    "A": 1 if layer == "A" else 0,
                    "B": 1 if layer == "B" else 0,
                },
                "cross_layer": False,
                "representative": it,
                "member_count": 1,
                "score_hint": _as_float(it.get("score")),
            }
        )
    return clusters


def create_pitches_from_signal_ids(
    signal_ids: Sequence[str],
    *,
    mode: str = "fresh",
    guidance: str = "",
    prior_pitch: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Score the selected presence topic(s) into Gate 1 pitch card(s).

    mode:
      - fresh: full regenerate (Create Pitch / Regenerate)
      - improve: rewrite using prior_pitch + HITL guidance notes
    """
    from app.trends.friction import score_clusters

    wanted = [str(s).strip() for s in signal_ids if str(s).strip()][:MAX_SELECTED_SIGNALS]
    hitl_mode = str(mode or "fresh").strip().lower()
    notes = str(guidance or "").strip()
    logger.info(
        "[create-pitch] Start · signal_ids=%s · hitl=%s · guidance_chars=%d",
        wanted,
        hitl_mode,
        len(notes),
    )
    if len(wanted) != MAX_SELECTED_SIGNALS:
        raise ValueError(f"Select exactly {MAX_SELECTED_SIGNALS} topic to create a pitch.")
    if hitl_mode in {"improve", "revise", "edit"} and not notes:
        raise ValueError("Add improvement notes before clicking Improve pitch.")

    bundle = load_raw_items()
    items = _research_feed_items(bundle.get("items") or [])
    topics = group_items_by_presence(items)
    logger.info(
        "[create-pitch] Loaded research feed · raw_items=%d · presence_topics=%d · run_date=%s",
        len(items),
        len(topics),
        bundle.get("run_date"),
    )
    by_topic = {str(t.get("id")): t for t in topics}
    # Also allow resolving legacy per-item signal ids to their presence group.
    item_to_topic: Dict[str, Dict[str, Any]] = {}
    for topic in topics:
        for member in topic.get("members") or []:
            item_to_topic[signal_id_for(member)] = topic

    selected_topics: List[Dict[str, Any]] = []
    seen_topic_ids = set()
    for sid in wanted:
        topic = by_topic.get(sid) or item_to_topic.get(sid)
        if not topic:
            logger.warning("[create-pitch] Signal id not found in today's feed: %s", sid)
            continue
        tid = str(topic.get("id"))
        if tid in seen_topic_ids:
            continue
        seen_topic_ids.add(tid)
        selected_topics.append(topic)

    if len(selected_topics) != MAX_SELECTED_SIGNALS:
        raise ValueError("Selected topic is no longer in today's research feed. Refresh and reselect.")

    selected_title = str((selected_topics[0].get("representative") or {}).get("title") or "")[:120]
    logger.info(
        "[create-pitch] Resolved topic · id=%s · title=%s · layers=%s · members=%d",
        selected_topics[0].get("id"),
        selected_title,
        selected_topics[0].get("layers"),
        len(selected_topics[0].get("members") or []),
    )

    run_date = str(bundle.get("run_date") or today_run_date())
    # Agent M handoff: AI editorial summary + cast take on the selected thin board.
    enrich_cards = [
        build_signal_card(topic, index=i) for i, topic in enumerate(selected_topics)
    ]
    logger.info("[create-pitch] Step 1/4 · OpenAI enrich (summary + Agent M take)")
    # Create Pitch path: OpenAI only — never inject heuristic Agent takes into the cluster.
    _enrich_viral_cards_with_openai(enrich_cards, allow_heuristic=False)
    enrich_by_id = {str(c.get("id")): c for c in enrich_cards}
    for topic in selected_topics:
        card = enrich_by_id.get(str(topic.get("id"))) or {}
        if card.get("ai_summary"):
            topic["ai_summary"] = card["ai_summary"]
        if card.get("agent_take"):
            topic["agent_take"] = card["agent_take"]
        if card.get("ai_consensus_score") is not None:
            topic["ai_consensus_score"] = card["ai_consensus_score"]
        if card.get("agent_take_source"):
            topic["agent_take_source"] = card["agent_take_source"]
        logger.info(
            "[create-pitch] Enrich result · source=%s · summary_chars=%d · take_chars=%d",
            card.get("agent_take_source") or "none",
            len(str(card.get("ai_summary") or "")),
            len(str(card.get("agent_take") or "")),
        )

    clusters = clusters_from_selected_topics(selected_topics)
    for cluster in clusters:
        tid = str(cluster.get("id") or "")
        card = enrich_by_id.get(tid) or {}
        if card.get("ai_summary"):
            cluster["ai_summary"] = card["ai_summary"]
        if card.get("agent_take"):
            cluster["agent_take"] = card["agent_take"]
            cluster["editorial"] = card["agent_take"]
        if card.get("ai_consensus_score") is not None:
            cluster["ai_consensus_score"] = card["ai_consensus_score"]
    logger.info("[create-pitch] Step 2/4 · Friction score clusters=%d · hitl=%s", len(clusters), hitl_mode)
    pitches = score_clusters(
        clusters,
        run_date=run_date,
        mode=hitl_mode,
        guidance=notes,
        prior_pitch=prior_pitch if isinstance(prior_pitch, dict) else None,
    )
    # Single-topic Create Pitch: keep the strongest card only.
    pitches = list(pitches or [])[:1]
    signal_id = wanted[0] if wanted else ""
    topic_id = str(selected_topics[0].get("id") or "") if selected_topics else ""
    for p in pitches:
        if not isinstance(p, dict):
            continue
        # Stable concept identity across regenerate / approve for this selection.
        p["signal_id"] = signal_id or topic_id
        p["id"] = signal_id or topic_id or p.get("id")
        if topic_id and not p.get("cluster_id"):
            p["cluster_id"] = topic_id
    logger.info(
        "[create-pitch] Step 3/4 · Scored pitch · count=%d · headline=%s · score=%s",
        len(pitches),
        (pitches[0].get("headline") if pitches else "")[:100],
        (pitches[0].get("consensus_score") if pitches else None),
    )
    selected_reps = [t.get("representative") or {} for t in selected_topics]
    run = normalize_pitch_run(
        pitches,
        run_date=run_date,
        meta={
            "mode": "selected_presence_topics",
            "hitl_mode": hitl_mode,
            "hitl_guidance": notes or "",
            "raw_count": len(items),
            "topic_count": len(topics),
            "selected_count": len(selected_topics),
            "cluster_count": len(clusters),
            "layer_counts": {
                "A": sum(1 for t in selected_topics if "A" in (t.get("layers") or [])),
                "B": sum(1 for t in selected_topics if "B" in (t.get("layers") or [])),
            },
            "selected_titles": [str(r.get("title") or "") for r in selected_reps],
            "source_signal_id": signal_id,
        },
    )
    if not run.get("pitches"):
        raise RuntimeError("Pitch generation returned no cards for the selected topic.")
    logger.info("[create-pitch] Step 4/4 · Saving pitch run + building concept card")
    save_pitch_run(run)
    concepts = pitches_to_concepts(run)
    for concept in concepts:
        if signal_id:
            concept["signal_id"] = signal_id
            concept["source_signal_id"] = signal_id
            concept["id"] = signal_id
    logger.info(
        "[create-pitch] Done · signal_id=%s · concept=%s",
        wanted[0] if wanted else "",
        (concepts[0].get("headline") or concepts[0].get("title") if concepts else "")[:100],
    )
    return {
        "run": run,
        "concepts": concepts[:1],
        "run_date": run_date,
        "signal_id": wanted[0] if wanted else "",
    }
