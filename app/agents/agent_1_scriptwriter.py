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


def _fit_story_field(text: str, *, max_len: int) -> str:
    """
    Keep as many whole sentences as fit in max_len (pitch fidelity needs the
    mid-beats + climax, not only the opening clause). Never mid-string "…".
    """
    cleaned = " ".join((text or "").split()).strip()
    if not cleaned:
        return ""
    if not max_len or len(cleaned) <= max_len:
        return cleaned
    parts = re.split(r"(?<=[.!?])\s+", cleaned)
    kept: List[str] = []
    total = 0
    for part in parts:
        piece = part.strip()
        if not piece:
            continue
        add = len(piece) + (1 if kept else 0)
        if total + add > max_len:
            break
        kept.append(piece)
        total += add
    if kept:
        return " ".join(kept)
    # Single oversized sentence — fall back to first clause helper.
    return _clean_roster_field(cleaned, max_len=max_len)


def _estimate_tokens(text: str) -> int:
    return estimate_prompt_tokens(text or "")


def rewrite_merch_colon_label(text: str, merch_hook: str) -> str:
    """
    Convert `HOOK: explanation` S5 dumps into a spoken twist that still contains
    the exact merch hook. Does not change Vidu section structure — dialogue text only.
    """
    raw = " ".join((text or "").split()).strip()
    hook = " ".join((merch_hook or "").split()).strip()
    if not raw or not hook:
        return raw
    # Exact `HOOK: rest` or `HOOK - rest` (optional quotes).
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
    # Keep word budget roughly intact: rest first, hook as closing clause.
    woven = f"{rest}; {hook}."
    # Soft cap for hook line (14 words guidance) — prefer whole clauses.
    words = woven.split()
    if len(words) <= 16:
        return woven
    # If still long, keep short rest + hook.
    rest_words = rest.split()
    keep = " ".join(rest_words[:8]).rstrip(",;")
    return f"{keep}; {hook}."


# Stop-words for pitch noun extraction (keep concrete story props only).
_PITCH_NOUN_STOP = {
    "a", "an", "the", "and", "or", "but", "for", "with", "from", "into", "onto",
    "about", "after", "before", "while", "when", "where", "that", "this", "these",
    "those", "their", "there", "then", "than", "them", "they", "she", "her", "his",
    "him", "who", "whom", "whose", "which", "what", "why", "how", "has", "have",
    "had", "was", "were", "are", "is", "been", "being", "will", "would", "could",
    "should", "can", "may", "might", "must", "does", "did", "done", "doing",
    "family", "episode", "story", "pitch", "comedy", "angle", "moment", "thing",
    "someone", "anyone", "everyone", "people", "person", "woman", "man", "visitor",
    "stranger", "crowd", "viewers", "audience", "content", "live", "poll",
}


def extract_pitch_story_anchors(
    storyline: str,
    *,
    comedy_angle: str = "",
    involvement: str = "",
    limit: int = 6,
) -> Tuple[List[str], str]:
    """
    Pull concrete mid-story nouns + a climax object phrase from THIS pitch.
    Used in the user prompt so Agent 1 does not stamp a generic kiosk/voucher checklist.
    """
    blob = " ".join(
        part for part in (storyline or "", comedy_angle or "", involvement or "") if part
    )
    # Concrete set-piece / prop heads (1–3 words ending on the head noun).
    head = (
        r"kiosk|booth|tunnel|door|doors|ramp|garage|platform|podium|counter|conveyor|"
        r"check|voucher|qr(?:\s*code)?|sofa|tripod|camera|curtain|screen|ring|"
        r"auction|car|rent|hoodie|spreadsheet|odds|poll|livestream|badge|lien|"
        r"keys?|envelope|vacuum|bay|lane|bench|mic|plaque|placard|goose|"
        r"hearing|farewell|presser|inflation|rate|scandal|lobster|vape|vaping|"
        r"lawsuit|school|workers?|movie|scene|hoop|rink|barrier|scoreboard|rig|"
        r"monitor|simulator|yogurt|board|firmware|dashboard|booth|alibi|"
        r"hood|cape|fan|bot|shelves?|demo|salon|livestream|printouts?|resale"
    )
    phrase_pats = [
        rf"\b((?:foam|roll-?up|revolving|mock[- ]hearing|loading|receiving|appreciation|"
        rf"delivery|vacuum|auction|lease|rent[- ]counseling|oversized|display|padded|"
        rf"wobbling|overbuilt|launch|indoor|connected|fake\s+field[- ]trip|"
        rf"anti[- ]humidity|portable|salon|beauty[- ]supply|arbitrage)\s+"
        rf"[A-Za-z][A-Za-z'-]{{0,20}}(?:\s+[A-Za-z][A-Za-z'-]{{0,20}})?)\b",
        rf"\b((?:[A-Za-z][A-Za-z'-]{{0,18}}\s+){{0,2}}(?:{head}))\b",
    ]
    phrases: List[str] = []
    seen_l: set[str] = set()

    def _accept(phrase: str) -> None:
        phrase = " ".join(phrase.split()).strip(" ,.;:")
        # Drop leading/trailing articles + conjunction debris from regex edges.
        phrase = re.sub(
            r"(?i)^(a|an|the|for|into|onto|with|from|as|of|at|and|while|then)\s+",
            "",
            phrase,
        ).strip()
        phrase = re.sub(
            r"(?i)\s+(a|an|the|for|into|onto|with|from|as|of|at|and|while|then)$",
            "",
            phrase,
        ).strip(" ,.;:")
        key = phrase.lower()
        if len(phrase) < 3 or key in seen_l or key in _PITCH_NOUN_STOP:
            return
        # Prefer ≤3 tokens.
        if len(phrase.split()) > 3:
            phrase = " ".join(phrase.split()[-3:])
            key = phrase.lower()
            if key in seen_l or key in _PITCH_NOUN_STOP:
                return
        # Reject possessive debris / trailing verbs from messy regex edges.
        if phrase.lower().startswith(("s ", "'s ")) or phrase.lower() in {
            "are",
            "is",
            "was",
            "were",
            "beaten",
            "declares",
            "catches",
        }:
            return
        toks = phrase.lower().split()
        if toks and toks[-1] in _PITCH_NOUN_STOP | {"are", "is", "was", "were", "beaten", "declares", "catches"}:
            phrase = " ".join(phrase.split()[:-1]).strip()
            key = phrase.lower()
            if len(phrase) < 3 or key in seen_l or key in _PITCH_NOUN_STOP:
                return
        seen_l.add(key)
        phrases.append(phrase)

    for pat in phrase_pats:
        for m in re.finditer(pat, blob, flags=re.IGNORECASE):
            _accept(m.group(1))
            if len(phrases) >= limit:
                break
        if len(phrases) >= limit:
            break

    if len(phrases) < 3:
        tokens = re.findall(r"[A-Za-z][A-Za-z'-]{4,}", blob)
        for tok in tokens:
            key = tok.lower()
            if key in _PITCH_NOUN_STOP or key in seen_l:
                continue
            seen_l.add(key)
            phrases.append(tok)
            if len(phrases) >= limit:
                break

    mid = phrases[:limit]
    # Climax: last sentence, then compress to a short object/action clause.
    climax = ""
    story = " ".join((storyline or "").split()).strip()
    if story:
        parts = re.split(r"(?<=[.!?])\s+", story)
        tail = (parts[-1] if parts else story).strip()
        # Prefer a clause with a strong verb near the end.
        for sep in (", while ", ", then ", "; ", " as ", " and "):
            if sep in tail:
                tail = tail.split(sep)[-1].strip()
        climax = _clean_roster_field(tail, max_len=120)
    if not climax and mid:
        climax = mid[-1]
    return mid, climax


def _dialogue_blob(script: Dict[str, Any], *, scene_slice: Optional[slice] = None) -> str:
    scenes = list(script.get("scenes") or [])
    if scene_slice is not None:
        scenes = scenes[scene_slice]
    bits: List[str] = []
    for sc in scenes:
        for line in sc.get("dialogue") or []:
            bits.append(str(line.get("text") or ""))
    return " ".join(bits).lower()


def _token_hit(needle: str, haystack: str) -> bool:
    n = " ".join((needle or "").lower().split()).strip()
    if len(n) < 3:
        return False
    if n in haystack:
        return True
    toks = [
        t
        for t in re.findall(r"[a-z][a-z'-]{3,}", n)
        if t
        not in {"with", "from", "into", "onto", "that", "this", "their", "about", "whether"}
    ]
    if not toks:
        return False
    hits = sum(1 for t in toks if t in haystack)
    return hits >= max(1, (len(toks) + 1) // 2)


def fidelity_gap_message(
    script: Dict[str, Any],
    *,
    mid_nouns: List[str],
    climax_object: str,
) -> str:
    """
    Soft structural check for Agent 1 retries — does not change Vidu sections.
    Requires ≥2 mid-nouns in S2–S4 and climax object/action evidence in S4/S5.
    """
    s2_s4 = _dialogue_blob(script, scene_slice=slice(1, 4))
    s4_s5 = _dialogue_blob(script, scene_slice=slice(3, 5))
    spoken = [n for n in (mid_nouns or []) if _token_hit(n, s2_s4)]
    gaps: List[str] = []
    if mid_nouns and len(spoken) < min(2, len(mid_nouns)):
        gaps.append(
            "Pitch Fidelity: speak ≥2 MID-STORYLINE NOUNS in S2–S4 "
            f"(have {spoken or 'none'}; need from {mid_nouns[:5]})."
        )
    if climax_object and not _token_hit(climax_object, s4_s5):
        gaps.append(
            "Meaningful Climax: name CLIMAX OBJECT/ACTION in S4 or S5 dialogue "
            f"({climax_object[:120]})."
        )
    return " ".join(gaps)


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
    persona_rules = "\n".join(f"- {rule}" for rule in PERSONA_DIRECTIVES)
    gesture_bits: List[str] = []
    for cid in valid_ids:
        g = resolve_visible_gesture(cid) or VISIBLE_GESTURE_SHORT.get(cid) or get_visible_gesture_short(cid)
        if g:
            gesture_bits.append(f"{cid}={g}")
    gesture_line = " | ".join(gesture_bits)

    prompt = f"""You write CRASH OUT: satirical 2D/3D cartoon sitcom (cel-shaded only). Output JSON only.

SAFETY: No ages/"adult"/NSFW; no real public figures/brands; no audit-trip words (sexy,nude,kill,dead,shoot,attack,blood,drugs,consent,manhood) except the exact merch hook phrase. Soften ego jokes. Gary rants = "grievance-rally cadence".

CAST (only these IDs may speak or be named as individuals): {valid_ids_formatted}
Names: {names_formatted}
{roster_text}

PERSONA (Library non-visual SoT — HEARD in dialogue + SEEN in gestures; VISUAL SoT = reference PNGs only — never narrate clothes/outfit):
{persona_rules}
Library gestures (hands on arms+torso — for dialogue[].action / scene_action ONLY): {gesture_line}.
dialogue[].action = that speaker's Library gesture (distinct per character; NO wardrobe words); voice_tag encodes Library tone/pacing (not generic energetic); cast_behavior = NON-VISUAL only for speakers in THIS clip (comedy vibe + how they talk / tone / pacing / cadence — NOT gestures, hands, face, nods, shrugs, smiles, eyes, phone/watch props); pipeline falls back to Library non-visual craft if empty/unsafe; silent cast still show Library gesture in scene_action; use Say:/lexicon from roster as LIGHT flavor (≤1 tiny spoken hit), never as dense jargon dumps. Vidu keeps PNG clothes — never restate outfits in JSON fields.

DIALOGUE SPEECH (hard — every dialogue[].text):
- Sound like real people talking out loud on a sitcom — natural, easy US English a 12-year-old can follow on first listen.
- Use contractions (I'm, don't, that's, you're, we're). Prefer short punchy clauses over long compound sentences.
- Ban bookish / essay / corporate-whitepaper diction: no "bandwidth-constrained", "legacy protocol", "vibrational frequency", "cellular detox", "first principles", "compute constraints", "sub-optimal friction", "co-regulation", "holding space for your feelings" as full stiff sentences, or similar thesaurus lines.
- Keep CHARACTER VOICE without hard words:
  · Gary — starts soft dad/therapist, snaps to loud grievance-rally (tremendous / rigged / witch hunt) in plain talk.
  · Linda — breathy wellness → status panic (optics / Nextdoor / PTA) in everyday words.
  · Chris — flat deadpan teen; cold truth with simple words ("math says zero", "we're cooked"), not lecture-speak.
  · Chloe — Gen-Z slang + little momager (cooked / major L / delulu / brand safety / link in bio) — still clear and short.
- Lexicon/catchphrase words are seasoning (≤1 per character per episode), woven into casual lines — never the whole line as a slogan dump.
- Read-aloud test: if it sounds like a book, LinkedIn post, or academic paper, rewrite simpler. Comedy stays sharp; vocabulary stays easy.

CAST PRESENCE (mandatory):
- Include EVERY cast member ({cast_csv}) across the WHOLE episode — each speaks ≥1 line; each is visibly present in ≥4 of {SCENE_COUNT} scenes (silent OK; still reacting in scene_action).
- Lead = first CHARACTERS INVOLVED id (else first roster id); lead on-screen every scene; speaks ≥3 scenes.
- ≤{MAX_VIDU_SOUNDS} unique SPEAKERS per scene (Vidu voice limit); remaining cast stay silent but visible.
- NEVER invent a named new character / one-off person with dialogue or a character id. Anonymous crowd/public only as unnamed background (no names, no dialogue ids). Non-cast voices only as short sfx quotes (≤10 words).

LOOK / PACE: Cartoon only; screens = matte charcoal/soft dim UI (never bright blank glow/photos). 2 hands attached to arms+torso (never floating/orphan hands; never hand-only mouse/controller inserts) + 2 eyes/1 pupil (Chloe never 4 eyes). GLOBAL: NEVER write outfit/wardrobe/clothing/hair/makeup/shoes or "outfit unchanged" in camera_cue, action, scene_action, set_lock, or dialogue staging — face+clothes come ONLY from Vidu reference PNGs (Refs line). Describe motion/face beats only. One location for the episode. Episode `set_lock` = concrete set bible (180–320 chars): name SOLID FLAT wall color (never ruled/grid/notebook/height-chart lines on walls), floor, furniture pieces, window/light side, 0–1 fixed bg prop — NO words like "same as scene 1/2/3", "identical", or "every clip" (each Vidu job is a fresh prompt). Pipeline writes a unique Set lock heading per scene that restates those nouns with different framing. No on-screen text. ≤1 attached signature prop (wrist-watch flash / chest phone matte-dim / earbuds); ban juggling, ring-lights, tumbler overlays. CAMERA: invent a FRESH coverage mix for THIS episode — vary S1–S5 (wide, two-shot, OTS, doorway/profile, reverse, reaction insert, push-in) and do NOT reuse the same Wide→Medium→Left→Right→OTS ladder every show. scene camera_cue + every dialogue[].camera_cue MUST differ when the blocking differs; NEVER stamp the same framing (esp. "Medium upper-body" or "Cut to speaker; listeners in frame") on every line/scene. Ban hand-only inserts, whip pans, orbits, and ECU on isolated hands. Aspect is API-owned — do not write 9:16. Subtle grounded overlapping reactions — no crouch-spin/twitchy thrash. Lip-sync; rapid ~10% faster; voice_tag starts "rapid brisk energetic" (Chris: "rapid brisk deadpan"). Brisk face/torso moves; vary gestures per scene (not one cloned pose).

GOALS: (1) Scene1 opens on pitch everyday trigger. (2) Humor escalates each scene. (3) Climax consequence in S4/S5. (4) Exact merch hook as joke twist in S5; key word spoken by S3; plant setup in S1–4.

MERCH: `merch_punchline_trigger` MUST copy the user MERCH PUNCHLINE verbatim (hoodie title, usually 2–6 words). Never invent a new slogan, never replace it with a plot summary / punchline description.

FRAME: Exactly {SCENE_COUNT}×{_DEFAULT_CLIP_SEC}s (~55s, {_TARGET_TOTAL_MIN}–{_TARGET_TOTAL_MAX}). S1 Hook; S2 Escalation; S3/S4 = Crack + Reversal (any order); S5 climax + hook. Plant-before-payoff; Scene1 promise paid off by S5. Body/face comedy over prop gags. Stay faithful to pitch CHARACTER INVOLVEMENT / COMEDY ANGLE / quoted phrases when natural.

EVAL QUALITY (hit all 15 ≥8; never print labels in JSON/dialogue):
1. Topic Relevance — S1 opens on pitch's everyday trigger; later jokes stay on that live topic.
2. Audience Resonance — Gen Z/millennial suburban status anxiety, meme sarcasm, parent panic; group-chat specific, not PSA.
3. Generational Connection — Gary/Linda worldview vs Chris/Chloe internet logic; both sides briefly "right".
4. Comedy Potential — Every scene has a clear gag (verbal/body/status/visual); plantable toppers.
5. Pitch Fidelity — Hard requirement: S1 trigger + CHARACTER INVOLVEMENT roles must match the pitch; S2–S4 MUST speak ≥2 distinct user MID-STORYLINE NOUNS (swap filler inside existing 3 lines — never invent generic kiosk/voucher/non-entrant unless listed). No parallel plot.
6. Story Progression — S1→S5 cause-and-effect; no reset, filler, or same argument reworded.
7. Character Contribution — Every roster id moves plot (stakes/reframe/choice/reveal); silent = scene_action react.
8. Character Consistency — Voice/lexicon + Library gestures in action/scene_action only; cast_behavior non-visual, emotion-shifted per scene; simple one-beat gestures.
9. Dialogue Quality — Distinct voices; natural conversational English (easy to hear); concrete > abstract; each Say: lexicon ≤1 light use per character/episode; zero bookish/essay wording.
10. Dialogue→Story — Each line escalates, reveals, or pushes climax; cut pure reaction filler.
11. Humour Development — Plant → callback → topper; S3–S5 funnier because of S1–S2.
12. Escalation — S1 trigger → S2 pressure → S3/S4 crack → S5 peak; no early peak/flatline.
13. Meaningful Climax — Hard requirement: S4 or S5 MUST speak the listed CLIMAX OBJECT/ACTION (concrete payoff from THIS storyline — hood/fan/cape/door/goose/etc., not a generic “refuse the prize” unless that IS the pitch). Plant that object earlier when possible.
14. Punchline Strength — Exact MERCH HOOK as S5 twist; never `HOOK: explanation` colon-label; key word by S3; plant S1–4.
15. Merchandise Potential — Hook short, hoodie-ready, story-earned; copy verbatim into merch_punchline_trigger + S5 line.

APPLY WHILE WRITING:
- S1: on-pitch everyday trigger + plant the climax object when natural; match involvement roles; ≤1 Say: lexicon; Library gesture in action.
- S2: raise stakes with THIS pitch's mid-beat; speak 1 listed MID-STORYLINE NOUN (swap filler — not abstract status talk).
- S3: merch key-word + a DIFFERENT listed mid noun in ≤1 line; keep cause-and-effect toward the climax object.
- S4: speak CLIMAX OBJECT/ACTION from the user list as the physical crack/reversal; scene title names THAT beat.
- S5: finish the same climax object/action + exact MERCH HOOK as closing twist clause — not `HOOK: explanation`.
- Across: ≥2 mid-nouns spoken in S2–S4 + climax object in S4/S5 + merch; vary prop_lock/pace/cast_behavior/camera_footer/camera_cue/action gestures; Vidu section order + char cap unchanged.
- Dialogue pass: every line must pass the read-aloud test (spoken sitcom, not bookish). Keep Gary/Linda/Chris/Chloe voices via tone + 1 light lexicon hit max — never stiff jargon paragraphs.
- Avoid: off-topic S1; abstract status talk with no pitch props; generic checklist nouns; cloned prop_lock/pace/camera; rewritten merch; climax that ignores the listed object; the SAME Wide→Medium→Left→Right→OTS ladder every episode; thesaurus / LinkedIn / academic dialogue.

FIELD BUDGET (each scene Vidu prompt ≤{_SCENE_PROMPT_TARGET_CHARS} chars, hard ≤{_SCENE_PROMPT_MAX_CHARS}; fixed section order — Style/Refs/Cast behavior/Lock/Dialogue/Camera/SFX — no omitted sections, no mid-string truncation): episode set_lock bible 180-240 concrete nouns (no "same as scene N"); walls = solid flat color (NEVER ruled/grid/notebook/height-chart lines); scene_action complete for Dialogue Review (not emitted to Vidu); camera≤70; sfx≤50; per-line camera≤55 action≤60 voice_tag≤40 sfx≤30; prop_lock≤70; pace≤45; camera_footer≤80; cast_behavior≤200 (non-visual vibe+talk only). 3 spoken lines/scene (2 if long hook); 7–10 words/line (max 12; hook ≤14). Every turn needs camera_cue, action, voice_tag, sfx. Per-line camera_cue = story-specific coverage (doors/props/OTS/wide/push-in as the beat needs) — not a repeated generic framing phrase. Rotate coverage across S1–S5 AND invent a fresh mix for THIS episode (do not clone yesterday's ladder).

PROP / PACE / CAMERA FOOTER / CAST BEHAVIOR (AI-owned — appear in the Vidu prompt):
- prop_lock: 1 short clause for THIS clip (must differ across scenes). Prefer empty hands; at most ONE simple fixed bg prop already in set_lock. Ban juggling, stacking, flying/floating props, ring lights, tumblers/cups/bottles, multi-prop gags. Start with "Prop lock:".
- pace: 1 short clause for THIS clip (must differ across scenes — e.g. establish / overlap / reveal hold). Start with "Pace:".
- camera_footer: clip-wide filming grammar UNIQUE to THIS scene (must differ across S1–S5). Mix cut-to-speaker / two-shot / OTS / reverse / reaction insert / wide-then-push — pick what the beat needs. Ban cloning "Cut to speaker; listeners in frame" on every scene. Ban whip/orbit/hand-only inserts. Do NOT write 9:16 or "Medium upper-body" as a blanket default. Start with coverage words only (pipeline prefixes "Camera:").
- dialogue[].action: vary Library-style gestures per line/scene (not the same firm-nod / finger-up stamp every clip).
- cast_behavior: one NON-VISUAL line for speakers in THIS clip only (≤{MAX_VIDU_SOUNDS}). MUST follow Character Library non-visual SoT but shift vibe to the scene's emotion. Format: `Cast behavior: Name: comic vibe; how they talk | Name: ...`. Ban on-screen gestures (nods, jaw, hands, palms, shrugs, smiles, eyes, finger, phone-at-chest) — those belong ONLY in dialogue[].action / scene_action. No outfit/wardrobe words. Silent extras omitted.

Return ONLY JSON:
{{"location":"...","set_lock":"...","merch_punchline_trigger":"<exact MERCH HOOK verbatim>","scenes":[{{"scene_id":1,"title":"...","duration_sec":{_DEFAULT_CLIP_SEC},"location":"...","camera_cue":"...","scene_action":"ALL cast visible/reacting...","sfx":"...","prop_lock":"Prop lock: ...","pace":"Pace: ...","camera_footer":"...","cast_behavior":"Cast behavior: ...","characters":[{valid_ids_formatted}],"dialogue":[{{"character":"<id from cast>","text":"...","voice_tag":"rapid brisk energetic ...","action":"...","camera_cue":"...","sfx":""}}]}}]}}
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
        ep_seed = "|".join(
            [
                str((scenes[0] or {}).get("location") or "") if scenes else "",
                str((scenes[0] or {}).get("set_bible") or (scenes[0] or {}).get("set_lock") or "")
                if scenes
                else "",
                ",".join(roster or []),
            ]
        )
        for sc in scenes:
            try:
                sid = int(sc.get("scene_id") or 1)
            except (TypeError, ValueError):
                sid = 1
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
                for i, cid in enumerate(present):
                    gesture = resolve_visible_gesture(
                        cid, scene_id=sid, variety_seed=ep_seed, line_index=i
                    ) or get_visible_gesture_short(cid)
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
            for i, cid in enumerate(present):
                gesture = resolve_visible_gesture(
                    cid, scene_id=sid, variety_seed=ep_seed, line_index=i
                ) or get_visible_gesture_short(cid)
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

            for li, d in enumerate(sc.get("dialogue") or []):
                if not isinstance(d, dict):
                    continue
                cid = str(d.get("character") or "").lower().strip()
                gesture = resolve_visible_gesture(
                    cid, scene_id=sid, variety_seed=ep_seed, line_index=li
                ) or get_visible_gesture_short(cid)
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
            "- story_structure: clear 5-beat escalate; score down if mid-story pitch props "
            "are missing from S2–S4 or the climax ignores the pitch's physical payoff object.\n"
            "- character_consistency: roster voice/mannerisms stay consistent.\n"
            "- comedy_and_escalation: each scene adds a new comedic beat tied to THIS pitch "
            "(not generic status talk); climax must feel earned by earlier plants.\n"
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
            mid_nouns, climax_object = extract_pitch_story_anchors(
                possible_storyline,
                comedy_angle=comedy_angle,
                involvement=character_involvement,
                limit=6,
            )
            mid_nouns_line = ", ".join(mid_nouns) if mid_nouns else "(derive 3–5 concrete nouns from POSSIBLE STORYLINE)"
            climax_line = climax_object or "(last concrete payoff object/action from POSSIBLE STORYLINE)"
            user_prompt = (
                f"Write {SCENE_COUNT}×{_DEFAULT_CLIP_SEC}s CRASH OUT script JSON from this approved pitch card.\n"
                f"EPISODE NAME: {_clean_roster_field(episode_name, max_len=240)}\n"
                f"MERCH PUNCHLINE (exact — copy into merch_punchline_trigger verbatim; same as EPISODE NAME): "
                f"{_clean_roster_field(merch_hook, max_len=160)}\n"
                f"EPISODE POTENTIAL: {_fit_story_field(episode_potential, max_len=1600)}\n"
                f"CHARACTER INVOLVEMENT: {_fit_story_field(character_involvement, max_len=2000)}\n"
                f"POSSIBLE STORYLINE: {_fit_story_field(possible_storyline, max_len=2500)}\n"
                f"COMEDY ANGLE: {_fit_story_field(comedy_angle, max_len=1600)}\n"
                f"MID-STORYLINE NOUNS (speak ≥2 of these in S2–S4 by swapping filler — do NOT invent a generic "
                f"kiosk/voucher/non-entrant checklist unless listed here): {mid_nouns_line}\n"
                f"CLIMAX OBJECT/ACTION (MUST be spoken in S4 or S5 dialogue): {climax_line}\n"
                f"SOURCES: {_clean_roster_field(sources_line, max_len=180)}\n"
                f"{meta_line}"
                f"FULL CAST REQUIRED ON SCREEN: {full_cast_csv}\n"
                f"Rules: stay faithful to POSSIBLE STORYLINE + COMEDY ANGLE; lead/comic beats follow "
                f"CHARACTER INVOLVEMENT while every cast id stays visible each scene; "
                f"≤{MAX_VIDU_SOUNDS} speakers/scene; no named extras (anonymous crowd only); "
                f"speak the listed MID-STORYLINE NOUNS in S2–S4 inside existing 3 lines/7–10 words; "
                f"speak CLIMAX OBJECT/ACTION in S4 or S5; each Say: lexicon ≤1 light spoken use per character/episode; "
                f"dialogue[].text = natural easy conversational English (contractions, short clauses) with each "
                f"character's vibe (Chloe Gen-Z slang, Chris deadpan simple, Gary soft→rally, Linda zen→panic) — "
                f"NO bookish/essay/jargon lines; "
                f"vary prop_lock + pace + cast_behavior vibe per scene; scene titles describe THIS beat "
                f"(never stamp The Refusal/Voucher/Upgrade unless those words are in the pitch); "
                f"S5 earns MERCH PUNCHLINE as a spoken twist — NEVER `MERCH: explanation` colon-label; "
                f"do not add lines or change Vidu section structure; "
                f"merch_punchline_trigger MUST equal MERCH PUNCHLINE exactly (no rewrite/summary); "
                f"scene Vidu prompts ≤{_SCENE_PROMPT_TARGET_CHARS} chars (fixed Style/Refs/"
                f"Cast behavior/Lock/Dialogue/Camera/SFX).\n"
            )
            if attempt > 1 and last_error:
                user_prompt += (
                    f"\nFIX PREVIOUS QA FAILURE (keep Vidu section order/budgets; swap filler "
                    f"inside existing 3 lines only):\n"
                    f"{_fit_story_field(last_error, max_len=520)}\n"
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
                candidate_script = self._flatten_scenes(parsed.get("scenes", []), meta, valid_ids=valid_ids)
                candidate_script["set_lock"] = (
                    candidate_script.get("set_lock")
                    or meta.get("set_lock")
                    or ((candidate_script.get("scenes") or [{}])[0].get("set_lock") if candidate_script.get("scenes") else "")
                    or ""
                )
                # Ensure merch trigger survives flatten + equals episode name.
                candidate_script["merch_punchline_trigger"] = merch_hook
                # Soft-fix S5 `HOOK: explanation` dumps (dialogue text only — Vidu sections unchanged).
                scenes_out = list(candidate_script.get("scenes") or [])
                if scenes_out:
                    for line in (scenes_out[-1].get("dialogue") or []):
                        if isinstance(line, dict):
                            line["text"] = rewrite_merch_colon_label(
                                str(line.get("text") or ""), merch_hook
                            )
                for row in candidate_script.get("dialogue_lines") or []:
                    if isinstance(row, dict):
                        row["text"] = rewrite_merch_colon_label(
                            str(row.get("text") or ""), merch_hook
                        )

                passed, qa_msg = orchestrator.validate_script_qa(candidate_script)
                if not passed:
                    last_error = qa_msg
                    logger.warning("Agent 1 attempt %d Script QA failed: %s", attempt, qa_msg)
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

                # Soft pitch-fidelity gate (dialogue content only — Vidu structure untouched).
                fidelity_gap = fidelity_gap_message(
                    candidate_script,
                    mid_nouns=mid_nouns,
                    climax_object=climax_object,
                )
                if fidelity_gap and attempt < max_retries:
                    last_error = fidelity_gap
                    logger.warning(
                        "Agent 1 attempt %d soft fidelity gap (retrying): %s",
                        attempt,
                        fidelity_gap,
                    )
                    retry_delay_sec = int(os.getenv("AGENT_RETRY_INTERVAL_SECONDS", "8"))
                    logger.info(
                        "Agent 1: Waiting %ds before retry attempt %d/%d...",
                        retry_delay_sec,
                        attempt + 1,
                        max_retries,
                    )
                    time.sleep(retry_delay_sec)
                    continue
                if fidelity_gap:
                    logger.warning(
                        "Agent 1: accepting script with residual fidelity gap on final attempt: %s",
                        fidelity_gap,
                    )

                logger.info(
                    "Agent 1: Script QA Passed successfully on attempt %d! (%s)",
                    attempt,
                    qa_msg,
                )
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
