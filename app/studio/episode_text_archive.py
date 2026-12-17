"""
Local-only episode debug archives under temp/episodes/ (gitignored).

Single format — one folder + one file per episode, matching the Studio UI folder:
  temp/episodes/<output_folder or ep_<id>_<UI Title>/<UI Title>.txt

Each write OVERWRITES that file (no Name (2).txt versioning). Sibling folders for
the same episode id are pruned so title renames cannot leave duplicates.

File body:
  APPROVED PITCH → PROMPT → SCRIPT (complete Vidu prompts per scene only)
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from typing import Any, Dict, List, Optional

from app.paths import TEMP_EPISODES_DIR, build_episode_folder_name, sanitize_episode_folder_name

logger = logging.getLogger(__name__)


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


def _episode_id(ep: Any) -> str:
    return str(getattr(ep, "id", "") or "").strip() or "ep_unknown"


def _canonical_folder_name(ep: Any) -> str:
    """Same folder naming as Studio outputs / UI (prefer ep.output_folder)."""
    claimed = str(getattr(ep, "output_folder", None) or "").strip()
    if claimed:
        return claimed
    return build_episode_folder_name(
        _episode_id(ep),
        str(getattr(ep, "title", "") or "Untitled"),
    )


def episode_temp_dir(ep: Any) -> str:
    folder = _canonical_folder_name(ep)
    path = os.path.join(TEMP_EPISODES_DIR, folder)
    os.makedirs(path, exist_ok=True)
    _prune_sibling_temp_dirs(_episode_id(ep), keep_folder=folder)
    return path


def _episode_display_name(ep: Any, concept: Optional[Dict[str, Any]] = None) -> str:
    """Prefer the UI episode title; fall back to approved pitch name."""
    c = concept or getattr(ep, "selected_concept", None) or {}
    title = (
        str(getattr(ep, "title", "") or "").strip()
        or str(c.get("episode_name") or c.get("headline") or c.get("title") or "").strip()
        or _episode_id(ep)
    )
    return sanitize_episode_folder_name(title) or "Untitled Episode"


def _archive_path(ep: Any, concept: Optional[Dict[str, Any]] = None) -> str:
    """Single debug file path — always overwritten (no (2)/(3) copies)."""
    folder = episode_temp_dir(ep)
    base = _episode_display_name(ep, concept)
    return os.path.join(folder, f"{base}.txt")


def _prune_sibling_temp_dirs(episode_id: str, *, keep_folder: str) -> None:
    """Remove other temp/episodes/ep_<id>_* dirs left behind by title renames."""
    eid = (episode_id or "").strip()
    if not eid or eid == "ep_unknown":
        return
    prefix = f"{eid}_"
    keep = (keep_folder or "").strip()
    try:
        os.makedirs(TEMP_EPISODES_DIR, exist_ok=True)
        for name in os.listdir(TEMP_EPISODES_DIR):
            if name == keep:
                continue
            if name != eid and not name.startswith(prefix):
                continue
            path = os.path.join(TEMP_EPISODES_DIR, name)
            if not os.path.isdir(path):
                continue
            try:
                shutil.rmtree(path)
                logger.info("Pruned stale debug archive folder: %s", name)
            except OSError as exc:
                logger.warning("Could not prune stale debug folder %s: %s", name, exc)
    except OSError:
        pass


def _write_txt(path: str, body: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # Drop leftover Name (2).txt style debug copies in this folder.
    folder = os.path.dirname(path)
    keep_name = os.path.basename(path)
    try:
        for name in os.listdir(folder):
            if name == keep_name:
                continue
            if name.lower().endswith(".txt"):
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass
    except OSError:
        pass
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

    # Canonical Agent 0 / Agent 1 pitch-card fields.
    episode_name = _pitch_first(pitch.get("episode_name"), pitch.get("headline"), pitch.get("title"))
    _emit("Episode name", episode_name)
    _emit(
        "Comedy angle",
        _pitch_first(
            pitch.get("comedy_angle"),
            pitch.get("youth_sentiment_summary"),
            pitch.get("cultural_hook"),
        ),
    )
    _emit(
        "Storyline",
        _pitch_first(
            pitch.get("possible_storyline"),
            pitch.get("crash_out_angle"),
            pitch.get("premise"),
            pitch.get("synopsis"),
            pitch.get("conflict"),
        ),
    )
    _emit("Character involvement", pitch.get("character_involvement"))
    _emit("Episode potential", pitch.get("episode_potential"))
    # Merch == episode name by rule; emit explicitly even when identical.
    merch = _pitch_first(
        pitch.get("merch_punchline"),
        pitch.get("episode_name"),
        pitch.get("proposed_merch_hook"),
        pitch.get("suggested_merch"),
        episode_name,
    )
    if merch:
        lines.append(f"Merch punchline: {merch}")
        if _pitch_norm(merch):
            seen_norms.add(_pitch_norm(merch))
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
    episode_name = str(
        c.get("episode_name")
        or c.get("headline")
        or c.get("title")
        or getattr(ep, "title", "")
        or ""
    ).strip()
    # Merch punchline must equal episode name (Agent 0 card rule).
    merch_hook = episode_name
    character_involvement = str(c.get("character_involvement") or "").strip()
    comedy_angle = str(
        c.get("comedy_angle") or c.get("youth_sentiment_summary") or c.get("cultural_hook") or ""
    ).strip()
    episode_potential = str(c.get("episode_potential") or "").strip()
    possible_storyline = str(
        c.get("possible_storyline")
        or c.get("crash_out_angle")
        or c.get("premise")
        or c.get("synopsis")
        or ""
    ).strip()
    sources = c.get("sources") if isinstance(c.get("sources"), dict) else {}
    mainstream = list(sources.get("mainstream") or [])[:6]
    youth_social = list(sources.get("youth_social") or [])[:6]
    sources_line = (
        f"mainstream={', '.join(str(x) for x in mainstream) or '—'}; "
        f"youth_social={', '.join(str(x) for x in youth_social) or '—'}"
    )
    valid_ids_str = ", ".join(valid_ids)
    user = (
        f"Write {SCENE_COUNT}×{SCENE_DURATION_SEC}s CRASH OUT script JSON from this approved pitch card.\n"
        f"EPISODE NAME: {episode_name}\n"
        f"MERCH PUNCHLINE (exact — copy into merch_punchline_trigger verbatim): {merch_hook}\n"
        f"EPISODE POTENTIAL: {episode_potential}\n"
        f"CHARACTER INVOLVEMENT: {character_involvement}\n"
        f"POSSIBLE STORYLINE: {possible_storyline}\n"
        f"COMEDY ANGLE: {comedy_angle}\n"
        f"SOURCES: {sources_line}\n"
        f"FULL CAST REQUIRED ON SCREEN: {valid_ids_str}\n"
        f"Rules: stay faithful to the pitch card; ≤{MAX_VIDU_SOUNDS} speakers/scene; "
        f"exact MERCH PUNCHLINE in S5; CAST IDs: {valid_ids_str}."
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
    Write/overwrite the single local debug archive for this episode (UI folder).
    Not used in production packaging — temp/ is gitignored.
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
    path = _archive_path(ep, pitch if isinstance(pitch, dict) else None)
    return _write_txt(path, body)


# Back-compat aliases — all overwrite the same single debug file.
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
