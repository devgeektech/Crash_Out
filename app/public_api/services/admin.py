"""
What the dashboard can change about the website: an episode's text, characters and
visibility, and each character's page. The public APIs read the same rows.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence

from app.public_api import repository
from app.public_api.services import episodes as catalog
from app.public_api.services import sync
from app.studio.characters import BIO_MAX_CHARS
from app.studio.episode_info import public_title

logger = logging.getLogger("app.public_api.admin")

ACCENTS = ("pink", "cyan", "yellow")
MAX_DYNAMICS = 6


# ------------------------------------------------------------------- episodes

def episode_records() -> Dict[str, Dict[str, Any]]:
    """Website rows by episode id, after adding any newly finished episode."""
    catalog.sync_records()
    return {r["episode_id"]: r for r in repository.list_episode_records()}


def set_episode_visible(episode_id: str, visible: bool) -> bool:
    """False when the episode has no website entry (it has no video yet)."""
    if episode_id not in episode_records():
        return False
    repository.update_episode_record(episode_id, is_visible=bool(visible))
    return True


def save_episode_details(
    ep: Any,
    *,
    title: str,
    slug: str,
    synopsis: str,
    description: str,
    category: str,
    character_ids: Sequence[str],
) -> None:
    """Save the admin's text and characters. Automatic copy never overwrites it."""
    records = episode_records()
    if ep.id not in records:
        raise ValueError("This episode is not on the website yet: it has no finished video.")
    title = " ".join(title.split())[:255]
    slug = re.sub(r"[^a-z0-9]+", "-", slug.lower().replace("'", "")).strip("-")[:150]
    if not title:
        raise ValueError("Enter a title.")
    if not slug:
        raise ValueError("Enter a web address made of letters or numbers.")
    if any(r["slug"] == slug for eid, r in records.items() if eid != ep.id):
        raise ValueError("Another episode already uses that web address.")
    category = catalog.normalize_category(category)
    if category not in catalog.CATEGORIES:
        raise ValueError("Choose a category.")

    known = set(catalog.character_names())
    chosen = [c for c in dict.fromkeys(character_ids) if c in known]
    # Matching the script means "no choice made", so later script edits still apply.
    if set(chosen) == known.intersection(catalog.character_ids_of(ep)):
        chosen = []
    # A new title renames the episode itself, not only its website page.
    if title != public_title(ep):
        from app.studio.rename import rename_everywhere

        rename_everywhere(ep, title)
    # An untouched address is left out, so a rename can move it (pages not live yet).
    address = {} if slug == records[ep.id]["slug"] else {"slug": slug}
    repository.update_episode_record(
        ep.id,
        title=title,
        **address,
        synopsis=" ".join(synopsis.split()),
        description=" ".join(description.split()),
        category=category,
        character_ids=json.dumps(chosen) if chosen else None,
        ai_copy=True,
    )


def sync_title(ep: Any, old_title: str) -> None:
    """Carry a rename over to the website."""
    try:
        records = {r["episode_id"]: r for r in repository.list_episode_records()}
        record = records.get(ep.id)
        if not record:
            return
        fields: Dict[str, Any] = {"title": public_title(ep)[:255]}
        # Nobody has a link to a page that is not live yet, so its automatic address can follow.
        if record["published_at"] is None:
            others = {r["slug"] for eid, r in records.items() if eid != ep.id}
            if record["slug"] == catalog._slugify(old_title, others):
                fields["slug"] = catalog._slugify(fields["title"], others)
        repository.update_episode_record(ep.id, **fields)
    except Exception:
        logger.warning("Website title for %s was not updated", ep.id, exc_info=True)


# ----------------------------------------------------------------- characters

def character_page(character_id: str, episodes: Sequence[Any]) -> Dict[str, Any]:
    """A character's website text and the finished episodes that feature them."""
    profile = repository.find_character_profile(character_id)
    records = episode_records()
    featured = [
        {"episode": ep, "record": records.get(ep.id)}
        for ep in episodes
        if character_id in catalog.featured_ids(records.get(ep.id), ep)
    ]
    dynamics = list((profile or {}).get("family_dynamics") or [])
    blank = max(1, 3 - len(dynamics))
    dynamics += [{"title": "", "accent": "pink", "body": ""}] * blank
    return {
        "web_profile": profile or {"stress_level": 50, "stress_accent": "pink", "is_visible": False},
        "web_dynamics": dynamics[:MAX_DYNAMICS],
        "character_episodes": featured,
        "accents": ACCENTS,
    }


def save_character_page(character_id: str, fields: Dict[str, Any], dynamics: List[Dict[str, str]]) -> None:
    data: Dict[str, Any] = {
        key: str(fields.get(key) or "").strip()
        for key in (
            "tagline", "role_line", "signature_quote", "bio", "stress_label", "stress_caption", "voice_line_quote",
        )
    }
    if len(data["stress_label"]) > 60:  # the database column holds 60
        raise ValueError("Keep the stress label to 60 characters or fewer.")
    if len(data["bio"]) > BIO_MAX_CHARS:
        raise ValueError(f"Keep the bio to {BIO_MAX_CHARS} characters or fewer.")
    try:
        data["stress_level"] = min(100, max(0, int(fields.get("stress_level") or 0)))
    except (TypeError, ValueError):
        raise ValueError("Stress level must be a number from 0 to 100.")
    accent = fields.get("stress_accent")
    data["stress_accent"] = accent if accent in ACCENTS else "pink"
    data["is_visible"] = bool(fields.get("is_visible"))
    if data["is_visible"] and not (data["bio"] and data["signature_quote"]):
        raise ValueError("Add a bio and a signature quote before showing this character on the website.")

    rows = []
    for row in dynamics:
        title = str(row.get("title") or "").strip()
        body = str(row.get("body") or "").strip()
        if title and body:
            rows.append(
                {"title": title, "accent": row.get("accent") if row.get("accent") in ACCENTS else "pink", "body": body}
            )
    data["family_dynamics"] = json.dumps(rows[:MAX_DYNAMICS])
    repository.save_character_profile(character_id, data)


def website_character_options() -> List[Dict[str, str]]:
    return [{"id": cid, "name": name} for cid, name in catalog.character_names().items()]


def episode_form(ep: Any) -> Optional[Dict[str, Any]]:
    """Values for the "Website details" form, or None when the episode has no video."""
    record = episode_records().get(ep.id)
    if not record:
        return None
    record = dict(record)
    record["category"] = catalog.normalize_category(record.get("category"))
    return _form_values(ep, record)


def studio_form(ep: Any) -> Optional[Dict[str, Any]]:
    """The same form on the Publishing page, before the episode is live."""
    record = catalog.studio_record(ep)
    if not record:
        return None
    if record["published_at"] is None:
        # The periodic job only covers live episodes, so ask for this one's text now.
        sync.write_copy_soon(record, ep)
    record = dict(record)
    record["category"] = catalog.normalize_category(record.get("category"))
    return _form_values(ep, record)


def _form_values(ep: Any, record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "record": record,
        "categories": catalog.CATEGORIES,
        "characters": website_character_options(),
        "selected": set(catalog.featured_ids(record, ep)),
    }
