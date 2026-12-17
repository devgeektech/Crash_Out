"""
Compact Vidu Q4 Preview prompt builder.

Hard rule: final prompt text must be <= VIDU_PROMPT_MAX_CHARS (2000).
Build target: SCENE_PROMPT_TARGET_CHARS (1980) via compact layout — no mid-string truncation.
Reference PNGs carry visual identity — character bible blocks are stripped for API calls.
"""
from __future__ import annotations

import hashlib
import random
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.core.personas import (
    CARTOON_STYLE_LOCK,
    CHARACTERS,
    MAX_VIDU_SOUNDS,
    STYLE_SHORT,
    VIDU_PROMPT_MAX_CHARS,
    characters_in_scene,
    default_cast_id,
    get_visible_gesture_short,
    is_known_character,
)
from app.paths import HEIGHT_REF_PATH, HEIGHT_REF_SOURCE_PATH

# Tallest → shortest from assets/height-ref.png (Chris, Chloe, Gary, Linda lineup).
_HEIGHT_ORDER_TALLEST_FIRST: Tuple[str, ...] = ("gary", "chris", "linda", "chloe")


def height_ref_ready() -> bool:
    """True when a usable height-chart image exists for Vidu attachment."""
    import os

    if os.path.isfile(HEIGHT_REF_PATH) and os.path.getsize(HEIGHT_REF_PATH) > 1000:
        return True
    return os.path.isfile(HEIGHT_REF_SOURCE_PATH) and os.path.getsize(HEIGHT_REF_SOURCE_PATH) > 1000


def should_attach_height_ref(cast: Sequence[str] | None) -> bool:
    """Relative scale only matters when ≥2 known speakers share the clip."""
    ids = [str(c).lower().strip() for c in (cast or []) if str(c).lower().strip()]
    known = [c for c in ids if is_known_character(c)]
    return len(known) >= 2 and height_ref_ready()


def height_scale_phrase(cast: Sequence[str] | None) -> str:
    """Compact tallest>…>shortest for speakers present in this clip."""
    present = {str(c).lower().strip() for c in (cast or []) if str(c).lower().strip()}
    ordered = [cid for cid in _HEIGHT_ORDER_TALLEST_FIRST if cid in present]
    if len(ordered) < 2:
        # Unknown custom cast — still point at the chart without inventing order.
        return "keep relative heights from height chart"
    names: List[str] = []
    for cid in ordered:
        char = _get_char(cid)
        names.append(str(char.get("name") or (CHARACTERS.get(cid) or {}).get("name") or cid.capitalize()))
    return ">".join(names)


def height_ref_binding_chunk(image_index: int, cast: Sequence[str] | None = None) -> str:
    """Image-only binding — never pairs with reference_audio.

    Explicitly bans copying chart backdrop/ruler lines into the episode set.
    """
    scale = height_scale_phrase(cast)
    return (
        f"[@reference_image_{int(image_index)}]="
        f"Height chart({scale};scale/silhouette ONLY;ignore backdrop;no ruler/grid lines on walls)"
    )


def append_height_ref_binding(
    bind_line: str,
    *,
    cast: Sequence[str] | None,
    cast_image_count: int,
) -> str:
    """Append height-chart tag after face/clothes refs when the clip has ≥2 speakers."""
    if not should_attach_height_ref(cast):
        return bind_line or ""
    idx = max(1, int(cast_image_count) + 1)
    chunk = height_ref_binding_chunk(idx, cast)
    text = (bind_line or "").rstrip().rstrip(".")
    if re.search(r"(?i)Height chart", text):
        # Refresh index / scale phrase if a stale chart tag exists.
        refreshed = re.sub(
            r",?\s*\[@reference_image_\d+\]=Height chart\([^)]*\)\.?",
            "",
            text,
        ).rstrip(" ,.")
        text = refreshed
    if text.lower().startswith("refs"):
        return f"{text},{chunk}."
    if text:
        return f"{text},{chunk}."
    return f"Refs(face/clothes): {chunk}."


def ensure_height_ref_in_prompt(
    prompt: str,
    *,
    cast: Sequence[str] | None,
    cast_image_count: int,
) -> str:
    """Inject / refresh height-chart binding on send so stored prompts stay aligned."""
    text = (prompt or "").strip()
    if not text or not should_attach_height_ref(cast):
        return text
    chunk = height_ref_binding_chunk(max(1, int(cast_image_count) + 1), cast)
    if re.search(r"(?i)\[@reference_image_\d+\]=Height chart", text):
        return re.sub(
            r"\[@reference_image_\d+\]=Height chart\([^)]*\)",
            chunk[chunk.find("[") :],
            text,
            count=1,
        )
    m = re.search(r"(?im)^(Refs(?:\s*\(|:)[^\n]+)", text)
    if m:
        line = m.group(1).rstrip().rstrip(".")
        new_line = f"{line},{chunk}."
        return text[: m.start(1)] + new_line + text[m.end(1) :]
    # No Refs line — prepend a minimal one after the style header.
    parts = text.split("\n\n", 1)
    height_line = f"Refs(face/clothes): {chunk}."
    if len(parts) == 2:
        return parts[0] + "\n\n" + height_line + "\n\n" + parts[1]
    return height_line + "\n\n" + text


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
    """Resolve cast member without remapping unknown ids to Gary."""
    key = str(cid or "").lower().strip()
    if not key:
        return {}
    try:
        from app.studio.characters import find_character

        hit = find_character(key)
        if hit:
            return hit
    except Exception:
        pass
    if key in CHARACTERS and is_known_character(key):
        return CHARACTERS[key]
    return {"id": key, "name": key.capitalize()}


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


def _truncate(text: str, limit: int = 0, *, collapse: bool = True) -> str:
    """
    Collapse whitespace only — never mid-string truncate with "…" / [:N].
    `limit` ignored (call-site compat). Over-budget Vidu prompts omit whole sections.
    """
    del limit
    return _collapse(text) if collapse else (text or "")


# Episode set bible = concrete nouns (walls/floor/furniture/light/prop).
# Each Vidu job is independent — never say "same as scene N" / "identical every clip".
# Per-scene Set lock headings restate those nouns with a unique framing emphasis.
SET_LOCK_MIN_CHARS = 180
SET_LOCK_MAX_CHARS = 240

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

# Framing pool — episodes shuffle these so S1–S5 are not a fixed Wide→OTS ladder.
_SET_FRAME_POOL: Tuple[str, ...] = (
    "Wide establish; full set depth",
    "Medium; furniture in frame",
    "Left bias; key light in view",
    "Right bias; side set edge",
    "OTS push; set still readable",
    "Tight two-shot; faces clear",
    "Low angle; ceiling edge peek",
    "High angle; floor readable",
    "Profile cross; depth layers",
    "Doorway frame; set beyond",
    "Reaction insert then widen",
    "Center hold; soft push-in",
    "Over-shoulder reverse ready",
    "Corner angle; both walls lit",
    "Table-level; props readable",
)

# Clip-wide Camera footer pool (fallback when AI omits camera_footer).
_CAMERA_FOOTER_POOL: Tuple[str, ...] = (
    "Cut to speaker; listeners in frame; locked set; soft hold on punchline",
    "Two-shot hold; cut in on reaction; locked set; no whip",
    "OTS on speaker; reverse for reply; listeners readable; locked set",
    "Wide then push to faces; cut on laugh; locked set; no orbit",
    "Single on speaker; peek listeners; locked set; hold on beat",
    "Cross-cut speakers; shared two-shot bridges; locked set",
    "Profile then front; cut to listener nod; locked set; no hand-only",
    "Group three-shot; punch-in on line; locked set; no whip",
)


def _prompt_rng(*parts: Any) -> random.Random:
    """Stable per-episode / per-scene RNG so variety is deterministic but not cloned."""
    raw = "|".join(str(p or "") for p in parts)
    digest = hashlib.md5(raw.encode("utf-8")).hexdigest()
    return random.Random(int(digest[:16], 16))


def pick_scene_framing(*, scene_id: int = 1, variety_seed: str = "") -> str:
    """
    Pick a framing for this scene that differs across the episode and across episodes.

    Uses variety_seed (set bible / location / episode id) so every show does not
    stamp the same Wide→Medium→Left→Right→OTS ladder.
    """
    sid = max(int(scene_id or 1), 1)
    pool = list(_SET_FRAME_POOL)
    # Episode-level shuffle of the pool, then assign distinct slots to scenes 1–5.
    order = list(range(len(pool)))
    _prompt_rng(variety_seed, "frame-order").shuffle(order)
    pick = order[(sid - 1) % len(order)]
    return pool[pick]


def pick_camera_footer_fallback(*, scene_id: int = 1, variety_seed: str = "") -> str:
    """Varied Camera footer when the script omits camera_footer."""
    sid = max(int(scene_id or 1), 1)
    pool = list(_CAMERA_FOOTER_POOL)
    order = list(range(len(pool)))
    _prompt_rng(variety_seed, "cam-order").shuffle(order)
    return pool[order[(sid - 1) % len(order)]]


def _variety_seed_from_scene(scene_data: Optional[Dict[str, Any]]) -> str:
    sc = scene_data or {}
    return "|".join(
        [
            str(sc.get("episode_id") or ""),
            str(sc.get("set_bible") or sc.get("set_lock") or ""),
            str(sc.get("location") or ""),
            str(sc.get("title") or ""),
        ]
    )


def _strip_relative_set_language(text: str) -> str:
    """Remove cross-scene 'same/identical' phrasing Vidu cannot ground."""
    cleaned = _RELATIVE_SET_RE.sub("", text or "")
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s*([,;:—])\s*", r"\1 ", cleaned)
    cleaned = re.sub(r"(?:[,;:\s—|-]){2,}", "; ", cleaned)
    return cleaned.strip(" ,;:.—|-")


def _ban_ruled_wall_language(text: str) -> str:
    """Keep set walls solid/flat — strip ruled/notebook/height-chart line cues."""
    cleaned = text or ""
    cleaned = re.sub(
        r"(?i)\b(?:ruled|notebook|graph[- ]?paper|lined|ruler|height[- ]?chart)\s+"
        r"(?:walls?|backdrop|background|lines?|grid)\b",
        "solid flat walls",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i)\b(?:horizontal|grid|ruler)\s+lines?\s+(?:on\s+)?(?:the\s+)?walls?\b",
        "solid flat wall color",
        cleaned,
    )
    return cleaned


def _concrete_set_bible(location: str = "", seed: str = "") -> str:
    """Noun-heavy set description with no cross-clip relative language."""
    loc = _collapse(location) or "plain suburban cartoon interior"
    base = _strip_relative_set_language(_collapse(seed))
    base = re.sub(r"(?i)^set\s*lock\s*:\s*", "", base).strip()
    base = re.sub(r"(?i)\s*Framing(?:\s+now)?\s*:.*$", "", base).strip()
    base = _ban_ruled_wall_language(base)
    if (not base) or _VAGUE_SET_RE.search(base):
        return (
            f"{loc}: solid flat warm-neutral wall color (no ruled/grid/notebook lines), "
            "simple trim, matte floor boards, "
            "one seating cluster and one low console or table in fixed positions, "
            "a single window with cool key light from the left, "
            "at most one fixed background prop, empty of crowds/posters/readable lettering; "
            "no handheld prop juggling."
        )
    if len(base) >= SET_LOCK_MIN_CHARS:
        if not re.search(r"(?i)\b(?:solid|flat)\b.*\bwalls?\b|\bwalls?\b.*\b(?:solid|flat)\b", base):
            base = f"{base.rstrip('.')}; solid flat wall color with no ruled/grid lines"
        return base
    return (
        f"{base.rstrip('.')}; solid flat warm-neutral walls (no ruled/grid lines), "
        "matte floor, fixed furniture depth, "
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


def _fit_whole_clauses(text: str, *, max_chars: int) -> str:
    """
    Keep as many complete clauses as fit under max_chars.
    Never mid-string truncate — drop trailing whole clauses if needed.
    """
    raw = _collapse(text)
    if not raw or len(raw) <= max_chars:
        return raw
    clauses = [c.strip(" .,") for c in re.split(r"[;—]", raw) if c.strip(" .,")]
    kept: List[str] = []
    for clause in clauses:
        trial = "; ".join(kept + [clause])
        if len(trial) <= max_chars:
            kept.append(clause)
        elif not kept and len(clause) <= max_chars:
            kept.append(clause)
    return "; ".join(kept) if kept else ""


def render_scene_set_lock(
    bible: str,
    *,
    scene_id: int = 1,
    location: str = "",
    camera_cue: str = "",
    variety_seed: str = "",
) -> str:
    """
    Unique Set lock heading for one Vidu job.

    Restates concrete set nouns from the episode bible (so props/background stay
    consistent) but rotates clause order + framing so scenes 1–5 are not one
    static duplicated paragraph. Oversized bibles drop trailing whole clauses
    (never mid-string "…" cuts) so Lock stays inside the fixed ≤2000 structure.
    """
    concrete = normalize_set_lock(bible, location=location)
    clauses = [c.strip(" .,") for c in re.split(r"[;—]", concrete) if c.strip(" .,")]
    if len(clauses) >= 2:
        rot = (max(int(scene_id or 1), 1) - 1) % len(clauses)
        clauses = clauses[rot:] + clauses[:rot]
    body = "; ".join(clauses)
    # Leave room for "Framing now: …" inside Lock (short frame strings).
    framing_budget = 40
    body = _fit_whole_clauses(body, max_chars=max(120, SET_LOCK_MAX_CHARS - framing_budget))
    if not body:
        loc = _collapse(location) or "plain suburban cartoon interior"
        body = (
            f"{loc}: solid flat walls, matte floor, fixed furniture, cool key light, "
            "0-1 fixed bg prop"
        )
    seed = variety_seed or f"{location}|{bible}"
    framing = pick_scene_framing(scene_id=scene_id, variety_seed=seed)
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
    seed = _variety_seed_from_scene(sc)
    raw = str(
        sc.get("set_lock")
        or sc.get("set_bible")
        or sc.get("background_lock")
        or ""
    ).strip()
    # Already a per-scene heading (has Framing now) — keep unique wording,
    # but re-roll fixed legacy ladders so old scripts pick up episode variety.
    if raw and re.search(r"(?i)\bFraming\s+now\s*:", raw):
        cleaned = _strip_relative_set_language(_collapse(raw))
        cleaned = _ban_ruled_wall_language(cleaned)
        # Drop legacy "camera beat" clauses so Lock does not fight Dialogue / Camera footer.
        cleaned = re.sub(r"(?i);\s*camera beat\s*[:;]?\s*[^.;]*", "", cleaned)
        cleaned = re.sub(r"(?i)\bFraming\s+now\s*;", "Framing now:", cleaned)
        # Replace the stamped Wide→OTS ladder with a seed-varied framing.
        framing = pick_scene_framing(scene_id=scene_id, variety_seed=seed)
        if re.search(r"(?i)\bFraming\s+now\s*:", cleaned):
            cleaned = re.sub(
                r"(?i)\bFraming\s+now\s*:[^.]*\.?",
                f"Framing now: {framing}.",
                cleaned,
                count=1,
            )
        return cleaned.strip(" ,.;")
    bible = normalize_set_lock(
        str(sc.get("set_bible") or raw or ""),
        location=location,
        max_chars=max_chars,
    )
    return render_scene_set_lock(
        bible,
        scene_id=scene_id,
        location=location,
        camera_cue=str(sc.get("camera_cue") or ""),
        variety_seed=seed,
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
            variety_seed=_variety_seed_from_scene({**sc, "set_bible": bible, "location": loc}),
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
    """Ordered unique speaking cast from dialogue (capped for Vidu sounds limit).

    Unknown / deleted character ids are skipped so Refs never remaps them to Gary.
    """
    ordered: List[str] = []
    for line in scene_data.get("dialogue") or []:
        cid = str(line.get("character") or "").lower().strip()
        if not cid or cid in ordered:
            continue
        if not is_known_character(cid):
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
        if cid and cid not in ordered and is_known_character(cid):
            ordered.append(cid)
        if len(ordered) >= cap:
            break
    return ordered or [default_cast_id()]


def build_reference_bindings(
    cast: Sequence[str],
    *,
    voice_cast: Sequence[str] | None = None,
) -> Tuple[str, List[str], Dict[str, int]]:
    """
    Map cast order to Vidu [@reference_image_n] (+ optional [reference_audio_n]) tags.

    Script speakers only (≤3): `[@reference_image_n]+[reference_audio_n]=Name` so
    image slot n and audio slot n are the same character. Silent extras are omitted.
    Unknown / deleted ids are skipped (never remapped to another character).
    Returns (binding_line, cast_ids_in_order, audio_index_by_cid).
    """
    ordered: List[str] = []
    image_index: Dict[str, int] = {}
    for cid_raw in cast:
        cid = str(cid_raw or "").lower().strip()
        if not cid or cid in image_index or not is_known_character(cid):
            continue
        char_data = _get_char(cid)
        c_name = char_data.get("name") or (CHARACTERS.get(cid) or {}).get("name")
        if not c_name:
            continue
        # Indexes are 1-based positions in the *resolved* ordered list (after skips).
        ordered.append(cid)
        image_index[cid] = len(ordered)

    audio_index: Dict[str, int] = {}
    voice_ids = [
        str(c).lower().strip()
        for c in (voice_cast or [])
        if c and is_known_character(str(c).lower().strip())
    ]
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

    bind = f"Refs(face/clothes): {','.join(chunks)}."
    bind = append_height_ref_binding(
        bind, cast=ordered, cast_image_count=len(ordered)
    )
    return (
        bind,
        ordered,
        audio_index,
    )


_CLOTHING_RE = re.compile(
    r"\b("
    r"jackets?|(?:knit|cropped|lace|crochet|bolero)\s+shrugs?|coats?|hoodies?|blazers?|"
    r"cardigans?|scarves|hats?|new outfits?|outfits?|wardrobe|clothing|clothes|"
    r"polo|khakis?|leggings?|sneakers?|loafers?|hoodie|wearing|dressed\s+in"
    r")\b",
    re.IGNORECASE,
)
# Explicit outfit callouts that fight reference PNGs (even "unchanged").
_OUTFIT_LANGUAGE_RE = re.compile(
    r"(?i)\b(?:"
    r"outfit\s+unchanged|unchanged\s+outfit|same\s+outfit|keep(?:s|ing)?\s+(?:the\s+)?outfit|"
    r"no\s+wardrobe\s+change|wardrobe\s+(?:lock|unchanged)|clothes?\s+unchanged|"
    r"exact(?:ly)?\s+reference\s+outfits?"
    r")\b"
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
def _cast_id_set(cast: Sequence[str] | None = None) -> set[str]:
    return {str(c).lower().strip() for c in (cast or []) if str(c).lower().strip()}


def _prop_stability_line(cast: Sequence[str] | None = None) -> str:
    """Long Prop lock — Chloe phone / Gary watch clauses only when that cast member speaks."""
    ids = _cast_id_set(cast)
    parts = [
        "Prop lock: empty hands preferred (Linda never holds tumbler/cup/bottle/straw)",
        "exactly two hands attached to visible arms+torso (no floating/orphan/extra hands)",
    ]
    if "chloe" in ids:
        parts.append("Chloe phone stays fixed at chest")
    if "gary" in ids:
        parts.append("Gary watch stays on wrist")
    parts.append(
        "background props (podium, mic, chairs, shuttle, windows, furniture) stay fixed in place — "
        "no drifting, morphing, floating, swapping, or mid-clip prop invention"
    )
    return "; ".join(parts) + "."


def _prop_stability_short(cast: Sequence[str] | None = None) -> str:
    """Compact prop clause (merged into Lock: with Set + Pace).

    Keep "Prop lock"/"hands empty" language so send-time energize does not
    re-inject the long block. Chloe=2 eyes only when Chloe is in speaking cast.
    """
    ids = _cast_id_set(cast)
    base = (
        "Prop lock: hands empty+attached, no floating hands/cups/bottles; "
        "phone/watch/set props fixed—nothing morphs mid-clip"
    )
    if "chloe" in ids:
        return f"{base}; Chloe=2 eyes"
    return base


# Back-compat aliases (no cast context → omit Chloe-specific clauses).
_PROP_STABILITY_LINE = _prop_stability_line()
_PROP_STABILITY_SHORT = _prop_stability_short()
# Fallback Pace / Camera when older scripts omit AI fields.
_PACE_LOCK_CLAUSE = "Pace: continuous dialogue; no dead air"
# Aspect / framing come from the Vidu API (aspect_ratio), not this line.
# Prefer AI `camera_footer` per scene; this is fallback only.
_CAMERA_GLOBAL_LINE = "Cut to speaker; listeners in frame; locked set; no whip/orbit/hand-only"

# Fixed Vidu prompt style header — identical on every scene (compact for ≤2000).
# Ban height-chart ruler bleed: Vidu otherwise paints ruled lines onto set walls.
_STYLE_PROMPT_LINE = (
    f"{CARTOON_STYLE_LOCK} "
    "Exactly 2 hands+2 eyes/character(1 pupil/eye—never 4). "
    "No on-screen text; screens=matte/dim; lip-sync; minimal props. "
    "Solid flat walls—never ruled/height-chart lines."
)
_SFX_FALLBACK = "ambient room tone"


def _sanitize_simple_prop_lock(text: str, *, cast: Sequence[str] | None = None) -> str:
    """Keep AI prop_lock short and Vidu-safe (no complicated prop choreography)."""
    raw = _collapse(text)
    if not raw:
        return _prop_stability_short(cast)
    had_complicated = bool(_COMPLICATED_PROP_RE.search(raw))
    cleaned = _COMPLICATED_PROP_RE.sub("", raw)
    cleaned = _SLEEVE_WIPE_RE.sub("hands empty", cleaned)
    # Drop leftover cups/bottles plurals the base regex may miss.
    cleaned = re.sub(
        r"(?i)\b(?:tumblers?|cups?|bottles?|straws?|ring\s*lights?)\b",
        "",
        cleaned,
    )
    cleaned = re.sub(r"(?i)\b(?:juggle|juggling|stacking|orbiting|flying)\b", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    # Word-boundary connectors only — bare "and"/"with" used to eat the middle of
    # "hands" / "handles" → "h s" / "h les".
    cleaned = re.sub(
        r"(?:\s*(?:,|;|\band\b|\bwhile\b|\bwith\b|\bthen\b)\s*)+",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = cleaned.strip(" ,.;")
    safe_enough = bool(
        re.search(
            r"(?i)(?:empty hands|hands empty|hands? attached|props? fixed|stays fixed|0\s*[–\-]\s*1)",
            cleaned,
        )
    )
    if had_complicated and not safe_enough:
        return _prop_stability_short(cast)
    if len(cleaned) < 12:
        return _prop_stability_short(cast)
    body = re.sub(r"(?i)^(?:prop lock|props?)\s*:\s*", "", cleaned).strip()
    if "prop lock" not in body.lower():
        body = f"Prop lock: {body}"
    # Never mid-string truncate — keep full sanitized clause.
    return body


def _sanitize_pace_lock(text: str) -> str:
    raw = _collapse(text)
    if not raw:
        return _PACE_LOCK_CLAUSE
    body = re.sub(r"(?i)^pace\s*:\s*", "", raw).strip(" ,.;")
    if not body:
        return _PACE_LOCK_CLAUSE
    # Never mid-string truncate — keep full sanitized clause.
    return f"Pace: {body}"


def _sanitize_camera_footer(
    text: str,
    *,
    scene_id: int = 1,
    variety_seed: str = "",
) -> str:
    """AI clip-wide Camera footer — strip hand-only / whip / aspect noise."""
    raw = _collapse(text)
    fallback = pick_camera_footer_fallback(scene_id=scene_id, variety_seed=variety_seed)
    if not raw:
        return fallback
    body = re.sub(r"(?i)^camera\s*:\s*", "", raw).strip(" ,.;")
    body = re.sub(r"(?i)\bnative spoken audio\.?\s*$", "", body).strip(" ,.;")
    body = re.sub(r"(?i)\b9\s*:\s*16\b", "", body)
    body = re.sub(r"(?i)\bmedium upper[- ]body(?: framing)?\b", "", body)
    body = re.sub(r"\s{2,}", " ", body).strip(" ,.;")
    if _HAND_ONLY_CAMERA_RE.search(body) or _FLOATING_LIMB_RE.search(body):
        body = _SAFE_CAMERA_FALLBACK
    if not body or len(body) < 12:
        return fallback
    # Never mid-string truncate — keep full sanitized clause.
    return body


def resolve_prop_lock(scene_data: Dict[str, Any] | None, cast: Sequence[str] | None = None) -> str:
    sc = scene_data or {}
    cast_ids = list(cast) if cast is not None else ordered_cast_for_vidu(sc)
    return _sanitize_simple_prop_lock(str(sc.get("prop_lock") or ""), cast=cast_ids)


def resolve_pace_lock(scene_data: Dict[str, Any] | None) -> str:
    return _sanitize_pace_lock(str((scene_data or {}).get("pace") or ""))


def resolve_camera_footer(scene_data: Dict[str, Any] | None) -> str:
    sc = scene_data or {}
    try:
        sid = int(sc.get("scene_id") or 1)
    except (TypeError, ValueError):
        sid = 1
    return _sanitize_camera_footer(
        str(sc.get("camera_footer") or ""),
        scene_id=sid,
        variety_seed=_variety_seed_from_scene(sc),
    )


def _cast_behavior_mentions_cast(text: str, cast_ids: Sequence[str]) -> bool:
    """True if the AI line names at least one speaker from this clip's cast."""
    low = (text or "").lower()
    if not low:
        return False
    for cid in cast_ids or []:
        key = str(cid or "").lower().strip()
        if not key:
            continue
        ch = _get_char(key)
        name = str(ch.get("name") or key).lower().strip()
        if name and name in low:
            return True
        if key in low:
            return True
    return False


def _sanitize_ai_cast_behavior(
    text: str,
    *,
    cast_ids: Sequence[str],
    detail: str = "core",
) -> str:
    """
    AI Cast behavior line: non-visual only — strip wardrobe, props, and on-screen
    gestures (those belong in dialogue action). Oversized → "" → Library fallback.
    """
    del cast_ids  # reserved for future per-speaker grounding merges
    raw = _collapse(text)
    if not raw:
        return ""
    if _OUTFIT_LANGUAGE_RE.search(raw) or _CLOTHING_RE.search(raw):
        raw = _OUTFIT_LANGUAGE_RE.sub("", raw)
        raw = _CLOTHING_RE.sub("", raw)
        raw = re.sub(r"\s{2,}", " ", raw).strip(" ,;|")
    raw = _sanitize_cast_behavior_props(raw)
    try:
        from app.studio.characters import strip_visual_gesture_language

        raw = strip_visual_gesture_language(raw)
    except Exception:
        pass
    body = re.sub(r"(?i)^cast behavior\s*:\s*", "", raw).strip(" ,;|")
    body = re.sub(r"\s{2,}", " ", body).strip(" ,;|")
    # If stripping gestures left only names/separators, reject for Library fallback.
    name_stripped = re.sub(
        r"(?i)\b(?:gary|linda|chris|chloe)\b\s*:?",
        "",
        body,
    )
    name_stripped = re.sub(r"[\s|;,]+", "", name_stripped)
    if not body or len(body) < 12 or len(name_stripped) < 8:
        return ""
    # Keep the full non-visual line — never mid-string truncate / soft-cap with "…".
    # Vidu budget is enforced by whole-section omit in build_scene_prompt.
    _ = detail
    return f"Cast behavior: {body}"


# Prefer AI cast_behavior only when it fits the lean Vidu band; else Library line.
_CAST_BEHAVIOR_PREFER_MAX: Dict[str, int] = {
    "full": 220,
    "core": 200,
    "gesture": 150,
}


def resolve_cast_behavior(
    scene_data: Dict[str, Any] | None,
    cast: Sequence[str] | None = None,
    *,
    detail: str = "core",
) -> str:
    """
    Prefer AI `cast_behavior` when non-visual, names this clip's cast, and fits the
    lean band. Oversized AI is replaced by the lean Library line (never mid-truncated).
    """
    sc = scene_data or {}
    cast_ids = list(cast) if cast is not None else ordered_cast_for_vidu(sc)
    # Always build the lean Library line used when AI is missing/over-budget.
    library = _library_behavior_line(cast_ids, detail=detail) or _library_behavior_line(
        cast_ids, detail="gesture"
    )
    ai = _sanitize_ai_cast_behavior(
        str(sc.get("cast_behavior") or ""),
        cast_ids=cast_ids,
        detail=detail,
    )
    if ai and _cast_behavior_mentions_cast(ai, cast_ids):
        prefer_max = _CAST_BEHAVIOR_PREFER_MAX.get(detail, 160)
        if len(ai) <= prefer_max:
            return ai
        return library or ai
    return library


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

# Glitchy / multi-joint choreography → energetic but Vidu-stable beats.
_GLITCHY_GESTURE_REWRITES: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\baccordion[- ]?(?:hand|palms?|ing)?\b(?:\s+chopping)?"), "open hands near chest"),
    (re.compile(r"(?i)\bhands?\s+accordion\b"), "open hands near chest"),
    (re.compile(r"(?i)\bexpand(?:ing|/ ?contract(?:ing)?)?\s+palms?\b"), "open hands near chest"),
    (re.compile(r"(?i)\b(?:soft\s+)?nod\s+snaps?\s+to\s+jaw[- ]?clench\b"), "firm nod; jaw set"),
    (re.compile(r"(?i)\bsoft\s+nod\s+snaps?\s*(?:shut)?\b"), "firm nod"),
    (re.compile(r"(?i)\bviolent\s+jaw[- ]?clench\b"), "jaw set"),
    (re.compile(r"(?i)\bjaw[- ]?clench(?:es|ed|ing)?\b"), "jaw set"),
    (re.compile(
        r"(?i)\bpause[- ]?finger\b(?:\s+(?:silences?|halts?|holds?|freezes?|lowers?|rises?|raises?)(?:\s+\w+)?)?"
    ), "one finger up"),
    # Cleanup partial rewrites left from earlier passes.
    (re.compile(r"(?i)\bone finger up\s+(?:lowers?|rises?|raises?|halts?|holds?|silences?)\b"), "one finger up"),
    (re.compile(r"(?i)\bopen hands near chest\s+fold\s+inward\b"), "open hands near chest"),
    (re.compile(r"(?i)\bfold(?:s|ing)?\s+inward\b"), "hands stay near chest"),
    (re.compile(r"(?i)\bsmile\s+(?:flips?|turns?)\s+(?:to\s+)?icy\b"), "sharp smile"),
    (re.compile(r"(?i)\bsnaps?\s+to\s+icy\s+(?:glare|smile)\b"), "sharp smile"),
    (re.compile(r"(?i)\bsugary\s+(?:influencer\s+)?smile\s+flips?\s+icy\b"), "sharp smile"),
    (re.compile(r"(?i)\bpalms\s+press(?:\s+flat)?\s+to\s+sternum\b"), "palms on chest"),
    (re.compile(r"(?i)\baccordion[- ]?palms?\b"), "open hands near chest"),
    (re.compile(r"(?i)\bchopping\b"), "small hand beat"),
    (re.compile(r"(?i)\bthrash(?:ing|y)?\b"), "small reaction"),
    (re.compile(r"(?i)\bfrantic\b"), "quick"),
)


def _vidu_safe_energetic_gesture(text: str, *, max_clauses: int = 2) -> str:
    """
    Keep gestures punchy/energetic but strip multi-joint glitch bait.
    Caps to max_clauses so each turn is one clear beat (+ optional face cue).
    """
    raw = _collapse(text)
    if not raw:
        return ""
    out = raw
    for pattern, repl in _GLITCHY_GESTURE_REWRITES:
        out = pattern.sub(repl, out)
    out = re.sub(r"\s*;\s*;+", "; ", out)
    out = re.sub(r"\s{2,}", " ", out).strip(" ,.;")
    clauses: List[str] = []
    seen: set[str] = set()
    for clause in re.split(r"\s*;\s*", out):
        key = clause.lower().strip(" .,")
        if not key or key in seen:
            continue
        seen.add(key)
        clauses.append(clause.strip(" .,"))
        if len(clauses) >= max_clauses:
            break
    return "; ".join(clauses)


_ANATOMY_MOTION_LOCK = (
    "Anatomy/motion: every hand stays attached to a visible arm+torso "
    "(no floating/orphan hands, no hand-only overlays on mouse/controller/keyboard); "
    "grounded natural sitcom motion — subtle overlapping reactions, "
    "not twitchy thrashing or spin gags."
)

# Safe camera rewrite when a cue fixates on isolated hands (preserve beat, not force MU).
_SAFE_CAMERA_FALLBACK = (
    "Hold on the speaker with set visible; arms attached; no hand-only inserts."
)


def _ground_anatomy_and_motion(text: str, *, kind: str = "action") -> str:
    """Rewrite hand-only framing and thrashy motion that cause Vidu limb overlays."""
    raw = _collapse(text)
    if not raw:
        return ""
    if kind == "camera" and _HAND_ONLY_CAMERA_RE.search(raw):
        return _SAFE_CAMERA_FALLBACK
    if _FLOATING_LIMB_RE.search(raw) or _HAND_ONLY_CAMERA_RE.search(raw):
        if kind == "camera":
            return _SAFE_CAMERA_FALLBACK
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
    # Face/clothes come from reference PNGs only — never narrate wardrobe in the prompt.
    if _OUTFIT_LANGUAGE_RE.search(raw) or _CLOTHING_RE.search(raw):
        if kind == "camera":
            return "Hold on the speaker."
        return "small attached-arm gesture"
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
        return _vidu_safe_energetic_gesture(grounded, max_clauses=2)
    grounded = _ground_anatomy_and_motion(raw, kind=kind)
    if kind == "action":
        return _vidu_safe_energetic_gesture(grounded, max_clauses=2)
    return grounded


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
    # Infer speaking cast from prompt text for Chloe/Gary-conditional prop clauses.
    regen_cast: List[str] = []
    for cid in ("gary", "linda", "chris", "chloe"):
        if re.search(rf"(?i)\b{cid}\b", text):
            regen_cast.append(cid)
    if not has_prop_lock:
        for lock in (
            _prop_stability_line(regen_cast),
            _prop_stability_short(regen_cast),
        ):
            candidate = re.sub(
                r"(?im)^((?:Lock|Set(?:\s*lock)?)\s*:.*)$",
                lambda m, lock=lock: m.group(1).rstrip(".") + ". " + lock,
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
    # Strengthen Chloe eye lock only when Chloe is actually in this clip.
    if "chloe" in regen_cast and not re.search(
        r"(?i)chloe[^\n]{0,80}(?:exactly two eyes|never four eyes|Chloe=2 eyes)", text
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
        "[Hold on the speaker; arms attached; set stays in frame.]",
        text,
    )
    text = re.sub(
        r"(?i)Brisk tilt from \w+(?:'s)? hands to ([^.]+)\.",
        r"Brisk tilt from the player to \1.",
        text,
    )
    text = re.sub(
        r"(?i)\bfloats? (?:her|his|their) hands?(?:\s+\w+){0,2}\b",
        "gestures lightly with both hands attached",
        text,
    )
    text = re.sub(
        r"(?i)\[Quick pan following the spin\.\]",
        "[Quick cut to the reacting speaker; set stays locked.]",
        text,
    )
    text = re.sub(
        r"(?i)\bChris's twitching shoulders\b",
        "Chris's subtle shoulder settle",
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
        "minimal props (0–1 fixed background prop); grounded natural sitcom motion.\n"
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
    cast_for_prop = ordered_cast_for_vidu(scene_data or {}) if scene_data else []
    prop_ai = resolve_prop_lock(scene_data, cast=cast_for_prop)
    pace_ai = resolve_pace_lock(scene_data)
    lock_line = f"Lock: {set_lock}. {prop_ai}. {pace_ai}."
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
        # Drop leftover Action: blocks and outfit callouts from legacy headers.
        style_scene = re.sub(r"(?im)^\s*Action\s*:.*$", "", style_scene).strip()
        style_scene = _OUTFIT_LANGUAGE_RE.sub("", style_scene)
        style_scene = re.sub(r"\s{2,}", " ", style_scene).strip()
        if style_scene:
            sections.append(style_scene)
    if refs:
        sections.append(refs)
    # Intentionally skip top-level Action: — redundant with Dialogue gestures + Cast behavior.
    _ = action
    if dialogue_block:
        sections.append(dialogue_block)
    # Preserve AI Camera footer from the stored prompt when present.
    if camera or "native spoken audio" in text.lower() or dialogue_block:
        footer = _sanitize_camera_footer(camera, variety_seed=refs or style_scene or "")
        sections.append(f"Camera: {footer}. Native spoken audio.")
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

    Fixed structure on EVERY scene (no omitted sections, no mid-string truncation):
      Style → Refs → Cast behavior → Lock → Dialogue → Camera → SFX
    Content is kept lean by default so the full shape fits ≤2000.
    Raises ValueError if spoken dialogue still cannot fit — never restructures.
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
    # scene camera_cue feeds Dialogue brackets via per-line cues; clip footer is AI camera_footer.
    _ = _simplify_staging(str(scene_data.get("camera_cue") or ""), kind="camera")
    sfx = _collapse(str(scene_data.get("sfx") or ""))
    dialogue = scene_data.get("dialogue") or []

    # scene_action is Dialogue Review only — never emitted to Vidu (gestures live
    # in Dialogue staging + Cast behavior).
    _ = action

    def _build_dialogue_lines() -> List[str]:
        """Fixed per-turn shape: [camera] Name: (voice, action) \"text\" [SFX:]."""
        lines_out: List[str] = []
        for line in dialogue:
            cid = str(line.get("character", "gary")).lower()
            char_data = _get_char(cid)
            name = char_data.get("name") or (CHARACTERS.get(cid) or {}).get("name") or cid.capitalize()
            text = _collapse(str(line.get("text", "")))
            if not text:
                continue

            cam = _simplify_staging(str(line.get("camera_cue") or ""), kind="camera")
            act = _simplify_staging(
                str(line.get("action") or line.get("vidu_action") or ""),
                kind="action",
            )
            # Empty/weak staging → one Vidu-safe library beat (do not stack extra clauses).
            if not act:
                act = _simplify_staging(_library_gesture(cid), kind="action")
            else:
                generic_act = (
                    "small gesture",
                    "small attached-arm gesture",
                    "small gesture, outfit unchanged",
                    "outfit unchanged",
                    "reacts",
                )
                if act.lower().strip(" .,") in generic_act:
                    act = _simplify_staging(_library_gesture(cid), kind="action")
            act = _vidu_safe_energetic_gesture(act, max_clauses=2)
            act = re.sub(
                r"(?i)(palms(?:\s+press\s+flat\s+to\s+sternum|\s+on\s+chest))"
                r"(?:[\s,;]+palms(?:\s+press\s+flat\s+to\s+sternum|\s+on\s+chest))+",
                r"\1",
                act,
            )

            vtag = _collapse(str(line.get("voice_tag") or line.get("emotion") or ""))
            lib_tag = _library_voice_tag(cid)
            generic_tags = (
                "rapid brisk energetic",
                "rapid brisk energetic, lips sync",
                "lips sync",
                "energetic",
            )
            if (not vtag) or vtag.lower().strip() in generic_tags:
                vtag = lib_tag
            else:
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
                "deadpan", "monotone", "flat",
            )
            has_energy = any(m in vtag.lower() for m in energetic_markers)
            if vtag and not has_energy:
                vtag = f"rapid brisk energetic, {vtag}"
            elif not vtag:
                vtag = lib_tag or "rapid brisk energetic, lips sync"

            turn_sfx = _collapse(str(line.get("sfx") or ""))

            if act and act.split()[0].lower() in (cid, name.lower()):
                act_clean = " ".join(act.split()[1:])
            else:
                act_clean = act
            if cid == "chloe" and act_clean and "eye" not in act_clean.lower():
                act_clean = act_clean.rstrip(".") + "; two eyes only"

            staging_parts = []
            if vtag:
                staging_parts.append(vtag)
            if act_clean and act_clean != vtag:
                staging_parts.append(act_clean.rstrip("."))
            staging_str = ", ".join(staging_parts).replace(" (", ", ").replace("(", "").replace(")", "")

            lines_out.append(
                _format_dialogue_turn(
                    character=name,
                    text=text,
                    camera=cam,
                    staging=staging_str,
                    sfx=turn_sfx,
                )
            )
        return lines_out

    # Prop / Pace / Camera footer: AI scene fields with safe fallbacks (full clauses).
    pace_line = resolve_pace_lock(scene_data)
    prop_for_cast = resolve_prop_lock(scene_data, cast=cast_ids)
    camera_footer = resolve_camera_footer(scene_data)
    # Cast behavior: always present, same lean non-visual detail on every scene.
    behavior_line = resolve_cast_behavior(scene_data, cast_ids, detail="core")
    if not behavior_line:
        behavior_line = resolve_cast_behavior({}, cast_ids, detail="gesture")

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

    def assemble(d_lines: List[str]) -> str:
        """
        Fixed section order for every scene — never omit / never restructure:
        Style, Refs, Cast behavior, Lock, Dialogue, Camera, SFX.
        """
        footer = (camera_footer or "").strip()
        if not footer:
            footer = pick_camera_footer_fallback(
                scene_id=int(scene_data.get("scene_id") or 1),
                variety_seed=_variety_seed_from_scene(scene_data),
            )
        footer = re.sub(r"(?i)^camera\s*:\s*", "", footer).strip(" .")
        footer = re.sub(r"(?i)\bnative spoken audio\.?\s*$", "", footer).strip(" .")
        sfx_body = (sfx or "").strip() or _SFX_FALLBACK
        sections = [
            _STYLE_PROMPT_LINE,
            bind_line or "Refs(face/clothes): (missing cast refs)",
            behavior_line or "Cast behavior: (cast delivery from Character Library)",
            _merged_lock_para(
                set_txt=set_lock,
                prop_txt=prop_for_cast,
                pace_txt=pace_line,
            ),
            "Dialogue:\n" + ("\n".join(d_lines) if d_lines else "(no dialogue)"),
            f"Camera: {footer}. Native spoken audio.",
            f"SFX: {sfx_body.rstrip('.')}.",
        ]
        return "\n\n".join(sections).strip()

    prompt = assemble(_build_dialogue_lines())
    # Soft target (max_chars, usually 1980) is aspirational via lean defaults above.
    # Hard ceiling is always VIDU_PROMPT_MAX_CHARS (2000) — never restructure to fit.
    _ = max_chars
    if len(prompt) > VIDU_PROMPT_MAX_CHARS:
        raise ValueError(
            f"Scene {scene_id} fixed-structure prompt is {len(prompt)} chars "
            f"(limit {VIDU_PROMPT_MAX_CHARS}) — shorten spoken lines / set_lock / "
            f"cast_behavior; sections are never omitted or mid-truncated."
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
