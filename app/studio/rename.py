"""
One title per episode: a rename, from the Studio or from "Website details", updates every place
that still shows the old title.

Left as they are: merch text (it is printed on the mockup), posts already published, and past
notifications and logs.
"""
from __future__ import annotations

import logging
from typing import Any

from app.studio.episode_info import public_title

logger = logging.getLogger("app.studio.rename")

_CONCEPT_KEYS = ("episode_name", "headline", "title")


def rename_everywhere(ep: Any, title: str) -> None:
    from app.state import state_manager

    old = public_title(ep)
    state_manager.rename_episode(ep.id, title)  # keeps the stored date stamp
    new = public_title(ep)

    if new != old:
        if isinstance(ep.script, dict) and ep.script.get("episode_title"):
            ep.script["episode_title"] = new
        for concept in [ep.selected_concept, *(ep.available_concepts or [])]:
            if isinstance(concept, dict):
                for key in _CONCEPT_KEYS:
                    if concept.get(key) == old:
                        concept[key] = new
        _rename_social_posts(ep, old, new)
        state_manager.save_episode(ep.id)

    _rename_catalog_item(ep)
    _rename_website(ep, old)


def _rename_social_posts(ep: Any, old: str, new: str) -> None:
    """Drafts only; a post that is already published keeps the title it went out with."""
    for platform, post in (ep.social_posts or {}).items():
        result = (ep.publish_results or {}).get(platform) or {}
        if not isinstance(post, dict) or result.get("status") == "published":
            continue
        for key, value in post.items():
            if isinstance(value, str):
                post[key] = value.replace(old, new)


def _rename_catalog_item(ep: Any) -> None:
    """The Studio queue can also hold its own copy of the title."""
    if not ep.catalog_id:
        return
    from app.core.catalog import _load_custom_catalog, _save_custom_catalog

    items = _load_custom_catalog()
    for item in items:
        if item.get("id") == ep.catalog_id:
            item["title"] = ep.title
            _save_custom_catalog(items)
            return


def _rename_website(ep: Any, old: str) -> None:
    from app.public_api.services.admin import sync_title

    sync_title(ep, old)
