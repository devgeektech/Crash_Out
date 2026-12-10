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
    CARTOON_STYLE_LOCK,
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


def _sanitize_cast_behavior_props(text: str) -> str:
    """Strip tumbler / sleeve-wipe cues that invent handheld props and orphan hands."""
    if not text:
        return ""
    out = _SLEEVE_WIPE_RE.sub("palms press flat to sternum", text)
    out = _COMPLICATED_PROP_RE.sub("", out)
    out = re.sub(r"(?i)\b(?:holding|holds|sipping|gripping)\b[^.|;]{0,40}\b(?:tumbler|stanley|cup|bottle|straw)\b", "empty hands", out)
    out = re.sub(r"\s{2,}", " ", out)
    out = re.sub(r"\s*;\s*;+", "; ", out)
    return out.strip(" ,;|")


def _library_behavior_line(
    cast_ids: Sequence[str],
    *,
    max_chars: int = 0,
    detail: str = "full",
) -> str:
    """
    Cast behavior line for Vidu. Never mid-string truncates with "…".
    detail=full|core|gesture drops whole optional craft fields for budget.
    """
    del max_chars
    try:
        from app.studio.characters import build_cast_behavior_line

        return _sanitize_cast_behavior_props(build_cast_behavior_line(cast_ids, detail=detail))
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


# Episode set bible = concrete nouns (walls/floor/furniture/light/prop).
# Each Vidu job is independent — never say "same as scene N" / "identical every clip".
# Per-scene Set lock headings restate those nouns with a unique framing emphasis.
SET_LOCK_MIN_CHARS = 180
SET_LOCK_MAX_CHARS = 320

_VAGUE_SET_RE = re.compile(
    r"(?i)^(same\s+)?(plain\s+)?(locked\s+)?(cartoon\s+)?(room|set|office|space|interior)\b"
    r"|^(set lock:\s*)?(same plain cartoon room|locked geometry)\b"
)

# Cross-clip relative language Vidu cannot resolve (each prompt is a fresh API call).
_RELATIVE_SET_RE = re.compile(
    r"(?i)\b("
    r"identical(?:ly)?|"
    r"the\s+same|"
    r"same\s+(?:as|locked|set|room|wall|floor|furniture|geometry|palette|prop|background|clip|scene)|"
    r"every\s+clip|across\s+(?:every|all)\s+clips?|between\s+clips?|"
    r"never\s+change|set\s+resets?|"
    r"as\s+(?:before|previous|prior|scene\s*\d+)|"
    r"scene\s*\d+\s+(?:set|background|room)|"
    r"locked\s+cartoon\s+set\s+for\s+every\s+clip"
    r")\b"
)

_SET_FRAME_BY_SCENE: Dict[int, str] = {
    1: "Wide establishing — full room depth behind the cast",
    2: "Medium seating-cluster angle — furniture shares the frame",
    3: "Slight left bias — window-side wall and key light in view",
    4: "Slight right bias — side furniture / lamp edge in view",
    5: "Closer over-shoulder push — architecture still readable behind faces",
}


def _strip_relative_set_language(text: str) -> str:
    """Remove cross-scene 'same/identical' phrasing Vidu cannot ground."""
    cleaned = _RELATIVE_SET_RE.sub("", text or "")
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s*([,;:—])\s*", r"\1 ", cleaned)
    cleaned = re.sub(r"(?:[,;:\s—|-]){2,}", "; ", cleaned)
    return cleaned.strip(" ,;:.—|-")


def _concrete_set_bible(location: str = "", seed: str = "") -> str:
    """Noun-heavy set description with no cross-clip relative language."""
    loc = _collapse(location) or "plain suburban cartoon interior"
    base = _strip_relative_set_language(_collapse(seed))
    base = re.sub(r"(?i)^set\s*lock\s*:\s*", "", base).strip()
    base = re.sub(r"(?i)\s*Framing(?:\s+now)?\s*:.*$", "", base).strip()
    if (not base) or _VAGUE_SET_RE.search(base):
        return (
            f"{loc}: warm neutral wall color with simple trim, matte floor boards, "
            "one seating cluster and one low console or table in fixed positions, "
            "a single window with cool key light from the left, "
            "at most one fixed background prop, empty of crowds/posters/readable lettering; "
            "no handheld prop juggling."
        )
    if len(base) >= SET_LOCK_MIN_CHARS:
        return base
    return (
        f"{base.rstrip('.')}; warm neutral walls, matte floor, fixed furniture depth, "
        "cool key light from the window side, 0–1 fixed background prop, "
        "no crowds/posters/readable lettering; no handheld prop juggling."
    )


def normalize_set_lock(text: str, *, location: str = "", max_chars: int = SET_LOCK_MAX_CHARS) -> str:
    """
    Normalize an episode set bible to concrete visual nouns.
    Does not inject 'same/identical' cross-clip language.
    max_chars accepted for call-site compatibility only.
    """
    del max_chars
    return _concrete_set_bible(location=location, seed=text)


def render_scene_set_lock(
    bible: str,
    *,
    scene_id: int = 1,
    location: str = "",
    camera_cue: str = "",
) -> str:
    """
    Unique Set lock heading for one Vidu job.

    Restates concrete set nouns from the episode bible (so props/background stay
    consistent) but rotates clause order + framing so scenes 1–5 are not one
    static duplicated paragraph.
    """
    concrete = normalize_set_lock(bible, location=location)
    clauses = [c.strip(" .,") for c in re.split(r"[;—]", concrete) if c.strip(" .,")]
    if len(clauses) >= 2:
        rot = (max(int(scene_id or 1), 1) - 1) % len(clauses)
        clauses = clauses[rot:] + clauses[:rot]
    body = "; ".join(clauses)
    idx = ((max(int(scene_id or 1), 1) - 1) % 5) + 1
    framing = _SET_FRAME_BY_SCENE[idx]
    # camera_cue belongs in Dialogue turn brackets / global Camera footer — not Lock.
    _ = camera_cue
    return f"{body}. Framing now: {framing}."


def resolve_set_lock(scene_data: Dict[str, Any] | None = None, *, max_chars: int = SET_LOCK_MAX_CHARS) -> str:
    """Prefer per-scene set_lock, else episode set_bible, then location fallback."""
    sc = scene_data or {}
    location = str(sc.get("location") or "").strip()
    try:
        scene_id = int(sc.get("scene_id") or 1)
    except (TypeError, ValueError):
        scene_id = 1
    raw = str(
        sc.get("set_lock")
        or sc.get("set_bible")
        or sc.get("background_lock")
        or ""
    ).strip()
    # Already a per-scene heading (has Framing now) — keep unique wording.
    if raw and re.search(r"(?i)\bFraming\s+now\s*:", raw):
        cleaned = _strip_relative_set_language(_collapse(raw))
        # Drop legacy "camera beat" clauses so Lock does not fight Dialogue / Camera footer.
        cleaned = re.sub(r"(?i);\s*camera beat\s*[:;]?\s*[^.;]*", "", cleaned)
        cleaned = re.sub(r"(?i)\bFraming\s+now\s*;", "Framing now:", cleaned)
        return cleaned.strip(" ,.;")
    bible = normalize_set_lock(
        str(sc.get("set_bible") or raw or ""),
        location=location,
        max_chars=max_chars,
    )
    # If caller only stored the shared bible, render a scene-unique heading.
    if raw and raw == str(sc.get("set_bible") or "").strip():
        return render_scene_set_lock(
            bible,
            scene_id=scene_id,
            location=location,
            camera_cue=str(sc.get("camera_cue") or ""),
        )
    if raw and not sc.get("set_bible"):
        # Legacy single lock — still emit a scene-unique heading from it.
        return render_scene_set_lock(
            bible,
            scene_id=scene_id,
            location=location,
            camera_cue=str(sc.get("camera_cue") or ""),
        )
    return render_scene_set_lock(
        bible,
        scene_id=scene_id,
        location=location,
        camera_cue=str(sc.get("camera_cue") or ""),
    )


def stamp_set_lock_on_scenes(
    scenes: Sequence[Dict[str, Any]],
    *,
    set_lock: str = "",
    location: str = "",
) -> str:
    """
    Stamp one concrete episode set_bible, then a UNIQUE set_lock heading per scene.

    Returns the shared set_bible (not a single repeated scene heading).
    """
    loc = ""
    for sc in scenes or []:
        loc = str((sc or {}).get("location") or "").strip()
        if loc:
            break
    loc = loc or (location or "").strip() or "Suburban Setting"
    bible = ""
    if set_lock:
        bible = normalize_set_lock(set_lock, location=loc)
    if not bible:
        for sc in scenes or []:
            seed = str((sc or {}).get("set_bible") or (sc or {}).get("set_lock") or "")
            if seed:
                bible = normalize_set_lock(seed, location=loc)
                if bible:
                    break
    if not bible:
        bible = normalize_set_lock("", location=loc)
    for sc in scenes or []:
        if not isinstance(sc, dict):
            continue
        try:
            sid = int(sc.get("scene_id") or 1)
        except (TypeError, ValueError):
            sid = 1
        sc["location"] = loc
        sc["set_bible"] = bible
        sc["set_lock"] = render_scene_set_lock(
            bible,
            scene_id=sid,
            location=loc,
            camera_cue=str(sc.get("camera_cue") or ""),
        )
    return bible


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
    """Characters present in this clip's script only (dialogue speakers).

    Vidu allows ≤3 voice refs (`MAX_VIDU_SOUNDS`). Do not pad Refs / images with
    silent extras from `scene.characters` — that wastes prompt budget and can
    desync `[@reference_image_n]` from `[reference_audio_n]` / `sounds[]`.
    """
    # Image slots stay 1:1 with voice slots for speaking cast.
    cap = min(max(1, int(max_images or MAX_VIDU_SOUNDS)), MAX_VIDU_SOUNDS)
    speakers = speakers_in_scene(scene_data, max_speakers=cap)
    if speakers:
        return speakers
    # No dialogue yet — fall back to declared cast, still capped at the voice limit.
    ordered: List[str] = []
    for cid in characters_in_scene(scene_data):
        if cid and cid not in ordered:
            ordered.append(cid)
        if len(ordered) >= cap:
            break
    return ordered or ["gary"]


def build_reference_bindings(
    cast: Sequence[str],
    *,
    voice_cast: Sequence[str] | None = None,
) -> Tuple[str, List[str], Dict[str, int]]:
    """
    Map cast order to Vidu [@reference_image_n] (+ optional [reference_audio_n]) tags.

    Script speakers only (≤3): `[@reference_image_n]+[reference_audio_n]=Name` so
    image slot n and audio slot n are the same character. Silent extras are omitted.
    Returns (binding_line, cast_ids_in_order, audio_index_by_cid).
    """
    ordered: List[str] = []
    image_index: Dict[str, int] = {}
    for idx, cid in enumerate(cast, start=1):
        char_data = _get_char(cid)
        c_name = char_data.get("name") or (CHARACTERS.get(cid) or {}).get("name")
        if not c_name:
            continue
        ordered.append(cid)
        image_index[cid] = idx

    audio_index: Dict[str, int] = {}
    voice_ids = [str(c).lower().strip() for c in (voice_cast or []) if c]
    if not voice_ids:
        # Prefer dialogue speakers that appear in image cast, else first N cast.
        voice_ids = [c for c in ordered if c][:MAX_VIDU_SOUNDS]
    for a_idx, cid in enumerate(voice_ids[:MAX_VIDU_SOUNDS], start=1):
        if cid not in ordered:
            continue
        audio_index[cid] = a_idx

    if not ordered:
        return "", [], {}

    # One binding per cast member — combine image+audio tags so the name appears once.
    chunks: List[str] = []
    for cid in ordered:
        char_data = _get_char(cid)
        c_name = char_data.get("name") or (CHARACTERS.get(cid) or {}).get("name") or cid.capitalize()
        img_i = image_index[cid]
        tags = [f"[@reference_image_{img_i}]"]
        if cid in audio_index:
            tags.append(f"[reference_audio_{audio_index[cid]}]")
        chunks.append(f"{'+'.join(tags)}={c_name}")

    return (
        f"Refs(face/clothes): {','.join(chunks)}.",
        ordered,
        audio_index,
    )


_CLOTHING_RE = re.compile(
    r"\b(jackets?|(?:knit|cropped|lace|crochet|bolero)\s+shrugs?|coats?|hoodies?|blazers?|cardigans?|scarves|hats?|new outfits?)\b",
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
    r"ring lights?|stanley(?:\s+cup)?|tumbler|water\s+bottle|sip(?:ping|s)?\s+(?:from\s+)?(?:a\s+)?(?:straw|cup|tumbler)|"
    r"multiple phones?|phones? and papers?"
    r")\b",
    re.IGNORECASE,
)
# Sleeve-wipe / snack-dust thrash → orphan/fused Linda hands + invented tumblers.
_SLEEVE_WIPE_RE = re.compile(
    r"(?i)\b(?:frantic\s+)?"
    r"(?:"
    r"sleeve/?hand\s+wipe(?:s|ing)?|"
    r"sleeve[- /\w]{0,48}?wipe(?:s|ing)?|"
    r"snack[- ]?dust(?:\s+wipe(?:s|ing)?)?|"
    r"wipe(?:s|ing)?\s+(?:snack\s+)?dust"
    r")\b"
)
_PROP_STABILITY_LINE = (
    "Prop lock: empty hands preferred (Linda never holds tumbler/cup/bottle/straw); "
    "exactly two hands attached to visible arms+torso (no floating/orphan/extra hands); "
    "Chloe phone stays fixed at chest if present; Gary watch stays on wrist; "
    "background props (podium, mic, chairs, shuttle, windows, furniture) stay fixed in place — "
    "no drifting, morphing, floating, swapping, or mid-clip prop invention."
)
# Compact prop clause (merged into Lock: with Set + Pace). Keep "Prop lock"/"hands empty"
# language so send-time energize does not re-inject the long block.
_PROP_STABILITY_SHORT = (
    "Prop lock: hands empty+attached, no floating hands/cups/bottles; "
    "phone/watch/set props fixed—nothing morphs mid-clip; Chloe=2 eyes"
)
# Lean Pace clause used inside the merged Lock: paragraph.
_PACE_LOCK_CLAUSE = "Pace: continuous dialogue; zero dead air; no pauses"
# Global Camera footer — filming grammar for the whole clip.
# Aspect / medium framing come from the Vidu API (aspect_ratio), not this line.
# Per-line coverage cuts stay in Dialogue [brackets] only.
_CAMERA_GLOBAL_LINE = (
    "Cut to speaker each line; listeners react in frame; "
    "brisk push-in; locked set; no whip/orbit/hand-only inserts"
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
    sleeve-wipe thrash, and hand-only / floating-limb staging that causes Vidu overlays.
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
    # Rewrite Linda sleeve-wipe / snack-dust before other prop stripping.
    if kind == "action" and _SLEEVE_WIPE_RE.search(raw):
        raw = _SLEEVE_WIPE_RE.sub("palms press flat to sternum", raw)
        raw = re.sub(
            r"(?i)(?:palms press flat to sternum(?:\s*[,;]\s*|\s+)+)+",
            "palms press flat to sternum; ",
            raw,
        )
        raw = re.sub(r"\s{2,}", " ", raw).strip(" ,.;")
        if "empty hand" not in raw.lower():
            raw = raw.rstrip(".") + "; empty hands attached"
    if kind == "action" and _COMPLICATED_PROP_RE.search(raw):
        # Strip the risky prop choreography phrase — keep the rest of the beat.
        cleaned = _COMPLICATED_PROP_RE.sub("", raw)
        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        cleaned = re.sub(r"\b(is|are|was|were)\s+(while|as|and)\b", r"reacts \2", cleaned, flags=re.I)
        cleaned = cleaned.strip(" ,.;")
        if len(cleaned) < 12:
            return (
                "Clear faces; one small attached-arm gesture; body reactions carry the gag; "
                "empty hands; no tumbler/cup; no prop juggling; arms attached."
            )
        grounded = _ground_anatomy_and_motion(cleaned, kind=kind)
        if "juggle" not in grounded.lower() and "tumbler" not in grounded.lower():
            grounded = grounded.rstrip(".") + "; empty hands; no tumbler/cup; no prop juggling; arms attached"
        return grounded
    return _ground_anatomy_and_motion(raw, kind=kind)


_PACE_FAST_LINE = (
    "Pace: snappy energetic TikTok-sitcom delivery ~10% faster than natural; "
    "rapid brisk enthusiastic speech; continuous dialogue with zero dead air; "
    "no pauses between lines; mouths lip-sync every spoken word; "
    "listeners keep reacting with subtle grounded motion."
)


def _if_fits(current: str, candidate: str, max_chars: int) -> str:
    """Accept a lock addition only while the prompt stays within the Vidu cap."""
    return candidate if len(candidate) <= max_chars else current


def _energize_stored_prompt(prompt: str, *, max_chars: int = VIDU_PROMPT_MAX_CHARS) -> str:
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
    # Stabilize Linda hands / ban invented tumblers on regenerate.
    text = _SLEEVE_WIPE_RE.sub("palms press flat to sternum", text)
    text = re.sub(
        r"(?i)\b(?:holds?|holding|gripping|sipping(?:\s+from)?)\b[^.|\n]{0,48}"
        r"\b(?:stanley(?:\s+cup)?|tumbler|water\s+bottle|cup with straw)\b",
        "empty hands attached",
        text,
    )
    text = re.sub(
        r"(?i)\boversized\s+light-?green\s+stanley\s+tumbler\s+with\s+straw\b",
        "empty hands",
        text,
    )
    has_prop_lock = bool(
        re.search(r"(?i)Prop lock:", text)
        or re.search(r"(?i)\bhands empty\b", text)
        or re.search(r"(?i)\bempty hands\b", text)
    )
    if not has_prop_lock:
        for lock in (_PROP_STABILITY_LINE, _PROP_STABILITY_SHORT):
            candidate = re.sub(
                r"(?im)^((?:Lock|Set(?:\s*lock)?)\s*:.*)$",
                lambda m: m.group(1).rstrip(".") + ". " + lock,
                text,
                count=1,
            )
            if candidate != text and len(candidate) <= max_chars:
                text = candidate
                break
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
        text = _if_fits(
            text,
            "Chloe face lock: exactly TWO eyes total (one pupil each) — never three/four eyeballs "
            "or double pupils.\n"
            + text,
            max_chars,
        )
    if not re.search(r"(?i)lip-?sync", text):
        text = _if_fits(
            text,
            re.sub(
                r"(?i)(Locks:[^\n]+)",
                r"\1 Mouths lip-sync every spoken word.",
                text,
                count=1,
            ),
            max_chars,
        )
    if not re.search(r"(?i)(?:0[–\-]1|minimal props|no prop juggl)", text):
        text = _if_fits(
            text,
            re.sub(
                r"(?i)(Locks:[^\n]+)",
                r"\1 Minimal props (0–1 fixed background prop; no juggling/stacking).",
                text,
                count=1,
            ),
            max_chars,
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
        text = _if_fits(
            text,
            re.sub(
                r"(?i)(Locks:[^\n]+)",
                r"\1 " + _ANATOMY_MOTION_LOCK,
                text,
                count=1,
            ),
            max_chars,
        )
        if "Locks:" not in text and "Anatomy/motion:" not in text:
            text = _if_fits(text, _ANATOMY_MOTION_LOCK + "\n" + text, max_chars)
    return text


def apply_simplicity_lock(prompt: str, *, scene_id: int = 1, max_chars: int = VIDU_PROMPT_MAX_CHARS) -> str:
    """
    Ensure wardrobe / set / pace / continuity locks exist on older stored prompts.

    Newer builders already emit a compact Set/Locks/Pace/Continuity block — do NOT
    prepend the legacy header (that re-bloats past 2000 and truncates Dialogue).
    Locks are added only while the result stays within max_chars; the prompt's
    own text is never cut.
    """
    text = (prompt or "").strip()
    if not text:
        return text
    text = _energize_stored_prompt(text, max_chars=max_chars)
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
        or bool(re.search(r"(?im)^(?:lock|set(?:\s*lock)?)\s*:", text))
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

    if has_set and has_no_text and has_cartoon_lock and has_screen_lock and has_anatomy_lock:
        return text
    if has_set:
        # Older stored prompts: inject missing locks without rebuilding the whole header.
        if not has_no_text:
            text = _if_fits(
                text,
                "No on-screen text, captions, subtitles, signs, labels, or readable lettering.\n" + text,
                max_chars,
            )
        if not (has_cartoon_lock and has_screen_lock and has_anatomy_lock):
            candidate = cartoon_lock + text
            if len(candidate) > max_chars and not has_screen_lock:
                candidate = "Screens = matte charcoal / soft dim UI shapes only.\n" + text
            text = _if_fits(text, candidate, max_chars)
        return text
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
    return _if_fits(text, header + trimmed, max_chars)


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
    Guarantee a Set lock line exists in the Vidu prompt.

    Uses the scene's unique concrete heading (shared nouns, unique framing) —
    never a cross-scene 'same as scene N' line.
    """
    text = (prompt or "").strip()
    if not text:
        return text
    set_lock = resolve_set_lock(scene_data or {})
    lock_line = (
        f"Lock: {set_lock}. {_PROP_STABILITY_SHORT}. {_PACE_LOCK_CLAUSE}."
    )
    lower = text.lower()
    # Replace an existing Lock / Set / Set lock block with the merged bible.
    replaced, n = re.subn(
        r"(?im)^(?:Lock|Set(?:\s*lock)?)\s*:.*$",
        lock_line,
        text,
        count=1,
    )
    if n:
        # Drop orphan Prop lock / Pace lines left from the pre-merge layout.
        replaced = re.sub(r"(?im)^\s*Prop lock\s*:.*\n?", "", replaced)
        replaced = re.sub(r"(?im)^\s*Pace\s*:.*\n?", "", replaced)
        return re.sub(r"\n{3,}", "\n\n", replaced).strip()
    # Insert after Match/bindings / Refs block when possible.
    m = re.search(
        r"(?im)^((?:Match cartoon reference images exactly\.|Refs(?:\s*\(|:))[^\n]*\n)",
        text,
    )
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

    cast_ids = list(cast) if cast is not None else ordered_cast_for_vidu(scene_data)
    # Always prefer script speakers for rebuilds (≤3) — drop silent 4th refs.
    script_cast = ordered_cast_for_vidu(scene_data)
    if script_cast:
        cast_ids = script_cast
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
    """Map reference_image_N / reference_audio_N → character display name from Refs line.

    Supports legacy `[@reference_image_n]=Name` / `[reference_audio_n]=Name` and the
    compact combined form `[@reference_image_n]+[reference_audio_m]=Name`.
    """
    names: Dict[str, str] = {}
    if not refs:
        return names
    # Combined: [@reference_image_n]+[reference_audio_m]=Name  (or image-only)
    for m in re.finditer(
        r"\[@?reference_image_(\d+)\]"
        r"(?:\s*\+\s*\[reference_audio_(\d+)\])?"
        r"\s*=\s*([^,;]+)",
        refs,
        re.IGNORECASE,
    ):
        name = m.group(3).strip().rstrip(".")
        names[f"image_{m.group(1)}"] = name
        if m.group(2):
            names[f"audio_{m.group(2)}"] = name
    # Legacy standalone audio bindings (not already captured via + combine)
    for m in re.finditer(
        r"\[reference_audio_(\d+)\]\s*=\s*([^,;]+?)(?:'s voice)?(?:\s*[.,;]|$)",
        refs,
        re.IGNORECASE,
    ):
        key = f"audio_{m.group(1)}"
        if key not in names:
            names[key] = m.group(2).strip().rstrip(".")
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
    ref_m = re.search(
        r"((?:Match reference images|Refs(?:\s*\(|:)).*)",
        header,
        re.DOTALL | re.IGNORECASE,
    )
    refs = ref_m.group(1).strip() if ref_m else header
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
    """Readable Name: + staging + quoted line; camera cut + per-turn SFX kept.

    Image/audio tags live once on the top Match/bindings line — never repeat
    [@reference_image_n] / [reference_audio_n] on dialogue turns.
    image_idx/audio_idx kept for call-site compat only.
    """
    _ = (image_idx, audio_idx)
    parts: List[str] = []
    if camera:
        cam_clean = camera if camera.startswith("[") else f"[{camera}]"
        parts.append(cam_clean)

    name = (character or "").strip()
    if name and name.lower() not in _RESERVED_SPEAKER_TOKENS:
        name = name[:1].upper() + name[1:]
    else:
        name = ""

    staging_str = f"({staging}) " if staging else ""
    if name:
        line = f"{name}: {staging_str}\"{text}\""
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

    ref_m = re.search(
        r"((?:Match reference images|VISUAL SoT|Refs(?:\s*\(|:)).*)",
        header,
        re.DOTALL | re.IGNORECASE,
    )
    if ref_m:
        style_scene = header[: ref_m.start()].strip()
        refs = ref_m.group(1).strip()
    else:
        style_scene = header
        refs = ""

    binding_names = _parse_binding_names(refs)

    # Drop Scene / Scene N / story-title lines entirely from generated prompts.
    style_scene = re.sub(
        r"(?im)^\s*Scene\s*(?:#|:)?\s*.*$",
        "",
        style_scene,
    ).strip()
    style_scene = re.sub(r"\n{3,}", "\n\n", style_scene)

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
    if dialogue_block:
        sections.append(dialogue_block)
    # Global Camera grammar after Dialogue (aspect/framing come from the API).
    if camera or "native spoken audio" in text.lower() or dialogue_block:
        sections.append(f"Camera: {_CAMERA_GLOBAL_LINE}. Native spoken audio.")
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
    - Every scene shares one structure; general sections are trimmed before
      per-line camera / acting / SFX cues
    - Spoken lines are never dropped: raises ValueError if they cannot fit
    """
    try:
        scene_id = int(scene_data.get("scene_id") or 1)
    except (TypeError, ValueError):
        scene_id = 1

    source_prompt = (scene_data.get("source_prompt") or "").strip()
    if prefer_source and source_prompt:
        # Strip any Scene / Scene N / story-title lines; per-turn refs already omitted.
        formatted = format_vidu_prompt(source_prompt)
        formatted = re.sub(r"(?im)^\s*Scene\s*(?:#|:)?\s*.*\n?", "", formatted)
        return re.sub(r"\n{3,}", "\n\n", formatted).strip()

    # Refs + cast behavior = script speakers only (≤3). Ignore silent padding in
    # scene.characters / caller cast lists so prompt space matches Vidu sounds[].
    voice_cast = speakers_in_scene(scene_data)
    cast_ids = ordered_cast_for_vidu(scene_data)
    if not voice_cast and cast is not None:
        cast_ids = []
        for cid in cast:
            c = str(cid).lower().strip()
            if c and c not in cast_ids:
                cast_ids.append(c)
            if len(cast_ids) >= MAX_VIDU_SOUNDS:
                break
        cast_ids = cast_ids or ordered_cast_for_vidu(scene_data)
    voice_cast = voice_cast or list(cast_ids)
    bind_line, ordered, _audio_index = build_reference_bindings(cast_ids, voice_cast=voice_cast)
    _ = ordered

    location = _collapse(str(scene_data.get("location") or "plain suburban cartoon interior"))
    set_lock = resolve_set_lock(scene_data)
    action = _simplify_staging(str(scene_data.get("scene_action") or ""), kind="action")
    camera = _simplify_staging(str(scene_data.get("camera_cue") or ""), kind="camera")
    sfx = _collapse(str(scene_data.get("sfx") or ""))
    dialogue = scene_data.get("dialogue") or []

    # Style heading: cartoon lock + anatomy — tight punctuation around special chars.
    style_line = (
        f"{CARTOON_STYLE_LOCK} "
        "Exactly 2 hands+2 eyes/character(1 pupil/eye—never 4). "
        "No on-screen text; screens=matte charcoal/soft dim UI; lip-sync; minimal props."
    )

    def _build_dialogue_lines(
        *,
        include_camera: bool = True,
        include_action: bool = True,
        include_voice_tag: bool = True,
        include_turn_sfx: bool = True,
        merge_gesture: bool = True,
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
            elif include_action and act and merge_gesture:
                # Merge Library gesture keywords if the line action is generic.
                gesture = _library_gesture(cid)
                if gesture:
                    keys = [w for w in re.split(r"[^a-z0-9]+", gesture.lower()) if len(w) > 3][:2]
                    if keys and not any(k in act.lower() for k in keys):
                        act = _simplify_staging(
                            f"{act.rstrip('.')}; {gesture}",
                            kind="action",
                        )
                # Dedupe repeated gesture clauses (e.g. double palms-to-sternum).
                if act:
                    seen_clauses: List[str] = []
                    for clause in re.split(r"\s*;\s*", act):
                        key = clause.lower().strip(" .,")
                        if key and key not in seen_clauses:
                            seen_clauses.append(key)
                    act = "; ".join(seen_clauses)
            act = re.sub(
                r"(?i)(palms press flat to sternum)(?:[\s,;]+palms press flat to sternum)+",
                r"\1",
                act,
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
                # Never mid-truncate voice_tag insertions — keep the full Library/delivery cue.
            turn_sfx = _collapse(str(line.get("sfx") or "")) if include_turn_sfx else ""

            if act and act.split()[0].lower() in (cid, name.lower()):
                act_clean = " ".join(act.split()[1:])
            else:
                act_clean = act
            if cid == "chloe" and act_clean and "eye" not in act_clean.lower():
                act_clean = (
                    act_clean.rstrip(".")
                    + "; keep exactly two eyes only, never four eyeballs"
                )

            staging_parts = []
            if vtag:
                staging_parts.append(vtag)
            if act_clean and act_clean != vtag:
                staging_parts.append(act_clean.rstrip("."))
            # Nested parentheses break format_vidu_prompt's turn parser.
            staging_str = ", ".join(staging_parts).replace(" (", ", ").replace("(", "").replace(")", "")

            lines_out.append(
                _format_dialogue_turn(
                    character=name,
                    text=text,
                    camera=cam,
                    staging=staging_str,
                    sfx=turn_sfx,
                    # Ref image/audio listed once in bind_line — not per turn.
                )
            )
        return lines_out

    # No cross-scene "same set" continuity lines — each Vidu job is independent.
    continuity = ""
    chloe_in_cast = any(str(c).lower() == "chloe" for c in (cast_ids or []))
    locks_line = ""  # Extra Locks: block retired — folded into merged Lock: para.
    pace_line = _PACE_LOCK_CLAUSE

    def _merged_lock_para(
        *,
        set_txt: str,
        prop_txt: str,
        pace_txt: str,
    ) -> str:
        """Single Lock: paragraph = set + prop stability + pace."""
        set_body = (set_txt or "").strip()
        set_body = re.sub(r"(?i)^(?:Lock|Set(?:\s*lock)?)\s*:\s*", "", set_body).strip()
        prop_body = (prop_txt or "").strip()
        pace_body = (pace_txt or "").strip()
        chunks: List[str] = []
        if set_body:
            chunks.append(set_body.rstrip("."))
        if prop_body:
            chunks.append(prop_body.rstrip("."))
        if pace_body:
            chunks.append(pace_body.rstrip("."))
        return "Lock: " + ". ".join(chunks) + "."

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
        include_behavior: bool = True,
        behavior_detail: str = "full",
        header_txt: str = "",
        set_lock_txt: str = "",
        prop_txt: str = "",
    ) -> str:
        sections: List[str] = []
        header = header_txt or (style_line if use_compact_style else STYLE_SHORT)
        sections.append(header)
        if bind_line:
            sections.append(bind_line)
        # Non-visual Character Library traits → acting cues (face/clothes from refs once above).
        # Never mid-string truncate with "…"; detail may drop whole optional craft fields.
        if include_behavior:
            behavior_line = _library_behavior_line(cast_ids, detail=behavior_detail)
            if behavior_line:
                sections.append(behavior_line)
        sections.append(
            _merged_lock_para(
                set_txt=set_lock_txt or set_lock,
                prop_txt=prop_txt if prop_txt is not None else _PROP_STABILITY_SHORT,
                pace_txt=pace_txt,
            )
        )
        if locks_txt:
            sections.append(locks_txt)
        if continuity_txt:
            sections.append(continuity_txt)
        if d_lines:
            # Single newlines between turns — denser than blank-line separated blocks.
            sections.append("Dialogue:\n" + "\n".join(d_lines))
        if action_txt:
            action_clean = _sanitize_screen_action(action_txt)
            action_clean = _ground_anatomy_and_motion(action_clean, kind="action")
            # Library gestures already live on the Cast behavior line — do not re-inject
            # (avoids duplicate bloat while keeping full untruncated behavior upstream).
            if "react" not in action_clean.lower() and "ground" not in action_clean.lower():
                action_clean = (
                    action_clean.rstrip(".")
                    + "; subtle grounded overlapping reactions; every hand attached to arm+torso."
                )
            if _COMPLICATED_PROP_RE.search(action_clean):
                stripped = _COMPLICATED_PROP_RE.sub("", action_clean)
                stripped = re.sub(r"\s{2,}", " ", stripped).strip(" ,.;")
                if len(stripped) < 12:
                    action_clean = (
                        "Clear faces; attached-arm gestures; body reactions carry the gag; "
                        "at most one simple fixed prop—no juggling/stacking/floating hands."
                    )
                else:
                    action_clean = (
                        stripped.rstrip(".")
                        + "; at most one simple fixed prop—no juggling or floating hands"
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
            if chloe_in_cast and "two eyes" not in action_clean.lower() and "2 eyes" not in action_clean.lower():
                action_clean = (
                    action_clean.rstrip(".")
                    + "; Chloe keeps exactly 2 eyes(never 4)."
                )
            sections.append(f"Action: {action_clean}")
        # Global Camera footer = clip-wide filming grammar only.
        # Scene/turn coverage stays in Dialogue [brackets]; aspect/framing via API.
        _ = camera_txt
        sections.append(f"Camera: {_CAMERA_GLOBAL_LINE}. Native spoken audio.")
        if sfx_txt:
            sections.append(f"SFX: {sfx_txt.rstrip('.')}.")
        return "\n\n".join(sections).strip()

    # Fit under Vidu hard cap without mid-string "…" truncation.
    # Prefer richest cast behavior; drop whole optional craft fields / sections if needed.
    include_turn_sfx = True
    include_voice_tag = True
    include_camera = True
    include_action = True
    include_behavior = True
    merge_gesture = True
    action_fit = action
    camera_fit = camera
    continuity_fit = continuity
    sfx_fit = sfx
    locks_fit = locks_line
    pace_fit = pace_line
    prop_fit = _PROP_STABILITY_SHORT
    use_compact_style = True
    # Lean cast behavior by default so set lock / camera / SFX keep room.
    behavior_detail = "core"
    header_fit = style_line
    set_lock_fit = set_lock
    hard_cap = min(int(max_chars or VIDU_PROMPT_MAX_CHARS), VIDU_PROMPT_MAX_CHARS)

    def _location_set_compact() -> str:
        # Budget compact still uses concrete nouns + this scene's framing — no "same as".
        compact_bible = (
            f"{location or 'plain suburban cartoon interior'}: warm neutral walls, "
            "matte floor, fixed seating cluster and console, cool window key light, "
            "0–1 fixed bg prop; no crowds/posters; no prop juggling"
        )
        return render_scene_set_lock(
            compact_bible,
            scene_id=scene_id,
            location=location,
            camera_cue=str(scene_data.get("camera_cue") or ""),
        )

    def _rebuild() -> str:
        d_lines = _build_dialogue_lines(
            include_camera=include_camera,
            include_action=include_action,
            include_voice_tag=include_voice_tag,
            include_turn_sfx=include_turn_sfx,
            merge_gesture=merge_gesture,
        )
        return assemble(
            d_lines,
            action_txt=action_fit,
            camera_txt=camera_fit,
            continuity_txt=continuity_fit,
            sfx_txt=sfx_fit,
            locks_txt=locks_fit,
            pace_txt=pace_fit,
            use_compact_style=use_compact_style,
            include_behavior=include_behavior,
            behavior_detail=behavior_detail,
            header_txt=header_fit,
            set_lock_txt=set_lock_fit,
            prop_txt=prop_fit,
        )

    prompt = _rebuild()

    # Omit whole optional sections only — never mid-cut strings.
    # General sections go first; per-line direction is the last thing to go.
    omit_steps = [
        "continuity",
        "locks",
        "voice_tag",
        "behavior_gesture",
        "header_compact",
        "scene_action",
        "pace",
        # Library gestures are already on the Cast behavior line.
        "lean_action",
        "scene_sfx",
        "prop_lean",
        "set_lock_compact",
        "behavior",
        "scene_camera",
        "turn_sfx",
        "turn_action",
        "turn_camera",
    ]
    for step in omit_steps:
        if len(prompt) <= hard_cap:
            break
        if step == "turn_sfx":
            include_turn_sfx = False
        elif step == "scene_sfx":
            sfx_fit = ""
        elif step == "pace":
            # Keep the lean no-dead-air clause inside Lock:.
            pace_fit = _PACE_LOCK_CLAUSE
        elif step == "prop_lean":
            prop_fit = "Prop lock: hands empty+attached; no cups; props fixed"
        elif step == "continuity":
            continuity_fit = ""
        elif step == "locks":
            locks_fit = ""
        elif step == "scene_action":
            action_fit = ""
        elif step == "scene_camera":
            camera_fit = "Brisk push-in, locked set"
        elif step == "turn_camera":
            include_camera = False
        elif step == "turn_action":
            include_action = False
        elif step == "lean_action":
            merge_gesture = False
        elif step == "voice_tag":
            include_voice_tag = False
        elif step == "behavior_gesture":
            behavior_detail = "gesture"
        elif step == "behavior":
            include_behavior = False
        elif step == "header_compact":
            header_fit = (
                f"{CARTOON_STYLE_LOCK} "
                "Exactly 2 hands+2 eyes/character(1 pupil/eye—never 4). "
                "Screens=matte/dim; no on-screen text."
            )
        elif step == "set_lock_compact":
            set_lock_fit = _location_set_compact()

        prompt = _rebuild()

    if len(prompt) > VIDU_PROMPT_MAX_CHARS:
        raise ValueError(
            f"Scene {scene_id} dialogue cannot fit in {VIDU_PROMPT_MAX_CHARS} chars "
            f"({len(prompt)} after trimming) — shorten the spoken lines."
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
