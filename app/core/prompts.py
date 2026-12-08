"""
Compact Vidu Q4 Preview prompt builder.

Hard rule: final prompt text must be <= VIDU_PROMPT_MAX_CHARS (2000).
Build target: SCENE_PROMPT_TARGET_CHARS (1980) via compact layout — no mid-string truncation.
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
    get_visible_gesture_short,
)


def _library_gesture(cid: str) -> str:
    """Prefer Character Library visible traits; fall back to personas short map."""
    try:
        from app.studio.characters import resolve_visible_gesture

        return resolve_visible_gesture(cid) or get_visible_gesture_short(cid)
    except Exception:
        return get_visible_gesture_short(cid)


def _library_voice_tag(cid: str) -> str:
    try:
        from app.studio.characters import vidu_voice_tag

        return vidu_voice_tag(cid)
    except Exception:
        return "rapid brisk energetic"


def _library_behavior_line(cast_ids: Sequence[str], *, max_chars: int = 320) -> str:
    try:
        from app.studio.characters import build_cast_behavior_line

        return build_cast_behavior_line(cast_ids, max_chars=max_chars)
    except Exception:
        return ""

# Preferred build ceiling — leave headroom under the Vidu 2000 hard cap.
SCENE_PROMPT_TARGET_CHARS = 1980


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
    Those requests routinely produce photoreal phone-screen glitches or bright blank panels.
    """
    text = (action or "").strip()
    if not text:
        return text
    if not _SCREEN_RISK_RE.search(text):
        return text
    cleaned = re.sub(
        r"(?i)\b(?:dramatic\s+|live\s+|real\s+|flood\s+|news\s+)*"
        r"(?:footage|clips?|videos?|photos?|photographs?|selfies?|livestreams?|recordings?)\b",
        "soft dim UI shapes",
        text,
    )
    cleaned = re.sub(
        r"(?i)\b(?:blank\s+)?(?:cartoon\s+)?(?:glow|glows|glowing)\b",
        "matte charcoal screen",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i)\bplays?\s+(?:soft dim UI shapes|matte charcoal screen)\b",
        "shows a soft dim UI shape",
        cleaned,
    )
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,.;")
    if cleaned and not cleaned.endswith("."):
        cleaned += "."
    cleaned += (
        " Device screens stay matte charcoal or soft dim abstract UI shapes only — "
        "never bright blank glow panels, never photos or realistic footage. "
        "Exactly two hands per character; no extra limbs."
    )
    return cleaned


def _collapse(text: str) -> str:
    """Normalize whitespace only — never mid-cut content."""
    return " ".join((text or "").split()).strip()


def _truncate(text: str, limit: int, *, collapse: bool = True) -> str:
    """Legacy helper kept for non-scene paths; scene prompts must not use this."""
    if collapse:
        text = _collapse(text)
    else:
        text = text or ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


# Identical technical set description stamped into every clip prompt.
# Soft "continuity" lines are ignored by Vidu because each scene is a fresh job —
# only a repeated, specific Set bible + character refs can stabilize backgrounds.
SET_LOCK_MIN_CHARS = 220
SET_LOCK_MAX_CHARS = 320


def normalize_set_lock(text: str, *, location: str = "", max_chars: int = SET_LOCK_MAX_CHARS) -> str:
    """
    Collapse whitespace for a reusable episode set bible.
    Does not truncate — scriptwriter field budget (220–320) owns length.
    max_chars is accepted for call-site compatibility only.
    """
    del max_chars  # length is not truncated here
    cleaned = _collapse(text)
    if cleaned:
        return cleaned
    loc = _collapse(location) or "plain suburban cartoon room"
    # Fallback bible when older scripts only stored a short location name.
    return (
        f"{loc}: single locked cartoon set for the whole episode — "
        "fixed architecture, fixed wall/floor materials and colors, fixed key light direction, "
        "at most one simple fixed background prop (or none), empty of crowds/signage/readable lettering; "
        "camera may move but the room geometry never changes; no handheld prop juggling."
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
        "VISUAL SoT = cartoon reference images exactly (Character Library PNGs). Same clothes/face only — no jackets, shrugs, coats, hats, or new outfits: "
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
_COMPLICATED_PROP_RE = re.compile(
    r"\b("
    r"jugg(?:le|ling)|stack(?:ing|s|ed)?|toss(?:ing|es|ed)?|fling(?:ing|s)?|"
    r"balancing|orbiting|flying|floating props?|prop gag|"
    r"falling (?:props?|objects?|phones?|cups?|bags?)|"
    r"ring lights?|stanley|tumbler|multiple phones?|phones? and papers?"
    r")\b",
    re.IGNORECASE,
)
# Vidu often invents a floating orphan hand when camera/action fixates on hands/mouse.
_HAND_ONLY_CAMERA_RE = re.compile(
    r"(?i)\b(?:"
    r"(?:arc|orbit|circle|pan|tilt|push|whip|close[- ]?in|close[- ]?up|ecu|insert)\b[^.…]{0,48}\bhands?\b|"
    r"\bhands?\b[^.…]{0,36}\b(?:close[- ]?up|insert|ecu|extreme)\b|"
    r"\bfrom\s+\w+(?:'s)?\s+hands?\b|"
    r"\baround\s+\w+(?:'s)?\s+(?:expanding\s+)?hands?\b|"
    r"\bhand(?:s)?\s+on\s+(?:the\s+)?(?:mouse|controller|keyboard|trackpad)\b"
    r")",
)
_FLOATING_LIMB_RE = re.compile(
    r"(?i)\b(?:"
    r"float(?:s|ing)?\s+(?:(?:her|his|their|both)\s+)?hands?|"
    r"disembodied|orphan(?:ed)?\s+hand|floating\s+(?:hand|limb|arm)|"
    r"hands?\s+accordion|expanding\s+hands?|"
    r"isolated\s+hand|hand[- ]only"
    r")\b",
)
_UNNATURAL_MOTION_RE = re.compile(
    r"(?i)\b(?:"
    r"crouch[- ]?spin|lopsided\s+spin|spin\s+once|following\s+the\s+spin|"
    r"swivel(?:s|ing)?\s+with\s+a\s+blank|"
    r"folds?\s+low,?\s+then\s+swivel|twitching\s+shoulders|"
    r"everyone\s+keeps\s+moving\s+and\s+reacting\s+together"
    r")\b",
)

_ANATOMY_MOTION_LOCK = (
    "Anatomy/motion: every hand stays attached to a visible arm+torso "
    "(no floating/orphan hands, no hand-only overlays on mouse/controller/keyboard); "
    "prefer medium upper-body framing; grounded natural sitcom motion — "
    "subtle overlapping reactions, not twitchy thrashing or spin gags."
)


def _ground_anatomy_and_motion(text: str, *, kind: str = "action") -> str:
    """Rewrite hand-only framing and thrashy motion that cause Vidu limb overlays."""
    raw = _collapse(text)
    if not raw:
        return ""
    if kind == "camera" and _HAND_ONLY_CAMERA_RE.search(raw):
        return "Medium upper-body framing on the speaking character; arms attached; same locked set."
    if _FLOATING_LIMB_RE.search(raw) or _HAND_ONLY_CAMERA_RE.search(raw):
        if kind == "camera":
            return "Medium upper-body framing; full arms visible; no hand-only inserts."
        return (
            "Small attached-arm gesture with face clear; no floating hands; "
            "no isolated hand on mouse/controller."
        )
    if kind == "action" and _UNNATURAL_MOTION_RE.search(raw):
        cleaned = _UNNATURAL_MOTION_RE.sub("subtle grounded reaction", raw)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,.;")
        if not cleaned:
            return "Subtle grounded overlapping reactions; arms attached to torsos."
        if "attached" not in cleaned.lower() and "ground" not in cleaned.lower():
            cleaned = cleaned.rstrip(".") + "; arms attached; no floating limbs"
        return cleaned
    return raw


def _simplify_staging(text: str, limit: int = 0, *, kind: str = "action") -> str:
    """
    Drop clothing changes, busy sets, complicated prop choreography,
    and hand-only / floating-limb staging that causes Vidu overlays.
    Never truncates — `limit` is ignored (kept for call-site compatibility).
    """
    del limit
    raw = _collapse(text)
    if not raw:
        return ""
    if _CLOTHING_RE.search(raw):
        return "Simple close-up, outfit unchanged." if kind == "camera" else "Small gesture, outfit unchanged."
    if kind == "action" and _BUSY_SET_RE.search(raw):
        return "They stay in the same plain room and react."
    if kind == "action" and _COMPLICATED_PROP_RE.search(raw):
        return (
            "Clear faces; one small attached-arm gesture; body reactions carry the gag; "
            "no prop juggling; no floating hands."
        )
    return _ground_anatomy_and_motion(raw, kind=kind)


_PACE_FAST_LINE = (
    "Pace: snappy energetic TikTok-sitcom delivery ~10% faster than natural; "
    "rapid brisk enthusiastic speech; tight short beats; mouths lip-sync every spoken word; "
    "no long pauses; listeners keep reacting with subtle grounded motion."
)


def _energize_stored_prompt(prompt: str) -> str:
    """
    Rewrite lethargic / bright-blank-glow / prop-heavy language on stored prompts so
    regenerating clips picks up engagement fixes without a full Agent 1 rewrite.
    """
    text = prompt or ""
    text = re.sub(
        r"(?i)Pace:\s*speak slowly and clearly,?\s*short pause between lines\.?",
        _PACE_FAST_LINE,
        text,
    )
    text = re.sub(
        r"(?i)Pace:\s*continuous clear speech;?\s*short beats only\.?",
        _PACE_FAST_LINE,
        text,
    )
    text = re.sub(
        r"(?i)Pace:\s*snappy energetic TikTok-sitcom delivery;?\s*brisk(?: energetic)?,?\s*enthusiastic(?: speech)?;?\s*"
        r"(?:no long pauses between lines|short beats only)[^\n]*",
        _PACE_FAST_LINE,
        text,
    )
    # Prefer whole-phrase rewrites so we don't mangle "never bright blank glow".
    text = re.sub(
        r"(?i)\bnever\s+bright\s+blank(?:\s+cartoon)?\s+glow\b",
        "never bright full-panel glow",
        text,
    )
    text = re.sub(
        r"(?i)\bblank(?:\s+flat)?(?:\s+cartoon)?\s+glow(?:/icons)?\b",
        "matte charcoal / soft dim UI shapes",
        text,
    )
    text = re.sub(
        r"(?i)Screens\s*=\s*flat cartoon glow/icons only",
        "Screens = matte charcoal / soft dim UI shapes only",
        text,
    )
    text = re.sub(
        r"(?i)\bBlank screen glow/icons\b",
        "Matte charcoal / soft dim screens",
        text,
    )
    text = re.sub(
        r"(?i)never bright matte charcoal / soft dim UI shapes",
        "never bright full-panel glow",
        text,
    )
    text = re.sub(r"(?i)\bslow\s+(push-?in|pan|dolly|track)\b", r"brisk \1", text)
    text = re.sub(
        r"(?i)\(clear(?!,?\s*(?:brisk|energetic))",
        "(brisk energetic",
        text,
    )
    text = re.sub(
        r"(?i)\bclear delivery\b",
        "rapid brisk energetic delivery, lips sync to speech",
        text,
    )
    text = re.sub(
        r"(?i)\bclear,\s+",
        "rapid brisk energetic, ",
        text,
    )
    # Strengthen Chloe eye lock + lip-sync + prop minimalism on regenerate.
    if re.search(r"(?i)\bchloe\b", text) and not re.search(
        r"(?i)chloe[^\n]{0,80}(?:exactly two eyes|never four eyes)", text
    ):
        text = (
            "Chloe face lock: exactly TWO eyes total (one pupil each) — never three/four eyeballs "
            "or double pupils.\n"
            + text
        )
    if not re.search(r"(?i)lip-?sync", text):
        text = re.sub(
            r"(?i)(Locks:[^\n]+)",
            r"\1 Mouths lip-sync every spoken word.",
            text,
            count=1,
        )
    if not re.search(r"(?i)(?:0[–\-]1|minimal props|no prop juggl)", text):
        text = re.sub(
            r"(?i)(Locks:[^\n]+)",
            r"\1 Minimal props (0–1 fixed background prop; no juggling/stacking).",
            text,
            count=1,
        )
    text = re.sub(
        r"(?i)\b1[–\-]2 blank props in fixed positions\b",
        "at most one simple fixed background prop (or none)",
        text,
    )
    text = re.sub(
        r"(?i)\bone or two props\b",
        "at most one simple fixed prop (or none)",
        text,
    )
    # Kill hand-only inserts / floating limbs on regenerate of stored prompts.
    text = re.sub(
        r"(?i)\[Fast arc around \w+(?:'s)? expanding hands\.\]",
        "[Medium upper-body push on the speaker; arms attached.]",
        text,
    )
    text = re.sub(
        r"(?i)Brisk tilt from \w+(?:'s)? hands to ([^.]+)\.",
        r"Brisk tilt from medium upper-body on the player to \1.",
        text,
    )
    text = re.sub(
        r"(?i)\bfloats? (?:her|his|their) hands?(?:\s+\w+){0,2}\b",
        "gestures lightly with both hands attached",
        text,
    )
    text = re.sub(
        r"(?i)\[Quick pan following the spin\.\]",
        "[Quick pan across medium upper-body framing.]",
        text,
    )
    text = re.sub(
        r"(?i)\bChris's twitching shoulders\b",
        "Chris's upper body in medium framing",
        text,
    )
    text = re.sub(
        r"(?i)\b(?:Gary's|his|her|their) hands accordion outward\b",
        "opens both arms in a small attached flourish",
        text,
    )
    text = re.sub(
        r"(?i)\bopens? (?:his|her|their) hands in a small flourish\b",
        "makes a small attached-arm flourish",
        text,
    )
    text = re.sub(
        r"(?i)\bhands opening wide\b",
        "arms opening slightly while staying attached",
        text,
    )
    text = re.sub(
        r"(?i)\bcrouch-spin\b",
        "awkward seated dodge",
        text,
    )
    text = re.sub(
        r"(?i)\blopsided spin\b",
        "awkward seated twist",
        text,
    )
    text = re.sub(
        r"(?i)everyone keeps moving and reacting together — no freeze-frame turn-taking",
        "subtle grounded overlapping reactions; every hand attached to arm+torso — no floating limbs",
        text,
    )
    text = re.sub(
        r"(?i)Hands mostly free with clear faces; body reactions carry the gag;",
        "Clear faces; attached-arm gestures; body reactions carry the gag;",
        text,
    )
    if not re.search(r"(?i)(?:no floating|orphan hand|attached to (?:a )?visible arm)", text):
        text = re.sub(
            r"(?i)(Locks:[^\n]+)",
            r"\1 " + _ANATOMY_MOTION_LOCK,
            text,
            count=1,
        )
        if "Locks:" not in text and "Anatomy/motion:" not in text:
            text = _ANATOMY_MOTION_LOCK + "\n" + text
    return text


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
    text = _energize_stored_prompt(text)
    text = _sanitize_prompt_action_blocks(text)
    lower = text.lower()
    cartoon_lock = (
        "Style lock: stylized 2D/3D cartoon only. No photoreal/live-action humans. "
        "Screens = matte charcoal / soft dim UI shapes only (never bright blank glow panels, never photos/footage). "
        "Exactly 2 hands attached to arms+torso (never floating/orphan hands or hand-only mouse overlays) "
        "and exactly 2 eyes per character (one pupil each; Chloe never has four eyeballs); "
        "no extra limbs; no pupils drawn on glasses lenses; mouths lip-sync spoken words; "
        "minimal props (0–1 fixed background prop); medium upper-body framing; grounded motion.\n"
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
        or "matte charcoal" in lower
        or "soft dim ui" in lower
        or "flat cartoon glow" in lower
        or "blank screen glow" in lower
        or "blank cartoon glow" in lower
    )
    has_anatomy_lock = (
        "exactly 2 hands" in lower
        or "exactly two hands" in lower
        or "2 hands per character" in lower
        or "hands attached" in lower
        or "no floating" in lower
        or "orphan hand" in lower
    )

    def _fit_keep_dialogue(body: str) -> str:
        """
        Keep prompt intact — never mid-cut Set lock / Action / Dialogue with "…".
        Over-budget bodies are returned as-is; prepare_api_prompt / UI rebuild compact.
        """
        return body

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
        "Set: simple flat cartoon background, one room, at most one simple fixed prop (or none). No busy detail.\n"
        "No on-screen text, captions, subtitles, signs, labels, or readable lettering.\n"
        f"{cartoon_lock}"
        "Wardrobe: exact reference outfits only. No jackets, shrugs, coats, or new clothes.\n"
        "Composition: characters clear in foreground; avoid complicated props; nothing covers faces/torsos.\n"
        "Motion: subtle grounded overlapping reactions — listeners react while someone speaks; "
        "arms attached; no floating hands or spin gags.\n"
        f"{_PACE_FAST_LINE}\n"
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
    # Rebuild when Dialogue is missing, prompt was mid-truncated, or over the hard cap.
    source_missing_dialogue = bool(source) and ("dialogue:" not in source.lower()) and has_structured_dialogue
    source_truncated = "…" in source
    source_over = bool(source) and len(source) > max_chars
    if has_structured_dialogue and (
        not source or source_missing_dialogue or source_truncated or source_over
    ):
        raw = build_scene_prompt(
            scene_data,
            cast=cast_ids,
            max_chars=min(max_chars, SCENE_PROMPT_TARGET_CHARS),
            prefer_source=False,
        )
    elif source:
        raw = ensure_set_lock_in_prompt(source, scene_data)
    else:
        raw = build_scene_prompt(
            scene_data,
            cast=cast_ids,
            max_chars=min(max_chars, SCENE_PROMPT_TARGET_CHARS),
            prefer_source=False,
        )
    raw = _energize_stored_prompt(raw)
    raw = _sanitize_prompt_action_blocks(raw)
    cleaned = apply_vidu_prompt_guardrails(raw).cleaned
    if len(cleaned) > max_chars and has_structured_dialogue:
        cleaned = build_scene_prompt(
            scene_data,
            cast=cast_ids,
            max_chars=min(max_chars, SCENE_PROMPT_TARGET_CHARS),
            prefer_source=False,
        )
        cleaned = _energize_stored_prompt(cleaned)
        cleaned = apply_vidu_prompt_guardrails(cleaned).cleaned
    return cleaned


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

    return _energize_stored_prompt("\n\n".join(sections).strip())


def build_scene_prompt(
    scene_data: Dict[str, Any],
    cast: Sequence[str] | None = None,
    max_chars: int = SCENE_PROMPT_TARGET_CHARS,
    *,
    prefer_source: bool = True,
) -> str:
    """
    Build a compact single-scene Vidu prompt under max_chars (default 1980).

    Optimization strategy (no mid-string truncation):
    - Compact header / locks / pace / continuity by default
    - Full set_lock, dialogue, camera, and gesture text preserved
    - If still over budget, omit whole optional sections only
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

    title = _collapse(str(scene_data.get("title") or f"Scene {scene_data.get('scene_id', 1)}"))
    try:
        scene_id = int(scene_data.get("scene_id") or 1)
    except (TypeError, ValueError):
        scene_id = 1

    location = _collapse(str(scene_data.get("location") or "same plain cartoon room"))
    set_lock = resolve_set_lock(scene_data)
    action = _simplify_staging(str(scene_data.get("scene_action") or ""), kind="action")
    camera = _simplify_staging(str(scene_data.get("camera_cue") or ""), kind="camera")
    sfx = _collapse(str(scene_data.get("sfx") or ""))
    dialogue = scene_data.get("dialogue") or []

    # Compact style — STYLE_SHORT already carries cartoon locks; keep scene line short.
    style_line = (
        "Stylized 2D/3D cel-shaded cartoon only; never photoreal/live-action. "
        "CRASH OUT 9:16. Matte charcoal / soft dim screens (never bright full-panel glow); "
        "2 hands attached to arms+torso (no floating/orphan hands); "
        "exactly 2 eyes/1 pupil each (Chloe never four eyes); "
        "lip-sync every spoken word; minimal props; no on-screen text."
    )

    def _build_dialogue_lines(
        *,
        include_camera: bool = True,
        include_action: bool = True,
        include_voice_tag: bool = True,
        include_turn_sfx: bool = True,
    ) -> List[str]:
        lines_out: List[str] = []
        for line in dialogue:
            cid = str(line.get("character", "gary")).lower()
            char_data = _get_char(cid)
            name = char_data.get("name") or (CHARACTERS.get(cid) or {}).get("name") or cid.capitalize()
            text = _collapse(str(line.get("text", "")))
            if not text:
                continue

            cam = (
                _simplify_staging(str(line.get("camera_cue") or ""), kind="camera")
                if include_camera
                else ""
            )
            act = (
                _simplify_staging(
                    str(line.get("action") or line.get("vidu_action") or ""),
                    kind="action",
                )
                if include_action
                else ""
            )
            # Empty/weak staging → inject Library gesture so Vidu shows persona behavior.
            if include_action and not act:
                act = _simplify_staging(_library_gesture(cid), kind="action")
            elif include_action and act:
                # Merge Library gesture keywords if the line action is generic.
                gesture = _library_gesture(cid)
                if gesture:
                    keys = [w for w in re.split(r"[^a-z0-9]+", gesture.lower()) if len(w) > 3][:2]
                    if keys and not any(k in act.lower() for k in keys):
                        act = _simplify_staging(
                            f"{act.rstrip('.')}; {gesture}",
                            kind="action",
                        )
            vtag = ""
            if include_voice_tag:
                vtag = _collapse(str(line.get("voice_tag") or line.get("emotion") or ""))
                lib_tag = _library_voice_tag(cid)
                # Generic / empty tags → Character Library tone/pacing.
                generic_tags = (
                    "rapid brisk energetic",
                    "rapid brisk energetic, lips sync",
                    "lips sync",
                    "energetic",
                )
                if (not vtag) or vtag.lower().strip() in generic_tags:
                    vtag = lib_tag
                else:
                    # Ensure character-specific markers from Library remain present.
                    need = []
                    for marker in ("deadpan", "monotone", "faux-zen", "shrill", "therapist", "rally", "fry", "pr shark"):
                        if marker in lib_tag.lower() and marker not in vtag.lower():
                            need.append(marker)
                    if need:
                        vtag = f"{vtag}, {', '.join(need[:2])}"
                slowish = ("slow" in vtag.lower()) or ("lethargic" in vtag.lower()) or ("drawn out" in vtag.lower())
                if slowish:
                    vtag = re.sub(
                        r"(?i)\b(slow(?:ly)?|lethargic|drawn[- ]out)\b",
                        "brisk",
                        vtag,
                    )
                    vtag = re.sub(r"(?i)\bbrisk(?:\s*,?\s*brisk)+\b", "brisk", vtag)
                energetic_markers = (
                    "brisk", "energetic", "enthusiastic", "punchy", "snappy", "rapid",
                    "fired-up", "hyped", "urgent", "hysterical", "shrill",
                    "deadpan", "monotone", "flat",  # Chris can stay dry but not slow
                )
                has_energy = any(m in vtag.lower() for m in energetic_markers)
                if vtag and not has_energy:
                    vtag = f"rapid brisk energetic, {vtag}"
                elif not vtag:
                    vtag = lib_tag or "rapid brisk energetic, lips sync"
                # Keep voice_tag compact (scriptwriter budget ~48 chars).
                if len(vtag) > 48:
                    vtag = vtag[:48].rsplit(",", 1)[0].rstrip()
            turn_sfx = _collapse(str(line.get("sfx") or "")) if include_turn_sfx else ""

            if act and act.split()[0].lower() in (cid, name.lower()):
                act_clean = " ".join(act.split()[1:])
            else:
                act_clean = act
            if cid == "chloe" and act_clean and "eye" not in act_clean.lower():
                act_clean = (
                    act_clean.rstrip(".")
                    + "; keep exactly two eyes only (never four eyeballs)"
                )

            staging_parts = []
            if vtag:
                staging_parts.append(vtag)
            if act_clean and act_clean != vtag:
                staging_parts.append(act_clean.rstrip("."))
            staging_str = ", ".join(staging_parts)

            lines_out.append(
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
        return lines_out

    set_lock_line = f"Set lock: {set_lock}"
    continuity = (
        "Set rule: identical Set lock every clip; no new architecture."
        if scene_id <= 1
        else f"Set rule: scene {scene_id} identical Set lock; start mid-action."
    )
    chloe_in_cast = any(str(c).lower() == "chloe" for c in (cast_ids or []))
    chloe_eye_bit = (
        " Chloe: exactly TWO eyes only (never 3/4 eyeballs or double pupils);"
        if chloe_in_cast
        else ""
    )
    locks_line = (
        "Locks: cartoon refs; matte/dim screens (no bright blank glow); "
        "2 hands attached to visible arms+torso (never floating/orphan hands or hand-only "
        "mouse/controller overlays); "
        f"exactly 2 eyes/1 pupil each;{chloe_eye_bit} mouths lip-sync every spoken word; "
        "no on-screen text; minimal props (0–1 fixed background prop, no juggling/stacking); "
        "props never cover faces/torsos; medium upper-body framing; "
        "subtle grounded overlapping reactions (no twitchy thrash or spin gags)."
    )
    pace_line = _PACE_FAST_LINE

    def assemble(
        d_lines: List[str],
        *,
        action_txt: str,
        camera_txt: str,
        continuity_txt: str,
        sfx_txt: str,
        locks_txt: str,
        pace_txt: str,
        use_compact_style: bool,
        behavior_max_chars: int = 380,
    ) -> str:
        sections: List[str] = []
        header = style_line if use_compact_style else STYLE_SHORT
        sections.append(f"{header}\nScene: {title}.")
        if bind_line:
            sections.append(bind_line)
        # Non-visual Character Library traits → acting cues (wardrobe stays on PNG refs).
        if behavior_max_chars > 0:
            behavior_line = _library_behavior_line(
                cast_ids[:4], max_chars=behavior_max_chars
            )
            if behavior_line:
                sections.append(behavior_line)
        sections.append(set_lock_line)
        if locks_txt:
            sections.append(locks_txt)
        if pace_txt:
            sections.append(pace_txt)
        if continuity_txt:
            sections.append(continuity_txt)
        if d_lines:
            # Single newlines between turns — denser than blank-line separated blocks.
            sections.append("Dialogue:\n" + "\n".join(d_lines))
        if action_txt:
            action_clean = _sanitize_screen_action(action_txt)
            action_clean = _ground_anatomy_and_motion(action_clean, kind="action")
            # Ensure each on-screen cast member's Library gesture appears once in Action.
            trait_bits: List[str] = []
            for cid in cast_ids[:4]:
                gesture = _library_gesture(cid)
                if not gesture:
                    continue
                keys = [w for w in re.split(r"[^a-z0-9]+", gesture.lower()) if len(w) > 3][:2]
                if keys and not any(k in action_clean.lower() for k in keys):
                    name = (CHARACTERS.get(cid) or {}).get("name") or cid.capitalize()
                    trait_bits.append(f"{name} {gesture}")
            if trait_bits:
                action_clean = (
                    action_clean.rstrip(".")
                    + "; "
                    + "; ".join(trait_bits[:3])
                )
            if "react" not in action_clean.lower() and "ground" not in action_clean.lower():
                action_clean = (
                    action_clean.rstrip(".")
                    + "; subtle grounded overlapping reactions; every hand attached to arm+torso."
                )
            if _COMPLICATED_PROP_RE.search(action_clean):
                action_clean = (
                    "Clear faces; attached-arm gestures; body reactions carry the gag; "
                    "at most one simple fixed prop — no juggling, stacking, floating hands, "
                    "or tumbler overlays."
                )
            elif "prop" in action_clean.lower() and "face" not in action_clean.lower():
                action_clean = (
                    action_clean.rstrip(".")
                    + "; keep any prop clear of faces/torsos; prefer fewer props."
                )
            if "floating" not in action_clean.lower() and "attached" not in action_clean.lower():
                action_clean = (
                    action_clean.rstrip(".")
                    + "; no floating/orphan hands."
                )
            if chloe_in_cast and "two eyes" not in action_clean.lower():
                action_clean = (
                    action_clean.rstrip(".")
                    + "; Chloe keeps exactly two eyes (never four eyeballs)."
                )
            sections.append(f"Action: {action_clean}")
        cam_part = camera_txt or "Brisk push-in, 9:16, same locked set."
        cam_part = re.sub(r"(?i)\bslow\s+(push-?in|pan|dolly|track)\b", r"brisk \1", cam_part)
        cam_part = _ground_anatomy_and_motion(cam_part, kind="camera")
        if not any(
            v in cam_part.lower()
            for v in ("push", "pan", "tilt", "dolly", "track", "orbit", "whip", "crane", "move")
        ):
            cam_part = cam_part.rstrip(".") + "; brisk push-in during the lines."
        sections.append(f"Camera: {cam_part}\nNative spoken audio in video.")
        if sfx_txt:
            sections.append(f"SFX: {sfx_txt.rstrip('.')}.")
        return "\n\n".join(sections).strip()

    # Start optimized: compact header + full content (no truncation).
    include_turn_sfx = True
    include_voice_tag = True
    include_camera = True
    include_action = True
    action_fit = action
    camera_fit = camera
    continuity_fit = continuity
    sfx_fit = sfx
    locks_fit = locks_line
    pace_fit = pace_line
    use_compact_style = True
    behavior_max = 380

    dialogue_lines = _build_dialogue_lines(
        include_camera=include_camera,
        include_action=include_action,
        include_voice_tag=include_voice_tag,
        include_turn_sfx=include_turn_sfx,
    )
    prompt = assemble(
        dialogue_lines,
        action_txt=action_fit,
        camera_txt=camera_fit,
        continuity_txt=continuity_fit,
        sfx_txt=sfx_fit,
        locks_txt=locks_fit,
        pace_txt=pace_fit,
        use_compact_style=use_compact_style,
        behavior_max_chars=behavior_max,
    )

    # If over target, omit whole optional sections only — never mid-cut strings.
    # Keep Library voice_tag / cast behavior as long as possible (character differentiation).
    omit_steps = [
        "turn_sfx",
        "scene_sfx",
        "pace",
        "continuity",
        "locks",
        "behavior_shrink",
        "scene_action",
        "behavior_drop",
        "voice_tag",
    ]
    for step in omit_steps:
        if len(prompt) <= max_chars:
            break
        if step == "turn_sfx":
            include_turn_sfx = False
        elif step == "scene_sfx":
            sfx_fit = ""
        elif step == "pace":
            pace_fit = ""
        elif step == "continuity":
            continuity_fit = ""
        elif step == "locks":
            locks_fit = ""
        elif step == "behavior_shrink":
            # Stay wide enough for all 4 cast gesture/voice briefs.
            behavior_max = 260
        elif step == "scene_action":
            action_fit = ""
        elif step == "behavior_drop":
            # Never fully drop — keep a tight all-cast behavior line.
            behavior_max = 200
        elif step == "voice_tag":
            include_voice_tag = False

        dialogue_lines = _build_dialogue_lines(
            include_camera=include_camera,
            include_action=include_action,
            include_voice_tag=include_voice_tag,
            include_turn_sfx=include_turn_sfx,
        )
        prompt = assemble(
            dialogue_lines,
            action_txt=action_fit,
            camera_txt=camera_fit,
            continuity_txt=continuity_fit,
            sfx_txt=sfx_fit,
            locks_txt=locks_fit,
            pace_txt=pace_fit,
            use_compact_style=use_compact_style,
            behavior_max_chars=behavior_max,
        )

    # Absolute last resort: keep set lock + dialogue + master camera; keep short cast behavior.
    if len(prompt) > max_chars:
        include_action = False
        dialogue_lines = _build_dialogue_lines(
            include_camera=include_camera,
            include_action=include_action,
            include_voice_tag=include_voice_tag,
            include_turn_sfx=False,
        )
        prompt = assemble(
            dialogue_lines,
            action_txt="",
            camera_txt=camera_fit or "Slow push-in, same locked set",
            continuity_txt="",
            sfx_txt="",
            locks_txt="",
            pace_txt="",
            use_compact_style=True,
            behavior_max_chars=min(behavior_max, 160) if behavior_max else 160,
        )

    # Hard Vidu ceiling — still never mid-truncate; raise if somehow impossible.
    if len(prompt) > VIDU_PROMPT_MAX_CHARS:
        raise ValueError(
            f"Vidu prompt exceeds {VIDU_PROMPT_MAX_CHARS} chars after compact build "
            f"(got {len(prompt)}). Reduce dialogue/set_lock length upstream."
        )

    return prompt


def prompt_char_count(prompt: str) -> int:
    return len(prompt or "")


def estimate_prompt_tokens(text: str) -> int:
    """Best-effort token count (tiktoken cl100k when available; else ~4 chars/token)."""
    raw = text or ""
    if not raw:
        return 0
    try:
        import tiktoken  # type: ignore

        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(raw))
    except Exception:
        return max(1, (len(raw) + 3) // 4)


def prompt_token_count(prompt: str) -> int:
    return estimate_prompt_tokens(prompt)


def assert_prompt_budget(prompt: str, max_chars: int = VIDU_PROMPT_MAX_CHARS) -> None:
    if len(prompt) > max_chars:
        raise ValueError(
            f"Vidu prompt exceeds {max_chars} chars (got {len(prompt)})."
        )
