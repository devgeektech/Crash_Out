"""Regenerate scripts for prior loop failures and re-evaluate."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from app.agents.agent_1_scriptwriter import (  # noqa: E402
    Agent1Scriptwriter,
    extract_pitch_story_anchors,
    rewrite_merch_colon_label,
)
from scratch.pitch_script_loop import evaluate_script  # noqa: E402

SRC = ROOT / "scratch" / "loop_runs" / "latest_results.json"


def main() -> None:
    # Unit checks first.
    assert rewrite_merch_colon_label(
        "CPI at Checkout: yogurt gets the budget, I get applause.",
        "CPI at Checkout",
    ).lower().startswith("yogurt")
    mid, _ = extract_pitch_story_anchors(
        "When Gary’s overbuilt prop rig tips onto the padded rink barrier, "
        "Chloe’s feed of the wobbling camera outtake climbs."
    )
    print("noun sample:", mid)
    assert not any(" are" in m.lower() or m.lower().startswith("s ") for m in mid)

    data = json.loads(SRC.read_text(encoding="utf-8"))
    failed = [r for r in data if (r.get("eval") or {}).get("flaws")]
    print(f"Retesting {len(failed)} failed pitches")
    writer = Agent1Scriptwriter()
    out = []
    for r in failed:
        pitch = r.get("pitch") or {}
        name = pitch.get("episode_name")
        print(f"\n=== Retest script · {name} ===")
        concept = dict(pitch)
        concept.setdefault("headline", name)
        concept.setdefault("merch_punchline", name)
        t0 = time.time()
        script = writer.generate_script(concept=concept, episode_id=f"retest_{name}")
        ev = evaluate_script(concept, script)
        print(f"score={ev['score']} flaws={ev['flaws']} ({time.time()-t0:.1f}s)")
        s5 = [
            d.get("text")
            for d in ((script.get("scenes") or [{}])[-1].get("dialogue") or [])
        ]
        print("S5:", s5)
        out.append({"pitch": name, "eval": ev, "s5": s5, "titles": [s.get("title") for s in (script.get("scenes") or [])]})
    path = ROOT / "scratch" / "loop_runs" / "retest_failed.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    ok = sum(1 for x in out if x["eval"]["score"] >= 9 and not x["eval"]["flaws"])
    print(f"\nRetest clean={ok}/{len(out)}")


if __name__ == "__main__":
    main()
