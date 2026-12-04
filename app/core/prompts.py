"""
Compact Vidu Q4 Preview prompt builder.

Hard rule: final prompt text must be <= VIDU_PROMPT_MAX_CHARS (2000).
Reference PNGs carry visual identity — character bible blocks are stripped for API calls.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Sequence, Tuple

from app.core.personas import (
    CHARACTERS,
    MAX_VIDU_SOUNDS,
    STYLE_SHORT,
    VIDU_PROMPT_MAX_CHARS,
    characters_in_scene,
)


def _get_char(cid: str) -> Dict[str, Any]:
    try:
        from app.studio.characters import get_character
        return get_character(cid)
    except Exception:
        return CHARACTERS.get(cid) or {}


_SCREEN_RISK_RE = re.compile(
    r"(?i)\b(?:footage|photograph|selfie|livestream|recording)\b"
    r"|\b(?:plays?|playing|shows?|showing|displays?|displaying|streams?|streaming)\b"
    r".{0,48}\b(?:clip|video|photo|footage|map)\b"
    r"|\b(?:clip|video|photo|footage|map)\b.{0,32}\b(?:phone|screen|tablet|tv)\b"
    r"|\blivestreams?\b"
)


def _sanitize_screen_action(action: str) -> str:
    """
    Soften action lines that ask Vidu to put real footage/photos on device screens.
    Those requests routinely produce photoreal phone-screen glitches.
    """
    text = (action or "").strip()
    if not text:
        return text
    if not _SCREEN_RISK_RE.search(text):
        return text
    cleaned = re.sub(
        r"(?i)\b(?:dramatic\s+|live\s+|real\s+|flood\s+|news\s+)*"
        r"(?:footage|clips?|videos?|photos?|photographs?|selfies?|livestreams?|recordings?)\b",
        "blank cartoon glow",
        text,
    )
    cleaned = re.sub(r"(?i)\bplays?\s+blank cartoon glow\b", "shows a blank cartoon glow", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,.;")
    if cleaned and not cleaned.endswith("."):
        cleaned += "."
    cleaned += (
        " Device screens stay blank flat cartoon glow only — never photos or realistic footage. "
        "Exactly two hands per character; no extra limbs."
    )
    return cleaned


def _truncate(text: str, limit: int, *, collapse: bool = True) -> str:
    if collapse:
        text = " ".join((text or "").split())
    else:
        text = text or ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


# Identical technical set description stamped into every clip prompt.
# Soft "continuity" lines are ignored by Vidu because each scene is a fresh job —
# only a repeated, specific Set bible + character refs can stabilize backgrounds.
SET_LOCK_MAX_CHARS = 320


def normalize_set_lock(text: str, *, location: str = "", max_chars: int = SET_LOCK_MAX_CHARS) -> str:
    """Collapse whitespace and cap length for a reusable episode set bible."""
    cleaned = " ".join((text or "").split()).strip()
    if cleaned:
        return _truncate(cleaned, max_chars)
    loc = " ".join((location or "").split()).strip() or "plain suburban cartoon room"
    # Fallback bible when older scripts only stored a short location name.
    return _truncate(
        (
            f"{loc}: single locked cartoon set for the whole episode — "
            "fixed architecture, fixed wall/floor materials and colors, fixed key light direction, "
            "1–2 blank props in fixed positions, empty of crowds/signage/readable lettering; "
            "camera may move but the room geometry never changes."
        ),
        max_chars,
    )


def resolve_set_lock(scene_data: Dict[str, Any] | None = None, *, max_chars: int = SET_LOCK_MAX_CHARS) -> str:
    """Prefer scene/episode set_lock, then location-derived fallback."""
    sc = scene_data or {}
    raw = (
        sc.get("set_lock")
        or sc.get("set_bible")
        or sc.get("background_lock")
        or ""
    )
    location = str(sc.get("location") or "").strip()
    return normalize_set_lock(str(raw or ""), location=location, max_chars=max_chars)


def stamp_set_lock_on_scenes(
    scenes: Sequence[Dict[str, Any]],
    *,
    set_lock: str = "",
    location: str = "",
) -> str:
    """
    Force one identical set_lock (+ location) onto every scene dict.
    Returns the canonical set_lock string used.
    """
    loc = ""
    for sc in scenes or []:
        loc = str((sc or {}).get("location") or "").strip()
        if loc:
            break
    loc = loc or (location or "").strip() or "Suburban Setting"
    canonical = ""
    if set_lock:
        canonical = normalize_set_lock(set_lock, location=loc)
    if not canonical:
        for sc in scenes or []:
            candidate = resolve_set_lock(sc)
            if candidate:
                canonical = candidate
                break
    if not canonical:
        canonical = normalize_set_lock("", location=loc)
    for sc in scenes or []:
        if not isinstance(sc, dict):
            continue
        sc["location"] = loc
        sc["set_lock"] = canonical
    return canonical


def strip_character_bible(text: str) -> str:
    """
    Remove long CHARACTERS / CHARACTER LOCK sections from human-editable prompts.
    Looks stay locked via Vidu reference images instead.
    """
    if not text:
        return ""
    cleaned = text
    cleaned = re.sub(
        r"(?is)\n?\s*\*{0,2}CHARACTER LOCK:\*{0,2}\s*\n.*?(?=\n\s*\*{0,2}TIMELINE)",
        "\n",
        cleaned,
    )
    cleaned = re.sub(
        r"(?is)\n?\s*\*{0,2}CHARACTERS?[^\n]*\n.*?(?=\n\s*\*{0,2}TIMELINE|\n\s*AUDIO:|\n\s*\*{0,2}PERFORMANCE|\n\s*\*{0,2}END)",
        "\n",
        cleaned,
    )
    # Collapse excess blank lines
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def speakers_in_scene(scene_data: Dict[str, Any], *, max_speakers: int = MAX_VIDU_SOUNDS) -> List[str]:
    """Ordered unique speaking cast from dialogue (capped for Vidu sounds limit)."""
    ordered: List[str] = []
    for line in scene_data.get("dialogue") or []:
        cid = str(line.get("character") or "").lower().strip()
        if not cid or cid in ordered:
            continue
        ordered.append(cid)
        if len(ordered) >= max_speakers:
            break
    return ordered


def ordered_cast_for_vidu(scene_data: Dict[str, Any], *, max_images: int = 7) -> List[str]:
    """Speakers first (aligns image + sound indices), then remaining visual cast."""
    speakers = speakers_in_scene(scene_data)
    rest = characters_in_scene(scene_data)
    ordered: List[str] = []
    for cid in speakers + rest:
        if cid and cid not in ordered:
            ordered.append(cid)
        if len(ordered) >= max_images:
            break
    return ordered or ["gary"]


def build_reference_bindings(
    cast: Sequence[str],
    *,
    voice_cast: Sequence[str] | None = None,
) -> Tuple[str, List[str], Dict[str, int]]:
    """
    Map cast order to Vidu [@reference_image_n] (+ optional [reference_audio_n]) tags.
    Returns (binding_line, cast_ids_in_order, audio_index_by_cid).
    """
    parts = []
    ordered: List[str] = []
    for idx, cid in enumerate(cast, start=1):
        char_data = _get_char(cid)
        c_name = char_data.get("name") or (CHARACTERS.get(cid) or {}).get("name")
        if not c_name:
            continue
        ordered.append(cid)
        parts.append(f"[@reference_image_{idx}]={c_name}")

    audio_index: Dict[str, int] = {}
    voice_ids = [str(c).lower().strip() for c in (voice_cast or []) if c]
    if not voice_ids:
        # Prefer dialogue speakers that appear in image cast, else first N cast.
        voice_ids = [c for c in ordered if c][:MAX_VIDU_SOUNDS]
    for a_idx, cid in enumerate(voice_ids[:MAX_VIDU_SOUNDS], start=1):
        if cid not in ordered:
            continue
        char_data = _get_char(cid)
        c_name = char_data.get("name") or (CHARACTERS.get(cid) or {}).get("name") or cid.capitalize()
        audio_index[cid] = a_idx
        parts.append(f"[reference_audio_{a_idx}]={c_name}'s voice")

    if not parts:
        return "", [], {}
    return (
        "Match cartoon reference images exactly. Same clothes only — no jackets, shrugs, coats, hats, or new outfits: "
        + ", ".join(parts)
        + ".",
        ordered,
        audio_index,
    )


_CLOTHING_RE = re.compile(
    r"\b(jackets?|shrugs?|coats?|hoodies?|blazers?|cardigans?|scarves|hats?|new outfits?)\b",
    re.IGNORECASE,
)
_BUSY_SET_RE = re.compile(
    r"\b(crowd|crowds|posters?|billboards?|detailed|busy|mall|skyline|cityscape)\b",
    re.IGNORECASE,
)


def _simplify_staging(text: str, limit: int, *, kind: str = "action") -> str:
    """Drop clothing changes and swap busy-set language for a plain-room beat."""
    raw = " ".join((text or "").split())
    if not raw:
        return ""
    if _CLOTHING_RE.search(raw):
        raw = "Simple close-up, outfit unchanged." if kind == "camera" else "Small gesture, outfit unchanged."
    elif kind == "action" and _BUSY_SET_RE.search(raw):
        raw = "They stay in the same plain room and react."
    return _truncate(raw, limit)


def apply_simplicity_lock(prompt: str, *, scene_id: int = 1, max_chars: int = VIDU_PROMPT_MAX_CHARS) -> str:
    """
    Ensure wardrobe / set / pace / continuity locks exist on older stored prompts.

    Newer builders already emit a compact Set/Locks/Pace/Continuity block — do NOT
    prepend the legacy header (that re-bloats past 2000 and truncates Dialogue).
    When trimming is required, keep the Dialogue block intact.
    """
    text = (prompt or "").strip()
    if not text:
        return text
    text = _sanitize_prompt_action_blocks(text)
    lower = text.lower()
    cartoon_lock = (
        "Style lock: stylized 2D/3D cartoon only. No photoreal/live-action humans. "
        "Screens = flat cartoon glow/icons only (never photos/footage). "
        "Exactly 2 hands per character; no extra limbs; no pupils drawn on glasses lenses.\n"
    )
    has_set = (
        "simple flat cartoon background" in lower
        or "locked cartoon location" in lower
        or "locked set" in lower
        or "set lock:" in lower
        or "set bible:" in lower
        or lower.startswith("set:")
        or "\nset:" in lower
    )
    has_no_text = "no on-screen text" in lower or "no readable lettering" in lower
    has_cartoon_lock = (
        "no photoreal" in lower
        or "never photoreal" in lower
        or "style lock: stylized 2d/3d" in lower
        or "stylized 2d/3d cartoon" in lower
        or "locks:" in lower
    )
    has_screen_lock = (
        "screens =" in lower
        or "flat cartoon glow" in lower
        or "blank screen glow" in lower
        or "blank cartoon glow" in lower
    )
    has_anatomy_lock = (
        "exactly 2 hands" in lower
        or "exactly two hands" in lower
        or "2 hands per character" in lower
    )

    def _fit_keep_dialogue(body: str) -> str:
        """Hard-cap without chopping the Dialogue section when present."""
        if len(body) <= max_chars:
            return body
        dlg_idx = body.find("\nDialogue:")
        if dlg_idx < 0:
            dlg_idx = 0 if body.startswith("Dialogue:") else -1
        if dlg_idx < 0:
            return body[: max_chars - 1].rstrip() + "…"
        head = body[:dlg_idx]
        tail = body[dlg_idx:]
        # Keep Dialogue through the next section or EOS.
        m = re.search(r"\n(?:Action:|Camera:|SFX:)", tail[1:])
        dlg_block = tail[: m.start() + 1] if m else tail
        rest = tail[m.start() + 1 :] if m else ""
        # Prefer full dialogue; trim head/rest around it.
        if len(dlg_block) >= max_chars:
            return dlg_block[: max_chars - 1].rstrip() + "…"
        budget = max_chars - len(dlg_block)
        head_budget = min(len(head), max(80, budget - min(120, len(rest))))
        kept_head = head if len(head) <= head_budget else (head[: head_budget - 1].rstrip() + "…")
        leftover = max_chars - len(kept_head) - len(dlg_block)
        kept_rest = rest if len(rest) <= leftover else (rest[: max(0, leftover - 1)].rstrip() + ("…" if leftover > 1 else ""))
        out = kept_head + dlg_block + kept_rest
        return out if len(out) <= max_chars else out[: max_chars - 1].rstrip() + "…"

    if has_set and has_no_text and has_cartoon_lock and has_screen_lock and has_anatomy_lock:
        return _fit_keep_dialogue(text)
    if has_set:
        # Older stored prompts: inject missing locks without rebuilding the whole header.
        inject = ""
        if not has_no_text:
            inject += "No on-screen text, captions, subtitles, signs, labels, or readable lettering.\n"
        if not (has_cartoon_lock and has_screen_lock and has_anatomy_lock):
            inject += cartoon_lock
        if inject:
            text = inject + text
        return _fit_keep_dialogue(text)
    try:
        sid = int(scene_id or 1)
    except (TypeError, ValueError):
        sid = 1
    if sid <= 1:
        continuity = "Continuity: one plain location for the whole episode."
    else:
        continuity = "Continuity: same room, clothes, and light. Continue the previous clip. Do not change location."
    header = (
        "Set: simple flat cartoon background, one room, one or two props. No busy detail.\n"
        "No on-screen text, captions, subtitles, signs, labels, or readable lettering.\n"
        f"{cartoon_lock}"
        "Wardrobe: exact reference outfits only. No jackets, shrugs, coats, or new clothes.\n"
        "Pace: speak slowly and clearly, short pause between lines.\n"
        f"{continuity}\n\n"
    )
    merged = header + text
    if len(merged) <= max_chars:
        return merged
    trimmed = re.sub(
        r"(?is)(\bAction:\s*).+?(?=\n\s*(?:Camera:|Dialogue:|SFX:|Native spoken))",
        r"\1Simple action in the same plain room. ",
        text,
        count=1,
    )
    merged = header + trimmed
    return _fit_keep_dialogue(merged)


def _sanitize_prompt_action_blocks(prompt: str) -> str:
    """Rewrite Action: lines that request photoreal phone/TV screen content."""

    def _repl(match: re.Match[str]) -> str:
        return f"Action: {_sanitize_screen_action(match.group(1))}"

    return re.sub(
        r"(?is)\bAction:\s*(.+?)(?=\n\s*(?:Camera:|Dialogue:|SFX:|Native spoken|Style lock|Prop lock|Anatomy lock|$))",
        _repl,
        prompt or "",
        count=1,
    )


def ensure_set_lock_in_prompt(prompt: str, scene_data: Dict[str, Any] | None = None) -> str:
    """
    Guarantee a technical Set lock line exists in the Vidu prompt.

    Soft Continuity prose is not enough across independent clip jobs — replace thin
    Set lines with the episode's identical set_lock bible when available.
    """
    text = (prompt or "").strip()
    if not text:
        return text
    set_lock = resolve_set_lock(scene_data or {})
    lock_line = f"Set lock: {set_lock}"
    lower = text.lower()
    # Replace an existing Set / Set lock block with the canonical bible.
    replaced, n = re.subn(
        r"(?im)^(Set(?:\s*lock)?\s*:)\s*.+$",
        lock_line,
        text,
        count=1,
    )
    if n:
        return replaced
    # Insert after Match/bindings block when possible.
    m = re.search(r"(?im)^(Match cartoon reference images exactly\.[^\n]*\n)", text)
    if m:
        return text[: m.end()] + "\n" + lock_line + "\n" + text[m.end() :]
    # Fallback: after first paragraph / style header.
    parts = text.split("\n\n", 1)
    if len(parts) == 2:
        return parts[0] + "\n\n" + lock_line + "\n\n" + parts[1]
    return lock_line + "\n\n" + text


def prepare_api_prompt(
    scene_data: Dict[str, Any],
    cast: Sequence[str] | None = None,
    max_chars: int = VIDU_PROMPT_MAX_CHARS,
) -> str:
    """Prompt text actually sent to Vidu — full editable prompt, with audit guardrails."""
    from app.core.vidu_guardrails import apply_vidu_prompt_guardrails

    cast_ids = list(cast) if cast is not None else characters_in_scene(scene_data)
    source = (scene_data.get("source_prompt") or scene_data.get("vidu_prompt") or "").strip()
    has_structured_dialogue = bool(
        any(str((ln or {}).get("text") or "").strip() for ln in (scene_data.get("dialogue") or []))
    )
    # Rebuild when stored prompt lost its Dialogue block (old 2000-char truncations).
    source_missing_dialogue = bool(source) and ("dialogue:" not in source.lower()) and has_structured_dialogue
    if source and not source_missing_dialogue:
        raw = ensure_set_lock_in_prompt(source, scene_data)
    else:
        raw = build_scene_prompt(
            scene_data, cast=cast_ids, max_chars=max_chars, prefer_source=False
        )
    raw = _sanitize_prompt_action_blocks(raw)
    # Always soften known Vidu AuditSubmitIllegal triggers before the API call.
    return apply_vidu_prompt_guardrails(raw, max_chars=max_chars).cleaned


_RESERVED_SPEAKER_TOKENS = frozenset(
    {"dialogue", "camera", "action", "sfx", "native", "scene", "says", "say", "match", "audio"}
)


def _parse_binding_names(refs: str) -> Dict[str, str]:
    """Map reference_image_N / reference_audio_N → character display name from Match line."""
    names: Dict[str, str] = {}
    if not refs:
        return names
    for m in re.finditer(
        r"\[@?reference_image_(\d+)\]\s*=\s*([^,\]]+)",
        refs,
        re.IGNORECASE,
    ):
        names[f"image_{m.group(1)}"] = m.group(2).strip().rstrip(".")
    for m in re.finditer(
        r"\[reference_audio_(\d+)\]\s*=\s*([^,\]]+?)(?:'s voice)?(?:\s*[.,]|$)",
        refs,
        re.IGNORECASE,
    ):
        names[f"audio_{m.group(1)}"] = m.group(2).strip().rstrip(".")
    return names


_DIALOGUE_TURN_RE = re.compile(
    r"(?:\[(?P<camera>[^\]]+)\]\s*)?"
    r"(?:(?P<character>(?!says\b)[A-Za-z][A-Za-z0-9_-]*)\s*:\s*)?"
    r"(?:\[@reference_image_(?P<img>\d+)\]\s*)?"
    r"(?:uses?\s*\[reference_audio_(?P<audio>\d+)\]\s*)?"
    r"(?:\((?P<staging>[^)]+)\)\s*)?"
    r"(?:says\s*:\s*)?"
    r'["\u201c](?P<text>[^"\u201d]+)["\u201d]'
    r"(?:\s*\[(?:SFX|Sound)\s*:\s*(?P<sfx>[^\]]+)\])?",
    re.DOTALL | re.IGNORECASE,
)


def _resolve_character_id(name: str) -> str:
    """Map display name / id to lowercase character id."""
    raw = (name or "").strip().lower()
    if not raw or raw in _RESERVED_SPEAKER_TOKENS:
        return ""
    if raw in CHARACTERS:
        return raw
    try:
        from app.studio.characters import list_characters

        for c in list_characters() or []:
            cid = str(c.get("id") or "").lower().strip()
            cname = str(c.get("name") or "").lower().strip()
            if raw in (cid, cname):
                return cid or raw
    except Exception:
        pass
    for cid, meta in CHARACTERS.items():
        if str(meta.get("name") or "").lower() == raw:
            return cid
    return raw


def parse_dialogue_turns_from_prompt(prompt: str) -> List[Dict[str, Any]]:
    """
    Parse Dialogue: from a Vidu clip prompt into Dialogue Review rows.
    Top prompt is source of truth — returned length matches spoken lines in the prompt.
    """
    if not prompt:
        return []
    text = prompt.strip()
    header_m = re.search(
        r"^(.*?)(?=\bAction\s*:|\bCamera\s*:|\bDialogue\s*:|\bSFX\s*:|$)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    header = header_m.group(1).strip() if header_m else ""
    ref_m = re.search(r"(Match reference images.*)", header, re.DOTALL | re.IGNORECASE)
    refs = ref_m.group(1).strip() if ref_m else ""
    binding_names = _parse_binding_names(refs)

    diag_m = re.search(
        r"\bDialogue:\s*(.*?)(?=(?:\n\s*|(?<!\[)\s+)SFX\s*:|$)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if not diag_m:
        return []

    turns: List[Dict[str, Any]] = []
    orphan_i = 0
    for m in _DIALOGUE_TURN_RE.finditer(diag_m.group(1)):
        char = (m.group("character") or "").strip()
        if char.lower() in _RESERVED_SPEAKER_TOKENS:
            char = ""
        img_s = m.group("img")
        aud_s = m.group("audio")
        img_i = int(img_s) if img_s else None
        aud_i = int(aud_s) if aud_s else None

        if not char and not img_i and not aud_i:
            orphan_i += 1
            img_i = orphan_i
            aud_i = orphan_i

        if not char:
            char = (
                binding_names.get(f"image_{img_i}" if img_i else "")
                or binding_names.get(f"audio_{aud_i}" if aud_i else "")
                or ""
            )

        cid = _resolve_character_id(char)
        text_line = (m.group("text") or "").strip()
        if not text_line:
            continue

        staging = (m.group("staging") or "").strip()
        voice_tag = ""
        action = ""
        if staging:
            parts = [p.strip() for p in staging.split(",") if p.strip()]
            if len(parts) >= 2:
                voice_tag = parts[0]
                action = ", ".join(parts[1:])
            elif parts:
                voice_tag = parts[0]

        turns.append(
            {
                "character": cid or "gary",
                "text": text_line,
                "camera_cue": (m.group("camera") or "").strip(),
                "voice_tag": voice_tag,
                "action": action,
                "sfx": (m.group("sfx") or "").strip(),
            }
        )
    return turns


def parse_vidu_prompt_fields(prompt: str) -> Dict[str, Any]:
    """Extract scene_action / camera_cue / sfx / dialogue from Vidu clip prompt."""
    text = (prompt or "").strip()
    out: Dict[str, Any] = {
        "dialogue": parse_dialogue_turns_from_prompt(text),
        "scene_action": "",
        "camera_cue": "",
        "sfx": "",
        "characters": [],
    }
    if not text:
        return out

    act_m = re.search(
        r"\bAction\s*:\s*(.*?)(?=\bCamera\s*:|\bNative spoken audio|\bDialogue\s*:|\bSFX\s*:|$)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if act_m:
        out["scene_action"] = act_m.group(1).strip()

    cam_m = re.search(
        r"\bCamera\s*:\s*(.*?)(?=\bNative spoken audio|\bDialogue\s*:|\bSFX\s*:|$)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if cam_m:
        out["camera_cue"] = cam_m.group(1).strip()

    sfx_m = re.search(
        r"(?:^|\n|(?<!\[)\s+)\bSFX\s*:\s*(?!.*\bSFX\s*:)(.*?)$",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if not sfx_m:
        sfx_m = re.search(
            r"(?<!\[)\bSFX\s*:\s*([^\[\n]+(?:\.[^\[\n]+)*?)$",
            text,
            re.DOTALL | re.IGNORECASE,
        )
    if sfx_m:
        out["sfx"] = sfx_m.group(1).strip().rstrip(".")

    speakers: List[str] = []
    for t in out["dialogue"]:
        cid = str(t.get("character") or "").lower()
        if cid and cid not in speakers:
            speakers.append(cid)
    out["characters"] = speakers
    return out


def merge_dialogue_preserve_staging(
    parsed: List[Dict[str, Any]],
    previous: List[Dict[str, Any]] | None = None,
) -> List[Dict[str, Any]]:
    """
    Keep Dialogue Review rich: spoken lines follow the prompt, but preserve
    voice_tag / camera_cue / gesture when the prompt line omitted them.
    """
    previous = list(previous or [])
    if not parsed:
        return []

    used_prev: set[int] = set()
    merged: List[Dict[str, Any]] = []

    def _pick_prev(idx: int, cid: str) -> Dict[str, Any] | None:
        if idx < len(previous) and idx not in used_prev:
            p = previous[idx]
            if str(p.get("character") or "").lower() == cid or not cid:
                used_prev.add(idx)
                return p
        for j, p in enumerate(previous):
            if j in used_prev:
                continue
            if str(p.get("character") or "").lower() == cid:
                used_prev.add(j)
                return p
        if idx < len(previous) and idx not in used_prev:
            used_prev.add(idx)
            return previous[idx]
        return None

    for idx, turn in enumerate(parsed):
        entry = dict(turn)
        cid = str(entry.get("character") or "").lower()
        prev = _pick_prev(idx, cid)
        if prev:
            if not str(entry.get("camera_cue") or "").strip():
                entry["camera_cue"] = str(prev.get("camera_cue") or "").strip()
            if not str(entry.get("voice_tag") or "").strip():
                entry["voice_tag"] = str(
                    prev.get("voice_tag") or prev.get("emotion") or ""
                ).strip()
            if not str(entry.get("action") or "").strip():
                entry["action"] = str(
                    prev.get("action") or prev.get("vidu_action") or ""
                ).strip()
            if not str(entry.get("sfx") or "").strip():
                entry["sfx"] = str(prev.get("sfx") or "").strip()
        if not entry.get("voice_tag") and entry.get("emotion"):
            entry["voice_tag"] = entry["emotion"]
        if entry.get("voice_tag") and not entry.get("emotion"):
            entry["emotion"] = entry["voice_tag"]
        if entry.get("action") and not entry.get("vidu_action"):
            entry["vidu_action"] = entry["action"]
        merged.append(entry)
    return merged


def _format_dialogue_turn(
    *,
    character: str,
    text: str,
    camera: str = "",
    staging: str = "",
    sfx: str = "",
    image_idx: int | None = None,
    audio_idx: int | None = None,
) -> str:
    """Readable Name: + Vidu image/audio bindings + staging + quoted line."""
    parts: List[str] = []
    if camera:
        cam_clean = camera if camera.startswith("[") else f"[{camera}]"
        parts.append(cam_clean)

    name = (character or "").strip()
    if name and name.lower() not in _RESERVED_SPEAKER_TOKENS:
        name = name[:1].upper() + name[1:]
    else:
        name = ""

    bind_bits: List[str] = []
    if image_idx:
        bind_bits.append(f"[@reference_image_{image_idx}]")
    if audio_idx:
        bind_bits.append(f"uses [reference_audio_{audio_idx}]")
    bind_str = (" ".join(bind_bits) + " ") if bind_bits else ""

    staging_str = f"({staging}) " if staging else ""
    line = ""
    if name:
        line = f"{name}: {bind_str}{staging_str}\"{text}\""
    elif bind_str:
        line = f"{bind_str}{staging_str}says: \"{text}\""
    else:
        line = f"{staging_str}\"{text}\"".strip()

    if sfx:
        sfx_clean = sfx if sfx.lower().startswith(("sfx:", "sound:")) else f"SFX: {sfx}"
        line += f" [{sfx_clean}]"
    parts.append(line)
    return "\n".join(parts)


def format_vidu_prompt(text: str) -> str:
    """Format any raw Vidu prompt into a structured prompt; preserve voice bindings."""
    if not text:
        return ""
    text = text.strip()

    # 1. Header (Style, Scene, Match reference images)
    header_m = re.search(
        r"^(.*?)(?=\bAction\s*:|\bCamera\s*:|\bDialogue\s*:|\bSFX\s*:|$)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    header = header_m.group(1).strip() if header_m else ""

    ref_m = re.search(r"(Match reference images.*)", header, re.DOTALL | re.IGNORECASE)
    if ref_m:
        style_scene = header[: ref_m.start()].strip()
        refs = ref_m.group(1).strip()
    else:
        style_scene = header
        refs = ""

    binding_names = _parse_binding_names(refs)

    if "Scene:" in style_scene:
        parts = re.split(r"\bScene\s*:\s*", style_scene, maxsplit=1)
        if len(parts) == 2:
            style_part = parts[0].strip()
            scene_title = parts[1].strip()
            style_scene = (
                f"{style_part}\nScene: {scene_title}" if style_part else f"Scene: {scene_title}"
            )

    # 2. Action
    act_m = re.search(
        r"\bAction\s*:\s*(.*?)(?=\bCamera\s*:|\bNative spoken audio|\bDialogue\s*:|\bSFX\s*:|$)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    action = act_m.group(1).strip() if act_m else ""

    # 3. Camera
    cam_m = re.search(
        r"\bCamera\s*:\s*(.*?)(?=\bNative spoken audio|\bDialogue\s*:|\bSFX\s*:|$)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    camera = cam_m.group(1).strip() if cam_m else ""

    # 4. Dialogue — support Name:, [@reference_image_n] uses [reference_audio_n], and legacy Says:
    diag_m = re.search(
        r"\bDialogue:\s*(.*?)(?=(?:\n\s*|(?<!\[)\s+)SFX\s*:|$)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    dialogue_block = ""
    if diag_m:
        diag_text = diag_m.group(1).strip()
        pattern = re.compile(
            r"(?:\[(?P<camera>[^\]]+)\]\s*)?"
            r"(?:(?P<character>(?!says\b)[A-Za-z][A-Za-z0-9_-]*)\s*:\s*)?"
            r"(?:\[@reference_image_(?P<img>\d+)\]\s*)?"
            r"(?:uses?\s*\[reference_audio_(?P<audio>\d+)\]\s*)?"
            r"(?:\((?P<staging>[^)]+)\)\s*)?"
            r"(?:says\s*:\s*)?"
            r'["\u201c](?P<text>[^"\u201d]+)["\u201d]'
            r"(?:\s*\[(?:SFX|Sound)\s*:\s*(?P<sfx>[^\]]+)\])?",
            re.DOTALL | re.IGNORECASE,
        )
        matches = list(pattern.finditer(diag_text))
        if matches:
            formatted_turns = []
            orphan_i = 0
            for m in matches:
                char = (m.group("character") or "").strip()
                if char.lower() in _RESERVED_SPEAKER_TOKENS:
                    char = ""
                img_s = m.group("img")
                aud_s = m.group("audio")
                img_i = int(img_s) if img_s else None
                aud_i = int(aud_s) if aud_s else None

                # Repair bare Says: lines by mapping to Match bindings in order.
                if not char and not img_i and not aud_i:
                    orphan_i += 1
                    img_i = orphan_i
                    aud_i = orphan_i

                if not char:
                    char = (
                        binding_names.get(f"image_{img_i}" if img_i else "")
                        or binding_names.get(f"audio_{aud_i}" if aud_i else "")
                        or ""
                    )

                formatted_turns.append(
                    _format_dialogue_turn(
                        character=char,
                        text=(m.group("text") or "").strip(),
                        camera=(m.group("camera") or "").strip(),
                        staging=(m.group("staging") or "").strip(),
                        sfx=(m.group("sfx") or "").strip(),
                        image_idx=img_i,
                        audio_idx=aud_i,
                    )
                )
            dialogue_block = "Dialogue:\n" + "\n\n".join(formatted_turns)
        else:
            dialogue_block = f"Dialogue:\n{diag_text}"

    # 5. Master SFX
    sfx_m = re.search(
        r"(?:^|\n|(?<!\[)\s+)\bSFX\s*:\s*(?!.*\bSFX\s*:)(.*?)$",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if not sfx_m:
        sfx_m = re.search(
            r"(?<!\[)\bSFX\s*:\s*([^\[\n]+(?:\.[^\[\n]+)*?)$",
            text,
            re.DOTALL | re.IGNORECASE,
        )
    sfx = sfx_m.group(1).strip().rstrip(".") if sfx_m else ""

    sections = []
    if style_scene:
        sections.append(style_scene)
    if refs:
        sections.append(refs)
    if action:
        sections.append(f"Action: {_sanitize_screen_action(action)}")
    if camera:
        sections.append(f"Camera: {camera}\nNative spoken audio in video.")
    elif "native spoken audio" in text.lower():
        sections.append("Native spoken audio in video.")
    if dialogue_block:
        sections.append(dialogue_block)
    if sfx:
        sections.append(f"SFX: {sfx}.")

    return "\n\n".join(sections).strip()


def build_scene_prompt(
    scene_data: Dict[str, Any],
    cast: Sequence[str] | None = None,
    max_chars: int = VIDU_PROMPT_MAX_CHARS,
    *,
    prefer_source: bool = True,
) -> str:
    """
    Build a rich, cinematic, well-structured single-scene Vidu prompt under max_chars (2000).
    Keeps character names + [@reference_image_n] / [reference_audio_n] voice bindings.
    """
    source_prompt = (scene_data.get("source_prompt") or "").strip()
    if prefer_source and source_prompt:
        return format_vidu_prompt(source_prompt)

    cast_ids = list(cast) if cast is not None else ordered_cast_for_vidu(scene_data)
    voice_cast = speakers_in_scene(scene_data)
    for cid in voice_cast:
        if cid not in cast_ids:
            cast_ids.append(cid)
    bind_line, ordered, audio_index = build_reference_bindings(cast_ids, voice_cast=voice_cast)
    image_index = {cid: i for i, cid in enumerate(ordered, start=1)}

    title = scene_data.get("title") or f"Scene {scene_data.get('scene_id', 1)}"
    try:
        scene_id = int(scene_data.get("scene_id") or 1)
    except (TypeError, ValueError):
        scene_id = 1
    # Keep Vidu prompts simple: short staging, locked set, locked clothes.
    location = _truncate(str(scene_data.get("location") or "same plain cartoon room").strip(), 72)
    # Identical technical Set bible on every clip (Vidu cannot "remember" prior clips).
    set_lock = resolve_set_lock(scene_data, max_chars=SET_LOCK_MAX_CHARS)
    action = _simplify_staging(str(scene_data.get("scene_action") or ""), 140, kind="action")
    camera = _simplify_staging(str(scene_data.get("camera_cue") or ""), 100, kind="camera")
    sfx = _truncate(str(scene_data.get("sfx") or "").strip(), 60)
    dialogue = scene_data.get("dialogue") or []

    # Compact per-turn staging so Dialogue fits under the 2000-char hard cap.
    turn_budget = {"cam": 70, "act": 70, "vtag": 48, "sfx": 28}
    dialogue_lines: List[str] = []
    for line in dialogue:
        cid = str(line.get("character", "gary")).lower()
        char_data = _get_char(cid)
        name = char_data.get("name") or (CHARACTERS.get(cid) or {}).get("name") or cid.capitalize()
        text = str(line.get("text", "")).strip()
        if not text:
            continue
        cam = _simplify_staging(str(line.get("camera_cue") or ""), turn_budget["cam"], kind="camera")
        act = _simplify_staging(str(line.get("action") or ""), turn_budget["act"], kind="action")
        vtag = str(line.get("voice_tag") or line.get("emotion") or "").strip()
        if vtag and "slow" not in vtag.lower() and "clear" not in vtag.lower():
            vtag = _truncate(f"clear, {vtag}", turn_budget["vtag"])
        elif not vtag:
            vtag = "clear delivery"
        else:
            vtag = _truncate(vtag, turn_budget["vtag"])
        turn_sfx = _truncate(str(line.get("sfx") or "").strip(), turn_budget["sfx"])

        # Remove redundant character name prefix from action if present.
        if act and act.split()[0].lower() in (cid, name.lower()):
            act_clean = " ".join(act.split()[1:])
        else:
            act_clean = act

        staging_parts = []
        if vtag:
            staging_parts.append(vtag)
        if act_clean and act_clean != vtag:
            staging_parts.append(act_clean.rstrip("."))
        staging_str = ", ".join(staging_parts)

        dialogue_lines.append(
            _format_dialogue_turn(
                character=name,
                text=text,
                camera=cam,
                staging=staging_str,
                sfx=turn_sfx,
                image_idx=image_index.get(cid),
                audio_idx=audio_index.get(cid),
            )
        )

    # Hard set lock replaces soft continuity prose — same bytes every scene.
    set_lock_line = f"Set lock: {set_lock}"
    if scene_id <= 1:
        continuity = (
            "Set rule: this exact Set lock is the only background for all clips; "
            "do not invent new walls, lights, shops, crowds, or architecture."
        )
    else:
        continuity = (
            f"Set rule: scene {scene_id} uses the identical Set lock as scene 1; "
            "start mid-action; do not change architecture, lights, props, or location."
        )

    def assemble(
        d_lines: List[str],
        *,
        action_txt: str,
        camera_txt: str,
        continuity_txt: str,
        set_lock_txt: str,
        sfx_txt: str,
        include_turn_staging: bool = True,
    ) -> str:
        sections = []
        sections.append(f"{STYLE_SHORT}\nScene: {title}.")
        if bind_line:
            sections.append(bind_line)
        # Identical technical Set bible every clip (character refs handle faces/clothes).
        sections.append(set_lock_txt)
        sections.append(
            "Locks: cartoon refs only; blank screen glow/icons; exactly 2 hands; "
            "exactly 2 eyes with 1 pupil each (never 4 pupils); no glasses unless in the ref; "
            "no pupils drawn on glass; no on-screen text."
        )
        sections.append("Pace: continuous clear speech fills the clip; short beat between lines only.")
        sections.append(continuity_txt)
        # Dialogue FIRST after locks — never truncate spoken lines away.
        if d_lines:
            if include_turn_staging:
                sections.append("Dialogue:\n" + "\n\n".join(d_lines))
            else:
                bare: List[str] = []
                for raw_line in dialogue:
                    cid = str(raw_line.get("character", "gary")).lower()
                    char_data = _get_char(cid)
                    name = (
                        char_data.get("name")
                        or (CHARACTERS.get(cid) or {}).get("name")
                        or cid.capitalize()
                    )
                    text = str(raw_line.get("text", "")).strip()
                    if not text:
                        continue
                    img = image_index.get(cid)
                    aud = audio_index.get(cid)
                    bind = ""
                    if img:
                        bind += f"[@reference_image_{img}] "
                    if aud:
                        bind += f"uses [reference_audio_{aud}] "
                    bare.append(f'{name}: {bind}"{text}"'.strip())
                sections.append("Dialogue:\n" + "\n".join(bare))
        if action_txt:
            sections.append(f"Action: {_sanitize_screen_action(action_txt)}")
        cam_part = (
            f"Camera: {camera_txt}"
            if camera_txt
            else "Camera: Slow push-in, 9:16, same locked set."
        )
        # Require a movement verb so clips don't freeze as static holds.
        cam_lower = cam_part.lower()
        if not any(
            v in cam_lower
            for v in ("push", "pan", "tilt", "dolly", "track", "orbit", "whip", "crane", "move")
        ):
            cam_part = cam_part.rstrip(".") + "; slow push-in during the lines."
        sections.append(f"{cam_part}\nNative spoken audio in video.")
        if sfx_txt:
            sections.append(f"SFX: {sfx_txt.rstrip('.')}.")
        return "\n\n".join(sections).strip()

    # Fit budget by shrinking staging — NEVER by dropping dialogue lines.
    # Prefer trimming Action/Camera/SFX before the Set lock bible.
    action_fit = action
    camera_fit = camera
    continuity_fit = continuity
    set_lock_fit = set_lock_line
    sfx_fit = sfx
    include_staging = True
    prompt = assemble(
        dialogue_lines,
        action_txt=action_fit,
        camera_txt=camera_fit,
        continuity_txt=continuity_fit,
        set_lock_txt=set_lock_fit,
        sfx_txt=sfx_fit,
        include_turn_staging=include_staging,
    )
    shrink_steps = [
        ("action", 100),
        ("camera", 80),
        ("continuity", 90),
        ("sfx", 40),
        ("action", 70),
        ("camera", 60),
        ("strip_turn_staging", 0),
        ("action", 0),
        ("sfx", 0),
        ("continuity", 55),
        ("set_lock", 240),
        ("set_lock", 180),
    ]
    for kind, limit in shrink_steps:
        if len(prompt) <= max_chars:
            break
        if kind == "action":
            action_fit = _truncate(action_fit, limit) if limit else ""
        elif kind == "camera":
            camera_fit = _truncate(camera_fit, limit) if limit else (
                "Slow push-in on speaker, same locked set"
            )
        elif kind == "continuity":
            continuity_fit = (
                _truncate(continuity_fit, limit)
                if limit
                else f"Set rule: identical Set lock ({location}); no new architecture."
            )
        elif kind == "set_lock":
            set_lock_fit = f"Set lock: {_truncate(set_lock, limit)}"
        elif kind == "sfx":
            sfx_fit = _truncate(sfx_fit, limit) if limit else ""
        elif kind == "strip_turn_staging":
            include_staging = False
        prompt = assemble(
            dialogue_lines,
            action_txt=action_fit,
            camera_txt=camera_fit,
            continuity_txt=continuity_fit,
            set_lock_txt=set_lock_fit,
            sfx_txt=sfx_fit,
            include_turn_staging=include_staging,
        )

    if len(prompt) > max_chars:
        # Last resort: keep header + dialogue; hard-trim trailing Action/Camera/SFX only.
        dlg_idx = prompt.find("\nDialogue:")
        if dlg_idx > 0:
            head = prompt[:dlg_idx]
            tail = prompt[dlg_idx:]
            # Find end of dialogue block (next section header or EOS).
            m = re.search(r"\n(?:Action:|Camera:|SFX:)", tail[1:])
            if m:
                dlg_only = tail[: m.start() + 1]
                rest = tail[m.start() + 1 :]
            else:
                dlg_only = tail
                rest = ""
            budget = max_chars - len(dlg_only) - 1
            if budget > 80:
                prompt = _truncate(head, budget, collapse=False).rstrip("…") + dlg_only
                # Append a minimal camera closer if room remains.
                closer = "\n\nCamera: Slow push-in, same locked set.\nNative spoken audio in video."
                if len(prompt) + len(closer) <= max_chars:
                    prompt = prompt + closer
            else:
                prompt = _truncate(dlg_only.strip(), max_chars, collapse=False)
        else:
            prompt = _truncate(prompt, max_chars, collapse=False)

    return prompt


def prompt_char_count(prompt: str) -> int:
    return len(prompt or "")


def assert_prompt_budget(prompt: str, max_chars: int = VIDU_PROMPT_MAX_CHARS) -> None:
    if len(prompt) > max_chars:
        raise ValueError(
            f"Vidu prompt exceeds {max_chars} chars (got {len(prompt)})."
        )
