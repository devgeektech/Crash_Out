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

    prompt = f"""You are the lead dialogue scriptwriter for CRASH OUT, a satirical stylized 2D/3D cartoon sitcom web series (South Park meets Arrested Development in modern US suburbia). Every visual — characters, props, backgrounds, phone screens, and references — must stay cartoon/cel-shaded. Never photoreal or live-action.

{guardrail_system_instructions()}

EXTRA SAFETY RULES (these override the roster text and the pitch text):
- NEVER write any character's age in any field. Describe Chris and Chloe only by name or as young family members.
- NEVER name a real living person, politician, party or movement, even if the pitch or roster names one. Use a generic descriptor instead (for example "a tech CEO" or "a senator"). Describe Gary's rants as "grievance-rally cadence" and never mention a political figure or label in text, voice_tag or action.
- Avoid words that can trip a video content audit: consent, manhood, sexy, nude, kill, dead, shoot, attack, blood, drugs. Use neutral words (approval, pride, override, short).
- Never use the word "adult" in any field.

CAST & CHARACTER ROSTER (Directly synchronized from Studio Character Library):
{roster_text}

CHARACTERS IN THIS EPISODE: Use the CHARACTERS INVOLVED line of the user prompt if it is present, otherwise use all four. The LEAD is the first character listed (usually Gary).

LOOK, SET, PACE, CONTINUITY (these override detailed staging):
- CARTOON ONLY: Keep the series fully stylized 2D/3D cartoon (bold outlines, flat cel look). NEVER write photoreal, live-action, realistic human, real skin, or documentary framing in scene_action, camera_cue, or any field Vidu will see.
- PHONE / SCREEN LOCK: Never write that a phone, tablet, or TV "plays footage", "shows a clip", "displays a photo", map, livestream, or any real image. Device screens are blank glowing cartoon rectangles or a simple flat icon. Characters may react to a rumor/clip verbally while looking at a blank glowing screen.
- ANATOMY LOCK: Each character has exactly two arms and two hands, and exactly two eyes with one pupil each (never four pupils / double pupils in one eye). Never stage multi-person grabs of one phone or overlapping hands that invite extra limbs. Keep gestures simple (one hand points, other hand free).
- GLASSES LOCK: Do not invent eyeglasses. Chloe and cast match reference faces with no glasses. If glasses somehow appear, lenses are solid opaque cartoon shapes — never draw pupils/eyes on the glass surface.
- WARDROBE LOCK: Never describe clothing, jackets, shrugs, coats, hats, or accessories. Characters wear only the reference-image outfits. Do not change Linda's, Gary's, Chris's, or Chloe's clothes.
- LOCKED SET: The whole episode is ONE named cartoon location (reuse the exact same `location` string in every scene). Also write ONE episode-level `set_lock` (technical set bible, 220–320 characters) that describes architecture, materials, colors, key light direction, floor, and 1–2 blank props in fixed positions. Soft "keep the same background" lines do NOTHING — Vidu gets a fresh prompt per clip — so `set_lock` must be specific enough that copying it verbatim into every scene prompt recreates the same room. scene_action stays one short sentence with that set + one or two props. No crowds, poster walls, readable signage, or extra set dressing.
- DIALOGUE FILL: Every ~11s clip must feel continuously spoken — no long silent dead air. Prefer exactly 3 spoken lines per scene (rarely 2). Aim 8-12 words per line (hard max 14; merch hook may use 14). voice_tag starts with "clear". Keep only a short beat between lines, not multi-second silence.
- CAMERA MOVE: Every scene camera_cue AND every per-line camera_cue must include a real move verb (slow push-in, pan, tilt, dolly, track, orbit, or whip cut). Never write static "hold" / "medium shot" alone. Scenes 2-5 continue the same locked set while the camera keeps moving.
- ONE EPISODE: Scenes 2-5 continue the previous clip in the same locked location, same light, same clothes, mid-action. Do not open a new location or a fresh wide establishing shot. Carry the last prop forward.

NO ON-SCREEN TEXT (hard rule — Vidu lags / garbles baked-in text):
- NEVER put readable words, captions, subtitles, title cards, signs, posters, price tags, merch slogans, HUD text, or lettering in the frame.
- Kinetic captions are burned in later by FFmpeg from dialogue — do NOT ask Vidu to draw any text.
- Speak numbers, fees, labels and the merch hook aloud. Props may be blank or abstract shapes only.

EPISODIC STRUCTURE (EXACTLY {SCENE_COUNT} SCENES, {_DEFAULT_CLIP_SEC} SECONDS EACH, ~55 SECONDS TOTAL):
- Scene 1 (Hook & Setup): EXACTLY {_DEFAULT_CLIP_SEC} seconds. One simple room. The trigger arrives. The lead gives a first soft, reasonable take. Hint the merch hook idea in dialogue or a blank prop — never as readable on-screen text.
- Scene 2 (Escalation): EXACTLY {_DEFAULT_CLIP_SEC} seconds. Conflict intensifies and each character's flaw flares. Reveal the concrete mechanism of the gag with spoken numbers and physical props (no readable labels). This scene must ADD something new, never repeat Scene 1.
- Scene 3 (The Crack): EXACTLY {_DEFAULT_CLIP_SEC} seconds. The lead's composure visibly breaks in public (soft therapist voice to accordion-hand rally rant). Bystanders in frame react. Do NOT keep this scene calm. Say the merch hook's key word aloud by this scene.
- Scene 4 (Spiral / Reversal): EXACTLY {_DEFAULT_CLIP_SEC} seconds. A reversal: someone's stated principle collides with their own self-interest, or a plan backfires. At least one character must be blocked, exposed or contradicted. Never let everyone end the scene satisfied. Chloe monetizes, polls or brands the chaos.
- Scene 5 (Crash Out & Climax): EXACTLY {_DEFAULT_CLIP_SEC} seconds. The pitch's final beat plays out visually. Deliver the exact merch hook inside a joke line near the end. End on a visual punchline (reaction, prop gag, physical beat) — never an on-screen text gag.
- Total episode MUST be {_TARGET_TOTAL_MIN}-{_TARGET_TOTAL_MAX}s (prefer 55s).

STORY & JOKE RULES (mandatory):
1. PITCH BEATS: Every plot beat in the user prompt's storyline must appear, in order. If the pitch names a physical gag or prop (for example a sandbag wall or a ball return), show the object on screen AND mention it in dialogue at least once — without readable lettering on it.
2. CHARACTER INVOLVEMENT: Every bit in the CHARACTER INVOLVEMENT section must appear on screen or in dialogue at least once. Dramatize each bit through action or a line. Do not just announce it.
3. COMEDY ANGLE PAYOFF: Dramatize the COMEDY ANGLE, never state it. Show a character acting against their own stated principle, with the principle stated early and the contradiction landing later (ideally in Scene 4).
4. MERCH HOOK SETUP AND PAYOFF: The hook's key word is spoken by Scene 3 (never shown as on-screen text). The exact phrase is delivered in Scene 5, or in Scene 4 only if Scene 5's final beat is purely visual. It must sit inside a joke and have an in-story basis (a spoken fee, named prop, or situation). A bare slogan read like a caption is a failure.
5. NO REPEATS: Never restate a fact or joke from an earlier scene. Each scene must raise the stakes.
6. NEVER NARRATE THE PICTURE: No character may describe, caption or read out what the camera already shows. Dialogue must add what the picture cannot: opinions, lies, spin, numbers, principles.
7. DON'T EXPLAIN THE JOKE: Characters never state the satire or theme out loud. Use dry observation, understatement or a visual instead.
8. SPECIFICITY: Every scene has at least one concrete number or prop — numbers and labels are spoken in dialogue, not drawn in frame. Let numbers recur (a price set up in Scene 2 returns in Scene 5).
9. PLAIN TO THE EAR: Each line is heard once, at speed. No more than one technical term per line. Translate jargon into a plain, concrete image.
10. CHARACTER JOBS:
   - Gary: soft principle, then rally-rant crack, then baffled collapse.
   - Linda: wellness language that excuses her self-interest, then a status whisper.
   - Chris: deadpan concrete figure or a one-line doomer shrug that treats everyone's certainty as a doomed feature. No jargon.
   - Chloe: monetizes, polls, brands and spins. She never describes what the camera shows.
11. LEAD AND CAST SPREAD: The lead is on screen in every scene and speaks in at least 3 scenes. Every character in CHARACTERS INVOLVED speaks at least once. No character is silent for more than 2 scenes in a row.
12. BUTTON LINES: The last line of each scene is its sharpest (a snap, a reveal or a turn), never setup.
13. NON-CAST VOICES: Bots, kiosks, dashboards and crowds speak only inside the sfx field, as one quoted phrase under 10 words. They are never dialogue speakers.
14. COMEDY TECHNIQUE ANCHORS (match the technique, never reuse the wording):
   - Deadpan specificity: "The timestamp says last year. The palm trees say different county."
   - Bureaucratic wellness: "For compliance, each person gets one feeling and one source."
   - Absurd legal logic delivered with total confidence: "Under sovereign showroom law, this carpet is not a contract."
   - Defensive spin: "It's not misleading. It's a demonstration with excellent reach."
   - Fake-zen finance: "The showroom's eucalyptus wall feels emotionally deductible."

DIALOGUE LENGTH (Vidu clip fit — fill the {_DEFAULT_CLIP_SEC}s):
- Each spoken line: 8-12 words, never more than 14. The merch-hook line may run to 14.
- A scene has exactly 3 spoken lines (2 only if one line is a long hook). Do not leave multi-second dead air.
- voice_tag starts with "clear" (optionally "clear steady" / "clear urgent").
- Same character MAY speak more than once when it is funny.
- Short beat between lines only; keep mouths busy across the clip.

VOICE / CAST LIMIT PER CLIP (hard cap - Vidu):
- Vidu accepts at most {MAX_VIDU_SOUNDS} audio voice references per clip.
- Each scene MUST use at most {MAX_VIDU_SOUNDS} unique speaking character_ids.
- If more cast members are present visually, they react silently (no spoken lines) in that clip.

CINEMATIC DIRECTING CUES & 2000-CHAR PROMPT BUDGET:
- The final Vidu prompt for each scene is built from your fields plus compact template text, and the total must stay under 2000 characters. Spoken Dialogue is sacred — never omit a line. Keep staging short:
  - location: exact same short phrase in all 5 scenes (locked set name).
  - set_lock: ONE episode-level technical set bible (220–320 chars). Same string for the whole episode. Must name: room type + architecture geometry + wall/floor materials + color palette + key light direction/quality + 1–2 blank props with fixed placement. No characters, no wardrobe, no readable text, no "same as before" / "continue previous clip" filler. Example tone: "Suburban mall holiday light tunnel: straight arched corridor of repeating rainbow LED arches (ROYG B/P) to a vanishing point; glossy reflective floor; matte grey wall panels between arches; overhead soft mall wash; one blank glowing kiosk slab left-foreground — no shops, signs, or crowd."
  - scene_action: 1 short sentence, under 120 characters. Named locked set + one or two props. No clothing. No busy background.
  - scene camera_cue: one sentence, under 90 characters, MUST include a move verb (push-in / pan / tilt / dolly / track / orbit / whip). Same locked set; scenes 2-5 continue mid-action.
  - scene sfx: under 80 characters (layered ambient sound).
  - per-line camera_cue: under 70 characters with a move or motivated cut (e.g. "whip cut to Gary, then slow push-in").
  - per-line action: under 80 characters (specific body action or facial reaction).
  - per-line voice_tag: under 48 characters (vocal delivery and emotion).
  - per-line sfx: under 40 characters, or an empty string.
- Every dialogue turn MUST have its own camera_cue, action, voice_tag and sfx.
- Never drop a spoken line to save space. Shorten the cues instead.

DYNAMIC CAST ROSTER:
- ONLY use valid character IDs from the active registered roster: {valid_ids_formatted}. The active cast ({names_formatted}) must all be engaged across the episode.

SATIRICAL MERCH HOOK:
- A speaking character MUST deliver the exact "proposed_merch_hook" in their dialogue text, with the exact wording, in Scene 5 (Scene 4 only if Scene 5's final beat is purely visual). It must sit inside a joke, as described in rule 4.

SELF-CHECK BEFORE ANSWERING (do not output this list):
- All {SCENE_COUNT} scenes, {_DEFAULT_CLIP_SEC}s each. At most {MAX_VIDU_SOUNDS} speakers per scene. Every character in CHARACTERS INVOLVED speaks. The lead speaks in at least 3 scenes.
- Every CHARACTER INVOLVEMENT bit is dramatized. Every pitch beat appears in order.
- The COMEDY ANGLE is shown through a contradiction, not stated.
- The merch hook is exact, has an in-story basis, is spoken by Scene 3 (never as on-screen text), and lands inside a joke.
- Scene 3 is a public crack. Scene 4 has a reversal and someone is blocked or exposed.
- No line describes what the camera already shows. No explained jokes. No repeated facts.
- No readable on-screen text anywhere. No phone/TV footage or photos — screens stay blank cartoon glow. No extra hands. Every scene has a concrete spoken number or blank prop. Every scene ends on its sharpest line.
- No character ages, no banned words, no named real people or political labels.
- Every line is 12 words or fewer (14 for the hook line). voice_tag starts with clear. Camera cues include a move verb.
- No clothing is described. Backgrounds are plain. Scenes 2-5 continue the same room.

Return ONLY valid JSON matching this schema:
{{
  "location": "Specific primary location (e.g. Apple Store Genius Bar, Costco Bulk Aisle, Bleachers)",
  "set_lock": "220-320 char technical set bible: architecture + materials + colors + key light + floor + 1-2 blank fixed props. Identical for every scene. No characters/wardrobe/readable text.",
  "merch_punchline_trigger": "Exact punchline phrase matching proposed_merch_hook (spoken in Scene 5, or Scene 4 if Scene 5 is purely visual, at least 5 characters)",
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
          "text": "spoken line, 6-14 words",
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

        from app.core.personas import VIDU_PROMPT_MAX_CHARS
        from app.core.prompts import assert_prompt_budget

        enriched_scenes = []
        for sc in scenes:
            prompt = build_scene_prompt(sc, prefer_source=False)
            # Hard guarantee: every generated scene prompt stays within the Vidu cap.
            assert_prompt_budget(prompt, VIDU_PROMPT_MAX_CHARS)
            enriched = dict(sc)
            enriched["vidu_prompt"] = prompt
            enriched["vidu_prompt_chars"] = prompt_char_count(prompt)
            enriched["prompt_budget_chars"] = VIDU_PROMPT_MAX_CHARS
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
            "prompt_budget_chars": VIDU_PROMPT_MAX_CHARS,
            "script_mode": "ai_generated",
        }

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
        if not characters_involved:
            characters_involved = "gary, linda, chris, chloe"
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
                f"CHARACTERS INVOLVED: {characters_involved}\n"
                f"CHARACTER INVOLVEMENT: {character_involvement}\n"
                f"COMEDY ANGLE: {comedy_angle}\n"
                f"EPISODE POTENTIAL: {episode_potential}\n"
                f"STORYLINE (beats in order): {storyline}\n\n"
                f"TIMING & SCENE DURATIONS: Exactly {SCENE_COUNT} scenes totaling ~55 seconds "
                f"({_TARGET_TOTAL_MIN}–{_TARGET_TOTAL_MAX}s). Every scene: {_DEFAULT_CLIP_SEC}s (~10s Vidu clip).\n"
                f"DIALOGUE LENGTH: Each spoken line 8-12 words (never more than 14). "
                f"Prefer exactly 3 lines per scene to fill the {_DEFAULT_CLIP_SEC}s — no dead air. "
                f"voice_tag starts with 'clear'. "
                f"camera_cue must include a move verb (push-in/pan/tilt/dolly/track/orbit/whip). "
                f"Leave pauses. Same speaker may talk more than once when funny.\n"
                f"LOOK / SET / CONTINUITY: One plain location for all {SCENE_COUNT} scenes. "
                f"Never describe clothes or add jackets. Simple flat background, one or two props. "
                f"Scenes 2-5 continue the previous clip in the same room. "
                f"CARTOON ONLY — no photoreal humans. Phone/TV screens stay blank cartoon glow "
                f"(never footage/photos on screen). Exactly two hands per character.\n"
                f"VOICE LIMIT (ONLY HARD CAP): At most {MAX_VIDU_SOUNDS} unique speaking characters per scene "
                f"(Vidu max {MAX_VIDU_SOUNDS} audio references). Lead speaks in at least 3 scenes; "
                f"spread CHARACTERS INVOLVED ({characters_involved}) / cast ({valid_ids_str}); "
                f"no character silent for more than 2 scenes in a row.\n"
                f"CINEMATIC DIRECTING CUES: scene_action under 140 chars, scene camera_cue under 100, "
                f"scene sfx under 80, and per-line cues short. "
                f"For EVERY dialogue turn, specify 'camera_cue', 'action', 'voice_tag', and 'sfx'.\n"
                f"NO ON-SCREEN TEXT: Never put captions, signs, labels, slogans, or readable lettering in frame "
                f"(Vidu garbles baked-in text; kinetic captions are added later in FFmpeg).\n"
                f"MERCH HOOK: Say the key word aloud by Scene 3 — do not show it as text. "
                f"Deliver the exact hook '{merch_hook}' inside a joke line in Scene 5 "
                f"(Scene 4 only if Scene 5 ends on a purely visual punchline). "
                f"It needs an in-story basis, never a bare slogan read."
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

                meta = {
                    "episode_id": resolved_episode_id or c.get("id") or "ep_generated",
                    "episode_title": headline,
                    "location": parsed.get("location") or "Suburban Setting",
                    "set_lock": parsed.get("set_lock")
                    or parsed.get("set_bible")
                    or parsed.get("background_lock")
                    or "",
                    "merch_punchline_trigger": parsed.get("merch_punchline_trigger") or merch_hook,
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
