"""
Episode-wise plain-text archives under temp/episodes/<folder>/.

One combined .txt per generation, named after the episode title:
  EP_2026-Dec-03 - Gutter Ballad.txt
  EP_2026-Dec-03 - Gutter Ballad (2).txt
  ...

Each file flows:
  APPROVED PITCH → PROMPT → SCRIPT (complete Vidu prompts per scene only)
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from app.paths import TEMP_EPISODES_DIR, build_episode_folder_name, sanitize_episode_folder_name


def _scene_vidu_prompt(sc: Dict[str, Any]) -> str:
    """
    Return the complete prompt we send / would send to Vidu for this scene.
    Prefer stored source/vidu prompt when complete; otherwise rebuild from structured fields.
    """
    stored = str(sc.get("source_prompt") or sc.get("vidu_prompt") or "").strip()
    has_dialogue = any(
        str((d or {}).get("text") or "").strip() for d in (sc.get("dialogue") or [])
    )
    # Rebuild when missing, mid-truncated, or Dialogue absent from a structured scene.
    needs_rebuild = has_dialogue and (
        not stored
        or "…" in stored
        or ("dialogue:" not in stored.lower())
    )
    if needs_rebuild:
        try:
            from app.core.prompts import build_scene_prompt

            return build_scene_prompt(sc, prefer_source=False).strip()
        except Exception:
            return stored
    return stored


_LEGACY_SPLIT_FILES = (
    "pitches.txt",
    "approved_pitch.txt",
    "script.txt",
    "script_generation_prompt.txt",
)


def episode_temp_dir(ep: Any) -> str:
    folder = getattr(ep, "output_folder", None) or build_episode_folder_name(
        str(getattr(ep, "id", "") or "ep_unknown"),
        str(getattr(ep, "title", "") or "Untitled"),
    )
    path = os.path.join(TEMP_EPISODES_DIR, folder)
    os.makedirs(path, exist_ok=True)
    return path


def _episode_display_name(ep: Any, concept: Optional[Dict[str, Any]] = None) -> str:
    c = concept or getattr(ep, "selected_concept", None) or {}
    title = (
        str(getattr(ep, "title", "") or "").strip()
        or str(c.get("episode_name") or c.get("headline") or c.get("title") or "").strip()
        or str(getattr(ep, "id", "") or "Untitled Episode")
    )
    return sanitize_episode_folder_name(title) or "Untitled Episode"


def _next_archive_path(ep: Any, concept: Optional[Dict[str, Any]] = None) -> str:
    """
    Windows-style versioning:
      Name.txt
      Name (2).txt
      Name (3).txt
    """
    folder = episode_temp_dir(ep)
    base = _episode_display_name(ep, concept)
    candidate = os.path.join(folder, f"{base}.txt")
    if not os.path.exists(candidate):
        return candidate
    n = 2
    while True:
        candidate = os.path.join(folder, f"{base} ({n}).txt")
        if not os.path.exists(candidate):
            return candidate
        n += 1


def _write_txt(path: str, body: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(body.rstrip() + "\n")
    return path


def _cleanup_legacy_split_files(ep: Any) -> None:
    folder = episode_temp_dir(ep)
    for name in _LEGACY_SPLIT_FILES:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass


def _pitch_norm(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, (dict, list)):
        return json.dumps(val, sort_keys=True, ensure_ascii=False)
    return " ".join(str(val).split()).strip().lower()


def _pitch_first(*vals: Any) -> Any:
    for val in vals:
        if val is None or val == "" or val == [] or val == {}:
            continue
        return val
    return None


def _fmt_pitch(pitch: Dict[str, Any]) -> str:
    """
    Format approved-pitch fields used by Agent 1 / archive readers.
    Drop unused aliases (title/episode_name, premise/synopsis/conflict, etc.)
    when they only duplicate the canonical value.
    """
    lines: List[str] = []
    seen_norms: set = set()

    def _emit(label: str, val: Any) -> None:
        if val is None or val == "" or val == [] or val == {}:
            return
        norm = _pitch_norm(val)
        if norm and norm in seen_norms:
            return
        if norm:
            seen_norms.add(norm)
        if isinstance(val, (dict, list)):
            lines.append(f"{label}:")
            lines.append(json.dumps(val, indent=2, ensure_ascii=False))
        else:
            lines.append(f"{label}: {val}")

    # Metadata (always unique keys)
    for key, label in (
        ("id", "ID"),
        ("rank", "Rank"),
        ("consensus_score", "Consensus score"),
        ("sensitivity_flag", "Sensitivity"),
        ("run_date", "Run date"),
        ("tone", "Tone"),
    ):
        _emit(label, pitch.get(key))

    # Canonical story fields Agent 1 reads (aliases collapsed when identical).
    _emit("Headline", _pitch_first(pitch.get("headline"), pitch.get("title"), pitch.get("episode_name")))
    _emit(
        "Youth take",
        _pitch_first(pitch.get("youth_sentiment_summary"), pitch.get("cultural_hook")),
    )
    _emit(
        "Crash-out angle",
        _pitch_first(pitch.get("crash_out_angle"), pitch.get("premise"), pitch.get("conflict")),
    )
    _emit(
        "Comedy angle",
        _pitch_first(pitch.get("comedy_angle"), pitch.get("cultural_hook"), pitch.get("youth_sentiment_summary")),
    )
    _emit(
        "Storyline",
        _pitch_first(
            pitch.get("possible_storyline"),
            pitch.get("synopsis"),
            pitch.get("premise"),
            pitch.get("crash_out_angle"),
            pitch.get("conflict"),
        ),
    )
    _emit("Character involvement", pitch.get("character_involvement"))
    _emit("Episode potential", pitch.get("episode_potential"))
    _emit(
        "Merch hook",
        _pitch_first(
            pitch.get("proposed_merch_hook"),
            pitch.get("suggested_merch"),
            pitch.get("merch_punchline"),
            pitch.get("headline"),
            pitch.get("title"),
        ),
    )
    _emit("Characters involved", pitch.get("characters_involved"))
    _emit("Sources", _pitch_first(pitch.get("sources"), pitch.get("source_trends")))
    _emit("Score breakdown", pitch.get("score_breakdown"))

    return "\n".join(lines) if lines else "(empty pitch)"


def _fmt_script(script: Dict[str, Any]) -> str:
    """
    Archive the complete per-scene Vidu prompts only (same text sent to Vidu / shown
    in the Scriptwriter textarea). Structured field dumps are omitted as duplicates.
    """
    lines: List[str] = [
        f"Episode ID: {script.get('episode_id') or ''}",
        f"Title: {script.get('episode_title') or ''}",
        f"Location: {script.get('location') or ''}",
        f"Duration: {script.get('total_duration_sec') or script.get('estimated_duration_sec') or ''}s",
        f"Merch punchline: {script.get('merch_punchline_trigger') or ''}",
        f"Source: {script.get('source') or ''}",
        f"Script mode: {script.get('script_mode') or script.get('script_key') or ''}",
        "",
    ]
    for sc in script.get("scenes") or []:
        if not isinstance(sc, dict):
            continue
        sid = sc.get("scene_id")
        title = sc.get("title") or f"Scene {sid}"
        dur = sc.get("duration_sec")
        time_range = sc.get("time_range") or ""
        timing = f"{time_range} ({dur}s)" if dur is not None else (time_range or "")
        vidu_prompt = _scene_vidu_prompt(sc)
        lines.append(f"===== SCENE {sid}: {title} — {timing} — {len(vidu_prompt)} chars =====")
        lines.append(vidu_prompt or "(no Vidu prompt)")
        lines.append(f"===== END SCENE {sid} =====")
        lines.append("")
    return "\n".join(lines)


def build_script_generation_prompt_text(
    *,
    system_prompt: str,
    user_prompt: str,
    model: str = "",
    concept: Optional[Dict[str, Any]] = None,
) -> str:
    parts = [
        f"Model: {model or '(default)'}",
        "Response format: json_object",
        "",
    ]
    if concept:
        parts.append("--- Concept snapshot used to build user prompt ---")
        parts.append(
            json.dumps(
                {
                    "headline": concept.get("headline") or concept.get("title"),
                    "crash_out_angle": concept.get("crash_out_angle")
                    or concept.get("premise")
                    or concept.get("conflict"),
                    "proposed_merch_hook": concept.get("proposed_merch_hook")
                    or concept.get("suggested_merch")
                    or concept.get("merch_punchline"),
                    "youth_sentiment_summary": concept.get("youth_sentiment_summary")
                    or concept.get("cultural_hook"),
                    "sources": concept.get("sources"),
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        parts.append("")
    parts.extend(
        [
            "========== SYSTEM PROMPT ==========",
            (system_prompt or "").strip() or "(no system prompt)",
            "",
            "========== USER PROMPT ==========",
            (user_prompt or "").strip() or "(no user prompt)",
            "",
        ]
    )
    return "\n".join(parts)


def _reconstruct_prompts(ep: Any, concept: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    from app.agents.agent_1_scriptwriter import build_scriptwriter_system_prompt
    from app.config import config
    from app.core.personas import MAX_VIDU_SOUNDS, SCENE_COUNT, SCENE_DURATION_SEC

    c = dict(concept or getattr(ep, "selected_concept", None) or {})
    system, valid_ids = build_scriptwriter_system_prompt()
    headline = str(c.get("headline") or c.get("title") or getattr(ep, "title", "") or "").strip()
    angle = str(c.get("crash_out_angle") or c.get("premise") or c.get("conflict") or "").strip()
    merch_hook = str(
        c.get("proposed_merch_hook") or c.get("suggested_merch") or c.get("merch_punchline") or ""
    ).strip()
    youth_take = str(c.get("youth_sentiment_summary") or c.get("cultural_hook") or "").strip()
    character_involvement = str(c.get("character_involvement") or "").strip()
    comedy_angle = str(c.get("comedy_angle") or c.get("cultural_hook") or youth_take or "").strip()
    episode_potential = str(c.get("episode_potential") or "").strip()
    storyline = str(
        c.get("possible_storyline") or c.get("synopsis") or c.get("premise") or angle or ""
    ).strip()
    characters_involved_raw = c.get("characters_involved") or []
    if isinstance(characters_involved_raw, str):
        characters_involved = characters_involved_raw.strip()
    elif isinstance(characters_involved_raw, (list, tuple)):
        characters_involved = ", ".join(str(x).strip() for x in characters_involved_raw if str(x).strip())
    else:
        characters_involved = ""
    if not characters_involved:
        characters_involved = "gary, linda, chris, chloe"
    sources = c.get("sources") or {}
    valid_ids_str = ", ".join(valid_ids)
    user = (
        f"Write a full {SCENE_COUNT}-scene (~55 second) CRASH OUT episodic script based on this approved concept:\n\n"
        f"HEADLINE: {headline}\n"
        f"CRASH-OUT NARRATIVE ANGLE: {angle}\n"
        f"PROPOSED MERCH HOOK: {merch_hook}\n"
        f"YOUTH TAKE: {youth_take}\n"
        f"SOURCES: {sources}\n\n"
        f"CHARACTERS INVOLVED: {characters_involved}\n"
        f"CHARACTER INVOLVEMENT: {character_involvement}\n"
        f"COMEDY ANGLE: {comedy_angle}\n"
        f"EPISODE POTENTIAL: {episode_potential}\n"
        f"STORYLINE (beats in order): {storyline}\n\n"
        f"TIMING & SCENE DURATIONS: Exactly {SCENE_COUNT} scenes totaling ~55 seconds "
        f"(50–58s). Every scene: {SCENE_DURATION_SEC}s (~10s Vidu clip).\n"
        f"DIALOGUE LENGTH: Each spoken line 6-14 words (aim 8-12, never more than 16; hook line may be 16). "
        f"Prefer 3 lines per scene, or 4 very short ones (under 8 words). "
        f"Same speaker may talk more than once when funny.\n"
        f"VOICE LIMIT (ONLY HARD CAP): At most {MAX_VIDU_SOUNDS} unique speaking characters per scene "
        f"(Vidu max {MAX_VIDU_SOUNDS} audio references). Lead speaks in at least 3 scenes; "
        f"spread CHARACTERS INVOLVED ({characters_involved}) / cast ({valid_ids_str}); "
        f"no character silent for more than 2 scenes in a row.\n"
        f"CINEMATIC DIRECTING CUES & 2000-CHAR BUDGET: Keep scene_action under 260 chars, "
        f"scene camera_cue under 140, scene sfx under 100, and per-line cues short. "
        f"For EVERY dialogue turn, specify 'camera_cue', 'action', 'voice_tag', and 'sfx'.\n"
        f"MERCH HOOK: Plant the hook idea in Scenes 1-4; someone must say the key word "
        f"aloud by Scene 3; deliver the exact hook '{merch_hook}' as the Scene 5 joke twist "
        f"(no colon/label/definition; not a bare slogan). "
        f"The early key-word mention must build anticipation without revealing the complete merch punchline before Scene 5."
    )
    return {
        "system_prompt": system,
        "user_prompt": user,
        "model": (config.openai_model or "").strip(),
    }


def build_combined_archive_text(
    ep: Any,
    *,
    concept: Optional[Dict[str, Any]] = None,
    script: Optional[Dict[str, Any]] = None,
    system_prompt: str = "",
    user_prompt: str = "",
    model: str = "",
) -> str:
    pitch = dict(concept or getattr(ep, "selected_concept", None) or {})
    script_data = dict(script if script is not None else (getattr(ep, "script", None) or {}) or {})

    if not (system_prompt and user_prompt) and pitch:
        try:
            rebuilt = _reconstruct_prompts(ep, pitch)
            system_prompt = system_prompt or rebuilt["system_prompt"]
            user_prompt = user_prompt or rebuilt["user_prompt"]
            model = model or rebuilt["model"]
        except Exception:
            pass

    pitch_body = _fmt_pitch(pitch) if pitch else "(No approved pitch on this episode.)"
    prompt_body = (
        build_script_generation_prompt_text(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=model,
            concept=pitch or None,
        )
        if (system_prompt or user_prompt or pitch)
        else "(No script-generation prompt recorded yet.)"
    )
    script_body = _fmt_script(script_data) if script_data else "(No script on this episode.)"

    return "\n".join(
        [
            "=" * 80,
            "APPROVED PITCH",
            "=" * 80,
            "",
            pitch_body.strip(),
            "",
            "=" * 80,
            "PROMPT",
            "=" * 80,
            "",
            prompt_body.strip(),
            "",
            "=" * 80,
            "SCRIPT",
            "=" * 80,
            "",
            script_body.strip(),
            "",
        ]
    )


def write_episode_archive(
    ep: Any,
    *,
    concept: Optional[Dict[str, Any]] = None,
    script: Optional[Dict[str, Any]] = None,
    system_prompt: str = "",
    user_prompt: str = "",
    model: str = "",
) -> str:
    """
    Write one combined archive txt for this generation.
    New pitch/script runs for the same episode create Name (2).txt, Name (3).txt, ...
    """
    _cleanup_legacy_split_files(ep)
    pitch = concept if concept is not None else getattr(ep, "selected_concept", None)
    body = build_combined_archive_text(
        ep,
        concept=pitch,
        script=script,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=model,
    )
    path = _next_archive_path(ep, pitch if isinstance(pitch, dict) else None)
    return _write_txt(path, body)


# Back-compat aliases used by older call sites — all write the same versioned combined file.
def save_pitches(ep: Any, pitches: Optional[List[Dict[str, Any]]] = None) -> str:
    return write_episode_archive(ep)


def save_approved_pitch(ep: Any, pitch: Optional[Dict[str, Any]] = None) -> str:
    return write_episode_archive(ep, concept=pitch)


def save_script(ep: Any, script: Optional[Dict[str, Any]] = None) -> str:
    return write_episode_archive(ep, script=script)


def save_script_generation_prompt(
    ep: Any,
    *,
    system_prompt: str,
    user_prompt: str,
    model: str = "",
    concept: Optional[Dict[str, Any]] = None,
) -> str:
    return write_episode_archive(
        ep,
        concept=concept,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=model,
    )


def dump_episode_text_archive(
    ep: Any,
    *,
    system_prompt: str = "",
    user_prompt: str = "",
    model: str = "",
) -> Dict[str, str]:
    path = write_episode_archive(
        ep,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=model,
    )
    return {"archive": path}
