"""
Generate 10 Create-Pitch cards (same flow as UI) → Agent 1 scripts → evaluate.

Usage:
  set PYTHONPATH=.
  python scratch/pitch_script_loop.py
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from app.agents.agent_1_scriptwriter import (  # noqa: E402
    Agent1Scriptwriter,
    extract_pitch_story_anchors,
)
from app.core.prompts import (  # noqa: E402
    _sanitize_simple_prop_lock,
    build_scene_prompt,
    prompt_char_count,
)
from app.trends.research_ui import (  # noqa: E402
    create_pitches_from_signal_ids,
    group_items_by_presence,
    load_raw_items,
    _research_feed_items,
)

OUT_DIR = ROOT / "scratch" / "loop_runs"
OUT_DIR.mkdir(parents=True, exist_ok=True)

# Prefer diverse topics (avoid flooding one WKRN kindness cluster).
PREFERRED_TOPIC_IDS = [
    "topic_5712e4f27d7ac7",  # Daily Show / hearing
    "topic_f3733cda685b0f",  # unplanned film moments / goose-adjacent
    "topic_4df3f82b3a4cad",  # inflation / Fed
    "topic_795260382f74f1",  # Putin presser
    "topic_ba221f8d415119",  # top secret movie
    "topic_b0078d193e8e59",  # workers dirty
    "topic_6991986ce369bc",  # lawsuit from grave
    "topic_9bc36806c75a2e",  # skip school
    "topic_eb6d5350025b00",  # dad vaping
    "topic_e105139208dcd9",  # Bethenny / lobster
    "topic_bdcc3665e5f349",  # WKRN kindness (keep 1)
    "topic_afc35a641fe0d5",  # Nashville car gift
]


GENERIC_CHECKLIST = re.compile(
    r"\b(kindness kiosk|appreciation kiosk|auction kiosk|entry kiosk|"
    r"voucher odds glitch|non-entrant|refuse(?:s|d)? the prize|"
    r"the refusal)\b",
    re.IGNORECASE,
)
TITLE_STAMP = re.compile(
    r"^(upgrade\b|voucher\b|the refusal\b|odds of\b)",
    re.IGNORECASE,
)
MERCH_LABEL = re.compile(
    r"^[\"']?(.{2,48}):\s+\S+",
    re.IGNORECASE,
)
LEXICON_PHRASES = [
    ("gary", re.compile(r"\bholding space\b", re.I)),
    ("linda", re.compile(r"\bvibrational frequency\b", re.I)),
    ("chris", re.compile(r"\blate-stage capitalism\b", re.I)),
]


def _pick_topics(n: int = 10) -> List[str]:
    bundle = load_raw_items()
    items = _research_feed_items(bundle.get("items") or [])
    topics = group_items_by_presence(items)
    by_id = {str(t.get("id")): t for t in topics}
    chosen: List[str] = []
    for tid in PREFERRED_TOPIC_IDS:
        if tid in by_id and tid not in chosen:
            chosen.append(tid)
        if len(chosen) >= n:
            break
    if len(chosen) < n:
        for t in topics:
            tid = str(t.get("id"))
            if tid and tid not in chosen:
                chosen.append(tid)
            if len(chosen) >= n:
                break
    return chosen[:n]


def _dialogue_corpus(script: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    rows = []
    for scene in script.get("scenes") or []:
        title = str(scene.get("title") or "")
        for line in scene.get("dialogue") or []:
            rows.append(
                (
                    title,
                    str(line.get("character") or "").lower(),
                    str(line.get("text") or ""),
                )
            )
    return rows


def evaluate_script(pitch: Dict[str, Any], script: Dict[str, Any]) -> Dict[str, Any]:
    flaws: List[str] = []
    goods: List[str] = []
    storyline = str(pitch.get("possible_storyline") or pitch.get("crash_out_angle") or "")
    mid_nouns, climax = extract_pitch_story_anchors(
        storyline,
        comedy_angle=str(pitch.get("comedy_angle") or ""),
        involvement=str(pitch.get("character_involvement") or ""),
    )
    scenes = list(script.get("scenes") or [])
    if len(scenes) != 5:
        flaws.append(f"scene_count={len(scenes)} (want 5)")
    else:
        goods.append("5 scenes")

    # Prompt budget + structure
    over_budget = []
    prop_locks = []
    paces = []
    titles = []
    for i, scene in enumerate(scenes, 1):
        cast = [
            str(line.get("character") or "").lower()
            for line in (scene.get("dialogue") or [])
            if str(line.get("character") or "").strip()
        ]
        prompt = build_scene_prompt(scene, cast=cast or None)
        n = prompt_char_count(prompt)
        if n > 2000:
            over_budget.append(f"S{i}:{n}")
        if "Style" in prompt[:80] or prompt.startswith("Stylized"):
            pass
        for marker in ("Refs(", "Cast behavior:", "Lock:", "Dialogue:", "Camera:", "SFX:"):
            if marker not in prompt and marker.replace(":", "") not in prompt:
                # Style line has no "Style:" label in current builder — ok.
                if marker != "Style":
                    flaws.append(f"S{i} missing section marker {marker}")
                    break
        prop_locks.append(str(scene.get("prop_lock") or ""))
        paces.append(str(scene.get("pace") or ""))
        titles.append(str(scene.get("title") or ""))
    if over_budget:
        flaws.append(f"over_2000={over_budget}")
    else:
        goods.append("all prompts ≤2000")

    # Hands sanitizer regression
    for i, pl in enumerate(prop_locks, 1):
        if re.search(r"\bh\s+s\b|\bh\s+les\b", pl, re.I):
            flaws.append(f"S{i} prop_lock mangled hands/handles: {pl[:60]}")
        sanitized = _sanitize_simple_prop_lock(pl)
        if re.search(r"\bh\s+s\b|\bh\s+les\b", sanitized, re.I):
            flaws.append(f"S{i} sanitizer still mangles: {sanitized[:60]}")

    # Prop/pace diversity
    if len(set(p.strip().lower() for p in prop_locks if p.strip())) <= 1 and len(prop_locks) == 5:
        flaws.append("prop_lock identical across all 5 scenes")
    else:
        goods.append("prop_lock varies")
    if len(set(p.strip().lower() for p in paces if p.strip())) <= 1 and len(paces) == 5:
        flaws.append("pace identical across all 5 scenes")
    else:
        goods.append("pace varies")

    # Title stamps
    stamped = [t for t in titles if TITLE_STAMP.search(t or "")]
    if stamped:
        flaws.append(f"stamped scene titles={stamped}")

    # Lexicon budget
    lines = _dialogue_corpus(script)
    for cid, pat in LEXICON_PHRASES:
        hits = [text for _t, ch, text in lines if ch == cid and pat.search(text)]
        if len(hits) > 1:
            flaws.append(f"{cid} lexicon overused x{len(hits)}")
        elif hits:
            goods.append(f"{cid} lexicon ≤1")

    # Mid-noun coverage (at least 1 pitch noun spoken in S2-S4)
    s2_s4 = " ".join(
        text for title, _ch, text in lines
        for i, scene in enumerate(scenes, 1)
        if 2 <= i <= 4 and title == str(scene.get("title") or "")
    )
    # Simpler: concatenate dialogue from scenes 2-4
    s2_s4 = " ".join(
        str(line.get("text") or "")
        for scene in scenes[1:4]
        for line in (scene.get("dialogue") or [])
    ).lower()
    def _mid_hit(noun: str) -> bool:
        n = noun.lower().strip()
        if len(n) >= 4 and n in s2_s4:
            return True
        toks = [t for t in re.findall(r"[a-z][a-z'-]{3,}", n) if t not in {"with", "from", "into", "onto", "that", "this"}]
        if not toks:
            return False
        # Require majority of content tokens present.
        hits = sum(1 for t in toks if t in s2_s4)
        return hits >= max(1, (len(toks) + 1) // 2)

    spoken_mid = [n for n in mid_nouns if _mid_hit(n)]
    need_mid = min(2, len(mid_nouns)) if mid_nouns else 0
    if mid_nouns and len(spoken_mid) < need_mid:
        flaws.append(
            f"need ≥{need_mid} pitch mid-nouns in S2–S4 "
            f"(have {spoken_mid or 'none'}; wanted {mid_nouns[:4]})"
        )
    elif spoken_mid:
        goods.append(f"mid-nouns spoken={spoken_mid[:4]}")

    # Climax object presence in S4/S5
    s4_s5 = " ".join(
        str(line.get("text") or "")
        for scene in scenes[3:5]
        for line in (scene.get("dialogue") or [])
    ).lower()
    climax_tokens = [t for t in re.findall(r"[A-Za-z][A-Za-z'-]{4,}", climax or "") if t.lower() not in {"while", "their", "about", "after"}]
    climax_hit = any(tok.lower() in s4_s5 for tok in climax_tokens[:8])
    if climax and climax_tokens and not climax_hit:
        flaws.append(f"climax object weak in S4/S5 ({climax[:80]})")
    elif climax_hit:
        goods.append("climax tokens in S4/S5")

    # Generic checklist bleed when not in pitch
    pitch_l = (storyline + " " + str(pitch.get("comedy_angle") or "")).lower()
    all_dialogue = " ".join(text for _t, _c, text in lines)
    for m in GENERIC_CHECKLIST.finditer(all_dialogue):
        phrase = m.group(0).lower()
        if phrase not in pitch_l and "non-entrant" not in pitch_l and "voucher" not in pitch_l:
            flaws.append(f"generic checklist phrase '{m.group(0)}' not in pitch")
            break

    # Merch exact + twist quality
    merch = str(script.get("merch_punchline_trigger") or pitch.get("merch_punchline") or pitch.get("episode_name") or "").strip()
    s5_texts = [
        str(line.get("text") or "")
        for line in ((scenes[4].get("dialogue") if len(scenes) >= 5 else []) or [])
    ]
    if merch and not any(merch.lower() in t.lower() for t in s5_texts):
        flaws.append("exact merch missing from S5")
    else:
        goods.append("merch in S5")
    if s5_texts and MERCH_LABEL.match(s5_texts[-1] or "") and s5_texts[-1].lower().startswith(merch.lower() + ":"):
        flaws.append("S5 merch is labeled Title: explanation")

    # Speakers ≤3
    for i, scene in enumerate(scenes, 1):
        speakers = {
            str(line.get("character") or "").lower()
            for line in (scene.get("dialogue") or [])
            if str(line.get("character") or "").strip()
        }
        if len(speakers) > 3:
            flaws.append(f"S{i} speakers={len(speakers)}")

    score = max(0, 10 - len(flaws))
    return {
        "score": score,
        "flaws": flaws,
        "goods": goods,
        "mid_nouns": mid_nouns,
        "climax": climax,
        "titles": titles,
        "merch": merch,
    }


def run() -> Dict[str, Any]:
    topic_ids = _pick_topics(10)
    print(f"Selected {len(topic_ids)} topics")
    writer = Agent1Scriptwriter()
    results: List[Dict[str, Any]] = []

    for idx, tid in enumerate(topic_ids, 1):
        print(f"\n=== [{idx}/10] Create Pitch · {tid} ===")
        entry: Dict[str, Any] = {"topic_id": tid, "ok": False}
        try:
            t0 = time.time()
            run = create_pitches_from_signal_ids([tid], mode="fresh")
            # UI Create Pitch returns concepts[] (and nested run.pitches).
            pitches = list((run or {}).get("concepts") or [])
            if not pitches:
                nested = ((run or {}).get("run") or {}).get("pitches") or []
                pitches = list(nested)
            if not pitches:
                entry["error"] = "no pitch returned"
                entry["return_keys"] = list((run or {}).keys())
                results.append(entry)
                print("FAIL: no pitch")
                continue
            pitch = pitches[0]
            headline = str(pitch.get("episode_name") or pitch.get("headline") or "")
            entry["pitch"] = {
                "episode_name": headline,
                "merch_punchline": pitch.get("merch_punchline") or headline,
                "possible_storyline": pitch.get("possible_storyline") or pitch.get("crash_out_angle"),
                "comedy_angle": pitch.get("comedy_angle") or pitch.get("youth_sentiment_summary"),
                "character_involvement": pitch.get("character_involvement"),
                "episode_potential": pitch.get("episode_potential"),
                "consensus_score": pitch.get("consensus_score"),
                "signal_id": pitch.get("signal_id") or tid,
            }
            print(f"Pitch: {headline} ({time.time() - t0:.1f}s)")

            t1 = time.time()
            script = writer.generate_script(concept=pitch, episode_id=f"loop_{idx}_{tid[-6:]}")
            entry["script_secs"] = round(time.time() - t1, 1)
            entry["script_summary"] = {
                "title": script.get("title") or script.get("episode_title"),
                "location": script.get("location"),
                "merch": script.get("merch_punchline_trigger"),
                "scene_count": len(script.get("scenes") or []),
                "scene_titles": [s.get("title") for s in (script.get("scenes") or [])],
            }
            ev = evaluate_script(pitch, script)
            entry["eval"] = ev
            entry["ok"] = ev["score"] >= 7 and len(ev["flaws"]) <= 3
            entry["full_script"] = script
            print(
                f"Script score={ev['score']}/10 flaws={len(ev['flaws'])} "
                f"ok={entry['ok']} ({entry['script_secs']}s)"
            )
            for f in ev["flaws"]:
                print(f"  - FL: {f}")
            for g in ev["goods"][:5]:
                print(f"  + OK: {g}")
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
            entry["trace"] = traceback.format_exc()[-1200:]
            print(f"ERROR: {entry['error']}")
        results.append(entry)
        # Persist incrementally
        (OUT_DIR / "latest_results.json").write_text(
            json.dumps(results, indent=2, default=str)[:2_000_000],
            encoding="utf-8",
        )

    summary = {
        "total": len(results),
        "ok": sum(1 for r in results if r.get("ok")),
        "failed": sum(1 for r in results if not r.get("ok")),
        "avg_score": round(
            sum(float((r.get("eval") or {}).get("score") or 0) for r in results) / max(1, len(results)),
            2,
        ),
        "common_flaws": {},
    }
    flaw_counts: Dict[str, int] = {}
    for r in results:
        for f in (r.get("eval") or {}).get("flaws") or []:
            key = re.sub(r"\(.*?\)", "", f).strip()[:80]
            flaw_counts[key] = flaw_counts.get(key, 0) + 1
    summary["common_flaws"] = dict(sorted(flaw_counts.items(), key=lambda kv: -kv[1])[:12])

    out = {"summary": summary, "results": results}
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = OUT_DIR / f"loop_{stamp}.json"
    # Store lighter payload without full scripts in summary file; keep latest with scripts.
    light = {
        "summary": summary,
        "results": [
            {k: v for k, v in r.items() if k != "full_script"}
            for r in results
        ],
    }
    path.write_text(json.dumps(light, indent=2, default=str), encoding="utf-8")
    print("\n==== SUMMARY ====")
    print(json.dumps(summary, indent=2))
    print(f"Wrote {path}")
    return out


if __name__ == "__main__":
    # Quick sanitizer self-check before spend.
    sample = _sanitize_simple_prop_lock(
        "Prop lock: Keep hands empty and Chloe's phone stays matte-dim at chest"
    )
    assert "h s" not in sample.lower(), sample
    assert "hands" in sample.lower() or "empty" in sample.lower(), sample
    print("Sanitizer OK:", sample)
    run()
