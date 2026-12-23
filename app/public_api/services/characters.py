"""
Character pages: name, portrait and voice come from the Character Library, the
website copy from the ``website_characters`` table.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from fastapi import Request

from app.paths import abspath_from_public
from app.public_api import repository
from app.public_api.common import absolute, shop_base_url
from app.public_api.services import episodes as catalog


def _library() -> Dict[str, Dict[str, Any]]:
    from app.studio.characters import list_characters

    return {c["id"]: c for c in list_characters()}


def _item(request: Request, profile: Dict[str, Any], entry: Dict[str, Any]) -> Dict[str, Any]:
    character_id = profile["id"]
    item = {
        "id": character_id,
        "slug": character_id,
        "name": entry.get("name") or character_id.title(),
        "signature_quote": profile["signature_quote"],
        "bio": profile["bio"],
        "stress_level": profile["stress_level"],
        "image_url": absolute(request, entry.get("image_url") or ""),
    }
    if entry.get("audio_url"):
        item["voice_clip_url"] = absolute(request, entry["audio_url"])
    if shop_base_url():
        item["shop_url"] = f"{shop_base_url()}/collections/{character_id}"
    return item


def list_items(request: Request) -> List[Dict[str, Any]]:
    library = _library()
    return [
        _item(request, profile, library[profile["id"]])
        for profile in repository.list_character_profiles()
        if profile["is_visible"] and profile["id"] in library
    ]


def _mockup_url(request: Request, record: Dict[str, Any], ep: Any) -> str:
    """The merch mockup if its file can be found, else the episode poster."""
    listing = ep.merch_listing or {}
    stored = ep.merch_mockup_url or listing.get("mockup_preview_url") or ""
    if stored.startswith(("http://", "https://")):
        return stored
    # Older episodes keep a link from before folders moved under outputs/episodes/.
    for url in (stored, stored.replace("/outputs/ep_", "/outputs/episodes/ep_", 1)):
        if url and os.path.isfile(abspath_from_public(url)):
            return absolute(request, url)
    return catalog.poster_url(request, record)


def _merch(request: Request, featured: List[catalog.Published]) -> List[Dict[str, Any]]:
    """Episode merch the character appears in. Needs a store to link to."""
    if not shop_base_url():
        return []
    merch = []
    for record, ep in featured:
        listing = ep.merch_listing or {}
        if not listing.get("product_title"):
            continue
        merch.append(
            {
                "id": f"merch-{record['number']:02d}",
                "type_label": "Tee",
                "title": listing["product_title"],
                "price": float(listing.get("retail_price_usd") or 0),
                "image_url": _mockup_url(request, record, ep),
                "href": shop_base_url(),
            }
        )
    return merch[:6]


def detail(request: Request, character_id: str) -> Optional[Dict[str, Any]]:
    profile = repository.find_character_profile(character_id)
    entry = _library().get(character_id)
    if not profile or not profile["is_visible"] or not entry:
        return None
    featured = [
        (record, ep)
        for record, ep in catalog.sync_records()
        if character_id in catalog.featured_ids(record, ep)
    ]
    names = catalog.character_names()
    return {
        **_item(request, profile, entry),
        "tagline": profile["tagline"],
        "role_line": profile["role_line"],
        "stress_label": profile["stress_label"],
        "stress_caption": profile["stress_caption"],
        "stress_accent": profile["stress_accent"],
        "voice_line_quote": profile["voice_line_quote"],
        "family_dynamics": profile["family_dynamics"],
        "highlight_episodes": [
            catalog.episode_item(request, record, ep, names) for record, ep in featured[:6]
        ],
        "merch": _merch(request, featured),
    }
