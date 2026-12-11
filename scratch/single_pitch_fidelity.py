"""
Create one pitch (UI flow) → Agent 1 script → fidelity/climax-focused eval + insights.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from app.agents.agent_1_scriptwriter import (  # noqa: E402
    Agent1Scriptwriter,
    extract_pitch_story_anchors,
    fidelity_gap_message,
    _fit_story_field,
)
from scratch.pitch_script_loop import (  # noqa: E402
    _pick_topics,
    evaluate_script,
)
from app.trends.research_ui import create_pitches_from_signal_ids  # noqa: E402

OUT_DIR = ROOT / "scratch" / "loop_runs"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def _enrich_eval(pitch: Dict[str, Any], script: Dict[str, Any], base: Dict[str, Any]) -> Dict[str, Any]:
    storyline = str(pitch.get("possible_storyline") or pitch.get("crash_out_angle") or "")
    fitted = _fit_story_field(storyline, max_len=900)
    mid, climax = extract_pitch_story_anchors(
        storyline,
        comedy_angle=str(pitch.get("comedy_angle") or ""),
        involvement=str(pitch.get("character_involvement") or ""),
    )
    gap = fidelity_gap_message(script, mid_nouns=mid, climax_object=climax)
    spoken = list(base.get("goods") or [])
    mid_goods = [g for g in spoken if g.startswith("mid-nouns spoken=")]
    # Soft ≥2 mid-noun rule (matches Agent 1 gate).
    if mid_goods:
        raw = mid_goods[0].split("=", 1)[-1].strip("[]'\" ")
        # goods format uses list repr truncated — recompute from base mid_nouns.
        pass
    scenes = list(script.get("scenes") or [])
    s2_s4 = " ".join(
        str(line.get("text") or "")
        for scene in scenes[1:4]
        for line in (scene.get("dialogue") or [])
    ).lower()
    from app.agents.agent_1_scriptwriter import _token_hit

    spoken_mid = [n for n in mid if _token_hit(n, s2_s4)]
    flaws = list(base.get("flaws") or [])
    goods = list(base.get("goods") or [])
    if mid and len(spoken_mid) < min(2, len(mid)):
        msg = f"need ≥2 mid-nouns in S2–S4 (have {spoken_mid or 'none'}; from {mid[:5]})"
        if not any("mid-noun" in f for f in flaws):
            flaws.append(msg)
        # Remove soft "spoken" credit if only 1.
        goods = [g for g in goods if not g.startswith("mid-nouns spoken=")]
    elif spoken_mid:
        goods = [g for g in goods if not g.startswith("mid-nouns spoken=")]
        goods.append(f"mid-nouns spoken={spoken_mid[:4]} (≥2)")

    score = max(0, 10 - len(flaws))
    return {
        **base,
        "score": score,
        "flaws": flaws,
        "goods": goods,
        "spoken_mid": spoken_mid,
        "fidelity_gap": gap,
        "storyline_raw_len": len(storyline),
        "storyline_fitted_len": len(fitted),
        "storyline_fitted_preview": fitted[:280],
        "mid_nouns": mid,
        "climax": climax,
    }


def run() -> Dict[str, Any]:
    tid = _pick_topics(1)[0]
    print(f"=== Create Pitch · {tid} ===")
    t0 = time.time()
    run_out = create_pitches_from_signal_ids([tid], mode="fresh")
    pitches = list((run_out or {}).get("concepts") or [])
    if not pitches:
        nested = ((run_out or {}).get("run") or {}).get("pitches") or []
        pitches = list(nested)
    if not pitches:
        raise RuntimeError(f"no pitch returned; keys={list((run_out or {}).keys())}")
    pitch = pitches[0]
    headline = str(pitch.get("episode_name") or pitch.get("headline") or "")
    print(f"Pitch: {headline} ({time.time() - t0:.1f}s)")
    print(f"Storyline len={len(str(pitch.get('possible_storyline') or ''))}")

    writer = Agent1Scriptwriter()
    t1 = time.time()
    script = writer.generate_script(concept=pitch, episode_id=f"fid_{int(time.time())}")
    script_secs = round(time.time() - t1, 1)
    print(f"Script done in {script_secs}s")

    base = evaluate_script(pitch, script)
    ev = _enrich_eval(pitch, script, base)
    print(f"Score={ev['score']}/10 flaws={len(ev['flaws'])}")
    print(f"Mid nouns: {ev['mid_nouns']}")
    print(f"Climax: {ev['climax']}")
    print(f"Spoken mid: {ev['spoken_mid']}")
    print(f"Fidelity gap: {ev['fidelity_gap'] or '(none)'}")
    for f in ev["flaws"]:
        print(f"  - FL: {f}")
    for g in ev["goods"]:
        print(f"  + OK: {g}")

    scenes = []
    for i, sc in enumerate(script.get("scenes") or [], 1):
        lines = [
            f"{(ln.get('character') or '?')}: {ln.get('text') or ''}"
            for ln in (sc.get("dialogue") or [])
        ]
        scenes.append({"n": i, "title": sc.get("title"), "lines": lines})
        print(f"\nS{i} · {sc.get('title')}")
        for line in lines:
            print(f"  {line}")

    out = {
        "topic_id": tid,
        "pitch": {
            "episode_name": headline,
            "merch_punchline": pitch.get("merch_punchline") or headline,
            "possible_storyline": pitch.get("possible_storyline"),
            "comedy_angle": pitch.get("comedy_angle"),
            "character_involvement": pitch.get("character_involvement"),
            "episode_potential": pitch.get("episode_potential"),
        },
        "script_secs": script_secs,
        "eval": ev,
        "scenes": scenes,
        "script": script,
    }
    path = OUT_DIR / f"fidelity_single_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(out, indent=2, default=str)[:2_000_000], encoding="utf-8")
    print(f"\nWrote {path}")
    return out


if __name__ == "__main__":
    try:
        run()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
