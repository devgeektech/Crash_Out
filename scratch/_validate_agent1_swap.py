"""Smoke-validate Agent 1 after integration fixes."""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agents import agent_1_scriptwriter as m
from app.core.prompts import build_scene_prompt, prompt_char_count, resolve_cast_behavior

issues = []
notes = []

w = m.Agent1Scriptwriter()
p, ids = m.build_scriptwriter_system_prompt()
toks = m._estimate_tokens(p)
print(f"system_tokens={toks} cast={ids}")
if toks > 3000:
    issues.append(f"System prompt over 3000 tokens ({toks})")

src = Path("app/agents/agent_1_scriptwriter.py").read_text(encoding="utf-8")
if "from app.state import store" in src:
    issues.append("Still imports app.state.store")
if "state_manager.episodes.get" not in src:
    issues.append("Missing state_manager.episodes.get archive path")
else:
    notes.append("Archive uses state_manager.episodes.get")

if "rewrite_merch_colon_label" not in src:
    issues.append("Missing rewrite_merch_colon_label")
else:
    fixed = m.rewrite_merch_colon_label("I Wasnt Acting: caps sold out", "I Wasnt Acting")
    print("merch_rewrite:", fixed)
    if "I Wasnt Acting" not in fixed or fixed.lower().startswith("i wasnt acting:"):
        issues.append(f"Merch colon rewrite weak: {fixed!r}")

climax = m._climax_sentence("A. " + ("word " * 100) + "end.", max_len=40)
print("climax:", repr(climax))
if "…" in climax or "..." in climax:
    issues.append(f"Climax still uses ellipsis: {climax!r}")

job = Path("app/studio/script_job.py").read_text(encoding="utf-8")
if "pitch=" not in job.split("score_script_quality(")[1][:500]:
    issues.append("script_job still not passing pitch=")
else:
    notes.append("script_job passes pitch= into score_script_quality")

# Caps
for name, call, want in (
    ("storyline", "max_len=2500", True),
    ("involvement", "max_len=2000", True),
    ("potential", "max_len=1600", True),
):
    if call not in src:
        issues.append(f"Missing raised cap marker {call} for {name}")

hook = "I Wasnt Acting"
parsed_ok = {
    "scenes": [
        {"dialogue": [{"character": "gary", "text": "x"}, {"character": "linda", "text": "y"}, {"character": "chris", "text": "z"}]},
        {"dialogue": [{"character": "gary", "text": "a"}, {"character": "chloe", "text": "b"}, {"character": "linda", "text": "c"}]},
        {"dialogue": [{"character": "chris", "text": "Wasnt"}, {"character": "gary", "text": "Acting"}, {"character": "chloe", "text": "e"}]},
        {"dialogue": [{"character": "gary", "text": "f"}, {"character": "linda", "text": "g"}, {"character": "chris", "text": "h"}]},
        {"dialogue": [{"character": "gary", "text": "i"}, {"character": "linda", "text": "j"}, {"character": "chloe", "text": "cost; I Wasnt Acting"}]},
    ]
}
err = w._validate_parsed_script(parsed_ok, ids, hook)
print("validate_good:", repr(err))
if err:
    issues.append(f"Pre-check rejects valid mock: {err}")

script = w._flatten_scenes(
    parsed_ok["scenes"],
    {
        "episode_id": "t",
        "episode_title": "T",
        "location": "County library community media lab",
        "set_lock": (
            "County library community media lab; muted sage walls; honey-oak floor; "
            "two low gray chairs and a narrow worktable; tall window at frame left; "
            "one fixed teleprompter with matte charcoal soft dim display"
        ),
        "merch_punchline_trigger": hook,
        "source": "test",
    },
    valid_ids=ids,
)
for i, sc in enumerate(script["scenes"], 1):
    sc["cast_behavior"] = ""
    cast = [str(d.get("character")) for d in (sc.get("dialogue") or [])]
    behavior = resolve_cast_behavior(sc, cast, detail="core")
    pr = build_scene_prompt(sc, cast=cast)
    n = prompt_char_count(pr)
    print(f"S{i} prompt_chars={n} behavior_ok={bool(behavior)}")
    if not behavior:
        issues.append(f"S{i}: empty cast_behavior no Library fallback")
    if n > 2000:
        issues.append(f"S{i} prompt over 2000 ({n})")

# Pre-check retry sleep present
if "PRE-CHECK FAILED" in src and "Waiting %ds before retry" in src:
    # ensure sleep path after pre_err
    if "pre-check failed" in src and "time.sleep(retry_delay_sec)" in src:
        notes.append("Pre-check retry uses backoff sleep")
    else:
        issues.append("Pre-check may still skip sleep")

print("\n==== ISSUES ====")
for x in issues:
    print("-", x)
print("\n==== NOTES ====")
for x in notes:
    print("-", x)
print(f"\nsummary: {len(issues)} issues, {len(notes)} notes")
sys.exit(1 if issues else 0)
