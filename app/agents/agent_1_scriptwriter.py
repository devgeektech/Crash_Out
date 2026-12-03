"""
Agent 1: Scriptwriter Agent.
Transforms approved Gate 1 concept/pitch into a 5-scene (~55s) episodic script
with active character roster, embedding the dynamic merch hook naturally across scenes
and synthesizing Vidu Q4 multi-character prompts (<= 2000 chars per scene).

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
from app.core.personas import CHARACTERS, MAX_VIDU_SOUNDS, SCENE_COUNT, SCENE_DURATION_SEC
from app.core.prompts import build_scene_prompt, prompt_char_count
from app.db import log_system_incident

logger = logging.getLogger(__name__)

# Five ~11s clips → 55s master (FFmpeg merge unchanged).
_TARGET_TOTAL_MIN = 50
_TARGET_TOTAL_MAX = 58
_DEFAULT_CLIP_SEC = SCENE_DURATION_SEC  # 11


def _fmt_mmss(sec: float) -> str:
    s = max(0, int(round(sec)))
    return f"{s // 60:02d}:{s % 60:02d}"


def build_scriptwriter_system_prompt(cast_characters: Optional[List[Dict[str, Any]]] = None) -> Tuple[str, List[str]]:
    """
    Build a dynamic system prompt synchronized with the Character Library.
    Pulls character details (archetype, mannerisms, psychological profile, voice)
    so newly added or edited characters in the UI are immediately respected.
    """
    from app.studio.characters import list_characters

    try:
        chars = cast_characters or list_characters()
    except Exception:
        chars = []

    if not chars:
        from app.core.personas import CHARACTERS
        chars = list(CHARACTERS.values())

    roster_lines = []
    valid_ids = []
    display_names = []

    for c in chars:
        cid = str(c.get("id") or "").lower().strip()
        cname = str(c.get("name") or cid.capitalize()).strip()
        age_val = c.get("age")
        age_str = f"({age_val})" if age_val else ""
        role = str(c.get("role") or "").strip()
        archetype = str(c.get("archetype") or "").strip()
        desc = str(c.get("description") or "").strip()
        mannerisms = str(c.get("personality") or "").strip()
        voice_tone = str((c.get("voice") or {}).get("tone") or "").strip()

        detail_parts = []
        if archetype:
            detail_parts.append(archetype)
        if role:
            detail_parts.append(f"Role: {role}")
        if desc:
            detail_parts.append(desc)
        if mannerisms:
            detail_parts.append(f"Mannerisms: {mannerisms}")
        if voice_tone:
            detail_parts.append(f"Voice: {voice_tone}")

        summary = ". ".join(detail_parts) if detail_parts else "Suburban character in CRASH OUT universe."
        roster_lines.append(f"- {cname.upper()} {age_str} [character_id: \"{cid}\"]: {summary}")
        valid_ids.append(cid)
        display_names.append(cname)

    roster_text = "\n".join(roster_lines)
    valid_ids_formatted = ", ".join(f'"{cid}"' for cid in valid_ids)
    names_formatted = ", ".join(display_names)

    from app.core.vidu_guardrails import guardrail_system_instructions

    prompt = f"""You are the lead dialogue scriptwriter for CRASH OUT, a satirical 2D animated cartoon sitcom web series (South Park meets Arrested Development in modern US suburbia).

{guardrail_system_instructions()}

CAST & CHARACTER ROSTER (Directly synchronized from Studio Character Library):
{roster_text}

EPISODIC STRUCTURE (EXACTLY {SCENE_COUNT} SCENES, ~55 SECONDS TOTAL RUNTIME):
- Scene 1 (Hook & Setup): EXACTLY {_DEFAULT_CLIP_SEC} seconds. Characters arrive; real-world news signal triggers anxiety or absurdity.
- Scene 2 (Escalation): EXACTLY {_DEFAULT_CLIP_SEC} seconds. Conflict intensifies; flaws flare; dry commentary.
- Scene 3 (The Crack): EXACTLY {_DEFAULT_CLIP_SEC} seconds. Social collapse peaks in public view.
- Scene 4 (Spiral): EXACTLY {_DEFAULT_CLIP_SEC} seconds. Fallout spreads; another character angle or complication.
- Scene 5 (The Crash Out & Climax): EXACTLY {_DEFAULT_CLIP_SEC} seconds. Climax and comedic fallout. Total episode MUST be {_TARGET_TOTAL_MIN}–{_TARGET_TOTAL_MAX}s (prefer 55s).

FREE DIALOGUE + VOICE CAP:
1. DIALOGUE (FREE / NATURAL — NO TURN OR WORD COUNT CAP):
   - Write natural satirical banter that fits a ~{_DEFAULT_CLIP_SEC}s 9:16 clip.
   - Same character MAY speak multiple times in one scene; back-and-forth is encouraged when funny.
   - Do NOT force a fixed number of turns or words per line — let the comedy dictate density.
   - Leave room for physical comedy; spoken lines should still be deliverable inside the clip runtime.
2. VOICE / CAST LIMIT PER CLIP (ONLY HARD CAP — VIDU):
   - Vidu accepts at most {MAX_VIDU_SOUNDS} audio voice references per clip.
   - Each scene MUST use at most {MAX_VIDU_SOUNDS} unique speaking character_ids.
   - The same speaker can have as many lines as needed; the limit is unique voices, not line count.
   - If more cast members are present visually, they react silently (no spoken lines) in that clip.
3. CINEMATIC DIRECTING CUES & 2000-CHAR PROMPT BUDGET:
   - Stay within Vidu Q4's 2000-character budget per scene (prefer filling the prompt with strong dialogue + cues).
   - Every dialogue turn MUST have its own camera movement, physical action, and sound cue:
     - `camera_cue`: Specific cinematic camera cut or shot framing this speaker.
     - `action`: Specific physical body action, hand movement, or facial reaction while talking.
     - `voice_tag`: Distinct vocal delivery and emotional tone.
     - `sfx`: Specific sound event on this line or empty string.
   - Scene-level:
     - `scene_action`: 2–3 detailed sentences for environment, props, lighting, positioning.
     - `camera_cue`: Master 9:16 vertical camera setup for the clip.
     - `sfx`: Layered ambient sound effects for the scene.
4. DYNAMIC CAST ROSTER:
   - ONLY use valid character IDs from the active registered roster: {valid_ids_formatted}. The active cast ({names_formatted}) should be engaged across the episode (spread speakers across clips so all get lines over the full episode).
5. SCENE DURATIONS:
   - Must follow: every scene {_DEFAULT_CLIP_SEC}s (±0), total ~55s ({_TARGET_TOTAL_MIN}–{_TARGET_TOTAL_MAX}s).
6. SATIRICAL MERCH HOOK (ANY SCENE):
   - A speaking character MUST naturally deliver the exact "proposed_merch_hook" in their dialogue text in ANY scene where it best lands with maximum comedic punch.
7. Return ONLY valid JSON matching this schema:
{{
  "location": "Specific primary location (e.g. Apple Store Genius Bar, Costco Bulk Aisle, Bleachers)",
  "merch_punchline_trigger": "Exact punchline phrase matching proposed_merch_hook (spoken in any scene, at least 5 characters)",
  "scenes": [
    {{
      "scene_id": 1,
      "title": "Scene 1: ...",
      "duration_sec": {_DEFAULT_CLIP_SEC},
      "location": "...",
      "camera_cue": "Wide 9:16 vertical tracking shot, low angle...",
      "scene_action": "Detailed comedic physical staging...",
      "sfx": "Master sound effect and environmental audio cues...",
      "dialogue": [
        {{
          "character": "<valid_character_id>",
          "text": "natural spoken dialogue (any length that fits the clip)",
          "voice_tag": "emotional vocal delivery",
          "action": "specific physical body action or facial reaction while speaking",
          "camera_cue": "specific camera cut or framing for this turn",
          "sfx": "sound trigger occurring on this line or empty string"
        }}
      ]
    }},
    {{ "scene_id": 2, "title": "Scene 2: ...", "duration_sec": {_DEFAULT_CLIP_SEC}, "location": "...", "camera_cue": "...", "scene_action": "...", "sfx": "...", "dialogue": [...] }},
    {{ "scene_id": 3, "title": "Scene 3: ...", "duration_sec": {_DEFAULT_CLIP_SEC}, "location": "...", "camera_cue": "...", "scene_action": "...", "sfx": "...", "dialogue": [...] }},
    {{ "scene_id": 4, "title": "Scene 4: ...", "duration_sec": {_DEFAULT_CLIP_SEC}, "location": "...", "camera_cue": "...", "scene_action": "...", "sfx": "...", "dialogue": [...] }},
    {{ "scene_id": 5, "title": "Scene 5: ...", "duration_sec": {_DEFAULT_CLIP_SEC}, "location": "...", "camera_cue": "...", "scene_action": "...", "sfx": "...", "dialogue": [...] }}
  ]
}}
"""
    return prompt, valid_ids


class Agent1Scriptwriter:
    def __init__(self):
        self.name = "Agent 1 (OpenAI Scriptwriter)"

    def _cap_speakers_per_scene(self, scenes: List[Dict[str, Any]], default_char: str) -> None:
        """Keep ≤ MAX_VIDU_SOUNDS unique speakers per clip (Vidu sounds limit)."""
        for sc in scenes:
            lines = sc.get("dialogue") or []
            if not lines:
                continue
            keep: List[Dict[str, Any]] = []
            seen: List[str] = []
            for d in lines:
                cid = str(d.get("character") or default_char).lower().strip()
                if cid not in seen:
                    if len(seen) >= MAX_VIDU_SOUNDS:
                        continue
                    seen.append(cid)
                d["character"] = cid
                keep.append(d)
            sc["dialogue"] = keep
            sc["characters"] = list(seen)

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

        self._cap_speakers_per_scene(scenes, default_char)

        for sc in scenes:
            sc_id = int(sc.get("scene_id", 1))
            duration = float(sc.get("duration_sec", _DEFAULT_CLIP_SEC))
            t0 = current_time
            t1 = current_time + duration
            sc["time_start_sec"] = int(round(t0))
            sc["time_end_sec"] = int(round(t1))
            sc["time_range"] = f"{_fmt_mmss(t0)}–{_fmt_mmss(t1)}"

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

        enriched_scenes = []
        for sc in scenes:
            prompt = build_scene_prompt(sc, prefer_source=False)
            enriched = dict(sc)
            enriched["vidu_prompt"] = prompt
            enriched["vidu_prompt_chars"] = prompt_char_count(prompt)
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
            "merch_punchline_trigger": merch_trigger,
            "merch_context": f"Scene {merch_scene} delivers '{merch_trigger}'.",
            "source": episode_meta.get("source", "openai_gpt6_luna"),
            "script_key": "ai_generated",
            "notes": ["Generated by Agent 1 Scriptwriter via OpenAI JSON Mode"],
            "scenes": enriched_scenes,
            "dialogue_lines": flat_lines,
            "prompt_budget_chars": 2000,
            "script_mode": "ai_generated",
        }

    def generate_script(
        self,
        concept: Optional[Dict[str, Any]] = None,
        *,
        episode_id: Optional[str] = None,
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
        headline = str(c.get("headline") or c.get("title") or "Suburban Crash Out").strip()
        angle = str(c.get("crash_out_angle") or c.get("premise") or c.get("conflict") or "").strip()
        merch_hook = str(
            c.get("proposed_merch_hook")
            or c.get("suggested_merch")
            or c.get("merch_punchline")
            or "Capitalism broke my dad"
        ).strip()
        youth_take = str(c.get("youth_sentiment_summary") or c.get("cultural_hook") or "").strip()
        sources = c.get("sources") or {}
        model = (config.openai_model or "gpt-6-luna").strip()

        system_prompt, valid_ids = build_scriptwriter_system_prompt(cast_characters)
        valid_ids_str = ", ".join(valid_ids)

        max_retries = 3
        last_error = ""

        for attempt in range(1, max_retries + 1):
            logger.info("Agent 1: Scriptwriter generating script via OpenAI (%s) — attempt %d/%d...", model, attempt, max_retries)

            user_prompt = (
                f"Write a full {SCENE_COUNT}-scene (~55 second) CRASH OUT episodic script based on this approved concept:\n\n"
                f"HEADLINE: {headline}\n"
                f"CRASH-OUT NARRATIVE ANGLE: {angle}\n"
                f"PROPOSED MERCH HOOK: {merch_hook}\n"
                f"YOUTH TAKE: {youth_take}\n"
                f"SOURCES: {sources}\n\n"
                f"TIMING & SCENE DURATIONS: Exactly {SCENE_COUNT} scenes totaling ~55 seconds "
                f"({_TARGET_TOTAL_MIN}–{_TARGET_TOTAL_MAX}s). Every scene: {_DEFAULT_CLIP_SEC}s (~10s Vidu clip).\n"
                f"DIALOGUE: Write freely — natural banter, multi-line exchanges OK; same speaker may talk "
                f"more than once. No fixed turn or word-count quota per scene.\n"
                f"VOICE LIMIT (ONLY HARD CAP): At most {MAX_VIDU_SOUNDS} unique speaking characters per scene "
                f"(Vidu max {MAX_VIDU_SOUNDS} audio references). Line count is unlimited within those voices. "
                f"Spread the cast ({valid_ids_str}) across clips.\n"
                f"CINEMATIC DIRECTING CUES & 2000-CHAR BUDGET: Stay under 2000 chars per scene. "
                f"For EVERY dialogue turn, specify 'camera_cue', 'action', 'voice_tag', and 'sfx'.\n"
                f"MERCH HOOK: A speaking character must naturally deliver the exact merch hook: '{merch_hook}' "
                f"in their dialogue in any scene."
            )
            if attempt > 1 and last_error:
                user_prompt += (
                    f"\n\nCRITICAL FIX REQUIRED (Previous attempt failed QA):\n"
                    f"{last_error}\n"
                    f"Please correct this exact issue in this attempt!"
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
                        episode_id=episode_id or c.get("id"),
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

                meta = {
                    "episode_id": episode_id or c.get("id") or "ep_generated",
                    "episode_title": headline,
                    "location": parsed.get("location") or "Suburban Setting",
                    "merch_punchline_trigger": parsed.get("merch_punchline_trigger") or merch_hook,
                    "source": f"openai_{model}",
                }
                candidate_script = self._flatten_scenes(parsed.get("scenes", []), meta, valid_ids=valid_ids)

                passed, qa_msg = orchestrator.validate_script_qa(candidate_script)
                if passed:
                    logger.info("Agent 1: Script QA Passed successfully on attempt %d! (%s)", attempt, qa_msg)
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
