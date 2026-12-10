"""
Agent 0 pitch-card schema (Gate 1 format) + concept adapter.
"""
from __future__ import annotations

import re
import time
from datetime import date
from typing import Any, Dict, List, Optional


SENSITIVITY_SAFE = "SAFE"
SENSITIVITY_REVIEW = "SENSITIVE_REVIEW"

# Hoodie-printable episode name / merch (must match script QA + Agent 0 prompt).
EPISODE_NAME_MAX_CHARS = 48
EPISODE_NAME_MAX_WORDS = 6
# Script QA allows slightly more headroom; normalize stays at the hoodie target.
MERCH_QA_MAX_CHARS = 60
MERCH_QA_MAX_WORDS = 8


def today_run_date() -> str:
    return date.today().isoformat()


def empty_pitch_run(*, run_date: Optional[str] = None, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {
        "run_date": run_date or today_run_date(),
        "pitches": [],
        "meta": meta or {},
        "generated_at": time.time(),
    }


def clamp_hoodie_title(text: str, *, fallback: str = "Crash Out") -> str:
    """
    Force a short hoodie-printable punchline: ≤6 words, ≤48 chars.
    Prefer keeping leading words (title case preserved as given).
    """
    raw = re.sub(r"\s+", " ", str(text or "").strip())
    if not raw:
        return fallback
    # Drop sentence-y tails after em-dash / colon / period.
    raw = re.split(r"[.:;|—–]", raw, maxsplit=1)[0].strip() or raw
    words = re.findall(r"[A-Za-z0-9']+", raw)
    if not words:
        return fallback[:EPISODE_NAME_MAX_CHARS]
    kept = words[:EPISODE_NAME_MAX_WORDS]
    # Rebuild from original casing where possible.
    out_parts: List[str] = []
    cursor = raw
    for w in kept:
        m = re.search(re.escape(w), cursor, flags=re.IGNORECASE)
        if m:
            out_parts.append(cursor[m.start() : m.end()])
            cursor = cursor[m.end() :]
        else:
            out_parts.append(w)
    out = " ".join(out_parts).strip()
    if len(out) > EPISODE_NAME_MAX_CHARS:
        # Trim to char budget on word boundaries.
        trimmed: List[str] = []
        for part in out.split():
            trial = (" ".join(trimmed + [part])).strip()
            if len(trial) > EPISODE_NAME_MAX_CHARS:
                break
            trimmed.append(part)
        out = " ".join(trimmed).strip() or out[:EPISODE_NAME_MAX_CHARS].rstrip()
    return out or fallback[:EPISODE_NAME_MAX_CHARS]


def normalize_pitch(raw: Dict[str, Any], *, rank: int, run_date: str) -> Dict[str, Any]:
    sources = raw.get("sources") if isinstance(raw.get("sources"), dict) else {}
    mainstream = _str_list(sources.get("mainstream"))
    youth = _str_list(sources.get("youth_social"))
    flag = str(raw.get("sensitivity_flag") or SENSITIVITY_SAFE).strip().upper()
    if flag not in {SENSITIVITY_SAFE, SENSITIVITY_REVIEW}:
        flag = SENSITIVITY_SAFE
    try:
        score = float(raw.get("consensus_score") or raw.get("friction_score") or 0)
    except (TypeError, ValueError):
        score = 0.0
    score = max(1.0, min(10.0, score)) if score else 1.0

    # Episode name is the canonical title; merch punchline must match it.
    episode_name = clamp_hoodie_title(
        str(raw.get("episode_name") or raw.get("headline") or raw.get("title") or f"Pitch {rank}"),
        fallback=f"Pitch {rank}",
    )
    merch = episode_name  # merch punchline == episode name

    # Accept legacy keys on input only; emit canonical fields.
    storyline = str(
        raw.get("possible_storyline")
        or raw.get("crash_out_angle")
        or raw.get("premise")
        or ""
    ).strip()
    comedy = str(
        raw.get("comedy_angle")
        or raw.get("youth_sentiment_summary")
        or raw.get("cultural_hook")
        or ""
    ).strip()
    potential = str(raw.get("episode_potential") or "").strip()
    characters = str(
        raw.get("character_involvement")
        or raw.get("characters_blurb")
        or ""
    ).strip()

    out = {
        "rank": int(raw.get("rank") or rank),
        "episode_name": episode_name,
        # headline kept — templates / history / dedup still read it
        "headline": episode_name,
        "merch_punchline": merch,
        "episode_potential": potential,
        "character_involvement": characters,
        "possible_storyline": storyline,
        "comedy_angle": comedy,
        "consensus_score": round(score, 1),
        "sources": {
            "mainstream": mainstream[:6],
            "youth_social": youth[:6],
        },
        "sensitivity_flag": flag,
        "run_date": run_date,
        "score_breakdown": raw.get("score_breakdown") if isinstance(raw.get("score_breakdown"), dict) else {},
        "cluster_id": raw.get("cluster_id"),
        "layer_hits": raw.get("layer_hits") if isinstance(raw.get("layer_hits"), dict) else {},
        "characters_involved": raw.get("characters_involved")
        if isinstance(raw.get("characters_involved"), list)
        else ["gary", "linda", "chris", "chloe"],
    }
    # Preserve stable concept id when regenerating the same selected topic.
    for key in ("id", "script_key", "signal_id"):
        val = raw.get(key)
        if val:
            out[key] = val
    if "embedding" in raw and isinstance(raw["embedding"], (list, tuple)) and len(raw["embedding"]) == 1536:
        out["embedding"] = list(raw["embedding"])
    return out


def normalize_pitch_run(
    pitches: List[Dict[str, Any]],
    *,
    run_date: Optional[str] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    day = run_date or today_run_date()
    cleaned = [normalize_pitch(p, rank=i, run_date=day) for i, p in enumerate(pitches[:1], 1)]
    cleaned.sort(key=lambda p: float(p.get("consensus_score") or 0), reverse=True)
    for i, p in enumerate(cleaned, 1):
        p["rank"] = i
    return {
        "run_date": day,
        "pitches": cleaned[:1],
        "meta": meta or {},
        "generated_at": time.time(),
    }


def pitch_to_concept(pitch: Dict[str, Any], *, run_date: Optional[str] = None) -> Dict[str, Any]:
    """Adapt a client pitch card into the Gate 1 / Agent 1 concept shape."""
    normalized = normalize_pitch(
        pitch,
        rank=int(pitch.get("rank") or 1),
        run_date=run_date or pitch.get("run_date") or today_run_date(),
    )
    day = str(normalized.get("run_date") or today_run_date())
    sources = normalized.get("sources") if isinstance(normalized.get("sources"), dict) else {}
    mainstream = _str_list(sources.get("mainstream"))
    youth = _str_list(sources.get("youth_social"))
    episode_name = str(normalized.get("episode_name") or "Untitled pitch").strip()
    storyline = str(normalized.get("possible_storyline") or "").strip()
    comedy = str(normalized.get("comedy_angle") or "").strip()
    merch = episode_name
    potential = str(normalized.get("episode_potential") or "").strip()
    characters = str(normalized.get("character_involvement") or "").strip()
    rank = int(normalized.get("rank") or 1)
    source_trends = (mainstream + youth)[:4] or [episode_name or "US culture"]
    cluster_id = str(normalized.get("cluster_id") or pitch.get("cluster_id") or "").strip()
    signal_id = str(
        pitch.get("signal_id")
        or pitch.get("source_signal_id")
        or normalized.get("signal_id")
        or pitch.get("id")
        or ""
    ).strip()
    concept_id = signal_id or (f"pitch_{cluster_id}" if cluster_id else f"pitch_{day}_{rank}")
    return {
        "id": concept_id,
        "title": episode_name[:120],
        "episode_name": episode_name,
        "headline": episode_name,
        "premise": storyline or comedy or episode_name,
        "synopsis": storyline or comedy,
        "cultural_hook": comedy or storyline,
        "conflict": storyline or "Suburban parent anxiety vs Gen Z internet humor.",
        "tone": "Friction-intersection satire — parent panic × youth meme culture",
        "merch_punchline": merch,
        "source_trends": source_trends,
        "characters_involved": normalized.get("characters_involved") or ["gary", "linda", "chris", "chloe"],
        "character_involvement": characters,
        "episode_potential": potential,
        "possible_storyline": storyline,
        "comedy_angle": comedy,
        "script_key": str(pitch.get("script_key") or "hoa_violation"),
        "is_pitch": True,
        "rank": rank,
        "consensus_score": float(normalized.get("consensus_score") or 0),
        "sources": {"mainstream": mainstream, "youth_social": youth},
        "sensitivity_flag": str(normalized.get("sensitivity_flag") or SENSITIVITY_SAFE),
        "run_date": day,
        "score_breakdown": normalized.get("score_breakdown") or {},
        "cluster_id": cluster_id or None,
        "signal_id": signal_id or None,
    }


def pitches_to_concepts(run_or_pitches: Any) -> List[Dict[str, Any]]:
    if isinstance(run_or_pitches, dict):
        day = str(run_or_pitches.get("run_date") or today_run_date())
        pitches = run_or_pitches.get("pitches") or []
    elif isinstance(run_or_pitches, list):
        day = today_run_date()
        pitches = run_or_pitches
    else:
        return []
    return [pitch_to_concept(p, run_date=day) for p in pitches[:1] if isinstance(p, dict)]


def is_sensitive_pitch(concept_or_pitch: Dict[str, Any]) -> bool:
    flag = str(
        concept_or_pitch.get("sensitivity_flag")
        or (concept_or_pitch.get("selected_concept") or {}).get("sensitivity_flag")
        or ""
    ).upper()
    return flag == SENSITIVITY_REVIEW


def _str_list(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if not isinstance(value, list):
        return []
    out: List[str] = []
    for item in value:
        text = str(item or "").strip()
        if text:
            out.append(text)
    return out
