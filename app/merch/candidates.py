"""Generate wearable merch punchline candidates from an episode script."""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List

import requests

from app.config import config
from app.merch import store
from app.studio.episode_info import character_ids_of, lead_character_of, scenes_of

logger = logging.getLogger("app.merch.candidates")

_WORD_RE = re.compile(r"[A-Za-z0-9']+")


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


def _shorten(text: str, limit: int = 8) -> str:
    words = _WORD_RE.findall(text)
    if not words:
        return text.strip()[:48]
    return " ".join(words[:limit])


def _heuristic(ep: Any) -> List[Dict[str, str]]:
    lead = lead_character_of(ep)
    seen = set()
    out: List[Dict[str, str]] = []
    for row in _dialogue_lines(ep):
        punch = _shorten(row["text"])
        key = punch.lower()
        if len(punch) < 8 or key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "punchline": punch,
                "character_id": row["character"] or lead,
            }
        )
        if len(out) >= 4:
            break
    if not out:
        title = str(getattr(ep, "title", "") or "Crash Out").strip()
        out.append({"punchline": _shorten(title, 6) or "Crash Out", "character_id": lead})
    return out


def _openai_candidates(ep: Any) -> List[Dict[str, str]]:
    api_key = (config.openai_api_key or "").strip()
    if not api_key:
        return []
    lines = _dialogue_lines(ep)[:40]
    if not lines:
        return []
    cast = ", ".join(character_ids_of(ep) or ["gary"])
    prompt = {
        "episode_title": str(getattr(ep, "title", "") or ""),
        "cast": cast,
        "dialogue": lines,
        "rules": (
            "Return JSON {\"candidates\":[{\"punchline\":\"...\",\"character_id\":\"gary\"}]}. "
            "Give 2 to 4 short wearable merch lines, 2 to 8 words, funny, not the episode title, "
            "not a plot summary. character_id must be one of the cast."
        ),
    }
    model = (config.openai_model or "gpt-4o-mini").strip()
    payload: Dict[str, Any] = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": "You write short Crash Out merch punchlines for apparel drops.",
            },
            {"role": "user", "content": json.dumps(prompt)},
        ],
    }
    if not any(m in model.lower() for m in ("luna", "o1", "o3", "reasoning")):
        payload["temperature"] = 0.8
    try:
        resp = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=45,
        )
        if resp.status_code != 200:
            logger.warning("Merch candidate OpenAI status %s", resp.status_code)
            return []
        content = (((resp.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        parsed = json.loads(content) if content else {}
        rows = parsed.get("candidates") if isinstance(parsed, dict) else []
        out = []
        valid = set(character_ids_of(ep) or ["gary", "linda", "chris", "chloe"])
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            punch = " ".join(str(row.get("punchline") or "").split())
            character = str(row.get("character_id") or "").strip().lower()
            if not punch:
                continue
            if character not in valid:
                character = lead_character_of(ep)
            out.append({"punchline": punch[:80], "character_id": character})
        return out[:4]
    except Exception as exc:
        logger.warning("Merch candidate generation failed: %s", exc)
        return []


def ensure_candidates(ep: Any) -> List[Dict[str, Any]]:
    existing = store.list_candidates(ep.id)
    if existing:
        return existing
    generated = _openai_candidates(ep) or _heuristic(ep)
    saved = []
    for row in generated:
        saved.append(
            store.save_candidate(
                {
                    "episode_id": ep.id,
                    "punchline": row["punchline"],
                    "character_id": row["character_id"],
                    "status": "pending",
                    "source": "generated",
                }
            )
        )
    return saved
