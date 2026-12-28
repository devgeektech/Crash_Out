"""Pick the punchline and character for an episode's merch image."""
from __future__ import annotations

import re
from typing import Any, Dict, List

from app.studio.episode_info import character_ids_of, lead_character_of, public_title, scenes_of

_WORD_RE = re.compile(r"[A-Za-z0-9']+")
MAX_PUNCHLINE = 120


def _dialogue_lines(ep: Any) -> List[Dict[str, str]]:
    rows = []
    for scene in scenes_of(ep):
        for line in scene.get("dialogue") or []:
            if not isinstance(line, dict):
                continue
            text = " ".join(str(line.get("text") or "").split())
            character = str(line.get("character") or "").strip().lower()
            if text:
                rows.append({"character": character, "text": text})
    return rows


def episode_punchline(ep: Any) -> str:
    """The merch punchline chosen on the script step."""
    script = getattr(ep, "script", None)
    script = script if isinstance(script, dict) else {}
    line = getattr(ep, "merch_punchline", "") or script.get("merch_punchline_trigger") or ""
    if not str(line).strip():
        line = public_title(ep) or "Crash Out"
    return " ".join(str(line).split())[:MAX_PUNCHLINE]


def character_for_line(ep: Any, punchline: str) -> str:
    """Whoever says the closest line in the script, else the episode's lead."""
    words = {w.lower() for w in _WORD_RE.findall(punchline or "")}
    cast = set(character_ids_of(ep))
    best, best_score = "", 0
    for row in _dialogue_lines(ep):
        if row["character"] not in cast:
            continue
        score = len(words & {w.lower() for w in _WORD_RE.findall(row["text"])})
        if score > best_score:
            best, best_score = row["character"], score
    return best if best_score >= 2 else lead_character_of(ep)
