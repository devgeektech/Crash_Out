"""Three merch punchline suggestions for each episode, kept on its script."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Tuple

import requests

from app.config import config
from app.merch.punchline import episode_punchline

logger = logging.getLogger("app.merch.suggestions")

KEY = "merch_punchline_suggestions"
COUNT = 3
_BANNED = {"sexy", "nude", "kill", "dead", "shoot", "attack", "blood", "drugs", "consent", "manhood"}
_RETRY_SEC = 300
_WORD_RE = re.compile(r"[A-Za-z0-9']+")

_guard = threading.Lock()
_locks: Dict[str, threading.Lock] = {}
_failed: Dict[str, float] = {}


def _clean(text: Any) -> str:
    line = " ".join(str(text or "").split()).strip(" \"“”.,;:")
    return line[1:-1].strip() if len(line) > 1 and line[0] == line[-1] == "'" else line


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _dialogue(script: Dict[str, Any]) -> List[str]:
    lines = script.get("dialogue_lines") or [
        line for scene in script.get("scenes") or [] if isinstance(scene, dict)
        for line in scene.get("dialogue") or []
    ]
    return [" ".join(str(line.get("text") or "").split()) for line in lines
            if isinstance(line, dict) and str(line.get("text") or "").strip()]


def _fits(line: str, spoken: str) -> bool:
    """Printable, safe, and accepted by the script check that runs before video generation."""
    words = _WORD_RE.findall(line)
    if not 5 <= len(line) <= 60 or not 1 <= len(words) <= 8:
        return False
    if _BANNED & {w.lower() for w in words}:
        return False
    if not spoken or line.lower() in spoken:
        return True
    tokens = sorted((t for t in re.findall(r"[a-z0-9']+", line.lower()) if len(t) >= 3), key=len, reverse=True)
    return any(t in spoken for t in tokens[:4])


def _from_dialogue(lines: List[str]) -> List[str]:
    """Short spoken phrases, latest scenes first."""
    found = []
    for line in reversed(lines):
        for part in re.split(r"[.!?;:,—–]+", line):
            words = _WORD_RE.findall(part)
            if 2 <= len(words) <= 6:
                found.append(" ".join(w[:1].upper() + w[1:] for w in words))
    return found


def _generic(base: str) -> List[str]:
    words = _WORD_RE.findall(base)
    tail = " ".join(words[-2:]) if words else "Crash Out"
    return [f"Certified {tail}", f"{tail} Survivor", "Professional Crash Out", "This Is Fine", "Send Help"]


def _ask(script: Dict[str, Any], base: str, concept: Dict[str, Any], api_key: str,
         episode_id: Any, user_id: Any) -> List[str]:
    model = (config.openai_model or "gpt-6-luna").strip()
    lines = _dialogue(script)
    story = " ".join(str(concept.get(k) or "") for k in ("possible_storyline", "comedy_angle", "synopsis")).strip()
    payload: Dict[str, Any] = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": (
                "You write merch slogans for CRASH OUT, a satirical animated family sitcom. "
                "Write 5 alternative punchlines for this episode that people would wear on a t-shirt or hoodie. "
                "Each one is 2 to 6 words and at most 48 characters, in Title Case, funny on its own, and about "
                "this episode. Quote or adapt a memorable phrase spoken in the dialogue, and reuse at least one "
                "distinctive word from the dialogue. Make them different from each other and from the main "
                "punchline. No real brands, real people, profanity or violent words. "
                'Return JSON {"suggestions": ["...", "..."]}.'
            )},
            {"role": "user", "content": (
                f"Main punchline: {base}\nStory: {story[:800]}\nDialogue:\n" + "\n".join(lines)[:5000]
            )},
        ],
    }
    if not any(m in model.lower() for m in ("luna", "o1", "o3", "reasoning")):
        payload["temperature"] = 0.9
    resp = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json=payload,
        timeout=45,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"OpenAI returned {resp.status_code}: {resp.text[:200]}")
    body = resp.json() or {}
    try:
        from app.infra.openai_usage import record_openai_usage

        record_openai_usage(body.get("usage") or {}, source="merch_punchline_suggestions", model=model,
                            episode_id=episode_id, user_id=user_id)
    except Exception:
        logger.debug("OpenAI usage was not recorded", exc_info=True)
    content = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    found = json.loads(content).get("suggestions") or []
    return [str(s) for s in found if isinstance(s, str)]


def _collect(base: str, candidates: Iterable[str], spoken: str) -> List[str]:
    out = [base]
    seen = {_key(base)}
    for raw in candidates:
        line = _clean(raw)
        if _key(line) in seen or not _fits(line, spoken):
            continue
        seen.add(_key(line))
        out.append(line)
        if len(out) == COUNT:
            break
    return out


def build(script: Dict[str, Any], base: str, *, concept: Any = None, api_key: str = "",
          episode_id: Any = None, user_id: Any = None) -> Tuple[List[str], bool]:
    """(three suggestions starting with `base`, whether OpenAI failed)."""
    lines = _dialogue(script)
    spoken = " ".join(lines).lower()
    written: List[str] = []
    failed = False
    if api_key:
        try:
            written = _ask(script, base, concept if isinstance(concept, dict) else {}, api_key, episode_id, user_id)
        except Exception as exc:
            failed = True
            logger.warning("Punchline suggestions for %s fell back to dialogue: %s", episode_id, exc)
    out = _collect(base, [*written, *_from_dialogue(lines), *_generic(base)], spoken)
    if len(out) < COUNT:
        # Nothing else passed the dialogue check; still offer a full set.
        out = _collect(base, [*out[1:], *_generic(base)], "")
    return out, failed


def attach(script: Dict[str, Any], base: str, **kwargs: Any) -> None:
    """Store suggestions on a newly written script."""
    try:
        found, failed = build(script, " ".join(base.split()), **kwargs)
        if not failed:
            script[KEY] = found
    except Exception:
        logger.warning("Could not prepare punchline suggestions", exc_info=True)


def stored(ep: Any) -> List[str]:
    script = getattr(ep, "script", None)
    found = script.get(KEY) if isinstance(script, dict) else None
    if not isinstance(found, list):
        return []
    return [str(s) for s in found if str(s or "").strip()][:COUNT]


def _base(ep: Any) -> str:
    """The episode's original punchline, even after the user picked another one."""
    from app.trends.schema import clamp_hoodie_title

    concept = getattr(ep, "selected_concept", None)
    concept = concept if isinstance(concept, dict) else {}
    pitch = clamp_hoodie_title(str(concept.get("episode_name") or concept.get("headline") or concept.get("title") or ""),
                               fallback="")
    current = episode_punchline(ep)
    script = getattr(ep, "script", None)
    if isinstance(script, dict) and script.get("merch_punchline_edited") and pitch:
        return pitch
    return current


def ensure(ep: Any) -> List[str]:
    """The episode's suggestions, written and saved on first use."""
    found = stored(ep)
    if found:
        return found
    script = getattr(ep, "script", None)
    if not isinstance(script, dict) or not script:
        return build({}, _base(ep))[0]
    eid = str(getattr(ep, "id", ""))
    with _guard:
        lock = _locks.setdefault(eid, threading.Lock())
    with lock:
        found = stored(ep)
        if found:
            return found
        script = ep.script
        from app.studio.artwork import api_key_for

        api_key = "" if time.time() - _failed.get(eid, 0) < _RETRY_SEC else api_key_for(ep)
        if not api_key and eid in _failed:
            return build(script, _base(ep))[0]
        found, failed = build(script, _base(ep), concept=getattr(ep, "selected_concept", None), api_key=api_key,
                              episode_id=eid, user_id=getattr(ep, "user_id", None))
        if failed:
            _failed[eid] = time.time()
            return found
        _failed.pop(eid, None)
        # Skip saving when the script was replaced while this ran.
        if ep.script is script:
            script[KEY] = found
            try:
                from app.state import state_manager

                state_manager.save_episode(eid)
            except Exception:
                logger.warning("Could not save punchline suggestions for %s", eid, exc_info=True)
        return found


def view(ep: Any, current: str = "", *, allow_empty: bool = False) -> Dict[str, Any]:
    """What the dropdown shows. `pending` means the suggestions still have to be loaded."""
    current = " ".join(str(current or "").split())
    if not current and not allow_empty:
        current = episode_punchline(ep)
    found = stored(ep)
    script = getattr(ep, "script", None)
    pending = not found and isinstance(script, dict) and bool(script)
    if not found and not pending:
        found = ensure(ep)
    options = found or [current or episode_punchline(ep)]
    return {"options": options, "current": current, "custom": current not in options, "pending": pending}
