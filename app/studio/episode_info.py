"""Small read-only facts about an episode, taken from its script and pitch."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List

CHARACTER_IDS = ("gary", "linda", "chris", "chloe")

_TITLE_PREFIX = re.compile(r"^EP[_ ]\d{4}-[A-Za-z]{3}-\d{1,2}(?:\s*\(\d+\))?(?:\s*-\s*|\s*$)")
_TITLE_SUFFIX = re.compile(r"(?:\s*\((?:test\s+)?copy(?:\s*\d+)?\))+\s*$", re.IGNORECASE)


def script_of(ep: Any) -> Dict[str, Any]:
    return ep.script if isinstance(ep.script, dict) else {}


def scenes_of(ep: Any) -> List[Dict[str, Any]]:
    return [s for s in script_of(ep).get("scenes") or [] if isinstance(s, dict)]


def character_ids_of(ep: Any) -> List[str]:
    seen = set()
    for scene in scenes_of(ep):
        seen.update(str(c).lower() for c in scene.get("characters") or [] if isinstance(c, str))
        seen.update(
            str(line.get("character") or "").lower()
            for line in scene.get("dialogue") or []
            if isinstance(line, dict)
        )
    seen.discard("")
    # The founding four first, then characters added later in the Characters Library.
    return [c for c in CHARACTER_IDS if c in seen] + sorted(seen.difference(CHARACTER_IDS))


def lead_character_of(ep: Any) -> str:
    """Whoever has the most dialogue lines."""
    lines = Counter(
        str(line.get("character") or "").lower()
        for scene in scenes_of(ep)
        for line in scene.get("dialogue") or []
        if isinstance(line, dict)
    )
    for character, _count in lines.most_common():
        if character in CHARACTER_IDS:
            return character
    return (character_ids_of(ep) or ["gary"])[0]


def public_title(ep: Any) -> str:
    """Studio names look like "EP_2026-Dec-11 (7) - Title"; this is just the title."""
    for raw in (ep.title, script_of(ep).get("episode_title"), ep.merch_punchline):
        title = _TITLE_SUFFIX.sub("", _TITLE_PREFIX.sub("", str(raw or "").strip())).strip()
        if title:
            return title
    return "Crash Out"


def concept_text(ep: Any) -> str:
    concept = ep.selected_concept if isinstance(ep.selected_concept, dict) else {}
    for key in ("synopsis", "premise", "cultural_hook"):
        text = " ".join(str(concept.get(key) or "").split())
        if text:
            return text
    return ""
