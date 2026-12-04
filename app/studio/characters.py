"""
Editable character library overlay on top of personas.CHARACTERS.

Runtime state:  characters/library.json          (gitignored — UI edits live here)
Seed defaults:  characters/library.seed.json     (tracked — bootstrap / reset source)
Images stay as *_9x16.png.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import time
from typing import Any, Dict, List, Optional

from app.paths import CHARACTERS_DIR
from app.core.personas import CHARACTERS, ensure_cartoon_visual_prompt

logger = logging.getLogger("app.studio.characters")

LIBRARY_PATH = os.path.join(CHARACTERS_DIR, "library.json")
LIBRARY_SEED_PATH = os.path.join(CHARACTERS_DIR, "library.seed.json")
CHAR_IDS = ("gary", "linda", "chris", "chloe")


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


def _seed_entry(char_id: str) -> Dict[str, Any]:
    base = CHARACTERS.get(char_id) or {}
    voice = dict(base.get("voice") or {})
    return {
        "id": char_id,
        "name": base.get("name") or char_id.title(),
        "age": base.get("age"),
        "role": base.get("role") or "",
        "archetype": base.get("archetype") or "",
        "description": base.get("psychological_profile") or "",
        "personality": base.get("mannerisms") or "",
        "visual_prompt": ensure_cartoon_visual_prompt(
            base.get("visual_prompt") or base.get("visual_short") or ""
        ),
        "image_file": f"{char_id}_9x16.png",
        "voice": {
            "tone": voice.get("tone") or "",
            "speed": format_speed_hint(voice.get("speed") or 1.0),
            "pitch": normalize_pitch_hint(voice.get("pitch") or "medium"),
            "delivery": voice.get("delivery") or voice.get("audio_tag") or "",
            "sample_file": voice.get("sample_file") or "",
        },
        "updated_at": time.time(),
    }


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
            out.append(_with_media_urls(dict(chars[cid])))
            seen.add(cid)
        else:
            out.append(_with_media_urls(_seed_entry(cid)))
            seen.add(cid)
    # Then any custom personas added later
    for cid, entry in sorted(chars.items()):
        if cid not in seen and cid not in deleted:
            out.append(_with_media_urls(dict(entry)))
            seen.add(cid)
    return out


def get_character(char_id: str) -> Dict[str, Any]:
    cid = (char_id or "").lower()
    lib = load_library()
    chars = lib.get("characters") or {}
    deleted = set(lib.get("deleted_ids") or [])
    if cid not in deleted:
        if cid in chars:
            return _with_media_urls(dict(chars[cid]))
        if cid in CHAR_IDS:
            return _with_media_urls(_seed_entry(cid))
    # Fallback to first available character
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
    slug = re.sub(r"[^a-z0-9]+", "_", clean_name.lower()).strip("_") or "character"
    lib = load_library()
    chars = lib.setdefault("characters", {})
    deleted = set(lib.get("deleted_ids") or [])

    cid = slug
    counter = 1
    while cid in chars or (cid in CHAR_IDS and cid not in deleted):
        cid = f"{slug}_{counter}"
        counter += 1

    entry = {
        "id": cid,
        "name": clean_name,
        "age": None,
        "role": role.strip(),
        "archetype": archetype.strip(),
        "description": description.strip(),
        "personality": personality.strip(),
        "visual_prompt": ensure_cartoon_visual_prompt(visual_prompt),
        "image_file": f"{cid}_9x16.png",
        "voice": {
            "tone": voice_tone.strip(),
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
    entry = dict(chars.get(cid) or _seed_entry(cid))
    lib = load_library()
    entry = dict(lib["characters"].get(cid) or _seed_entry(cid))
    for key in (
        "name",
        "role",
        "archetype",
        "description",
        "personality",
        "visual_prompt",
    ):
        if key in patch and patch[key] is not None:
            val = str(patch[key])
            if key == "visual_prompt":
                val = ensure_cartoon_visual_prompt(val)
            entry[key] = val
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
    entry["updated_at"] = time.time()
    lib["characters"][cid] = entry
    save_library(lib)
    return get_character(cid)


def save_character_image(char_id: str, src_path: str, *, ext: str = ".png") -> str:
    """Validate + store a Vidu-ready PNG portrait as characters/{id}_9x16.png."""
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
