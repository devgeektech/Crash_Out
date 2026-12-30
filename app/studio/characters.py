"""
Character Library — dual source of truth for Crash Out cast.

VISUAL SoT: the uploaded reference portrait (`*_9x16.png`) sent to Vidu as
`[@reference_image_n]`. Clothes / face / silhouette come from that image only.

NON-VISUAL SoT: Character Library fields (identity, psychology, inner conflict,
behavior, style, tone, pacing, relationships, lexicon, visible gesture cues).
`personas.CHARACTERS` is bootstrap / fallback defaults only — library values win
once present.

Runtime state:  characters/library.json          (gitignored — UI edits live here)
Seed defaults:  characters/library.seed.json     (tracked — bootstrap / reset source)
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional, Sequence

from app.paths import CHARACTER_SOURCES_DIR, CHARACTERS_DIR
from app.core.personas import (
    CHARACTERS,
    VISIBLE_GESTURE_SHORT,
    ensure_cartoon_visual_prompt,
)

logger = logging.getLogger("app.studio.characters")

LIBRARY_PATH = os.path.join(CHARACTERS_DIR, "library.json")
LIBRARY_SEED_PATH = os.path.join(CHARACTERS_DIR, "library.seed.json")
CHAR_IDS = ("gary", "linda", "chris", "chloe")
# Website / library Bio field.
BIO_MAX_CHARS = 150

# Editable / craft fields stored on each library character (non-visual SoT).
LIBRARY_CRAFT_KEYS: Sequence[str] = (
    "description",
    "psychological_profile",
    "inner_conflict",
    "behavior",
    "personality",
    "mannerisms",
    "style",
    "tone",
    "pacing",
    "relationships",
    "visible_traits",
    "lexicon",
    "catchphrases",
    "trigger",
    "guru",
)


def _has_text(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, (list, tuple, dict)):
        return bool(value)
    return bool(str(value).strip())


def _relations_to_text(relations: Any) -> str:
    if isinstance(relations, dict):
        bits = []
        for k, v in relations.items():
            label = str(k).strip().capitalize()
            text = str(v or "").strip()
            if label and text:
                bits.append(f"{label}: {text}")
        return " | ".join(bits)
    return str(relations or "").strip()


def _lexicon_to_list(value: Any) -> List[str]:
    if isinstance(value, (list, tuple)):
        return [str(x).strip() for x in value if str(x).strip()]
    raw = str(value or "").strip()
    if not raw:
        return []
    return [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]


def _lexicon_to_store(value: Any) -> List[str]:
    return _lexicon_to_list(value)


def parse_speed_hint(value: Any, default: float = 1.0) -> float:
    """Normalize legacy '1.15x' / strings into a 0–2 speed multiplier."""
    raw = str(value or "").strip().lower().replace("x", "")
    try:
        num = float(raw) if raw else float(default)
    except (TypeError, ValueError):
        num = float(default)
    return max(0.0, min(2.0, round(num, 2)))


def format_speed_hint(value: Any, default: float = 1.0) -> str:
    # Snap to 0.25 steps within 0–2; always show two decimals (default 1.00).
    stepped = round(parse_speed_hint(value, default) * 4) / 4
    stepped = max(0.0, min(2.0, stepped))
    return f"{stepped:.2f}"


PITCH_HINTS = ("low", "medium", "high")


def normalize_pitch_hint(value: Any, default: str = "medium") -> str:
    raw = str(value or default).strip().lower()
    return raw if raw in PITCH_HINTS else default


def _persona_defaults(char_id: str) -> Dict[str, Any]:
    """Bootstrap defaults from personas.CHARACTERS (used only when library field empty)."""
    base = CHARACTERS.get(char_id) or {}
    if not base:
        return {}
    voice = dict(base.get("voice") or {})
    speed = format_speed_hint(voice.get("speed") or 1.0)
    relations_text = _relations_to_text(base.get("relations"))
    return {
        "name": base.get("name") or char_id.title(),
        "age": base.get("age"),
        "role": base.get("role") or "",
        "archetype": base.get("archetype") or "",
        "description": base.get("psychological_profile") or "",
        "psychological_profile": base.get("psychological_profile") or "",
        "inner_conflict": base.get("inner_conflict") or "",
        "behavior": base.get("mannerisms") or "",
        "personality": base.get("mannerisms") or "",
        "mannerisms": base.get("mannerisms") or "",
        "style": base.get("style") or base.get("archetype") or "",
        "tone": voice.get("tone") or "",
        "pacing": base.get("pacing") or f"Rapid delivery ~{speed}x sitcom pace",
        "relationships": relations_text,
        "visible_traits": base.get("visible_traits")
        or VISIBLE_GESTURE_SHORT.get(char_id)
        or "",
        "lexicon": list(base.get("lexicon") or []),
        "catchphrases": list(base.get("catchphrases") or []),
        "trigger": base.get("trigger") or "",
        "guru": base.get("guru") or "",
        "visual_prompt": ensure_cartoon_visual_prompt(
            base.get("visual_prompt") or base.get("visual_short") or ""
        ),
        "voice": {
            "tone": voice.get("tone") or "",
            "speed": speed,
            "pitch": normalize_pitch_hint(voice.get("pitch") or "medium"),
            "delivery": voice.get("delivery") or voice.get("audio_tag") or "",
            "sample_file": voice.get("sample_file") or "",
        },
    }


def _fill_from_defaults(entry: Dict[str, Any], defaults: Dict[str, Any]) -> Dict[str, Any]:
    """Library values win; defaults only fill empty craft/identity fields."""
    out = dict(entry)
    for key, val in defaults.items():
        if key == "voice":
            continue
        if key == "visual_prompt":
            # Visual identity is the PNG; prompt is optional helper — keep library if set.
            if not _has_text(out.get(key)) and _has_text(val):
                out[key] = val
            continue
        if not _has_text(out.get(key)) and _has_text(val):
            out[key] = val
    # Alias sync so Agent 1 can read either name.
    if _has_text(out.get("description")) and not _has_text(out.get("psychological_profile")):
        out["psychological_profile"] = out["description"]
    if _has_text(out.get("psychological_profile")) and not _has_text(out.get("description")):
        out["description"] = out["psychological_profile"]
    if _has_text(out.get("personality")) and not _has_text(out.get("behavior")):
        out["behavior"] = out["personality"]
    if _has_text(out.get("behavior")) and not _has_text(out.get("personality")):
        out["personality"] = out["behavior"]
    if _has_text(out.get("behavior")) and not _has_text(out.get("mannerisms")):
        out["mannerisms"] = out["behavior"]
    if _has_text(out.get("tone")):
        voice = dict(out.get("voice") or {})
        if not _has_text(voice.get("tone")):
            voice["tone"] = out["tone"]
            out["voice"] = voice
    elif _has_text((out.get("voice") or {}).get("tone")):
        out["tone"] = (out.get("voice") or {}).get("tone")
    if isinstance(out.get("lexicon"), str):
        out["lexicon"] = _lexicon_to_list(out["lexicon"])
    if isinstance(out.get("catchphrases"), str):
        out["catchphrases"] = [
            p.strip() for p in str(out["catchphrases"]).split("\n") if p.strip()
        ]
    return out


def _persona_overlay(char_id: str, entry: Dict[str, Any]) -> Dict[str, Any]:
    """
    Normalize a library entry for consumers.

    Source of truth:
    - Visual: reference image file on the entry (never overwritten here).
    - Non-visual craft: library fields; personas defaults fill gaps only.
    """
    defaults = _persona_defaults(char_id)
    out = _fill_from_defaults(dict(entry), defaults)
    # Ensure voice block exists / speed+pitch normalized without clobbering library tone.
    voice = dict(out.get("voice") or {})
    dvoice = dict(defaults.get("voice") or {})
    for vk in ("tone", "delivery", "sample_file"):
        if not _has_text(voice.get(vk)) and _has_text(dvoice.get(vk)):
            voice[vk] = dvoice[vk]
    voice["speed"] = format_speed_hint(voice.get("speed") or dvoice.get("speed") or 1.0)
    voice["pitch"] = normalize_pitch_hint(voice.get("pitch") or dvoice.get("pitch") or "medium")
    out["voice"] = voice
    if not _has_text(out.get("tone")):
        out["tone"] = voice.get("tone") or ""
    if not _has_text(out.get("pacing")):
        out["pacing"] = f"Rapid delivery ~{voice['speed']}x sitcom pace"
    return out


def _seed_entry(char_id: str) -> Dict[str, Any]:
    defaults = _persona_defaults(char_id)
    entry = {
        "id": char_id,
        "name": defaults.get("name") or char_id.title(),
        "age": defaults.get("age"),
        "role": defaults.get("role") or "",
        "archetype": defaults.get("archetype") or "",
        "description": defaults.get("description") or "",
        "psychological_profile": defaults.get("psychological_profile") or "",
        "inner_conflict": defaults.get("inner_conflict") or "",
        "behavior": defaults.get("behavior") or "",
        "personality": defaults.get("personality") or "",
        "mannerisms": defaults.get("mannerisms") or "",
        "style": defaults.get("style") or "",
        "tone": defaults.get("tone") or "",
        "pacing": defaults.get("pacing") or "",
        "relationships": defaults.get("relationships") or "",
        "visible_traits": defaults.get("visible_traits") or "",
        "lexicon": list(defaults.get("lexicon") or []),
        "catchphrases": list(defaults.get("catchphrases") or []),
        "trigger": defaults.get("trigger") or "",
        "guru": defaults.get("guru") or "",
        "visual_prompt": defaults.get("visual_prompt") or "",
        "image_file": f"{char_id}_9x16.png",
        "voice": dict(defaults.get("voice") or {}),
        "updated_at": time.time(),
    }
    return _persona_overlay(char_id, entry)


def resolve_visible_gesture(
    char_id: str,
    *,
    scene_id: int = 1,
    variety_seed: str = "",
    line_index: int = 0,
) -> str:
    """On-screen gesture cue from Character Library (fallback: varied personas map)."""
    from app.core.personas import pick_visible_gesture

    cid = (char_id or "").lower().strip()
    # When a variety seed is provided (script build), rotate poses per scene/episode.
    if variety_seed:
        picked = pick_visible_gesture(
            cid,
            scene_id=scene_id,
            variety_seed=variety_seed,
            line_index=line_index,
        )
        if picked:
            return picked
    try:
        entry = get_character(cid)
    except Exception:
        entry = CHARACTERS.get(cid) or {}
    for key in ("visible_traits", "behavior", "mannerisms", "personality"):
        raw = str(entry.get(key) or "").strip()
        if not raw:
            continue
        # Prefer the compact ON-SCREEN clause for Vidu budgets.
        if raw.upper().startswith("ON-SCREEN:"):
            raw = raw.split(":", 1)[-1].strip()
        raw = _clause(raw)
        # Prefer dedicated short gesture when library text is a long bible paragraph.
        # Never mid-string truncate with [:N] / "…".
        short = VISIBLE_GESTURE_SHORT.get(cid) or ""
        if short and len(raw) > 110:
            return pick_visible_gesture(
                cid, scene_id=scene_id, variety_seed=variety_seed or short, line_index=line_index
            ) or short
        return raw or short
    return pick_visible_gesture(
        cid, scene_id=scene_id, variety_seed=variety_seed, line_index=line_index
    )


def craft_profile(char_id: str) -> Dict[str, Any]:
    """Normalized non-visual craft profile for Agent 1 / QA (Library SoT)."""
    c = get_character(char_id)
    voice = dict(c.get("voice") or {})
    return {
        "id": c.get("id") or char_id,
        "name": c.get("name") or str(char_id).title(),
        "role": c.get("role") or "",
        "archetype": c.get("archetype") or "",
        "psychological_profile": c.get("psychological_profile") or c.get("description") or "",
        "inner_conflict": c.get("inner_conflict") or "",
        "behavior": c.get("behavior") or c.get("personality") or c.get("mannerisms") or "",
        "style": c.get("style") or c.get("archetype") or "",
        "tone": c.get("tone") or voice.get("tone") or "",
        "pacing": c.get("pacing") or f"Rapid ~{format_speed_hint(voice.get('speed') or 1.0)}x",
        "relationships": c.get("relationships") or _relations_to_text(c.get("relations")),
        "visible_traits": resolve_visible_gesture(char_id),
        "lexicon": _lexicon_to_list(c.get("lexicon")),
        "catchphrases": list(c.get("catchphrases") or [])
        if isinstance(c.get("catchphrases"), (list, tuple))
        else [p.strip() for p in str(c.get("catchphrases") or "").split("\n") if p.strip()],
        "trigger": c.get("trigger") or "",
        "image_file": c.get("image_file") or f"{char_id}_9x16.png",
    }


def _clause(text: Any) -> str:
    """Collapse whitespace only — never mid-string truncate with ellipsis."""
    return " ".join(str(text or "").split()).strip()


# On-screen gesture / body cues — must NOT appear in Cast behavior (they live in
# dialogue[].action / scene_action only, to avoid clashing with Library gestures).
_VISUAL_GESTURE_PHRASE_RE = re.compile(
    r"(?i)\b(?:"
    r"firm\s+nods?|nods?\s+firm(?:ly)?|jaw\s+sets?|sets?\s+(?:his\s+|her\s+)?jaw|"
    r"open\s+hands?(?:\s+near\s+(?:his\s+|her\s+|the\s+)?chest)?|"
    r"hands?\s+near\s+(?:his\s+|her\s+|the\s+)?chest|"
    r"palms?(?:\s+press(?:\s+flat)?|\s+lift|\s+stay|\s+rest)?(?:\s+(?:flat\s+)?(?:to|on|at|near))?"
    r"(?:\s+(?:her\s+|his\s+|the\s+)?)?(?:sternum|chest)?|"
    r"one\s+finger\s+up|raises?\s+one\s+finger|finger\s+up|"
    r"sharp\s+smile|tight\s+smile|smile\s+tightens|smile\s+eases|"
    r"eyes?\s+widen(?:s|ing)?|tech[- ]?neck|watch\s+flashes|"
    r"phone\s+(?:still\s+)?(?:held\s+)?(?:at|to|near)\s+(?:her\s+|his\s+)?chest|"
    r"small\s+shrug|shrugs?\s+small|flat\s+stare(?:\s+aside)?|stares?\s+aside|"
    r"earbuds?\s+(?:stay\s+)?on|visible[_ ]traits|on[- ]screen(?:\s+gesture)?"
    r")\b"
)


def _first_clause(text: Any, *, max_chars: int = 90) -> str:
    """First complete clause only — drop whole clause if still over budget (no '…')."""
    t = _clause(text)
    if not t:
        return ""
    for sep in (". ", "; ", " — ", " – ", " - "):
        if sep in t:
            t = t.split(sep, 1)[0].strip()
            break
    t = _VISUAL_GESTURE_PHRASE_RE.sub("", t)
    t = re.sub(r"\s{2,}", " ", t)
    t = re.sub(r"\s*[,;:|/]+\s*", "; ", t).strip(" ,;:|/.")
    if not t or len(t) > max_chars:
        return ""
    return t


def strip_visual_gesture_language(text: str) -> str:
    """Remove on-screen gesture/body phrases from Cast behavior strings."""
    raw = _clause(text)
    if not raw:
        return ""
    out = _VISUAL_GESTURE_PHRASE_RE.sub("", raw)
    out = re.sub(r"\s{2,}", " ", out)
    out = re.sub(r"(?:\s*[,;:|/]\s*){2,}", "; ", out)
    out = re.sub(r"\s*;\s*", "; ", out)
    return out.strip(" ,;:|/")


# Lean non-visual delivery seeds for Vidu Cast behavior (fixed ≤2000 structure).
_VIDU_TONE_SHORT: Dict[str, str] = {
    "gary": "soft therapist to grievance-rally",
    "linda": "breathy faux-zen to shrill panic",
    "chris": "flat deadpan monotone",
    "chloe": "sugary fry to cold PR",
}
_VIDU_VIBE_SHORT: Dict[str, str] = {
    "gary": "cracking gentle-parent comedy",
    "linda": "faux-zen wellness hypocrite",
    "chris": "deadpan techno-doomer",
    "chloe": "momager monetization shark",
}


def vidu_behavior_brief(char_id: str, *, max_len: int = 0, detail: str = "full") -> str:
    """
    NON-VISUAL Cast behavior cue for Vidu (comedy vibe + how they talk).

    Gestures / face / hands / props stay in dialogue[].action + scene_action only —
    Cast behavior must not restate them (avoids gesture clashes).

    detail:
      - "full": short vibe + tone
      - "core": short vibe + tone (Vidu default)
      - "gesture": tone/delivery only (leanest)
    Whole optional fields may be omitted for budget — never slice mid-clause with "…".
    `max_len` ignored (call-site compat).
    """
    del max_len
    mode = str(detail or "full").strip().lower()
    if mode not in {"full", "core", "gesture"}:
        mode = "full"
    cid = (char_id or "").lower().strip()
    tone = _VIDU_TONE_SHORT.get(cid) or _first_clause(
        (craft_profile(cid).get("tone") if cid else "") or "", max_chars=48
    ) or _clause(vidu_voice_tag(cid))
    vibe = _VIDU_VIBE_SHORT.get(cid) or _first_clause(
        (craft_profile(cid).get("style") if cid else "") or "", max_chars=40
    )
    if mode == "gesture":
        bits = [b for b in (tone,) if b]
    elif mode == "core":
        bits = [b for b in (vibe, tone) if b]
    else:
        bits = [b for b in (vibe, tone) if b]
    out: List[str] = []
    seen = set()
    for b in bits:
        key = b.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(b)
    return "; ".join(out)


def vidu_voice_tag(char_id: str, *, max_len: int = 0) -> str:
    """Library tone/pacing for Vidu dialogue voice_tag (no ellipsis truncation)."""
    del max_len
    cid = (char_id or "").lower().strip()
    try:
        craft = craft_profile(cid)
    except Exception:
        craft = {}
    tone = str(craft.get("tone") or "").lower()
    pacing = str(craft.get("pacing") or "").lower()
    # Character-specific delivery seeds (still overridable by richer library tone).
    if cid == "chris" or "deadpan" in tone or "monotone" in tone:
        tag = "rapid brisk deadpan monotone"
    elif cid == "linda" or "zen" in tone or "breathy" in tone:
        tag = "rapid brisk breathy faux-zen to shrill"
    elif cid == "chloe" or "influencer" in tone or "fry" in tone:
        tag = "rapid brisk sugary fry to PR shark"
    elif cid == "gary" or "therapist" in tone or "grievance" in tone or "trump" in tone:
        tag = "rapid brisk therapist to rally panic"
    else:
        tag = "rapid brisk energetic"
    if "shrill" in tone or "panic" in pacing:
        if "shrill" not in tag:
            tag = f"{tag}, shrill"
    return tag


def build_cast_behavior_line(
    cast_ids: Sequence[str],
    *,
    max_chars: int = 0,
    detail: str = "full",
) -> str:
    """
    One Vidu prompt section: NON-VISUAL vibe + delivery per cast member.
    Gestures stay out of this line (dialogue action / scene_action only).
    Never mid-string truncates with "…". Optional craft fields may be dropped
    via detail=full|core|gesture to fit the Vidu 2000 budget.
    `max_chars` ignored (call-site compat).
    """
    del max_chars
    ids = [str(c or "").lower().strip() for c in cast_ids if str(c or "").strip()]
    if not ids:
        return ""
    prefix = "Cast behavior: "
    parts: List[str] = []
    for cid_l in ids:
        brief = vidu_behavior_brief(cid_l, detail=detail)
        if not brief:
            brief = _clause(vidu_voice_tag(cid_l) or "")
        if not brief:
            continue
        try:
            name = str(craft_profile(cid_l).get("name") or cid_l).strip()
        except Exception:
            name = cid_l.capitalize()
        parts.append(f"{name}: {brief}")
    if not parts:
        return ""
    return prefix + " | ".join(parts)


def _default_library() -> Dict[str, Any]:
    return {
        "version": 1,
        "updated_at": time.time(),
        "characters": {cid: _seed_entry(cid) for cid in CHAR_IDS},
    }


def _read_json_file(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except Exception as exc:
        logger.warning("Could not read character library %s: %s", path, exc)
    return None


def _bootstrap_library_from_seed() -> Dict[str, Any]:
    """
    Create runtime library.json from the tracked seed (or persona defaults).
    Never writes back into library.seed.json — that stays deploy-stable.
    """
    seed = _read_json_file(LIBRARY_SEED_PATH)
    if seed is not None:
        data = seed
        logger.info("Bootstrapped characters/library.json from library.seed.json")
    else:
        data = _default_library()
        logger.info("Bootstrapped characters/library.json from persona defaults")
    save_library(data)
    return data


def load_library() -> Dict[str, Any]:
    if not os.path.isfile(LIBRARY_PATH):
        return _bootstrap_library_from_seed()
    data = _read_json_file(LIBRARY_PATH)
    if data is None:
        return _bootstrap_library_from_seed()
    data.setdefault("characters", {})
    data.setdefault("deleted_ids", [])
    return data


def save_library(data: Dict[str, Any]) -> None:
    """Persist runtime library only — never overwrite the tracked seed file."""
    data["updated_at"] = time.time()
    os.makedirs(CHARACTERS_DIR, exist_ok=True)
    tmp = LIBRARY_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, LIBRARY_PATH)


def reset_library_from_seed() -> Dict[str, Any]:
    """Replace runtime library.json with a fresh copy of the tracked seed."""
    if os.path.isfile(LIBRARY_SEED_PATH):
        os.makedirs(CHARACTERS_DIR, exist_ok=True)
        shutil.copy2(LIBRARY_SEED_PATH, LIBRARY_PATH)
        data = _read_json_file(LIBRARY_PATH)
        if data is not None:
            data.setdefault("characters", {})
            data.setdefault("deleted_ids", [])
            return data
    return _bootstrap_library_from_seed()


def _cache_bust(path: str, *markers: Any) -> str:
    """Append ?v= so replaced images/audio show immediately (same filename)."""
    stamp = ""
    for m in markers:
        if m is None or m == "":
            continue
        try:
            stamp = str(int(float(m)))
        except (TypeError, ValueError):
            stamp = str(m)
        break
    if not stamp and path:
        abs_path = path if os.path.isabs(path) else os.path.join(CHARACTERS_DIR, os.path.basename(path))
        try:
            stamp = str(int(os.path.getmtime(abs_path)))
        except OSError:
            stamp = "1"
    return f"{path}?v={stamp}" if stamp else path


def _with_media_urls(entry: Dict[str, Any]) -> Dict[str, Any]:
    cid = entry.get("id") or ""
    out = dict(entry)
    voice = dict(out.get("voice") or {})
    voice["speed"] = format_speed_hint(voice.get("speed") or 1.0)
    voice["pitch"] = normalize_pitch_hint(voice.get("pitch") or "medium")
    out["voice"] = voice
    out["visual_prompt"] = ensure_cartoon_visual_prompt(out.get("visual_prompt") or "")
    image_file = out.get("image_file") or f"{cid}_9x16.png"
    updated = out.get("updated_at")
    out["image_url"] = _cache_bust(f"/characters/{image_file}", updated)
    sample = str(voice.get("sample_file") or "").strip()
    if sample:
        out["audio_url"] = _cache_bust(f"/characters/{sample}", updated)
    else:
        out["audio_url"] = ""
    return out


def list_characters() -> List[Dict[str, Any]]:
    lib = load_library()
    chars = lib.get("characters") or {}
    deleted = set(lib.get("deleted_ids") or [])
    out = []
    seen = set()
    # Core IDs first in order (unless deleted)
    for cid in CHAR_IDS:
        if cid in deleted:
            continue
        if cid in chars:
            out.append(_with_media_urls(_persona_overlay(cid, dict(chars[cid]))))
            seen.add(cid)
        else:
            out.append(_with_media_urls(_seed_entry(cid)))
            seen.add(cid)
    # Then any custom personas added later
    for cid, entry in sorted(chars.items()):
        if cid not in seen and cid not in deleted:
            out.append(_with_media_urls(_persona_overlay(cid, dict(entry))))
            seen.add(cid)
    return out


def find_character(char_id: str) -> Optional[Dict[str, Any]]:
    """
    Return the character if present and not deleted.
    No silent remapping to another cast member (avoids wrong Vidu refs).
    """
    cid = (char_id or "").lower().strip()
    if not cid:
        return None
    lib = load_library()
    chars = lib.get("characters") or {}
    deleted = {str(x).lower().strip() for x in (lib.get("deleted_ids") or [])}
    if cid in deleted:
        return None
    if cid in chars:
        return _with_media_urls(_persona_overlay(cid, dict(chars[cid])))
    if cid in CHAR_IDS:
        return _with_media_urls(_seed_entry(cid))
    return None


def get_character(char_id: str) -> Dict[str, Any]:
    """Resolve a character for UI / helpers. Falls back only when id is missing/deleted."""
    hit = find_character(char_id)
    if hit:
        return hit
    # Fallback to first available character (UI pages that always need *a* persona).
    available = list_characters()
    if available:
        return available[0]
    return _with_media_urls(_seed_entry("gary"))


def delete_character(char_id: str) -> bool:
    """Delete any character persona (founding or custom) and its reference media."""
    cid = (char_id or "").lower()
    lib = load_library()
    chars = lib.setdefault("characters", {})
    deleted = lib.setdefault("deleted_ids", [])
    if cid not in deleted:
        deleted.append(cid)
    if cid in chars:
        chars.pop(cid, None)
    save_library(lib)
    return True


def create_character(
    *,
    name: str,
    role: str = "",
    archetype: str = "",
    description: str = "",
    personality: str = "",
    inner_conflict: str = "",
    behavior: str = "",
    style: str = "",
    tone: str = "",
    pacing: str = "",
    relationships: str = "",
    visible_traits: str = "",
    lexicon: str = "",
    catchphrases: str = "",
    trigger: str = "",
    visual_prompt: str = "",
    voice_tone: str = "",
    voice_speed: str = "1.00",
    voice_pitch: str = "medium",
    voice_delivery: str = "",
) -> Dict[str, Any]:
    import re

    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Character name cannot be empty.")
    if len((description or "").strip()) > BIO_MAX_CHARS:
        raise ValueError(f"Keep the bio to {BIO_MAX_CHARS} characters or fewer.")
    slug = re.sub(r"[^a-z0-9]+", "_", clean_name.lower()).strip("_") or "character"
    lib = load_library()
    chars = lib.setdefault("characters", {})
    deleted = set(lib.get("deleted_ids") or [])

    cid = slug
    counter = 1
    # "none" and "all" are reserved merch design choices.
    while cid in chars or cid in ("none", "all") or (cid in CHAR_IDS and cid not in deleted):
        cid = f"{slug}_{counter}"
        counter += 1

    behavior_text = (behavior or personality or "").strip()
    tone_text = (tone or voice_tone or "").strip()
    entry = {
        "id": cid,
        "name": clean_name,
        "age": None,
        "role": role.strip(),
        "archetype": archetype.strip(),
        "description": description.strip(),
        "psychological_profile": description.strip(),
        "inner_conflict": inner_conflict.strip(),
        "behavior": behavior_text,
        "personality": behavior_text,
        "mannerisms": behavior_text,
        "style": style.strip() or archetype.strip(),
        "tone": tone_text,
        "pacing": pacing.strip(),
        "relationships": relationships.strip(),
        "visible_traits": visible_traits.strip(),
        "lexicon": _lexicon_to_store(lexicon),
        "catchphrases": [
            p.strip() for p in str(catchphrases or "").split("\n") if p.strip()
        ],
        "trigger": trigger.strip(),
        "visual_prompt": ensure_cartoon_visual_prompt(visual_prompt),
        "image_file": f"{cid}_9x16.png",
        "voice": {
            "tone": tone_text,
            "speed": format_speed_hint(voice_speed),
            "pitch": normalize_pitch_hint(voice_pitch),
            "delivery": voice_delivery.strip(),
            "sample_file": "",
        },
        "updated_at": time.time(),
    }
    chars[cid] = entry
    if cid in deleted:
        lib["deleted_ids"].remove(cid)
    save_library(lib)
    return get_character(cid)


def update_character(char_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    cid = (char_id or "").lower()
    lib = load_library()
    chars = lib.setdefault("characters", {})
    if cid not in chars and cid not in CHAR_IDS:
        raise ValueError(f"Unknown character: {char_id}")
    lib = load_library()
    entry = dict(lib["characters"].get(cid) or _seed_entry(cid))
    text_keys = (
        "name",
        "role",
        "archetype",
        "description",
        "psychological_profile",
        "inner_conflict",
        "behavior",
        "personality",
        "mannerisms",
        "style",
        "tone",
        "pacing",
        "relationships",
        "visible_traits",
        "trigger",
        "guru",
        "visual_prompt",
    )
    for key in text_keys:
        if key in patch and patch[key] is not None:
            val = str(patch[key])
            if key == "visual_prompt":
                val = ensure_cartoon_visual_prompt(val)
            entry[key] = val
    if "lexicon" in patch and patch["lexicon"] is not None:
        entry["lexicon"] = _lexicon_to_store(patch["lexicon"])
    if "catchphrases" in patch and patch["catchphrases"] is not None:
        raw = patch["catchphrases"]
        if isinstance(raw, (list, tuple)):
            entry["catchphrases"] = [str(x).strip() for x in raw if str(x).strip()]
        else:
            entry["catchphrases"] = [
                p.strip() for p in str(raw).split("\n") if p.strip()
            ]
    # Keep aliases aligned when UI saves one side.
    if "description" in patch and patch["description"] is not None:
        entry["psychological_profile"] = str(patch["description"])
    if "personality" in patch and patch["personality"] is not None and "behavior" not in patch:
        entry["behavior"] = str(patch["personality"])
        entry["mannerisms"] = str(patch["personality"])
    if "behavior" in patch and patch["behavior"] is not None:
        entry["personality"] = str(patch["behavior"])
        entry["mannerisms"] = str(patch["behavior"])
    if "voice" in patch and isinstance(patch["voice"], dict):
        voice = dict(entry.get("voice") or {})
        for vk, vv in patch["voice"].items():
            if vv is None:
                continue
            if str(vk) == "speed":
                voice["speed"] = format_speed_hint(vv)
            elif str(vk) == "pitch":
                voice["pitch"] = normalize_pitch_hint(vv)
            else:
                voice[str(vk)] = str(vv)
        entry["voice"] = voice
        if voice.get("tone"):
            entry["tone"] = voice["tone"]
    elif entry.get("tone"):
        voice = dict(entry.get("voice") or {})
        voice["tone"] = entry["tone"]
        entry["voice"] = voice
    entry["updated_at"] = time.time()
    lib["characters"][cid] = entry
    save_library(lib)
    return get_character(cid)


def save_character_image(char_id: str, src_path: str, *, ext: str = ".png") -> str:
    """Validate + store a transparent PNG portrait as characters/{id}_9x16.png."""
    from app.studio.character_media import prepare_vidu_portrait_png

    cid = (char_id or "").lower()
    lib = load_library()
    chars = lib.setdefault("characters", {})
    if cid not in chars and cid not in CHAR_IDS:
        raise ValueError(f"Unknown character: {char_id}")
    safe_ext = (ext if ext.startswith(".") else f".{ext}").lower()
    if safe_ext not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise ValueError("Unsupported image type — use PNG, JPEG, or WebP")

    # Always store as *_9x16.png for Vidu/mock path consistency.
    dest_name = f"{cid}_9x16.png"
    dest = os.path.join(CHARACTERS_DIR, dest_name)
    meta = prepare_vidu_portrait_png(src_path, dest)
    try:
        source_dest = os.path.join(CHARACTER_SOURCES_DIR, f"{cid}.png")
        shutil.copyfile(dest, source_dest)
    except OSError:
        logger.warning("Could not store the transparent source for %s", cid, exc_info=True)
    try:
        from app.studio import character_display

        character_display.ensure(cid, dest, upload=dest)
    except Exception:
        logger.warning("Could not prepare the transparent portrait for %s", cid, exc_info=True)

    lib = load_library()
    entry = dict(lib["characters"].get(cid) or _seed_entry(cid))
    entry["image_file"] = dest_name
    entry["image_meta"] = {
        "width": meta.get("width"),
        "height": meta.get("height"),
        "aspect": meta.get("aspect"),
        "note": meta.get("message") or "",
    }
    entry["updated_at"] = time.time()
    lib["characters"][cid] = entry
    save_library(lib)
    return dest_name


_AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".webm", ".aac", ".mp4"}


def save_character_audio(char_id: str, src_path: str, *, ext: str = ".mp3") -> str:
    """
    Persist a Vidu-ready voice sample as characters/{id}_voice_sample.mp3.
    Always normalizes to mono MP3 ~8s (Vidu requires 3–12s).
    """
    from app.studio.character_media import normalize_voice_to_vidu_mp3

    cid = (char_id or "").lower()
    lib = load_library()
    chars = lib.setdefault("characters", {})
    if cid not in chars and cid not in CHAR_IDS:
        raise ValueError(f"Unknown character: {char_id}")
    safe_ext = (ext if ext.startswith(".") else f".{ext}").lower()
    if safe_ext == ".mpeg":
        safe_ext = ".mp3"
    if safe_ext not in _AUDIO_EXTS:
        raise ValueError("Unsupported audio type — use mp3, wav, m4a, ogg, or webm")

    dest_name = f"{cid}_voice_sample.mp3"
    dest = os.path.join(CHARACTERS_DIR, dest_name)

    lib = load_library()
    entry = dict(lib["characters"].get(cid) or _seed_entry(cid))
    voice = dict(entry.get("voice") or {})
    old = str(voice.get("sample_file") or "").strip()
    # Drop previous sample if extension/name changed (e.g. old .wav).
    if old and old != dest_name:
        old_path = os.path.join(CHARACTERS_DIR, old)
        if os.path.isfile(old_path):
            try:
                os.remove(old_path)
            except OSError:
                pass
        # Also clear any runtime normalize cache next to old file.
        root, _ = os.path.splitext(old_path)
        for suffix in (".vidu8s.mp3", ".vidu3s.mp3"):
            cached = root + suffix
            if os.path.isfile(cached):
                try:
                    os.remove(cached)
                except OSError:
                    pass

    meta = normalize_voice_to_vidu_mp3(src_path, dest)
    voice["sample_file"] = dest_name
    voice["sample_duration_sec"] = meta.get("duration_sec")
    voice["sample_source_duration_sec"] = meta.get("source_duration_sec")
    voice["sample_note"] = meta.get("message") or ""
    entry["voice"] = voice
    entry["updated_at"] = time.time()
    lib["characters"][cid] = entry
    save_library(lib)
    return dest_name


def character_prompt_overlay(char_id: str) -> Optional[str]:
    """Return library visual/personality text for prompt assembly."""
    entry = get_character(char_id)
    bits = [
        entry.get("visual_prompt") or "",
        entry.get("personality") or "",
        entry.get("description") or "",
    ]
    text = " ".join(b for b in bits if b).strip()
    return text or None
