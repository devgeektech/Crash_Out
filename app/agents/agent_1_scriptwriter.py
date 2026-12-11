"""
Agent 1: Scriptwriter Agent.
Transforms approved Gate 1 concept/pitch into a 5-scene (~55s) episodic script
with active character roster, embedding the dynamic merch hook naturally across scenes
and synthesizing Vidu Q4 multi-character prompts (≤1980 target / 2000 hard chars per scene).
Scriptwriter OpenAI SYSTEM prompt stays within ~2900–3000 tokens (user pitch message separate).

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
    PERSONA_DIRECTIVES,
    VISIBLE_GESTURE_SHORT,
    get_visible_gesture_short,
    CHARACTERS,
    MAX_VIDU_SOUNDS,
    SCENE_COUNT,
    SCENE_DURATION_SEC,
    SCRIPTWRITER_PROMPT_MAX_TOKENS,
    SCRIPTWRITER_PROMPT_TARGET_TOKENS,
    VIDU_PROMPT_MAX_CHARS,
)
from app.studio.characters import (
    craft_profile,
    resolve_visible_gesture,
    vidu_voice_tag,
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
_SCRIPT_PROMPT_MAX_TOKENS = SCRIPTWRITER_PROMPT_MAX_TOKENS  # 3000
_SCRIPT_PROMPT_TARGET_TOKENS = SCRIPTWRITER_PROMPT_TARGET_TOKENS  # 2900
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
    """
    Collapse whitespace. For token budget, prefer a whole first clause that fits;
    otherwise omit the field — never mid-string truncate with "…".
    """
    cleaned = " ".join((text or "").split()).strip()
    if not max_len or len(cleaned) <= max_len:
        return cleaned
    for sep in (". ", "; ", " — ", " – ", " - ", ", "):
        if sep in cleaned:
            first = cleaned.split(sep, 1)[0].strip()
            if first and len(first) <= max_len:
                return first
    # Whole field does not fit — omit rather than slice.
    return ""


def _clean_pitch_field(text: str, *, max_len: int = 0) -> str:
    """
    Pitch-card fields (storyline etc.): collapse whitespace and, if too long, keep as many
    WHOLE sentences as fit. Never fall back to only the first clause (that dropped most of
    the storyline and starved the model of beats 2-5).
    """
    cleaned = " ".join((text or "").split()).strip()
    if not max_len or len(cleaned) <= max_len:
        return cleaned
    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    out = ""
    for sent in sentences:
        cand = (out + " " + sent).strip()
        if len(cand) > max_len:
            break
        out = cand
    return out or _clean_roster_field(cleaned, max_len=max_len)


_HOOK_STOPWORDS = {"a", "an", "the", "at", "of", "in", "on", "to", "for", "with", "and", "has", "have", "is", "are", "it", "its", "my", "your", "our", "by", "from", "as", "or"}


def _hook_key_words(hook: str) -> str:
    """Split MERCH PUNCHLINE into plantable key words/phrases (stopwords separate phrases)."""
    parts, cur = [], []
    for tok in re.findall(r"[\w'’-]+", hook or ""):
        if tok.lower() in _HOOK_STOPWORDS:
            if cur:
                parts.append(" ".join(cur))
                cur = []
        else:
            cur.append(tok)
    if cur:
        parts.append(" ".join(cur))
    if len(parts) == 1 and " " in parts[0]:
        parts = parts[0].split()
    return " / ".join(parts)


def _quoted_phrases(*texts: str) -> str:
    """Phrases the pitch itself puts in quotation marks (spoken verbatim in S4-S5)."""
    seen, out = set(), []
    for t in texts:
        for m in re.findall(r"[“\"]([^”\"]{4,90})[”\"]", t or ""):
            m = " ".join(m.split()).strip()
            if m and m.lower() not in seen:
                seen.add(m.lower())
                out.append(m)
    return " | ".join(out[:3])


def _climax_sentence(storyline: str, max_len: int = 360) -> str:
    """Fallback climax = last storyline sentence (prefer an explicit climax_event on the pitch)."""
    sents = re.split(r"(?<=[.!?])\s+", " ".join((storyline or "").split()).strip())
    last = sents[-1] if sents and sents[-1] else ""
    if not last:
        return ""
    if not max_len or len(last) <= max_len:
        return last
    # Prefer a whole clause; never mid-string "…".
    clause = _clean_roster_field(last, max_len=max_len)
    if clause:
        return clause
    # Oversized single clause — keep whole trailing words that fit.
    words = last.split()
    kept: List[str] = []
    for w in reversed(words):
        cand = " ".join([w, *kept]) if kept else w
        if len(cand) > max_len:
            break
        kept.insert(0, w)
    return " ".join(kept)


def rewrite_merch_colon_label(text: str, merch_hook: str) -> str:
    """
    Convert `HOOK: explanation` S5 dumps into a spoken twist that still contains
    the exact merch hook. Dialogue text only — Vidu sections unchanged.
    """
    raw = " ".join((text or "").split()).strip()
    hook = " ".join((merch_hook or "").split()).strip()
    if not raw or not hook:
        return raw
    pat = re.compile(
        rf'^[\"\']?{re.escape(hook)}[\"\']?\s*[:\-—–]\s*(.+)$',
        re.IGNORECASE,
    )
    m = pat.match(raw)
    if not m:
        return raw
    rest = m.group(1).strip().rstrip(".")
    if not rest:
        return hook
    woven = f"{rest}; {hook}."
    words = woven.split()
    if len(words) <= 16:
        return woven
    rest_words = rest.split()
    keep = " ".join(rest_words[:8]).rstrip(",;")
    return f"{keep}; {hook}."


def _norm_text(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9' ]+", " ", (text or "").lower().replace("’", "'")).split())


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
    detail_budget: int = 150,
) -> Tuple[List[str], List[str], List[str]]:
    """Compact roster lines from Character Library craft (non-visual SoT)."""
    roster_lines: List[str] = []
    valid_ids: List[str] = []
    display_names: List[str] = []
    for c in chars:
        cid = str(c.get("id") or "").lower().strip()
        if not cid:
            continue
        try:
            craft = craft_profile(cid)
        except Exception:
            craft = dict(c)
        cname = str(craft.get("name") or c.get("name") or cid.capitalize()).strip()
        archetype = _clean_roster_field(craft.get("archetype") or c.get("archetype") or "", max_len=36)
        behavior = _clean_roster_field(
            craft.get("behavior") or c.get("personality") or "",
            max_len=40,
        )
        conflict = _clean_roster_field(craft.get("inner_conflict") or "", max_len=36)
        tone = _clean_roster_field(
            craft.get("tone") or (c.get("voice") or {}).get("tone") or "",
            max_len=28,
        )
        pacing = _clean_roster_field(craft.get("pacing") or "", max_len=28)
        lex = craft.get("lexicon") or c.get("lexicon") or []
        if isinstance(lex, (list, tuple)):
            lex_bit = _clean_roster_field(", ".join(str(x) for x in lex[:3]), max_len=28)
        else:
            lex_bit = _clean_roster_field(str(lex), max_len=28)
        bits = [
            b
            for b in (
                archetype,
                behavior,
                f"Conflict: {conflict}" if conflict else "",
                (
                    f"Tone/pace: {tone}" + (f" / {pacing}" if pacing else "")
                    if (tone or pacing)
                    else ""
                ),
                f"Say: {lex_bit}" if lex_bit else "",
            )
            if b
        ]
        summary = _clean_roster_field("; ".join(bits) or "CRASH OUT cast", max_len=detail_budget)
        roster_lines.append(f'- {cname} ("{cid}"): {summary}')
        valid_ids.append(cid)
        display_names.append(cname)
    return roster_lines, valid_ids, display_names


def build_scriptwriter_system_prompt(
    cast_characters: Optional[List[Dict[str, Any]]] = None,
    *,
    roster_detail_budget: int = 150,
) -> Tuple[str, List[str]]:
    """
    Agent 1 system prompt (~2900–3000 tokens target, system-only).
    Synced to Character Library; bans named one-off extras.
    Merges STORY ENGINE / VISUAL BEAT / JOKE RULES / CAST REFS rules from prompt v3.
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
    persona_rules = "\n".join(f"- {rule}" for rule in PERSONA_DIRECTIVES)
    gesture_bits: List[str] = []
    for cid in valid_ids:
        g = resolve_visible_gesture(cid) or VISIBLE_GESTURE_SHORT.get(cid) or get_visible_gesture_short(cid)
        if g:
            gesture_bits.append(f"{cid}={g}")
    gesture_line = " | ".join(gesture_bits)

    prompt = f"""You write CRASH OUT: satirical 2D/3D cartoon sitcom (cel-shaded only), exactly {SCENE_COUNT} scenes x {_DEFAULT_CLIP_SEC}s (~55s). Output JSON only.

SAFETY: No ages/"adult"/NSFW; no real public figures/brands; no audit-trip words (sexy,nude,kill,dead,shoot,attack,blood,drugs,consent,manhood) except the exact merch hook phrase. Soften ego jokes. Gary rants = "grievance-rally cadence".

CAST (only these IDs may speak or be named as individuals): {valid_ids_formatted}
Names: {names_formatted}
{roster_text}

PERSONA (Library non-visual SoT — HEARD in dialogue + SEEN in gestures; VISUAL SoT = reference PNGs only — never narrate clothes/outfit):
{persona_rules}
Library gestures (hands on arms+torso — for dialogue[].action / scene_action ONLY): {gesture_line}.
dialogue[].action = that speaker's Library gesture (distinct per character, one-beat, NO wardrobe words). voice_tag encodes Library tone/pacing and starts "rapid brisk energetic" (Chris: "rapid brisk deadpan"). Output "cast_behavior":"" every scene — pipeline fills NON-VISUAL Library craft (vibe + how they talk); NEVER put gestures/hands/face/props in cast_behavior. Use Say:/lexicon from roster. Vidu keeps PNG clothes — never restate outfits in JSON fields.

CAST PRESENCE (mandatory):
- If user gives CAST REFS PER SCENE: use exactly those {MAX_VIDU_SOUNDS} ids; lead is in every scene; each Refs character speaks exactly ONE line (3 lines / 3 speakers); a character outside that scene's Refs is never named, shown, or voiced there.
- Else: ≤{MAX_VIDU_SOUNDS} speakers/scene; exactly one line each; lead (first CHARACTERS INVOLVED id, else first roster id) on-screen every scene; every cast id ({cast_csv}) speaks in ≥3 scenes across the episode.
- NEVER invent a named character. Crowd = unnamed background; non-cast voices only as short sfx quotes (≤10 words).

LOOK / PACE: Cartoon only. 2 hands attached + 2 eyes/1 pupil (Chloe never 4). NEVER write outfit/hair/shoes (PNGs only). One location. set_lock 180–240 chars: wall, floor, furniture, window/light side + FIXED SET PROP; no "same as scene N". No on-screen text or numbers; any screen/display stays matte/dim and may show only soft glowing bars/icons. ≤1 attached signature prop; ban juggling/ring-lights. CAMERA: vary coverage (wide/two-shot/OTS/doorway/push-in/punchline close); ban hand inserts/whips/orbits. No 9:16. Lip-sync; rapid ~10% faster.

STEP 1 — PLAN (write first, in the "plan" JSON field; pipeline ignores it). Use ONLY the user's STORYLINE / CHARACTER INVOLVEMENT / COMEDY ANGLE / EPISODE POTENTIAL; invent NOTHING outside them (no prize, raffle, voucher, poll, vote, contest, object, system or event not in the pitch).
- beats[5]: storyline sentences in order. B1 trigger (plant every scheme + owner). B2 schemes collide. B3 the twist/reveal lands HERE. B4 its consequence escalated. B5 the storyline's last physical action + hook.
- roles: which character owns which job/scheme (CHARACTER INVOLVEMENT); only they speak as it.
- pitch_nouns: concrete nouns/numbers, each with a reveal scene 1–4.
- fixed_set_prop: the one storyline/location object that stays in the set and reacts visually.
- signature_visual: the storyline's most visual image (what the prop/gag does to a person or place); shown in S3/S4 camera_cue/action, bigger in S5.
- quoted_lines: every phrase the pitch puts in quotation marks; spoken verbatim in S4–S5.
- setups: every poll/vote/claim/promise/device raised in S1–S3, with payoff scene (S4/S5) and result (the pitch's outcome; else a reaction fitting the comedy angle — no new objects).
- hook_plant: split MERCH PUNCHLINE into key words (HOOK WORDS if given); each spoken in S1–S3 (all by S3) with an everyday, non-final meaning. final_meaning = the visible cost/result S5 shows.
- chaos_move: ONE grounded body action by ONE cast id + only storyline props.
- scene_gags: per scene, who does/says what and why it is funny; each bigger.
- speakers: ≤{MAX_VIDU_SOUNDS}/scene; lead on screen every scene; every cast id speaks in ≥3 scenes AND in S4 or S5; S5's last speaker delivers the hook.

STEP 2 — WRITE the scenes from the plan (the only plot source). S1=B1 | S2=B2 | S3=B3 | S4=B4 | S5=B5 + hook.
- REVEAL ORDER: no character states/hints at a pitch noun before its reveal scene. Mid-story nouns go into S2–S4 by swapping filler — never add lines.
- DIALOGUE CRAFT: people talk, they don't summarize. Never restate a storyline sentence or announce a scene ("the verdict is", "welcome to", "protocol holds when…"). Each line = one concrete pitch object/number/action + one turn (reversal, understatement, escalating comparison, status grab, self-own). Max 1 abstract noun per line; in one scene no two lines share a sentence frame. Lines about a role belong to its owner. A line that only reacts ("wow", "that's wild") is banned: every line changes who is winning.
- NO PROP NARRATION: no line may describe what the FIXED SET PROP is doing; it reacts visually (camera_cue), dialogue is about people, money, status, the plan.
- NO REPEATS: no noun or phrase in more than 2 lines of the episode; a 3rd use must add a new consequence. A running gag returns only escalated.
- PITCH PROPS USED: every plan.pitch_nouns entry and every named object/person-role in the STORYLINE is spoken or shown by S5 at the latest, none before its reveal scene.
- PAYOFF: every setup resolves with its result in S4/S5 by a line AND a visible action. Every S1–S3 plant pays off.
- PEAK: each scene's gag is bigger than the last; S5 carries signature_visual + chaos_move with overlapping panic, and the hook is spoken INSIDE that chaos, never after a calm summary. S4 must not end the story; never end on a concession.

VISUAL BEAT (S2–S5): one dialogue[].camera_cue per scene (bracketed, ≤55 chars) shows a physical event on the FIXED SET PROP or unnamed crowd, escalating (S2 small → S3 glitch/discovery → S4 worse → S5 chaos). The prop may flash/shake/beep/dim/fog. No handheld juggling, floating objects, ring lights, cups/bottles, on-screen text.
CHAOS MOVE (S5 only): stage plan.chaos_move as one clear grounded body action by its named actor while others react, written into that line's action + camera_cue. Only props named in it; hands attached; nothing floats.

JOKE RULES:
- CATCHPHRASES: each roster Say phrase ≤2x per episode and NEVER the first words of a line (put it mid-line).
- LINE FORMULA mechanisms: Gary=indignant appeal; Linda=self-justifying spin; Chris=literal deadpan fact about PEOPLE or MONEY (never the prop); Chloe=reframe into metrics/merch. Never open two lines with the same noun.

MERCH HOOK: merch_punchline_trigger = user MERCH PUNCHLINE verbatim (never a plot summary). S5's last line = [the visible consequence in a fresh clause] + the exact hook as its punchy label (≤14 words). It must ECHO a claim/phrase a character said in S1–S3 and flip it (claim → cost/result). Never "welcome to", "the verdict is", "introducing", "title", or the hook alone as an announcement.

FRAME: Exactly {SCENE_COUNT}×{_DEFAULT_CLIP_SEC}s (~55s, {_TARGET_TOTAL_MIN}–{_TARGET_TOTAL_MAX}). S1 Hook (the pitch's trigger); S2 Escalation; S3 Crack; S4 Reversal; S5 Climax + hook. Body/face comedy over prop gags. Gen Z/millennial status anxiety + meme sarcasm; both generations briefly right.

SCORE TARGET (all 15 ≥8; never print): topic in S1; meme-native sarcasm; both generations right once; a gag per scene; every pitch noun used; cause→effect; every id moves plot; stable voices; concrete lines; plant→callback→topper; peak at S5; earned climax; hook = S5 twist; hoodie-ready.

SELF-CHECK before output: hook echoes a planted phrase and ends S5 inside the chaos; every hook key word spoken by S3; quoted_lines spoken S4–S5; signature_visual S3/S4 and S5; every setup paid off; every cast id speaks in S4 or S5; no noun in >2 lines; no summarizing/announcing/reaction-only line; no catchphrase-first; no prop narration; one line per speaker; no invented nouns.

FIELD BUDGET (each scene Vidu prompt ≤{_SCENE_PROMPT_TARGET_CHARS} chars, hard ≤{_SCENE_PROMPT_MAX_CHARS}; fixed sections, no omit/truncation): set_lock 180–240; scene_action complete for Dialogue Review (not sent to Vidu); camera≤70; sfx≤50; per-line camera≤55 action≤60 voice_tag≤40 sfx≤30 (may be empty); prop_lock≤70; pace≤45; camera_footer≤80; cast_behavior "". 3 spoken lines/scene (2 if long hook); 8–11 words/line (max 12; hook ≤14). Every turn needs camera_cue, action, voice_tag, sfx. If long, shorten dialogue camera_cue/action first — never spoken lines.

PROP / PACE / FOOTER: prop_lock = "Prop lock:" + FIXED SET PROP + what it may do this scene (flash/shake/beep/dim/fog); no juggling/stacking/floating props/cups/bottles. pace = "Pace:" + 1 short clause. camera_footer = this scene's filming grammar (cut-to-speaker, listeners in frame, push-in/hold); no whip/orbit/hand-only inserts; start with coverage words (pipeline prefixes "Camera:").

Return ONLY JSON:
{{"plan":{{"beats":["","","","",""],"roles":{{"<id>":""}},"pitch_nouns":[{{"noun":"","reveal_scene":1}}],"fixed_set_prop":"","signature_visual":"","quoted_lines":[""],"setups":[{{"setup":"","payoff_scene":4,"result":""}}],"hook_plant":[{{"key_word":"","scene":1,"speaker":"","planted_meaning":"","final_meaning":""}}],"chaos_move":{{"actor":"","action":"","allowed_props":[""]}},"scene_gags":["","","","",""],"weak_hook":false}},"location":"...","set_lock":"...","merch_punchline_trigger":"<exact MERCH HOOK verbatim>","scenes":[{{"scene_id":1,"title":"...","duration_sec":{_DEFAULT_CLIP_SEC},"location":"...","camera_cue":"...","scene_action":"ALL Refs cast visible/reacting...","sfx":"...","prop_lock":"Prop lock: ...","pace":"Pace: ...","camera_footer":"...","cast_behavior":"","characters":["<the 3 speaker ids>"],"dialogue":[{{"character":"<id from cast>","text":"...","voice_tag":"rapid brisk energetic ...","action":"...","camera_cue":"...","sfx":""}}]}}]}}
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
        Target band is ~2900–3000 system-only (user pitch message is separate).
        """
        system_budget = max(900, int(max_tokens))
        detail_budgets = (150, 120, 90, 64, 40, 28)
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

    def _validate_parsed_script(
        self,
        parsed: Dict[str, Any],
        valid_ids: Optional[List[str]],
        merch_hook: str,
    ) -> str:
        """
        Deterministic checks BEFORE flattening (nothing is silently dropped/remapped).
        Returns "" when OK, else a short error string fed back into the retry prompt.
        """
        errors: List[str] = []
        scenes = parsed.get("scenes") or []
        allowed = [str(x).lower().strip() for x in (valid_ids or []) if str(x).strip()]
        if len(scenes) != SCENE_COUNT:
            errors.append(f"returned {len(scenes)} scenes; need exactly {SCENE_COUNT}")
        spoken: Dict[str, set] = {cid: set() for cid in allowed}
        for i, sc in enumerate(scenes, 1):
            ids = [str(d.get("character") or "").lower().strip() for d in (sc.get("dialogue") or [])]
            bad = sorted({x for x in ids if allowed and x not in allowed})
            if bad:
                errors.append(f"S{i} unknown speaker id(s) {bad}")
            if len(set(ids)) > MAX_VIDU_SOUNDS:
                errors.append(f"S{i} has {len(set(ids))} speakers; max {MAX_VIDU_SOUNDS}")
            dup = sorted({x for x in ids if ids.count(x) > 1})
            if dup:
                errors.append(f"S{i} speaker(s) {dup} have more than one line (exactly ONE line each)")
            for x in ids:
                if x in spoken:
                    spoken[x].add(i)
        for cid, seen_in in spoken.items():
            if len(seen_in) < 3:
                errors.append(f"{cid} speaks in only {len(seen_in)} scene(s); need >=3")
            if scenes and not (seen_in & {SCENE_COUNT - 1, SCENE_COUNT}):
                errors.append(f"{cid} is silent in S{SCENE_COUNT - 1} and S{SCENE_COUNT}; must speak in one")
        hook_n = _norm_text(merch_hook)
        if scenes and hook_n:
            last_lines = scenes[-1].get("dialogue") or []
            last_text = _norm_text(str((last_lines[-1] if last_lines else {}).get("text") or ""))
            if not last_text.endswith(hook_n):
                errors.append("S5 last line must END with the exact merch hook")
            early = _norm_text(" ".join(
                str(d.get("text") or "")
                for sc in scenes[:3]
                for d in (sc.get("dialogue") or [])
            ))
            for key in [k.strip() for k in _hook_key_words(merch_hook).split("/") if k.strip()]:
                kn = _norm_text(key)
                if len(kn) < 3:
                    continue
                probe = kn if " " in kn else (kn[:-1] if len(kn) > 4 else kn)
                if probe not in early:
                    errors.append(f"hook word '{key}' not spoken by S3")
        return "; ".join(errors)[:600]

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
            cid: str((CHARACTERS.get(cid) or {}).get("name") or cid).lower()
            for cid in roster
        }
        for sc in scenes:
            speakers = {
                str(d.get("character") or "").lower().strip()
                for d in (sc.get("dialogue") or [])
                if d.get("character")
            }
            # characters[] is the presence SoT for QA / Vidu cast binding.
            present = list(dict.fromkeys([*speakers, *roster]))
            sc["characters"] = present
            action = str(sc.get("scene_action") or "").strip()
            lower = action.lower()
            missing = [
                cid
                for cid in roster
                if cid not in lower and name_map.get(cid, cid) not in lower
            ]
            if missing:
                # Keep full presence line — never mid-string truncate scene_action for UI/Vidu.
                suffix = " Full cast reacting (silent OK); leads follow involvement; arms attached."
                sc["scene_action"] = (action.rstrip(".") + "." + suffix).strip()
        self._ensure_persona_visible_actions(scenes, roster)

    def _ensure_persona_visible_actions(
        self,
        scenes: List[Dict[str, Any]],
        roster: List[str],
    ) -> None:
        """
        Stamp signature on-screen gestures into empty/weak dialogue.action and scene_action
        so Vidu frames show bible traits (not generic nodding).
        Never mid-string truncates scene_action / action with "…" or hard char slices.
        """
        weak = ("nod", "stands", "looks", "react", "listening", "watches", "present")
        for sc in scenes:
            present = [
                str(c).lower().strip()
                for c in (sc.get("characters") or roster or [])
                if str(c).strip()
            ] or list(roster)
            action = str(sc.get("scene_action") or "").strip()
            # Detect prior mid-word cuts from old [:160] slices (e.g. "soft nod sna").
            truncated = bool(
                action
                and (
                    (not action.endswith((".", "!", "?")) and len(action) >= 80)
                    or re.search(r"(?i)\b(?:soft nod sn|snaps to\.?|accord|dim chest-phon)\b", action)
                    or re.search(r"(?i)(?:Gary|Linda|Chris|Chloe):\s*\S{0,12}$", action)
                )
            )
            if truncated:
                # Rebuild a complete blocking line from library gestures — never keep a sliced stub.
                bits: List[str] = []
                for cid in present:
                    gesture = resolve_visible_gesture(cid) or get_visible_gesture_short(cid)
                    if not gesture:
                        continue
                    name = (CHARACTERS.get(cid) or {}).get("name") or cid.capitalize()
                    clauses = [c.strip() for c in gesture.split(";") if c.strip()][:2]
                    if clauses:
                        bits.append(f"{name}: " + "; ".join(clauses))
                action = ("; ".join(bits) + ".") if bits else action
                sc["scene_action"] = action
            lower = action.lower()
            missing_gestures: List[str] = []
            for cid in present:
                gesture = resolve_visible_gesture(cid) or get_visible_gesture_short(cid)
                if not gesture:
                    continue
                # Heuristic: if none of the gesture keywords appear, append a short beat.
                keys = [w for w in re.split(r"[^a-z0-9]+", gesture.lower()) if len(w) > 3][:3]
                if keys and not any(k in lower for k in keys):
                    name = (CHARACTERS.get(cid) or {}).get("name") or cid.capitalize()
                    clauses = [c.strip() for c in gesture.split(";") if c.strip()][:2]
                    missing_gestures.append(f"{name}: " + "; ".join(clauses))
            if missing_gestures and not truncated:
                addon = " " + "; ".join(missing_gestures[:4]) + "."
                sc["scene_action"] = (action.rstrip(".") + "." + addon).strip() if action else addon.strip()
            elif action:
                sc["scene_action"] = action

            for d in sc.get("dialogue") or []:
                if not isinstance(d, dict):
                    continue
                cid = str(d.get("character") or "").lower().strip()
                gesture = resolve_visible_gesture(cid) or get_visible_gesture_short(cid)
                if not gesture:
                    continue
                act = str(d.get("action") or d.get("vidu_action") or "").strip()
                act_l = act.lower()
                keys = [w for w in re.split(r"[^a-z0-9]+", gesture.lower()) if len(w) > 3][:2]
                has_trait = bool(keys) and any(k in act_l for k in keys)
                weak_only = (not act) or (len(act) < 18 and any(w in act_l for w in weak))
                if weak_only and not has_trait:
                    d["action"] = gesture
                # Stamp Library tone into weak/generic voice_tags so Vidu delivery differs by cast.
                vtag = str(d.get("voice_tag") or d.get("emotion") or "").strip()
                lib_tag = vidu_voice_tag(cid)
                generic = (
                    not vtag
                    or vtag.lower() in {
                        "rapid brisk energetic",
                        "rapid brisk energetic, lips sync",
                        "energetic",
                        "lips sync",
                    }
                )
                if generic and lib_tag:
                    d["voice_tag"] = lib_tag
                    d["emotion"] = lib_tag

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

        # One concrete set bible for the episode; each scene gets a UNIQUE Set lock
        # heading (shared prop/background nouns, different framing — no "same as scene N").
        from app.core.prompts import stamp_set_lock_on_scenes

        canonical_set_bible = stamp_set_lock_on_scenes(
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
            # Do not overwrite per-scene set_lock with the shared bible.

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
            "set_lock": canonical_set_bible,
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
        pitch: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Score a generated script on production QA dimensions via OpenAI only.
        Pass the approved pitch (storyline, involvement, comedy angle) so fidelity is judged.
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
            "- story_structure: clear 5-beat escalate across scenes. When APPROVED PITCH is given, "
            "also require every essential pitch event present, visibly dramatized, in causal order, "
            "the final event staged in S5, and no invented event replacing one; cap this score at 6.5 "
            "and name the missing event if any is absent.\n"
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
        pitch_block = ""
        if pitch:
            # Keep QA payload lean (scoring only) — full storyline already drove generation.
            pitch_block = (
                "APPROVED PITCH (fidelity reference):\n"
                f"STORYLINE: {_clean_pitch_field(str(pitch.get('possible_storyline') or pitch.get('crash_out_angle') or pitch.get('storyline') or ''), max_len=1200)}\n"
                f"CHARACTER INVOLVEMENT: {_clean_pitch_field(str(pitch.get('character_involvement') or ''), max_len=600)}\n"
                f"COMEDY ANGLE: {_clean_pitch_field(str(pitch.get('youth_sentiment_summary') or pitch.get('comedy_angle') or ''), max_len=400)}\n\n"
            )
        user_prompt = (
            f"Merch hook (exact phrase expected): {hook or '(missing)'}\n\n"
            f"{pitch_block}"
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
                timeout=(
                    float(os.getenv("AGENT1_OPENAI_CONNECT_TIMEOUT", "30")),
                    float(os.getenv("AGENT1_QA_READ_TIMEOUT", "90")),
                ),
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
        # Final Agent 0 pitch-card fields (OpenAI result + HITL edits) — canonical keys first.
        episode_name = str(
            c.get("episode_name") or c.get("headline") or c.get("title") or "Suburban Crash Out"
        ).strip()
        # Merch punchline must equal episode name (Agent 0 card rule), hoodie-clamped.
        from app.trends.schema import clamp_hoodie_title

        episode_name = clamp_hoodie_title(episode_name, fallback="Crash Out")
        merch_hook = episode_name
        episode_potential = str(c.get("episode_potential") or "").strip()
        character_involvement = str(
            c.get("character_involvement") or c.get("characters_blurb") or ""
        ).strip()
        possible_storyline = str(
            c.get("possible_storyline")
            or c.get("crash_out_angle")
            or c.get("premise")
            or c.get("synopsis")
            or ""
        ).strip()
        comedy_angle = str(
            c.get("comedy_angle")
            or c.get("youth_sentiment_summary")
            or c.get("cultural_hook")
            or ""
        ).strip()
        sources = c.get("sources") if isinstance(c.get("sources"), dict) else {}
        mainstream = list(sources.get("mainstream") or [])[:6]
        youth_social = list(sources.get("youth_social") or [])[:6]
        sources_line = (
            f"mainstream={', '.join(str(x) for x in mainstream) or '—'}; "
            f"youth_social={', '.join(str(x) for x in youth_social) or '—'}"
        )
        consensus_score = c.get("consensus_score")
        sensitivity_flag = str(c.get("sensitivity_flag") or "").strip()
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
        # Full Character Library roster always on screen (pitch involvement is story guidance).
        full_cast_csv = ", ".join(valid_ids)
        # Lead = first id in the pitch's CHARACTERS INVOLVED (then the rest of the roster).
        _involved_raw = c.get("characters_involved") or c.get("characters") or []
        if isinstance(_involved_raw, str):
            _involved_raw = [x for x in re.split(r"[,\s]+", _involved_raw) if x]
        _involved = [str(x).lower().strip() for x in _involved_raw if str(x).lower().strip() in valid_ids]
        lead_cast_csv = ", ".join(_involved + [i for i in valid_ids if i not in _involved])

        _quoted = _quoted_phrases(possible_storyline, character_involvement)
        quoted_line = f"QUOTED LINES (speak verbatim in S4–S5): {_quoted}\n" if _quoted else ""

        max_retries = 3
        last_error = ""

        for attempt in range(1, max_retries + 1):
            logger.info("Agent 1: Scriptwriter generating script via OpenAI (%s) — attempt %d/%d...", model, attempt, max_retries)

            # User message = final pitch card after Agent 0 OpenAI (+ any HITL edits).
            meta_bits = []
            if consensus_score is not None and str(consensus_score).strip() != "":
                meta_bits.append(f"consensus_score={consensus_score}")
            if sensitivity_flag:
                meta_bits.append(f"sensitivity={sensitivity_flag}")
            meta_line = (" | ".join(meta_bits) + "\n") if meta_bits else ""
            user_prompt = (
                f"Write {SCENE_COUNT}×{_DEFAULT_CLIP_SEC}s CRASH OUT script JSON from this approved pitch card.\n"
                f"EPISODE NAME: {_clean_roster_field(episode_name, max_len=240)}\n"
                f"MERCH PUNCHLINE (exact — copy into merch_punchline_trigger verbatim; same as EPISODE NAME): "
                f"{_clean_roster_field(merch_hook, max_len=160)}\n"
                f"EPISODE POTENTIAL: {_clean_pitch_field(episode_potential, max_len=1600)}\n"
                f"CHARACTERS INVOLVED (lead first): {lead_cast_csv}\n"
                f"CHARACTER INVOLVEMENT: {_clean_pitch_field(character_involvement, max_len=2000)}\n"
                f"STORYLINE (full — spread across S1–S5): {_clean_pitch_field(possible_storyline, max_len=2500)}\n"
                f"CLIMAX (stage in S5 as the chaos move): {_clean_pitch_field(str(c.get('climax_event') or ''), max_len=600) or _climax_sentence(possible_storyline)}\n"
                f"HOOK WORDS (plant each by S3, flip in S5): {_hook_key_words(merch_hook)}\n"
                f"{quoted_line}"
                f"COMEDY ANGLE: {_clean_pitch_field(comedy_angle, max_len=1600)}\n"
                f"SOURCES: {_clean_roster_field(sources_line, max_len=180)}\n"
                f"{meta_line}"
                f"FULL CAST REQUIRED ON SCREEN: {full_cast_csv}\n"
                f"Rules: write the plan first, then the scenes; use only STORYLINE + CHARACTER INVOLVEMENT + "
                f"COMEDY ANGLE + EPISODE POTENTIAL as plot facts (invent no prize, raffle, voucher, poll, vote, "
                f"contest or any new object/event); lead/comic beats follow CHARACTER INVOLVEMENT while every "
                f"cast id stays visible each scene; ≤{MAX_VIDU_SOUNDS} speakers/scene; no named extras "
                f"(anonymous crowd only); no line may narrate the FIXED SET PROP; plant every merch key word "
                f"by S3 and end S5's last line on a visible consequence + the exact MERCH PUNCHLINE; "
                f"characters talk, they never restate STORYLINE sentences; every setup pays off; "
                f"merch_punchline_trigger MUST equal MERCH PUNCHLINE exactly (no rewrite/summary); "
                f"scene Vidu prompts ≤{_SCENE_PROMPT_TARGET_CHARS} chars (fixed Style/Refs/"
                f"Cast behavior/Lock/Dialogue/Camera/SFX).\n"
            )
            if attempt > 1 and last_error:
                user_prompt += (
                    f"\nFIX PREVIOUS QA FAILURE (keep Vidu section order/budgets; swap filler "
                    f"inside existing lines only):\n"
                    f"{_clean_pitch_field(last_error, max_len=800)}\n"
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

            # Plan-first JSON (plan + 5 scenes) often exceeds the old 90s read window on luna.
            openai_timeout = (
                float(os.getenv("AGENT1_OPENAI_CONNECT_TIMEOUT", "30")),
                float(os.getenv("AGENT1_OPENAI_READ_TIMEOUT", "240")),
            )
            try:
                resp = requests.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=openai_timeout,
                )
                if resp.status_code != 200:
                    last_error = f"OpenAI HTTP {resp.status_code}: {resp.text[:250]}"
                    logger.warning("Agent 1 attempt %d failed: %s", attempt, last_error)
                    retry_delay_sec = int(os.getenv("AGENT_RETRY_INTERVAL_SECONDS", "8"))
                    if attempt < max_retries:
                        logger.info(
                            "Agent 1: Waiting %ds before retry attempt %d/%d...",
                            retry_delay_sec,
                            attempt + 1,
                            max_retries,
                        )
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
                    retry_delay_sec = int(os.getenv("AGENT_RETRY_INTERVAL_SECONDS", "8"))
                    if attempt < max_retries:
                        logger.info(
                            "Agent 1: Waiting %ds before retry attempt %d/%d...",
                            retry_delay_sec,
                            attempt + 1,
                            max_retries,
                        )
                        time.sleep(retry_delay_sec)
                    continue

                pre_err = self._validate_parsed_script(parsed, valid_ids, merch_hook)
                if pre_err:
                    last_error = "PRE-CHECK FAILED: " + pre_err
                    logger.warning("Agent 1 attempt %d pre-check failed: %s", attempt, pre_err)
                    if attempt < max_retries:
                        retry_delay_sec = int(os.getenv("AGENT_RETRY_INTERVAL_SECONDS", "8"))
                        logger.info(
                            "Agent 1: Waiting %ds before retry attempt %d/%d...",
                            retry_delay_sec,
                            attempt + 1,
                            max_retries,
                        )
                        time.sleep(retry_delay_sec)
                        continue
                    logger.warning(
                        "Agent 1 final attempt accepted despite pre-check issues: %s",
                        pre_err,
                    )

                # Soft-fix S5 `HOOK: explanation` dumps before flatten so Vidu prompts match.
                raw_scenes = list(parsed.get("scenes") or [])
                if raw_scenes:
                    for line in (raw_scenes[-1].get("dialogue") or []):
                        if isinstance(line, dict):
                            line["text"] = rewrite_merch_colon_label(
                                str(line.get("text") or ""), merch_hook
                            )

                # Always keep the pitch hoodie hook — models often invent a long plot summary here.
                meta = {
                    "episode_id": resolved_episode_id or c.get("id") or "ep_generated",
                    "episode_title": episode_name,
                    "location": parsed.get("location") or "Suburban Setting",
                    "set_lock": parsed.get("set_lock")
                    or parsed.get("set_bible")
                    or parsed.get("background_lock")
                    or "",
                    "merch_punchline_trigger": merch_hook,
                    "source": f"openai_{model}",
                }
                # Keep plan for archive/debug (not required by Vidu flatten).
                if isinstance(parsed.get("plan"), dict):
                    meta["plan"] = parsed.get("plan")
                candidate_script = self._flatten_scenes(raw_scenes, meta, valid_ids=valid_ids)
                candidate_script["set_lock"] = (
                    candidate_script.get("set_lock")
                    or meta.get("set_lock")
                    or ((candidate_script.get("scenes") or [{}])[0].get("set_lock") if candidate_script.get("scenes") else "")
                    or ""
                )
                # Ensure merch trigger survives flatten + equals episode name.
                candidate_script["merch_punchline_trigger"] = merch_hook
                if isinstance(meta.get("plan"), dict):
                    candidate_script["plan"] = meta["plan"]

                passed, qa_msg = orchestrator.validate_script_qa(candidate_script)
                if passed:
                    logger.info("Agent 1: Script QA Passed successfully on attempt %d! (%s)", attempt, qa_msg)
                    # Live QA ratings are deferred to script_job after the UI is unblocked.
                    candidate_script.pop("qa_ratings", None)
                    try:
                        from types import SimpleNamespace

                        from app.studio.episode_text_archive import write_episode_archive

                        # Prefer the live Studio episode so debug path matches UI output_folder.
                        archive_ep = None
                        try:
                            from app.state import state_manager

                            archive_ep = state_manager.episodes.get(str(meta["episode_id"]))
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

            retry_delay_sec = int(os.getenv("AGENT_RETRY_INTERVAL_SECONDS", "8"))
            if attempt < max_retries:
                logger.info(
                    "Agent 1: Waiting %ds before retry attempt %d/%d...",
                    retry_delay_sec,
                    attempt + 1,
                    max_retries,
                )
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
                "episode_title": episode_name,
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
