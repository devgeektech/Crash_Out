"""
Which episodes the website shows, and how they are described.

An episode is public once it is in Episode Management and its merged video exists.
The first time that is seen it gets a row in ``website_episodes`` with a stable
slug and number; ``services/sync.py`` then improves the text. The images are the
ones made and reviewed in Studio (``app/studio/artwork.py``).
"""
from __future__ import annotations

import logging
import re
import threading
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import Request

from app.infra.suggestions import CATEGORIES as SUGGESTION_CATEGORIES
from app.paths import abspath_from_public
from app.public_api import repository
from app.public_api.common import API_PREFIX, FALLBACK_IMAGE, absolute, shop_base_url
from app.studio.episode_info import (  # noqa: F401  (re-exported for the routes)
    CHARACTER_IDS,
    character_ids_of,
    concept_text,
    lead_character_of,
    public_title,
    scenes_of,
)

logger = logging.getLogger("app.public_api.episodes")

# Same labels as the public suggestion form.
CATEGORIES = {label: label for label in SUGGESTION_CATEGORIES}

_LEGACY_CATEGORIES = {
    "tech-burnout": "Tech Burnout",
    "family-chaos": "Family Chaos",
    "wellness-scams": "Everything Else",
    "economy": "Money Problems",
}

_CATEGORY_WORDS = {
    "Tech Burnout": "app phone wifi wi-fi ai smart algorithm software screen device online crypto robot password email zoom",
    "Work Drama": "boss coworker office meeting hr workplace manager deadline",
    "School Stress": "school teacher homework exam class principal campus student",
    "Family Chaos": "family mom dad kids sibling parent home dinner",
    "Dating & Relationships": "date dating boyfriend girlfriend crush wedding marriage",
    "Roommate Wars": "roommate apartment lease dishes chore chores",
    "Neighbor & HOA Beef": "neighbor hoa fence lawn yard",
    "Money Problems": "price prices rent money mortgage tariff inflation fee fees cost costs bank job layoff budget pay paycheck debt",
    "Customer Service": "refund cashier store receipt customer complaint support",
}


def canonical_category(value: Any) -> Optional[str]:
    """Return a suggestion-form label when the value is known, else None."""
    raw = " ".join(str(value or "").split())
    if raw in CATEGORIES:
        return raw
    lowered = raw.lower()
    if lowered in _LEGACY_CATEGORIES:
        return _LEGACY_CATEGORIES[lowered]
    for label in CATEGORIES:
        if label.lower() == lowered:
            return label
    return None


def normalize_category(value: Any) -> str:
    """Map a stored or queried category onto the suggestion-form labels."""
    known = canonical_category(value)
    if known:
        return known
    return "Everything Else" if str(value or "").strip() else "Family Chaos"

_sync_lock = threading.Lock()

# website row, studio episode
Published = Tuple[Dict[str, Any], Any]


# ---------------------------------------------------------------- source data

def video_url_of(ep: Any) -> str:
    return str(ep.merged_video_url or ep.video_url or "")


def public_video_path(slug: str) -> str:
    """Website video path. The slug keeps internal episode folder names private."""
    return f"{API_PREFIX}/episodes/{slug}/video.mp4"


_YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_URL = re.compile(
    r"(?:youtube\.com/(?:shorts/|embed/)|youtu\.be/|youtube\.com/watch\?(?:[^#]*&)?v=)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])"
)


def _youtube_id_from(value: Any) -> str:
    text = str(value or "").strip()
    if _YOUTUBE_ID.fullmatch(text):
        return text
    match = _YOUTUBE_URL.search(text)
    return match.group(1) if match else ""


def youtube_video_id_of(ep: Any) -> str:
    """YouTube ID from the Gate 4 publish result, else the publish_jobs row."""
    results = getattr(ep, "publish_results", None) or {}
    if isinstance(results, dict):
        for key in ("youtube_shorts", "youtube"):
            result = results.get(key)
            if not isinstance(result, dict):
                continue
            status = str(result.get("status") or "").strip().lower()
            if status and status != "published":
                continue
            for field in ("video_id", "id", "publish_id", "url"):
                found = _youtube_id_from(result.get(field))
                if found:
                    return found
            raw = result.get("raw")
            if isinstance(raw, dict):
                found = _youtube_id_from(raw.get("id"))
                if found:
                    return found
    episode_id = str(getattr(ep, "id", "") or "")
    if not episode_id:
        return ""
    try:
        row = repository.latest_youtube_publish(episode_id)
    except Exception:
        logger.exception("Could not read the YouTube publish job for %s", episode_id)
        return ""
    if not row:
        return ""
    return _youtube_id_from(row.get("external_media_id")) or _youtube_id_from(row.get("external_url"))


def _has_video(ep: Any) -> bool:
    from app.infra.storage import video_exists

    url = video_url_of(ep)
    return bool(url) and video_exists(abspath_from_public(url))


def _is_public(ep: Any) -> bool:
    """The episodes listed in Episode Management, as long as the video exists."""
    from app.studio.generation import is_final_episode

    return is_final_episode(ep) and _has_video(ep)


def _first_sentence(text: str) -> str:
    """The opening sentence, complete. All of the text when it has only one."""
    text = " ".join(str(text or "").split())
    return re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0]


def _guess_category(text: str) -> str:
    words = Counter(re.findall(r"[a-z\-]+", text.lower()))
    scores = {
        category: sum(words[w] for w in keywords.split())
        for category, keywords in _CATEGORY_WORDS.items()
    }
    best = max(scores, key=scores.get)
    return best if scores[best] else "Family Chaos"


def _published_at(ep: Any) -> datetime:
    """First time any platform accepted it, else the last save."""
    stamps = []
    for result in (ep.publish_results or {}).values():
        if isinstance(result, dict) and result.get("status") == "published":
            try:
                stamps.append(float(result.get("published_at") or 0))
            except (TypeError, ValueError):
                pass
    stamps = [s for s in stamps if s > 0]
    return datetime.fromtimestamp(min(stamps) if stamps else ep.updated_at, tz=timezone.utc)


def _slugify(title: str, taken: set) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", title.lower().replace("'", "")).strip("-")[:150] or "episode"
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug


# ---------------------------------------------------------------------- sync

def _new_record(ep: Any, taken_slugs: set) -> Dict[str, Any]:
    title = public_title(ep)
    text = concept_text(ep) or f"A new family crash-out: {title}."
    script = ep.script if isinstance(ep.script, dict) else {}
    try:
        duration = int(float(script.get("total_duration_sec") or 0))
    except (TypeError, ValueError):
        duration = 0
    return {
        "episode_id": ep.id,
        "slug": _slugify(title, taken_slugs),
        "title": title,
        "synopsis": _first_sentence(text),
        "description": " ".join(text.split()),
        "category": _guess_category(f"{title} {text}"),
        "duration_sec": duration,
        "published_at": _published_at(ep),
    }


def sync_records() -> List[Published]:
    """Add rows for newly finished episodes and return the public ones, newest first."""
    from app.state import state_manager
    from app.studio.episode_db import sync_episode_record

    with _sync_lock:
        episodes = {ep.id: ep for ep in list(state_manager.episodes.values()) if _is_public(ep)}
        records = repository.list_episode_records()
        known = {r["episode_id"] for r in records}
        missing = sorted((ep for ep in episodes.values() if ep.id not in known), key=_published_at)
        if missing:
            taken = {r["slug"] for r in records}
            for ep in missing:
                try:
                    sync_episode_record(ep)  # the episodes row the website row points to
                    record = _new_record(ep, taken)
                    repository.insert_episode_record(record)
                    taken.add(record["slug"])
                except Exception:
                    logger.exception("Could not add episode %s to the website", ep.id)
            records = repository.list_episode_records()
        # Rows prepared in the Studio get their publish date when the episode goes live.
        went_live = [r for r in records if r["published_at"] is None and r["episode_id"] in episodes]
        for record in went_live:
            repository.update_episode_record(
                record["episode_id"], published_at=_published_at(episodes[record["episode_id"]])
            )
        if went_live:
            records = repository.list_episode_records()
    return [(r, episodes[r["episode_id"]]) for r in records if r["is_visible"] and r["episode_id"] in episodes]


def studio_record(ep: Any) -> Optional[Dict[str, Any]]:
    """The episode's website row, prepared early if it is still in the Studio (and has a video)."""
    from app.studio.episode_db import sync_episode_record

    if not _has_video(ep):
        return None
    sync_records()
    with _sync_lock:
        records = repository.list_episode_records()
        found = next((r for r in records if r["episode_id"] == ep.id), None)
        if found:
            return found
        sync_episode_record(ep)
        record = _new_record(ep, {r["slug"] for r in records})
        record["published_at"] = None
        repository.insert_episode_record(record)
        return next((r for r in repository.list_episode_records() if r["episode_id"] == ep.id), None)


# ------------------------------------------------------------------ responses

def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def duration_label(seconds: int) -> str:
    seconds = max(0, int(seconds or 0))
    return f"{seconds // 60}:{seconds % 60:02d}"


def list_badge(record: Dict[str, Any]) -> Optional[str]:
    age_days = (datetime.now(timezone.utc) - record["published_at"]).days
    if age_days <= 14:
        return "NEW"
    if int(record["view_count"] or 0) >= 100_000:
        return "TRENDING"
    if age_days > 90:
        return "CLASSIC"
    return None


def artwork_url(request: Request, filename: str) -> str:
    return absolute(request, f"{API_PREFIX}/media/{filename}" if filename else FALLBACK_IMAGE)


def poster_url(request: Request, record: Dict[str, Any]) -> str:
    return artwork_url(request, record["poster_file"])


def character_names() -> Dict[str, str]:
    """Names of the characters the website shows."""
    from app.studio.characters import list_characters

    library = {c["id"]: c.get("name") or c["id"].title() for c in list_characters()}
    return {
        p["id"]: library[p["id"]]
        for p in repository.list_character_profiles()
        if p["is_visible"] and p["id"] in library
    }


def featured_ids(record: Optional[Dict[str, Any]], ep: Any) -> List[str]:
    """The admin's choice of characters for the episode, else whoever is in the script."""
    chosen = (record or {}).get("character_ids")
    return list(chosen) if chosen else character_ids_of(ep)


def lead_of(record: Dict[str, Any], ep: Any, names: Dict[str, str]) -> str:
    featured = [c for c in featured_ids(record, ep) if c in names]
    lead = lead_character_of(ep)
    return lead if lead in featured or not featured else featured[0]


def episode_item(
    request: Request, record: Dict[str, Any], ep: Any, names: Dict[str, str]
) -> Dict[str, Any]:
    item: Dict[str, Any] = {
        "id": f"ep-{record['number']:02d}",
        "slug": record["slug"],
        "title": record["title"],
        "synopsis": record["synopsis"],
        "description": record["description"],
        "category": normalize_category(record["category"]),
        "thumbnail_url": poster_url(request, record),
        "published_at": iso(record["published_at"]),
        "view_count": int(record["view_count"] or 0),
        "duration_label": duration_label(record["duration_sec"]),
        "youtube_video_id": youtube_video_id_of(ep),
        "featured_characters": [{"id": c, "name": names[c]} for c in featured_ids(record, ep) if c in names],
    }
    badge = list_badge(record)
    if badge:
        item["list_badge"] = badge
    if shop_base_url():
        from app.public_api.common import live_merch

        products = live_merch(ep)
        item["shop_label"] = "Shop"
        item["shop_href"] = products[0]["shopify_url"] if products else shop_base_url()
    return item


def episode_link(request: Request, record: Dict[str, Any], ep: Any) -> Dict[str, Any]:
    return {
        "id": f"ep-{record['number']:02d}",
        "slug": record["slug"],
        "title": record["title"],
        "thumbnail_url": poster_url(request, record),
        "view_count": int(record["view_count"] or 0),
        "duration_label": duration_label(record["duration_sec"]),
        "youtube_video_id": youtube_video_id_of(ep),
    }


def episode_detail(request: Request, published: List[Published], index: int) -> Dict[str, Any]:
    record, ep = published[index]
    item = episode_item(request, record, ep, character_names())
    item["video_url"] = absolute(request, public_video_path(record["slug"]))
    item["trending_tag"] = normalize_category(record["category"])

    if "shop_href" in item:
        from app.public_api.common import live_merch

        products = live_merch(ep)
        if products:
            item["related_merch"] = {"label": products[0]["title"], "url": products[0]["shopify_url"]}

    # "Next" is the next one down the newest-first list, wrapping to the newest.
    following = published[(index + 1) % len(published)] if len(published) > 1 else None
    if following:
        item["next_episode"] = episode_link(request, following[0], following[1])

    mine = set(featured_ids(record, ep))
    skip = {record["episode_id"], following[0]["episode_id"] if following else None}
    others = [(r, e) for r, e in published if r["episode_id"] not in skip]
    others.sort(
        key=lambda pair: (normalize_category(pair[0]["category"]) == normalize_category(record["category"]), len(mine & set(featured_ids(*pair)))),
        reverse=True,
    )
    item["more_like_this"] = [episode_link(request, r, e) for r, e in others[:4]]
    return item
