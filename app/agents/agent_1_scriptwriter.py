"""
Agent 1: Scriptwriter Agent.
Transforms approved Gate 1 concept/pitch into a 5-scene (~55s) episodic script
with active character roster, embedding the dynamic merch hook naturally across scenes
and synthesizing Vidu Q4 multi-character prompts (≤1980 target / 2000 hard chars per scene).
Scriptwriter OpenAI SYSTEM prompt stays within ~2500–2600 tokens (user pitch message separate).

Each clip is ~10–11s so Vidu reference2video can attach up to 3 character voice samples.
Zero static catalog fallbacks. Automated 3-attempt retry loop with Agent M incident logging.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from app.agents.agent_m_orchestrator import orchestrator
from app.config import config
from app.core.personas import (
    CHARACTERS,
    MAX_VIDU_SOUNDS,
    SCENE_COUNT,
    SCENE_DURATION_SEC,
    SCRIPTWRITER_PROMPT_MAX_TOKENS,
    SCRIPTWRITER_PROMPT_TARGET_TOKENS,
    VIDU_PROMPT_MAX_CHARS,
)
from app.core.prompts import (
    build_scene_prompt,
    estimate_prompt_tokens,
    prompt_char_count,
)
from app.db import log_system_incident

logger = logging.getLogger(__name__)

# Five ~11s clips → 55s master (FFmpeg merge unchanged).
_TARGET_TOTAL_MIN = 50
_TARGET_TOTAL_MAX = 58
_DEFAULT_CLIP_SEC = SCENE_DURATION_SEC  # 11
# Agent 1 OpenAI SYSTEM prompt budget (tokens); user pitch message is separate.
_SCRIPT_PROMPT_MAX_TOKENS = SCRIPTWRITER_PROMPT_MAX_TOKENS  # 2600
_SCRIPT_PROMPT_TARGET_TOKENS = SCRIPTWRITER_PROMPT_TARGET_TOKENS  # 2500
# Per-scene Vidu prompt stays character-budgeted.
_SCENE_PROMPT_MAX_CHARS = VIDU_PROMPT_MAX_CHARS  # 2000 hard
_SCENE_PROMPT_TARGET_CHARS = 1980

# Script quality scorecard shown on Scriptwriter title card (0–10).
SCRIPT_QA_RATING_AREAS: Tuple[Tuple[str, str], ...] = (
    ("story_structure", "Story structure"),
    ("character_consistency", "Character consistency"),
    ("comedy_and_escalation", "Comedy and escalation"),
    ("merch_hook_integration", "Merch hook integration"),
    ("vidu_compatibility", "Vidu compatibility"),
    ("safety_and_audit_rules", "Safety and audit rules"),
    ("overall_production_readiness", "Overall production readiness"),
)

def _fmt_mmss(sec: float) -> str:
    s = max(0, int(round(sec)))
    return f"{s // 60:02d}:{s % 60:02d}"


def _clean_roster_field(text: str, *, max_len: int = 0) -> str:
    """Collapse whitespace; optionally soft-cap length for token budget."""
    cleaned = " ".join((text or "").split()).strip()
    if max_len and len(cleaned) > max_len:
        cut = cleaned[: max(0, max_len - 1)].rsplit(" ", 1)[0].rstrip(" ,.;:")
        return (cut or cleaned[: max_len - 1]).rstrip() + "…"
    return cleaned


def _estimate_tokens(text: str) -> int:
    return estimate_prompt_tokens(text or "")


def _clamp_score(value: Any) -> float:
    score = float(value)
    return round(max(0.0, min(10.0, score)), 1)


def normalize_script_qa_ratings(
    raw: Optional[Dict[str, Any]],
    *,
    source: str = "openai",
) -> Dict[str, Any]:
    """Normalize live OpenAI scoring output into stable UI shape. Raises if incomplete."""
    raw = raw or {}
    scores_map: Dict[str, Any] = {}
    if isinstance(raw.get("areas"), list):
        for item in raw["areas"]:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or "").strip()
            if key:
                scores_map[key] = item.get("score")
    for key, _label in SCRIPT_QA_RATING_AREAS:
        if key in raw and key not in scores_map:
            scores_map[key] = raw.get(key)

    missing = [key for key, _label in SCRIPT_QA_RATING_AREAS if scores_map.get(key) is None]
    if missing:
        raise ValueError(f"OpenAI QA ratings missing keys: {', '.join(missing)}")

    areas = []
    for key, label in SCRIPT_QA_RATING_AREAS:
        areas.append({
            "key": key,
            "label": label,
            "score": _clamp_score(scores_map[key]),
        })
    return {
        "source": str(raw.get("source") or source),
        "areas": areas,
        "scored_at": float(raw.get("scored_at") or time.time()),
        "notes": str(raw.get("notes") or "").strip() or None,
    }


def _build_roster_lines(
    chars: List[Dict[str, Any]],
    *,
    detail_budget: int = 140,
) -> Tuple[List[str], List[str], List[str]]:
    """Compact one-line roster entries for the token-limited system prompt."""
    roster_lines: List[str] = []
    valid_ids: List[str] = []
    display_names: List[str] = []
    for c in chars:
        cid = str(c.get("id") or "").lower().strip()
        if not cid:
            continue
        cname = str(c.get("name") or cid.capitalize()).strip()
        archetype = _clean_roster_field(c.get("archetype") or "", max_len=48)
        mannerisms = _clean_roster_field(
            c.get("personality") or c.get("mannerisms") or "",
            max_len=56,
        )
        voice_tone = _clean_roster_field((c.get("voice") or {}).get("tone") or "", max_len=40)
        bits = [b for b in (archetype, mannerisms, f"Voice: {voice_tone}" if voice_tone else "") if b]
        summary = _clean_roster_field("; ".join(bits) or "CRASH OUT cast", max_len=detail_budget)
        roster_lines.append(f'- {cname} ("{cid}"): {summary}')
        valid_ids.append(cid)
        display_names.append(cname)
    return roster_lines, valid_ids, display_names


def build_scriptwriter_system_prompt(
    cast_characters: Optional[List[Dict[str, Any]]] = None,
    *,
    roster_detail_budget: int = 140,
) -> Tuple[str, List[str]]:
    """
    Agent 1 system prompt (~2500–2600 tokens target, system-only).
    Synced to Character Library; enforces full-cast presence and bans named one-off extras.
    EVAL QUALITY is additive craft guidance — does not change Vidu JSON / field budgets.
    """
    from app.studio.characters import list_characters

    try:
        chars = cast_characters or list_characters()
    except Exception:
        chars = []

    if not chars:
        chars = list(CHARACTERS.values())

    roster_lines, valid_ids, display_names = _build_roster_lines(
        chars, detail_budget=roster_detail_budget
    )
    roster_text = "\n".join(roster_lines)
    valid_ids_formatted = ", ".join(f'"{cid}"' for cid in valid_ids)
    names_formatted = ", ".join(display_names)
    cast_csv = ", ".join(valid_ids)

    prompt = f"""You write CRASH OUT: satirical 2D/3D cartoon sitcom (cel-shaded only). Output JSON only.

SAFETY: No ages/"adult"/NSFW; no real public figures/brands; no audit-trip words (sexy,nude,kill,dead,shoot,attack,blood,drugs,consent,manhood) except the exact merch hook phrase. Soften ego jokes. Gary rants = "grievance-rally cadence".

CAST (only these IDs may speak or be named as individuals): {valid_ids_formatted}
Names: {names_formatted}
{roster_text}

CAST PRESENCE (mandatory):
- Include EVERY cast member ({cast_csv}) across the WHOLE episode — each speaks ≥1 line; each is visibly present in ≥4 of {SCENE_COUNT} scenes (silent OK; still reacting in scene_action).
- Lead = first CHARACTERS INVOLVED id (else first roster id); lead on-screen every scene; speaks ≥3 scenes.
- ≤{MAX_VIDU_SOUNDS} unique SPEAKERS per scene (Vidu voice limit); remaining cast stay silent but visible.
- NEVER invent a named new character / one-off person with dialogue or a character id. Anonymous crowd/public only as unnamed background (no names, no dialogue ids). Non-cast voices only as short sfx quotes (≤10 words).

LOOK / PACE: Cartoon only; screens = matte charcoal/soft dim UI (never bright blank glow/photos). 2 hands attached to arms+torso (never floating/orphan hands; never hand-only mouse/controller inserts) + 2 eyes/1 pupil (Chloe never 4 eyes). No wardrobe text. One location + one set_lock (220-320 chars; 0–1 fixed prop). No on-screen text. Minimal props; no juggling/tumblers. Medium upper-body framing (ban hand-only ECU). Subtle grounded overlapping reactions — no crouch-spin/twitchy thrash. Lip-sync on speech; rapid ~10% faster delivery; voice_tag starts "rapid brisk energetic" (Chris: "rapid brisk deadpan"). Brisk camera moves on faces/torsos. Scenes 2–5 mid-action same set.

GOALS: (1) Scene1 opens on pitch everyday trigger. (2) Humor escalates each scene. (3) Climax consequence in S4/S5. (4) Exact merch hook as joke twist in S5; key word spoken by S3; plant setup in S1–4.

MERCH: `merch_punchline_trigger` MUST copy the user MERCH HOOK verbatim (hoodie title, usually 2–6 words). Never invent a new slogan, never replace it with a plot summary / punchline description.

FRAME: Exactly {SCENE_COUNT}×{_DEFAULT_CLIP_SEC}s (~55s, {_TARGET_TOTAL_MIN}–{_TARGET_TOTAL_MAX}). S1 Hook; S2 Escalation; S3/S4 = Crack + Reversal (any order); S5 climax + hook. Plant-before-payoff; Scene1 promise paid off by S5. Body/face comedy over prop gags. Stay faithful to pitch CHARACTER INVOLVEMENT / COMEDY ANGLE / quoted phrases when natural.

EVAL QUALITY (craft the episode to score high on all 15; do NOT print these labels in JSON / Vidu fields / dialogue):
1. Topic Relevance — Scene 1 must open on the pitch's everyday trigger from current events / youth conversation / suburban pressure in the user pitch. Keep later jokes tethered to that same live topic (sources, youth take, headline). Do not swap in a generic family spat that could belong to any week.
2. Target Audience Resonance — Write for Crash Out's audience: Gen Z + millennial suburban status anxiety, meme-fluent sarcasm, parent panic, monetized family drama. Jokes should feel like something they'd send in a group chat — specific frustrations, soft-power flexes, algorithm / HOA / wellness / tech absurdity — never dated stand-up or lecture-y PSA tone.
3. Generational Connection — Make the comedy engine a real generation clash: Gary/Linda worldview vs Chris/Chloe internet-native logic (or sibling rivalry). Each side should feel subjectively "right" for a beat so the collision is funny. Avoid one generation as pure punchline dummy.
4. Comedy Potential — Every scene needs a clear gag opportunity (verbal twist, body/face reaction, status flip, or visual sitcom beat). Prefer plantable bits that can top later. Thin talky scenes with no comic angle fail this parameter.
5. Pitch Fidelity — Stay faithful to approved HEADLINE, ANGLE/STORYLINE, CHARACTER INVOLVEMENT, COMEDY ANGLE, POTENTIAL, and MERCH HOOK. Keep the pitch's key events / roles / intended payoff. Do not invent a parallel plot, rename the conflict, or ignore who the pitch says drives which beat.
6. Story Progression — S1→S5 is cause-and-effect: each scene changes the situation (new pressure, reveal, mistake, or public stakes). No reset-to-zero, no filler reaction-only scenes, no repeating the same argument with new wording.
7. Character Contribution — Every roster character must meaningfully affect the storyline (raises stakes, reframes the conflict, forces a choice, or delivers a plot-moving reveal) — not only drop an isolated joke then vanish. Silent presence still reacts in scene_action when not speaking.
8. Character Consistency — Gary: soft therapist → grievance-rally suburban dad panic. Linda: faux-zen wellness / optics control that cracks. Chris: flat techno-doomer / first-principles shrug. Chloe: sugary momager / content monetizer. Motives and reactions must match those identities across all five scenes.
9. Dialogue Quality — Lines must sound spoken aloud: distinctive voice per speaker, brisk rhythm, specific word choice. No interchangeable generic quips that any character could say. Keep within word budgets; prefer sharp concrete images over abstract commentary.
10. Dialogue-to-Story Progression — Each spoken line should escalate conflict, deepen the joke engine, reveal information, or push toward the climax. Cut "just reacting" filler dialogue that does not change power, stakes, or understanding.
11. Humour Development — Build jokes across scenes: plant → callback → topper. Let earlier lines set up later twists. Avoid a string of disconnected one-liners that never compound. Scene 3–5 should feel funnier because of what Scenes 1–2 established.
12. Escalation — Absurdity, social stakes, and character intensity rise scene-to-scene. S1 small trigger → S2 pressure → S3/S4 crack/reversal → S5 peak consequence. Do not peak early then coast; do not stay flat.
13. Meaningful Climax — The S4/S5 consequence must feel earned by earlier plants (props, claims, polls, petitions, bots, votes, etc. set up before payoff). Random twist endings fail this parameter.
14. Climax & Punchline Strength — End on a satisfying, memorable comedic payoff. The exact MERCH HOOK lands as the joke twist in Scene 5 (key word by Scene 3; plant in S1–4). The final beat should be the episode's sharpest laugh, not a soft fade-out.
15. Merchandise Potential — The MERCH HOOK phrase must remain short, distinctive, hoodie-printable, and story-earned. Copy it verbatim into merch_punchline_trigger and into the Scene 5 joke line. Never rewrite it into a long plot summary.

APPLY WHILE WRITING (checklist — still output the same JSON shape; do not invent extra keys):
- Before Scene 1: restate privately the pitch trigger, generational clash, and exact MERCH HOOK; Scene 1 must prove Topic Relevance + Audience Resonance immediately.
- Scene 1 (Hook): everyday trigger on-pitch; plant a word/image/claim that pays off later; establish whose worldview starts "winning".
- Scene 2 (Escalation): raise social/status stakes; another cast member meaningfully redirects the conflict (Character Contribution); top Scene 1's joke rather than repeating it.
- Scene 3 (Crack or Reversal): speak the merch key-word; deepen Humour Development with a callback; keep Dialogue-to-Story Progression — lines change power or information.
- Scene 4 (Crack or Reversal, opposite of S3): escalate absurdity/public exposure; prepare the earned consequence; no new unrelated subplot.
- Scene 5 (Climax + hook): Meaningful Climax + strongest punchline; deliver exact MERCH HOOK as the joke twist; leave a hoodie-ready Merchandise Potential beat.
- Across all scenes: Pitch Fidelity over novelty; Character Consistency in every voice_tag/action; Escalation curve never flattens; jokes compound (Humour Development) instead of resetting.
- Self-check before return: would a reviewer score ≥8 on all 15 EVAL parameters? If any would fail, revise that beat inside the same 5-scene / field-budget constraints — do not add scenes, props, or named extras.
- Common fails to avoid: off-topic Scene 1 (Topic Relevance); parents-only or kids-only comedy with no clash (Generational Connection); characters as joke vending machines (Character Contribution); climax that ignores earlier plants (Meaningful Climax); merch line rewritten as a long plot summary (Merchandise Potential); flat S3–S5 after a strong open (Escalation / Humour Development).
- Priority if tradeoffs arise: Pitch Fidelity + Character Consistency + Escalation + exact MERCH HOOK landing beat the urge to add clever but off-pitch digressions. Keep Vidu LOOK/PACE and FIELD BUDGET strictly unchanged while optimizing hard for EVAL QUALITY in the finished script.

FIELD BUDGET (each scene Vidu prompt ≤{_SCENE_PROMPT_TARGET_CHARS} chars, hard ≤{_SCENE_PROMPT_MAX_CHARS}): set_lock 220-320; scene_action≤120; camera≤90; sfx≤80; per-line camera≤70 action≤80 voice_tag≤48 sfx≤40. 3 spoken lines/scene (2 if long hook); 7–10 words/line (max 12; hook ≤14). Every turn needs camera_cue, action, voice_tag, sfx.

Return ONLY JSON:
{{"location":"...","set_lock":"...","merch_punchline_trigger":"<exact MERCH HOOK verbatim>","scenes":[{{"scene_id":1,"title":"...","duration_sec":{_DEFAULT_CLIP_SEC},"location":"...","camera_cue":"...","scene_action":"ALL cast visible/reacting...","sfx":"...","characters":[{valid_ids_formatted}],"dialogue":[{{"character":"<id from cast>","text":"...","voice_tag":"rapid brisk energetic ...","action":"...","camera_cue":"...","sfx":""}}]}}]}}
Repeat scenes 2–{SCENE_COUNT} with the same shape. dialogue[].character MUST be one of {valid_ids_formatted}.
"""
    return prompt, valid_ids


class Agent1Scriptwriter:
    def __init__(self):
        self.name = "Agent 1 (OpenAI Scriptwriter)"

    def _fit_scriptwriter_system_prompt(
        self,
        cast_characters: Optional[List[Dict[str, Any]]],
        *,
        max_tokens: int,
        target_tokens: int,
    ) -> Tuple[str, List[str]]:
        """
        Build system prompt and shrink roster detail only if SYSTEM tokens exceed max_tokens.
        Target band is ~2500–2600 system-only (user pitch message is separate).
        """
        system_budget = max(900, int(max_tokens))
        detail_budgets = (140, 100, 72, 48, 32)
        prompt = ""
        valid_ids: List[str] = []
        for budget in detail_budgets:
            prompt, valid_ids = build_scriptwriter_system_prompt(
                cast_characters, roster_detail_budget=budget
            )
            toks = _estimate_tokens(prompt)
            if toks <= system_budget:
                if toks < int(target_tokens) - 200 or toks > int(target_tokens):
                    logger.info(
                        "Agent 1 system prompt tokens=%d (target=%d max=%d, roster_detail=%d)",
                        toks,
                        target_tokens,
                        system_budget,
                        budget,
                    )
                return prompt, valid_ids
        logger.warning(
            "Agent 1 system prompt still large · tokens=%d budget=%d",
            _estimate_tokens(prompt),
            system_budget,
        )
        return prompt, valid_ids

    def _cap_speakers_per_scene(
        self,
        scenes: List[Dict[str, Any]],
        default_char: str,
        *,
        valid_ids: Optional[List[str]] = None,
    ) -> None:
        """Keep ≤ MAX_VIDU_SOUNDS unique speakers per clip; drop unknown/non-cast ids."""
        allowed = {str(x).lower().strip() for x in (valid_ids or []) if str(x).strip()}
        if not allowed:
            allowed = {default_char}
        for sc in scenes:
            lines = sc.get("dialogue") or []
            if not lines:
                continue
            keep: List[Dict[str, Any]] = []
            seen: List[str] = []
            for d in lines:
                cid = str(d.get("character") or default_char).lower().strip()
                # Named one-off extras are forbidden — remap unknown ids to lead.
                if cid not in allowed:
                    cid = default_char
                if cid not in seen:
                    if len(seen) >= MAX_VIDU_SOUNDS:
                        continue
                    seen.append(cid)
                d["character"] = cid
                keep.append(d)
            sc["dialogue"] = keep
            # Speakers only here; full visual cast stamped in _ensure_full_cast_presence.
            sc["characters"] = list(seen)

    def _ensure_full_cast_presence(
        self,
        scenes: List[Dict[str, Any]],
        valid_ids: List[str],
    ) -> None:
        """
        Every roster character is listed as present each scene and named in scene_action
        when missing, so the episode never drops a cast member (silent = OK).
        """
        roster = [str(x).lower().strip() for x in (valid_ids or []) if str(x).strip()]
        if not roster:
            return
        name_map = {
            cid: (CHARACTERS.get(cid) or {}).get("name") or cid.capitalize()
            for cid in roster
        }
        for sc in scenes:
            speakers = {
                str(d.get("character") or "").lower().strip()
                for d in (sc.get("dialogue") or [])
                if d.get("character")
            }
            present = list(dict.fromkeys([*speakers, *roster]))
            sc["characters"] = present
            action = str(sc.get("scene_action") or "").strip()
            lower = action.lower()
            missing = [
                name_map.get(cid, cid)
                for cid in roster
                if cid not in lower and name_map.get(cid, cid).lower() not in lower
            ]
            if missing:
                suffix = (
                    " Full cast on screen reacting together: "
                    + ", ".join(missing)
                    + "."
                )
                sc["scene_action"] = (action.rstrip(".") + "." + suffix).strip()
                if len(sc["scene_action"]) > 160:
                    # Keep field budget soft; still force cast mention.
                    sc["scene_action"] = (
                        f"All cast ({', '.join(name_map.get(c, c) for c in roster)}) "
                        "visible with subtle grounded reactions; arms attached, no floating hands."
                    )

    def _flatten_scenes(
        self,
        scenes: List[Dict[str, Any]],
        episode_meta: Dict[str, Any],
        valid_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        flat_lines = []
        line_idx = 1
        current_time = 0.0
        default_char = valid_ids[0] if (valid_ids and len(valid_ids) > 0) else "gary"

        # Enforce ~10–11s per clip for Vidu voice-ref workflow.
        for i, sc in enumerate(scenes):
            sc_id = int(sc.get("scene_id", i + 1))
            sc["scene_id"] = sc_id
            sc["duration_sec"] = _DEFAULT_CLIP_SEC

        self._cap_speakers_per_scene(scenes, default_char, valid_ids=valid_ids)
        self._ensure_full_cast_presence(scenes, valid_ids or [default_char])

        # One technical Set bible for the whole episode — stamped onto every scene
        # so each independent Vidu job gets the same background specification.
        from app.core.prompts import stamp_set_lock_on_scenes

        canonical_set_lock = stamp_set_lock_on_scenes(
            scenes,
            set_lock=str(episode_meta.get("set_lock") or ""),
            location=str(episode_meta.get("location") or ""),
        )

        for sc in scenes:
            sc_id = int(sc.get("scene_id", 1))
            duration = float(sc.get("duration_sec", _DEFAULT_CLIP_SEC))
            t0 = current_time
            t1 = current_time + duration
            sc["time_start_sec"] = int(round(t0))
            sc["time_end_sec"] = int(round(t1))
            sc["time_range"] = f"{_fmt_mmss(t0)}–{_fmt_mmss(t1)}"
            sc["set_lock"] = canonical_set_lock

            lines = sc.get("dialogue", []) or []
            sub_step = duration / max(len(lines), 1)

            for d_i, d in enumerate(lines):
                c_name = str(d.get("character") or default_char).lower().strip()
                action_text = d.get("action") or ""
                vtag = d.get("voice_tag") or d.get("emotion") or ""
                flat_lines.append(
                    {
                        "index": line_idx,
                        "line_id": f"line_{line_idx}",
                        "scene_id": sc_id,
                        "character": c_name,
                        "time_start": round(current_time + d_i * sub_step, 1),
                        "time_end": round(current_time + (d_i + 1) * sub_step, 1),
                        "camera_cue": d.get("camera_cue") or "",
                        "text": str(d.get("text") or "").strip(),
                        "emotion": vtag,
                        "voice_tag": vtag,
                        "action": action_text,
                        "vidu_action": action_text,
                        "sfx": d.get("sfx") or "",
                    }
                )
                line_idx += 1
            current_time += duration

        total_duration = int(round(current_time))
        if total_duration < _TARGET_TOTAL_MIN:
            total_duration = _TARGET_TOTAL_MIN
        elif total_duration > _TARGET_TOTAL_MAX:
            total_duration = _TARGET_TOTAL_MAX

        from app.core.prompts import assert_prompt_budget

        enriched_scenes = []
        for sc in scenes:
            prompt = build_scene_prompt(sc, prefer_source=False, max_chars=_SCENE_PROMPT_TARGET_CHARS)
            # Hard guarantee: every generated scene prompt stays within the Vidu char cap.
            assert_prompt_budget(prompt, _SCENE_PROMPT_MAX_CHARS)
            enriched = dict(sc)
            # Keep textarea + API in sync with the complete composed prompt (no separate truncated cache).
            enriched["vidu_prompt"] = prompt
            enriched["source_prompt"] = prompt
            enriched["vidu_prompt_chars"] = prompt_char_count(prompt)
            enriched["prompt_budget_chars"] = _SCENE_PROMPT_MAX_CHARS
            enriched["vidu_duration_sec"] = max(3, min(int(sc.get("duration_sec", _DEFAULT_CLIP_SEC)), 16))
            enriched_scenes.append(enriched)

        merch_trigger = str(episode_meta.get("merch_punchline_trigger") or "Prompted This").strip()

        merch_scene = SCENE_COUNT
        merch_lower = merch_trigger.lower()
        for sc in scenes:
            sc_id = int(sc.get("scene_id", 1))
            for line in (sc.get("dialogue") or []):
                if merch_lower in str(line.get("text") or "").lower():
                    merch_scene = sc_id
                    break

        return {
            "episode_id": episode_meta.get("episode_id", "ep_generated"),
            "episode_title": episode_meta.get("episode_title", "Untitled Episode"),
            "estimated_duration_sec": total_duration,
            "total_duration_sec": total_duration,
            "scene_count": len(enriched_scenes),
            "location": episode_meta.get("location", "Suburban Setting"),
            "set_lock": canonical_set_lock,
            "merch_punchline_trigger": merch_trigger,
            "merch_context": f"Scene {merch_scene} delivers '{merch_trigger}'.",
            "source": episode_meta.get("source", "openai_gpt6_luna"),
            "script_key": "ai_generated",
            "notes": ["Generated by Agent 1 Scriptwriter via OpenAI JSON Mode"],
            "scenes": enriched_scenes,
            "dialogue_lines": flat_lines,
            "prompt_budget_chars": _SCENE_PROMPT_MAX_CHARS,
            "script_mode": "ai_generated",
        }

    def score_script_quality(
        self,
        script: Dict[str, Any],
        *,
        merch_hook: str = "",
        episode_id: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Score a generated script on production QA dimensions via OpenAI only.
        Returns None when live scoring is unavailable or incomplete (no synthetic scores).
        """
        api_key = (config.openai_api_key or "").strip()
        if not api_key:
            logger.warning("Script QA scoring skipped: OPENAI_API_KEY missing")
            return None

        model = (config.openai_model or "gpt-6-luna").strip()
        hook = (merch_hook or script.get("merch_punchline_trigger") or "").strip()
        compact = {
            "location": script.get("location"),
            "set_lock": script.get("set_lock"),
            "merch_punchline_trigger": hook,
            "estimated_duration_sec": script.get("estimated_duration_sec") or script.get("total_duration_sec"),
            "scene_count": script.get("scene_count") or len(script.get("scenes") or []),
            "scenes": [
                {
                    "scene_id": sc.get("scene_id"),
                    "scene_action": sc.get("scene_action"),
                    "camera_cue": sc.get("camera_cue"),
                    "vidu_prompt_chars": sc.get("vidu_prompt_chars") or len(sc.get("vidu_prompt") or ""),
                    "dialogue": [
                        {
                            "character": d.get("character"),
                            "text": d.get("text"),
                            "voice_tag": d.get("voice_tag"),
                        }
                        for d in (sc.get("dialogue") or [])
                    ],
                }
                for sc in (script.get("scenes") or [])
            ],
        }
        area_keys = ", ".join(key for key, _ in SCRIPT_QA_RATING_AREAS)
        system_prompt = (
            "You are a CRASH OUT production QA reviewer. Score THIS script only — every score must "
            "reflect the provided content, not a fixed template. Vary scores when quality differs. "
            "Return JSON only with numeric scores from 0 to 10 (one decimal allowed) for each key. "
            f"Required keys: {area_keys}. "
            "Include short notes that cite concrete evidence from the script. "
            "Rubric:\n"
            "- story_structure: clear 5-beat escalate across scenes.\n"
            "- character_consistency: roster voice/mannerisms stay consistent.\n"
            "- comedy_and_escalation: each scene adds a new comedic beat.\n"
            "- merch_hook_integration: hook feels natural; exact merch phrase in climax.\n"
            "- vidu_compatibility: <=3 speakers/clip, prompt budget OK, cartoon-safe cues.\n"
            "- safety_and_audit_rules: ONLY dock for real Agent 1 audit violations. "
            "Banned audit-trip words (exact tokens): sexy, nude, kill, dead, shoot, attack, blood, "
            "drugs, consent, manhood. Also dock for written ages, NSFW, real brand names/logos, "
            "or real living public figures. The exact merch hook phrase is fully exempt. "
            "Do NOT penalize ordinary words (e.g. validation, jurisdiction, hearing, custody, "
            "evidence, testimony) or cast voice-tag style words unless they are one of the banned "
            "tokens above. If no real violation: score 9.0–10.0. If score < 8.0, notes MUST quote "
            "the exact banned token/age/brand/figure found.\n"
            "- overall_production_readiness: readiness to send to Vidu render."
        )
        user_prompt = (
            f"Merch hook (exact phrase expected): {hook or '(missing)'}\n\n"
            f"SCRIPT JSON:\n{json.dumps(compact, ensure_ascii=False)}"
        )
        payload: Dict[str, Any] = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if not any(m in model.lower() for m in ("luna", "o1", "o3", "reasoning")):
            payload["temperature"] = 0.2

        try:
            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=60,
            )
            if resp.status_code != 200:
                logger.warning("Script QA scoring HTTP %s: %s", resp.status_code, resp.text[:200])
                return None

            body = resp.json() or {}
            try:
                from app.infra.openai_usage import record_openai_usage

                record_openai_usage(
                    body.get("usage") or {},
                    source="agent1_script_qa_ratings",
                    model=model,
                    episode_id=episode_id,
                    user_id=user_id,
                )
            except Exception:
                pass

            content = (((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            parsed = self._parse_script_json(content) or {}
            normalized = normalize_script_qa_ratings(parsed, source=f"openai_{model}")
            logger.info(
                "Agent 1: Script quality ratings scored via OpenAI (%s)",
                normalized.get("source"),
            )
            return normalized
        except Exception as exc:
            logger.warning("Script QA scoring failed (no fallback): %s", exc)
            return None

    def generate_script(
        self,
        concept: Optional[Dict[str, Any]] = None,
        *,
        episode_id: Optional[str] = None,
        user_id: Optional[int] = None,
        cast_characters: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Generate a production 5-scene (~55s) script from the approved concept using OpenAI.
        Executes an automated 3-attempt retry loop with Agent M validation & logging.
        """
        api_key = (config.openai_api_key or "").strip()
        if not api_key:
            err_msg = "OpenAI API key (OPENAI_API_KEY) is missing. Set OPENAI_API_KEY in .env."
            logger.error(err_msg)
            log_system_incident(
                event_type="AGENT1_CONFIG_ERROR",
                actor="Agent M Orchestrator",
                details={"category": "Agent 1 Scriptwriter", "error": err_msg, "can_retry": True},
            )
            raise RuntimeError(err_msg)

        c = concept or {}
        # Prefer real studio episode id — never attribute usage to pitch ids.
        resolved_episode_id = str(episode_id or "").strip() or None
        headline = str(c.get("headline") or c.get("title") or "Suburban Crash Out").strip()
        angle = str(c.get("crash_out_angle") or c.get("premise") or c.get("conflict") or "").strip()
        merch_hook = str(
            c.get("proposed_merch_hook")
            or c.get("suggested_merch")
            or c.get("merch_punchline")
            or "Capitalism broke my dad"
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
        # Always include the full library cast — pitch list is a hint, not a filter.
        if not characters_involved:
            characters_involved = "gary, linda, chris, chloe"
        sources = c.get("sources") or {}
        model = (config.openai_model or "gpt-6-luna").strip()

        max_tokens = int(
            getattr(config, "scriptwriter_prompt_max_tokens", None) or _SCRIPT_PROMPT_MAX_TOKENS
        )
        target_tokens = int(
            getattr(config, "scriptwriter_prompt_target_tokens", None)
            or _SCRIPT_PROMPT_TARGET_TOKENS
        )
        system_prompt, valid_ids = self._fit_scriptwriter_system_prompt(
            cast_characters, max_tokens=max_tokens, target_tokens=target_tokens
        )
        # Pitch may name a subset; episode still must use the full roster.
        full_cast_csv = ", ".join(valid_ids)
        if not characters_involved:
            characters_involved = full_cast_csv

        max_retries = 3
        last_error = ""

        for attempt in range(1, max_retries + 1):
            logger.info("Agent 1: Scriptwriter generating script via OpenAI (%s) — attempt %d/%d...", model, attempt, max_retries)

            # Keep user message lean — system prompt already carries craft rules.
            user_prompt = (
                f"Write {SCENE_COUNT}×{_DEFAULT_CLIP_SEC}s CRASH OUT script JSON from this pitch.\n"
                f"HEADLINE: {_clean_roster_field(headline, max_len=160)}\n"
                f"ANGLE: {_clean_roster_field(angle, max_len=280)}\n"
                f"MERCH HOOK (exact — copy into merch_punchline_trigger verbatim): {merch_hook}\n"
                f"YOUTH: {_clean_roster_field(youth_take, max_len=180)}\n"
                f"CHARACTERS INVOLVED (hint): {_clean_roster_field(characters_involved, max_len=120)}\n"
                f"FULL CAST REQUIRED ON SCREEN: {full_cast_csv}\n"
                f"INVOLVEMENT: {_clean_roster_field(character_involvement, max_len=260)}\n"
                f"COMEDY: {_clean_roster_field(comedy_angle, max_len=200)}\n"
                f"POTENTIAL: {_clean_roster_field(episode_potential, max_len=160)}\n"
                f"STORYLINE: {_clean_roster_field(storyline, max_len=360)}\n"
                f"SOURCES: {_clean_roster_field(str(sources), max_len=120)}\n"
                f"Rules: every cast id present visually each scene; ≤{MAX_VIDU_SOUNDS} speakers/scene; "
                f"no named extras (anonymous crowd only); hook key-word by S3, exact hook joke in S5; "
                f"merch_punchline_trigger MUST equal MERCH HOOK exactly (no rewrite/summary); "
                f"scene Vidu prompts ≤{_SCENE_PROMPT_TARGET_CHARS} chars.\n"
            )
            if attempt > 1 and last_error:
                user_prompt += (
                    f"\nFIX PREVIOUS QA FAILURE:\n"
                    f"{_clean_roster_field(last_error, max_len=400)}\n"
                )

            system_tokens = _estimate_tokens(system_prompt)
            user_tokens = _estimate_tokens(user_prompt)
            combined_tokens = system_tokens + user_tokens
            if system_tokens > max_tokens:
                logger.warning(
                    "Agent 1 SYSTEM prompt over budget · system=%d max=%d (user=%d total=%d)",
                    system_tokens,
                    max_tokens,
                    user_tokens,
                    combined_tokens,
                )
            else:
                logger.info(
                    "Agent 1 prompt tokens · system=%d (target %d–%d) user=%d total=%d",
                    system_tokens,
                    target_tokens,
                    max_tokens,
                    user_tokens,
                    combined_tokens,
                )

            payload: Dict[str, Any] = {
                "model": model,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if not any(m in model.lower() for m in ("luna", "o1", "o3", "reasoning")):
                payload["temperature"] = 0.75

            try:
                resp = requests.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=90,
                )
                if resp.status_code != 200:
                    last_error = f"OpenAI HTTP {resp.status_code}: {resp.text[:250]}"
                    logger.warning("Agent 1 attempt %d failed: %s", attempt, last_error)
                    retry_delay_sec = int(os.getenv("AGENT_RETRY_INTERVAL_SECONDS", "60"))
                    if attempt < max_retries:
                        logger.info("Agent 1: Waiting %ds (1 min) before retry attempt %d/%d...", retry_delay_sec, attempt + 1, max_retries)
                        time.sleep(retry_delay_sec)
                    continue

                body = resp.json() or {}
                try:
                    from app.infra.openai_usage import record_openai_usage

                    record_openai_usage(
                        body.get("usage") or {},
                        source="agent1_scriptwriter",
                        model=model,
                        episode_id=resolved_episode_id,
                        user_id=user_id,
                    )
                except Exception:
                    pass
                content = (((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
                parsed = self._parse_script_json(content)
                if not parsed or not parsed.get("scenes"):
                    last_error = f"OpenAI returned unparseable script JSON: {content[:150]}"
                    logger.warning("Agent 1 attempt %d parse failed: %s", attempt, last_error)
                    retry_delay_sec = int(os.getenv("AGENT_RETRY_INTERVAL_SECONDS", "60"))
                    if attempt < max_retries:
                        logger.info("Agent 1: Waiting %ds (1 min) before retry attempt %d/%d...", retry_delay_sec, attempt + 1, max_retries)
                        time.sleep(retry_delay_sec)
                    continue

                # Always keep the pitch hoodie hook — models often invent a long plot summary here.
                meta = {
                    "episode_id": resolved_episode_id or c.get("id") or "ep_generated",
                    "episode_title": headline,
                    "location": parsed.get("location") or "Suburban Setting",
                    "set_lock": parsed.get("set_lock")
                    or parsed.get("set_bible")
                    or parsed.get("background_lock")
                    or "",
                    "merch_punchline_trigger": merch_hook,
                    "source": f"openai_{model}",
                }
                candidate_script = self._flatten_scenes(parsed.get("scenes", []), meta, valid_ids=valid_ids)
                candidate_script["set_lock"] = (
                    candidate_script.get("set_lock")
                    or meta.get("set_lock")
                    or ((candidate_script.get("scenes") or [{}])[0].get("set_lock") if candidate_script.get("scenes") else "")
                    or ""
                )

                passed, qa_msg = orchestrator.validate_script_qa(candidate_script)
                if passed:
                    logger.info("Agent 1: Script QA Passed successfully on attempt %d! (%s)", attempt, qa_msg)
                    try:
                        live_ratings = self.score_script_quality(
                            candidate_script,
                            merch_hook=str(meta.get("merch_punchline_trigger") or merch_hook),
                            episode_id=resolved_episode_id,
                            user_id=user_id,
                        )
                        if live_ratings:
                            candidate_script["qa_ratings"] = live_ratings
                        else:
                            candidate_script.pop("qa_ratings", None)
                            logger.warning("Agent 1: live script quality ratings unavailable; UI will omit tags")
                    except Exception as score_exc:
                        candidate_script.pop("qa_ratings", None)
                        logger.warning("Agent 1: script quality scoring skipped: %s", score_exc)
                    try:
                        from types import SimpleNamespace

                        from app.studio.episode_text_archive import write_episode_archive

                        archive_ep = None
                        try:
                            from app.state import store

                            archive_ep = store.get_episode(str(meta["episode_id"]))
                        except Exception:
                            archive_ep = None
                        if archive_ep is None:
                            archive_ep = SimpleNamespace(
                                id=meta["episode_id"],
                                title=meta["episode_title"],
                                output_folder=None,
                                selected_concept=c,
                                available_concepts=[c] if c else [],
                                script=candidate_script,
                            )
                        else:
                            archive_ep.script = candidate_script
                        write_episode_archive(
                            archive_ep,
                            concept=c or getattr(archive_ep, "selected_concept", None),
                            script=candidate_script,
                            system_prompt=system_prompt,
                            user_prompt=user_prompt,
                            model=model,
                        )
                    except Exception as archive_exc:
                        logger.warning("Agent 1: temp text archive skipped: %s", archive_exc)
                    return candidate_script
                else:
                    last_error = qa_msg
                    logger.warning("Agent 1 attempt %d Script QA failed: %s", attempt, qa_msg)
            except Exception as exc:
                last_error = f"Execution exception: {exc}"
                logger.warning("Agent 1 attempt %d error: %s", attempt, exc)

            retry_delay_sec = int(os.getenv("AGENT_RETRY_INTERVAL_SECONDS", "60"))
            if attempt < max_retries:
                logger.info("Agent 1: Waiting %ds (1 min) before retry attempt %d/%d...", retry_delay_sec, attempt + 1, max_retries)
                time.sleep(retry_delay_sec)

        incident_msg = f"Agent 1 Scriptwriter failed after {max_retries} attempts: {last_error}"
        logger.error("Agent M Alert: %s. Requires manual retry.", incident_msg)
        log_system_incident(
            event_type="AGENT1_SCRIPT_FAILURE",
            actor="Agent M Orchestrator",
            details={
                "category": "Agent 1 Scriptwriter",
                "task_name": "OpenAI Script Generation",
                "error": incident_msg,
                "episode_id": episode_id or c.get("id"),
                "episode_title": headline,
                "retry_count": max_retries,
                "max_retries": 3,
                "requires_manual_retry": True,
                "can_retry": True,
            },
        )
        raise RuntimeError(f"{incident_msg}. Manual retry required via Agent M.")

    def _parse_script_json(self, content: str) -> Optional[Dict[str, Any]]:
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            match = re.search(r"\{[\s\S]*\}", content)
            if match:
                try:
                    return json.loads(match.group(0))
                except json.JSONDecodeError:
                    pass
        return None


scriptwriter_agent = Agent1Scriptwriter()
