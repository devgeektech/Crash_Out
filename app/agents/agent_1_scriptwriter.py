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
_SCRIPT_PROMPT_MAX_TOKENS = SCRIPTWRITER_PROMPT_MAX_TOKENS  # 6000, warning only
_SCRIPT_PROMPT_TARGET_TOKENS = SCRIPTWRITER_PROMPT_TARGET_TOKENS  # 4000, log only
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


def _clean_roster_field(text: str) -> str:
    """Collapse whitespace. Prompt text is never shortened or dropped."""
    return " ".join((text or "").split()).strip()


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


# Ordinary words and cast names that say nothing about what a pitch is about.
_PITCH_WORD_STOP = {
    "about", "after", "again", "all", "also", "and", "any", "are", "because", "been",
    "before", "being", "but", "can", "could", "did", "does", "doing", "for", "from",
    "had", "has", "have", "her", "him", "his", "how", "into", "its", "just", "not",
    "off", "onto", "out", "over", "she", "should", "than", "that", "the", "their",
    "them", "then", "there", "these", "they", "this", "those", "through", "was",
    "were", "what", "when", "where", "whether", "which", "while", "who", "why",
    "will", "with", "would", "family", "episode", "story", "pitch",
    "gary", "linda", "chris", "chloe",
}


def _word_root(word: str) -> str:
    """Loose match so "treats"/"treat" and "filming"/"film" count as the same word."""
    w = re.sub(r"'s$", "", (word or "").lower())
    for suffix in ("ing", "ed", "es", "s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            return w[: -len(suffix)]
    return w


def _content_roots(text: str) -> List[str]:
    roots: List[str] = []
    for word in re.findall(r"[a-z][a-z'-]*", (text or "").lower().replace("\u2019", "'")):
        if len(word) < 3 or word in _PITCH_WORD_STOP:
            continue
        root = _word_root(word)
        if root not in roots:
            roots.append(root)
    return roots


def extract_pitch_story_anchors(storyline: str) -> Tuple[List[str], List[str]]:
    """
    Word roots from THIS pitch's storyline, and from its closing sentence.
    Used only to check the finished script stayed on the story. The model is not
    handed a word list or a sentence to quote.
    """
    story = " ".join((storyline or "").split()).strip()
    if not story:
        return [], []
    sentences = [p for p in re.split(r"(?<=[.!?])\s+", story) if p.strip()]
    return _content_roots(story), _content_roots(sentences[-1] if sentences else story)


def _dialogue_blob(script: Dict[str, Any], *, scene_slice: Optional[slice] = None) -> str:
    scenes = list(script.get("scenes") or [])
    if scene_slice is not None:
        scenes = scenes[scene_slice]
    bits: List[str] = []
    for sc in scenes:
        for line in sc.get("dialogue") or []:
            bits.append(str(line.get("text") or ""))
    return " ".join(bits).lower()


def fidelity_gap_message(
    script: Dict[str, Any],
    *,
    story_words: List[str],
    ending_words: List[str],
) -> str:
    """
    Soft check for Agent 1 retries — does not change Vidu sections.
    S2–S4 should talk about this storyline and S4/S5 should reach its ending,
    in the characters' own words.
    """
    s2_s4 = set(_content_roots(_dialogue_blob(script, scene_slice=slice(1, 4))))
    s4_s5 = set(_content_roots(_dialogue_blob(script, scene_slice=slice(3, 5))))
    gaps: List[str] = []
    if story_words and len(s2_s4.intersection(story_words)) < min(2, len(story_words)):
        gaps.append(
            "Pitch Fidelity: in S2–S4 the characters should be talking about the things "
            "that happen in POSSIBLE STORYLINE."
        )
    if ending_words and not s4_s5.intersection(ending_words):
        gaps.append(
            "Meaningful Climax: S4 or S5 should show how POSSIBLE STORYLINE ends, "
            "with the characters reacting in their own words."
        )
    return " ".join(gaps)


_NGRAM_STOP = {
    "a", "an", "the", "and", "or", "but", "for", "with", "from", "into", "to",
    "of", "on", "in", "at", "by", "is", "are", "was", "were", "be", "am", "it",
    "its", "i", "i'm", "i've", "you", "you're", "your", "we", "we're", "our",
    "they", "they're", "their", "he", "she", "his", "her", "my", "me", "this",
    "that", "that's", "these", "those", "there", "here", "not", "don't", "doesn't",
    "didn't", "can't", "won't", "so", "just", "if", "then", "than", "as", "do",
    "does", "did", "have", "has", "had", "what", "who", "how", "why", "when",
    "no", "yes", "all", "up", "out", "about", "now", "too", "very", "get", "got",
}

_GENERIC_DIALOGUE_WORDS = {
    "still", "needs", "need", "says", "said", "know", "think", "want", "like",
    "make", "makes", "going", "right", "really", "thing", "things", "look",
    "looks", "come", "comes", "take", "takes", "tell", "told", "yeah", "okay",
    "while", "keeps", "keep", "space",
}


def _norm_words(text: str) -> List[str]:
    text = (text or "").lower().replace("’", "'").replace("–", "-").replace("—", "-")
    text = text.replace("-", " ")
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text)


def _norm_text(text: str) -> str:
    return " ".join(_norm_words(text))


def _contains_phrase(haystack: str, phrase: str) -> bool:
    phrase_n = _norm_text(phrase)
    if not phrase_n:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(phrase_n)}(?![a-z0-9])", haystack) is not None


def _script_dialogue_text(script: Dict[str, Any]) -> str:
    bits: List[str] = []
    for sc in script.get("scenes") or []:
        if not isinstance(sc, dict):
            continue
        for line in sc.get("dialogue") or []:
            if isinstance(line, dict):
                bits.append(str(line.get("text") or ""))
    if not bits:
        for line in script.get("dialogue_lines") or []:
            if isinstance(line, dict):
                bits.append(str(line.get("text") or ""))
    return " ".join(bits)


def _script_title_text(script: Dict[str, Any]) -> List[str]:
    titles = []
    for sc in script.get("scenes") or []:
        if isinstance(sc, dict):
            title = re.sub(r"(?i)^\s*scene\s*\d+\s*:\s*", "", str(sc.get("title") or "")).strip()
            if title:
                titles.append(title)
    return titles


def _library_stock_phrases() -> List[str]:
    phrases: List[str] = []
    try:
        from app.studio.characters import list_characters

        chars = list_characters()
    except Exception:
        chars = []
    if not chars:
        chars = list(CHARACTERS.values())
    for c in chars:
        try:
            craft = craft_profile(str(c.get("id") or ""))
        except Exception:
            craft = dict(c)
        for key in ("lexicon", "catchphrases"):
            values = craft.get(key) or c.get(key) or []
            if isinstance(values, str):
                values = [values]
            for value in values:
                phrase = str(value or "").strip()
                if phrase:
                    phrases.append(phrase)
    return phrases


def load_previous_episode_scripts(
    *,
    exclude_episode_id: Optional[str] = None,
    user_id: Optional[int] = None,
    limit: int = 12,
) -> List[Dict[str, Any]]:
    """Recent saved scripts, used only to notice wording repeated across episodes."""
    try:
        from app.state import state_manager

        episodes = list(state_manager.episodes.values())
    except Exception:
        return []
    episodes.sort(key=lambda ep: float(getattr(ep, "updated_at", 0) or 0), reverse=True)
    out: List[Dict[str, Any]] = []
    seen_dialogue: set[str] = set()
    exclude = str(exclude_episode_id or "").strip()
    for ep in episodes:
        if exclude and str(getattr(ep, "id", "")) == exclude:
            continue
        if user_id is not None and getattr(ep, "user_id", None) not in (None, user_id):
            continue
        script = getattr(ep, "script", None)
        if not isinstance(script, dict) or not script.get("scenes"):
            continue
        dialogue_key = _norm_text(_script_dialogue_text(script))
        if not dialogue_key or dialogue_key in seen_dialogue:
            continue
        seen_dialogue.add(dialogue_key)
        out.append(script)
        if len(out) >= limit:
            break
    return out


def _phrase_ngrams(text: str) -> set[str]:
    words = _norm_words(text)
    grams: set[str] = set()
    for size in (2, 3, 4):
        for i in range(0, max(0, len(words) - size + 1)):
            chunk = words[i : i + size]
            content = [w for w in chunk if w not in _NGRAM_STOP and len(w) >= 4]
            if len(content) < 1:
                continue
            if size == 2 and len(content) < 2:
                continue
            if chunk[0] in _NGRAM_STOP and chunk[-1] in _NGRAM_STOP:
                continue
            grams.add(" ".join(chunk))
    return grams


def repetition_gap_message(
    script: Dict[str, Any],
    *,
    pitch_text: str,
    previous_scripts: List[Dict[str, Any]],
    merch_hook: str = "",
) -> str:
    """
    Find dialogue and scene titles that repeat earlier episodes. Compares against
    saved scripts and the Character Library; there is no fixed banned-word list.
    """
    pitch_n = _norm_text(f"{pitch_text} {merch_hook}")
    dialogue_n = _norm_text(_script_dialogue_text(script))
    titles = _script_title_text(script)
    issues: List[str] = []

    prior_dialogue = [_norm_text(_script_dialogue_text(prev)) for prev in previous_scripts]
    prior_titles = [
        {_norm_text(t) for t in _script_title_text(prev) if _norm_text(t)}
        for prev in previous_scripts
    ]

    repeated_library: List[str] = []
    for phrase in _library_stock_phrases():
        phrase_n = _norm_text(phrase)
        if len(phrase_n) < 4 or _contains_phrase(pitch_n, phrase):
            continue
        if not _contains_phrase(dialogue_n, phrase):
            continue
        prior_uses = sum(1 for prev in prior_dialogue if _contains_phrase(prev, phrase))
        if phrase_n in _GENERIC_DIALOGUE_WORDS or phrase_n in {"content", "boundaries", "boundary"}:
            continue
        # Single ordinary words count only when earlier episodes already reused them.
        if prior_uses >= 2 or (len(phrase_n.split()) >= 2 and prior_uses >= 1):
            repeated_library.append(phrase)
    if repeated_library:
        issues.append(
            "Rewrite these stock character phrases as natural conversation about this pitch: "
            + "; ".join(list(dict.fromkeys(repeated_library))[:8])
            + "."
        )

    phrase_counts: Dict[str, int] = {}
    for prev in prior_dialogue:
        for gram in _phrase_ngrams(prev):
            phrase_counts[gram] = phrase_counts.get(gram, 0) + 1
    candidate_grams = _phrase_ngrams(dialogue_n)
    pitch_words = set(pitch_n.split())

    def _grounded_in_pitch(gram: str) -> bool:
        content = [w for w in gram.split() if w not in _NGRAM_STOP and len(w) >= 4]
        return bool(content) and all(w in pitch_words for w in content)

    repeated_phrases = [
        gram
        for gram, count in phrase_counts.items()
        if count >= 2
        and gram in candidate_grams
        and not _contains_phrase(pitch_n, gram)
        and not _grounded_in_pitch(gram)
        and not any(_contains_phrase(gram, lib) for lib in repeated_library)
        and sum(1 for w in gram.split() if w not in _NGRAM_STOP and w not in _GENERIC_DIALOGUE_WORDS and len(w) >= 4) >= 1
    ]
    repeated_phrases.sort(key=lambda g: (-len(g.split()), -phrase_counts[g], g))
    kept_phrases: List[str] = []
    for gram in repeated_phrases:
        if any(gram in longer for longer in kept_phrases):
            continue
        kept_phrases.append(gram)
        if len(kept_phrases) >= 6:
            break
    if kept_phrases:
        issues.append(
            "These dialogue phrases already appear in earlier episodes. Say the same idea "
            "in fresh, natural words that follow this pitch: "
            + "; ".join(kept_phrases)
            + "."
        )

    repeated_titles: List[str] = []
    hook_n = _norm_text(merch_hook)
    for title in titles:
        t_n = _norm_text(title)
        if not t_n or t_n == hook_n or _contains_phrase(pitch_n, title):
            continue
        if any(t_n in prev for prev in prior_titles):
            repeated_titles.append(title)
    if repeated_titles:
        issues.append(
            "These scene titles were used in earlier episodes. Rename them from this pitch's beats: "
            + "; ".join(dict.fromkeys(repeated_titles))
            + "."
        )

    return " ".join(issues)


def _script_structure_signature(script: Dict[str, Any]) -> List[Any]:
    signature: List[Any] = []
    for sc in script.get("scenes") or []:
        if not isinstance(sc, dict):
            continue
        signature.append(
            (
                sc.get("scene_id"),
                tuple(sorted(str(k) for k in sc.keys())),
                tuple(
                    (
                        str(line.get("character") or "").lower(),
                        tuple(sorted(str(k) for k in line.keys())),
                    )
                    for line in (sc.get("dialogue") or [])
                    if isinstance(line, dict)
                ),
            )
        )
    return signature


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
) -> Tuple[List[str], List[str], List[str]]:
    """Roster lines from Character Library craft (non-visual SoT), sent in full."""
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

        def _field(value: Any) -> str:
            return _clean_roster_field(str(value or "")).rstrip(".")

        archetype = _field(craft.get("archetype") or c.get("archetype"))
        behavior = _field(craft.get("behavior") or c.get("personality"))
        conflict = _field(craft.get("inner_conflict"))
        tone = _field(craft.get("tone") or (c.get("voice") or {}).get("tone"))
        pacing = _field(craft.get("pacing"))
        # Library lexicon phrases are intentionally left out so every episode
        # does not receive the same suggested spoken wording.
        bits = [
            b
            for b in (
                f"Voice: {tone}" if tone else "",
                archetype,
                behavior,
                f"Conflict: {conflict}" if conflict else "",
                f"Pace: {pacing}" if pacing else "",
            )
            if b
        ]
        summary = "; ".join(bits) or "CRASH OUT cast"
        roster_lines.append(f'- {cname} ("{cid}"): {summary}')
        valid_ids.append(cid)
        display_names.append(cname)
    return roster_lines, valid_ids, display_names


def build_scriptwriter_system_prompt(
    cast_characters: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, List[str]]:
    """
    Agent 1 system prompt (system-only).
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

    roster_lines, valid_ids, display_names = _build_roster_lines(chars)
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
dialogue[].action = that speaker's Library gesture (distinct per character; NO wardrobe words); voice_tag encodes Library tone/pacing (not generic energetic); cast_behavior = NON-VISUAL only for speakers in THIS clip (comedy vibe + how they talk / tone / pacing / cadence — NOT gestures, hands, face, nods, shrugs, smiles, eyes, phone/watch props); pipeline falls back to Library non-visual craft if empty/unsafe; silent cast still show Library gesture in scene_action; show each character through tone, pacing, and what they want in THIS pitch, in ordinary spoken words. Vidu keeps PNG clothes — never restate outfits in JSON fields.

DIALOGUE SPEECH (hard — every dialogue[].text):
- Sound like real people talking out loud on a sitcom — natural, easy US English a 12-year-old can follow on first listen.
- Use contractions (I'm, don't, that's, you're, we're). Prefer short punchy clauses over long compound sentences.
- Ban bookish / essay / corporate-whitepaper diction, therapy jargon, and thesaurus lines. Write what a person would actually say in this situation.
- Keep CHARACTER VOICE through attitude and rhythm, using words that fit THIS conversation:
  · Gary — starts as a soft dad/therapist, then snaps into a loud grievance-rally rant in plain talk.
  · Linda — breathy wellness calm that breaks into status panic, in everyday words.
  · Chris — flat deadpan teen; a cold, simple observation about what is happening.
  · Chloe — quick, sharp, self-interested online-business attitude, still clear and short.
- Lines answer or react to each other, about what happens in this pitch, without stock labels or slogans.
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
5. Pitch Fidelity — Hard requirement: S1 trigger + CHARACTER INVOLVEMENT roles must match the pitch; S2–S4 talk about what happens in POSSIBLE STORYLINE. Objects, devices, and events come from this pitch. No parallel plot.
6. Story Progression — S1→S5 cause-and-effect; no reset, filler, or same argument reworded.
7. Character Contribution — Every roster id moves plot (stakes/reframe/choice/reveal); silent = scene_action react.
8. Character Consistency — Voice through tone and attitude + Library gestures in action/scene_action only; cast_behavior non-visual, emotion-shifted per scene; simple one-beat gestures.
9. Dialogue Quality — Distinct voices; natural conversational English (easy to hear); concrete > abstract; lines respond to one another; zero bookish/essay wording and no repeated stock catchphrases.
10. Dialogue→Story — Each line escalates, reveals, or pushes climax; cut pure reaction filler.
11. Humour Development — Plant → callback → topper; S3–S5 funnier because of S1–S2.
12. Escalation — S1 trigger → S2 pressure → S3/S4 crack → S5 peak; no early peak/flatline.
13. Meaningful Climax — Hard requirement: S4 or S5 pays off how POSSIBLE STORYLINE ends, in the characters' own words. Plant it earlier when possible.
14. Punchline Strength — Exact MERCH HOOK as S5 twist; never `HOOK: explanation` colon-label; key word by S3; plant S1–4.
15. Merchandise Potential — Hook short, hoodie-ready, story-earned; copy verbatim into merch_punchline_trigger + S5 line.

APPLY WHILE WRITING:
- S1: on-pitch everyday trigger + plant the payoff when natural; match involvement roles; Library gesture in action.
- S2: raise stakes with THIS pitch's mid-beat.
- S3: merch key-word said naturally; keep cause-and-effect toward the payoff.
- S4: the storyline's ending starts as the physical crack/reversal; scene title names THAT beat.
- S5: finish that payoff + exact MERCH HOOK as closing twist clause — not `HOOK: explanation`.
- Across: storyline events in S2–S4 + payoff in S4/S5 + merch; vary prop_lock/pace/cast_behavior/camera_footer/camera_cue/action gestures; Vidu section order + char cap unchanged.
- Dialogue pass: every line must pass the read-aloud test (spoken sitcom, not bookish). Keep Gary/Linda/Chris/Chloe voices through tone and attitude, and let their words follow what is happening in this pitch.
- Avoid: off-topic S1; abstract status talk with no pitch props; objects or events absent from this pitch; cloned prop_lock/pace/camera; rewritten merch; climax that ignores the storyline's ending; quoting pitch sentences or narrating yourself by name; the SAME Wide→Medium→Left→Right→OTS ladder every episode; thesaurus / LinkedIn / academic dialogue; wording, scene titles, or props copied from earlier episodes. Scene titles name this pitch's beats.

FIELD BUDGET (each scene Vidu prompt ≤{_SCENE_PROMPT_TARGET_CHARS} chars, hard ≤{_SCENE_PROMPT_MAX_CHARS}; fixed section order — Style/Refs/Cast behavior/Lock/Dialogue/Camera/SFX — no omitted sections, no mid-string truncation): episode set_lock bible 180-240 concrete nouns (no "same as scene N"); walls = solid flat color (NEVER ruled/grid/notebook/height-chart lines); scene_action complete for Dialogue Review (not emitted to Vidu); camera≤70; sfx≤50; per-line camera≤55 action≤60 voice_tag≤40 sfx≤30; prop_lock≤70; pace≤45; camera_footer≤80; cast_behavior≤200 (non-visual vibe+talk only). 3 spoken lines/scene (2 if long hook); 7–10 words/line (max 12; hook ≤14). Every turn needs camera_cue, action, voice_tag, sfx. Per-line camera_cue = story-specific coverage (doors/props/OTS/wide/push-in as the beat needs) — not a repeated generic framing phrase. Rotate coverage across S1–S5 AND invent a fresh mix for THIS episode (do not clone yesterday's ladder).

PROP / PACE / CAMERA FOOTER / CAST BEHAVIOR (AI-owned — appear in the Vidu prompt):
- prop_lock: 1 short clause for THIS clip naming a simple, fixed background object from THIS pitch's setting. set_lock names the place and objects from this pitch. Hands stay empty unless this pitch has someone hold one simple object. Ban juggling, stacking, flying/floating props, ring lights, tumblers/cups/bottles, multi-prop gags. Start with "Prop lock:".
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

    def _scriptwriter_system_prompt(
        self,
        cast_characters: Optional[List[Dict[str, Any]]],
        *,
        max_tokens: int,
    ) -> Tuple[str, List[str]]:
        """Build the system prompt in full. Going over max_tokens only logs a warning."""
        prompt, valid_ids = build_scriptwriter_system_prompt(cast_characters)
        toks = _estimate_tokens(prompt)
        if toks > max_tokens:
            logger.warning(
                "Agent 1 system prompt is over the limit · tokens=%d limit=%d (sent in full)",
                toks,
                max_tokens,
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
        system_prompt, valid_ids = self._scriptwriter_system_prompt(
            cast_characters, max_tokens=max_tokens
        )
        # Full Character Library roster always on screen (pitch involvement is story guidance).
        full_cast_csv = ", ".join(valid_ids)

        max_retries = 3
        last_error = ""
        pitch_text = " ".join(
            part
            for part in (
                episode_name,
                episode_potential,
                character_involvement,
                possible_storyline,
                comedy_angle,
            )
            if part
        )
        previous_scripts = load_previous_episode_scripts(
            exclude_episode_id=resolved_episode_id,
            user_id=user_id,
        )
        for attempt in range(1, max_retries + 1):
            logger.info("Agent 1: Scriptwriter generating script via OpenAI (%s) — attempt %d/%d...", model, attempt, max_retries)

            # User message = final pitch card after Agent 0 OpenAI (+ any HITL edits).
            meta_bits = []
            if consensus_score is not None and str(consensus_score).strip() != "":
                meta_bits.append(f"consensus_score={consensus_score}")
            if sensitivity_flag:
                meta_bits.append(f"sensitivity={sensitivity_flag}")
            meta_line = (" | ".join(meta_bits) + "\n") if meta_bits else ""
            story_words, ending_words = extract_pitch_story_anchors(possible_storyline)
            user_prompt = (
                f"Write {SCENE_COUNT}×{_DEFAULT_CLIP_SEC}s CRASH OUT script JSON from this approved pitch card.\n"
                f"EPISODE NAME: {_clean_roster_field(episode_name)}\n"
                f"MERCH PUNCHLINE (exact — copy into merch_punchline_trigger verbatim; same as EPISODE NAME): "
                f"{_clean_roster_field(merch_hook)}\n"
                f"EPISODE POTENTIAL: {_clean_roster_field(episode_potential)}\n"
                f"CHARACTER INVOLVEMENT: {_clean_roster_field(character_involvement)}\n"
                f"POSSIBLE STORYLINE: {_clean_roster_field(possible_storyline)}\n"
                f"COMEDY ANGLE: {_clean_roster_field(comedy_angle)}\n"
                f"SOURCES: {_clean_roster_field(sources_line)}\n"
                f"{meta_line}"
                f"FULL CAST REQUIRED ON SCREEN: {full_cast_csv}\n"
                f"Rules: stay faithful to POSSIBLE STORYLINE + COMEDY ANGLE; lead/comic beats follow "
                f"CHARACTER INVOLVEMENT while every cast id stays visible each scene; "
                f"≤{MAX_VIDU_SOUNDS} speakers/scene; no named extras (anonymous crowd only); "
                f"S2–S4 are about what happens in POSSIBLE STORYLINE; S4 or S5 reaches its ending; "
                f"the pitch is a description, so characters say things in their own words instead of "
                f"quoting it, and never narrate their own actions by name; "
                f"dialogue[].text = natural conversation in easy English (contractions, short clauses), where characters "
                f"respond to each other about what happens in this pitch, with each character's attitude "
                f"(Chloe quick and self-interested, Chris deadpan and simple, Gary soft→rally, Linda zen→panic) — "
                f"NO bookish/essay/jargon lines and no stock catchphrases; "
                f"prop_lock uses a simple background object from this pitch's setting; "
                f"vary pace + cast_behavior vibe per scene; scene titles describe THIS beat in wording drawn from this pitch; "
                f"S5 earns MERCH PUNCHLINE as a spoken twist — NEVER `MERCH: explanation` colon-label; "
                f"do not add lines or change Vidu section structure; "
                f"merch_punchline_trigger MUST equal MERCH PUNCHLINE exactly (no rewrite/summary); "
                f"scene Vidu prompts ≤{_SCENE_PROMPT_TARGET_CHARS} chars (fixed Style/Refs/"
                f"Cast behavior/Lock/Dialogue/Camera/SFX).\n"
            )
            if attempt > 1 and last_error:
                user_prompt += (
                    f"\nFIX PREVIOUS QA FAILURE (keep Vidu section order/budgets and the existing "
                    f"3 lines per scene; keep the dialogue natural):\n"
                    f"{_clean_roster_field(last_error)}\n"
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
                    story_words=story_words,
                    ending_words=ending_words,
                )
                repetition_gap = repetition_gap_message(
                    candidate_script,
                    pitch_text=pitch_text,
                    previous_scripts=previous_scripts,
                    merch_hook=merch_hook,
                )
                if attempt < max_retries and (fidelity_gap or repetition_gap):
                    retry_notes = [fidelity_gap] if fidelity_gap else []
                    if repetition_gap:
                        retry_notes.append(
                            "Variety: write natural conversation about this pitch. " + repetition_gap
                        )
                        logger.warning(
                            "Agent 1 attempt %d repeated earlier wording (retrying): %s",
                            attempt,
                            repetition_gap,
                        )
                    last_error = " ".join(retry_notes)
                    logger.warning(
                        "Agent 1 attempt %d dialogue check (retrying): %s",
                        attempt,
                        last_error,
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

                if repetition_gap:
                    repaired = self._repair_repeated_wording(
                        candidate_script,
                        repetition_gap=repetition_gap,
                        pitch_text=pitch_text,
                        merch_hook=merch_hook,
                        model=model,
                        api_key=api_key,
                        valid_ids=valid_ids,
                        episode_id=resolved_episode_id,
                        user_id=user_id,
                        story_words=story_words,
                        ending_words=ending_words,
                        previous_scripts=previous_scripts,
                    )
                    if repaired is not None:
                        candidate_script = repaired
                    else:
                        logger.warning(
                            "Agent 1: repeated wording remained after the final attempt: %s",
                            repetition_gap,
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

    def _repair_repeated_wording(
        self,
        script: Dict[str, Any],
        *,
        repetition_gap: str,
        pitch_text: str,
        merch_hook: str,
        model: str,
        api_key: str,
        valid_ids: List[str],
        episode_id: Optional[str],
        user_id: Optional[int],
        story_words: List[str],
        ending_words: List[str],
        previous_scripts: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """
        Ask for a rewrite of repeated dialogue, scene titles, and prop wording.
        The JSON keys, scene count, line count, and speakers must stay the same,
        and the Vidu prompt is rebuilt with the existing section order.
        """
        editable = {
            "location": script.get("location"),
            "set_lock": script.get("set_lock"),
            "merch_punchline_trigger": merch_hook,
            "scenes": [
                {
                    key: sc.get(key)
                    for key in (
                        "scene_id",
                        "title",
                        "duration_sec",
                        "location",
                        "camera_cue",
                        "scene_action",
                        "sfx",
                        "prop_lock",
                        "pace",
                        "camera_footer",
                        "cast_behavior",
                        "characters",
                        "dialogue",
                    )
                    if key in sc
                }
                for sc in (script.get("scenes") or [])
                if isinstance(sc, dict)
            ],
        }
        system = (
            "You revise a CRASH OUT episode script so its dialogue sounds like natural conversation "
            "about its own pitch. Return JSON only, with exactly the same keys, the same number of scenes, "
            "the same scene_id values, and the same dialogue lines in the same order with the same character ids. "
            "Change only the wording of dialogue text, scene titles, scene_action, location, set_lock, and prop_lock "
            "where the noted repetition appears. Keep every other field as it is. "
            "Keep merch_punchline_trigger exactly as given, and keep that phrase spoken in the last scene. "
            "Do not add or remove lines."
        )
        user = (
            f"PITCH:\n{_clean_roster_field(pitch_text)}\n\n"
            f"MERCH PUNCHLINE (keep exact): {merch_hook}\n\n"
            f"REPETITION TO FIX:\n{repetition_gap}\n\n"
            "Rewrite the affected lines as people talking naturally to each other about this pitch. "
            "Use the setting and objects described in the pitch.\n\n"
            f"SCRIPT JSON:\n{json.dumps(editable, ensure_ascii=False)}"
        )
        payload: Dict[str, Any] = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if not any(m in model.lower() for m in ("luna", "o1", "o3", "reasoning")):
            payload["temperature"] = 0.8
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
                logger.warning("Agent 1 repetition repair HTTP %s", resp.status_code)
                return None
            body = resp.json() or {}
            try:
                from app.infra.openai_usage import record_openai_usage

                record_openai_usage(
                    body.get("usage") or {},
                    source="agent1_script_repetition_repair",
                    model=model,
                    episode_id=episode_id,
                    user_id=user_id,
                )
            except Exception:
                pass
            content = (((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            parsed = self._parse_script_json(content)
        except Exception as exc:
            logger.warning("Agent 1 repetition repair failed: %s", exc)
            return None
        if not parsed or not isinstance(parsed.get("scenes"), list):
            return None

        original_scenes = [sc for sc in (script.get("scenes") or []) if isinstance(sc, dict)]
        revised_scenes = [sc for sc in parsed.get("scenes") or [] if isinstance(sc, dict)]
        if len(original_scenes) != len(revised_scenes):
            return None

        merged_scenes: List[Dict[str, Any]] = []
        editable_scene_fields = ("title", "scene_action", "prop_lock", "location")
        for original, revised in zip(original_scenes, revised_scenes):
            if original.get("scene_id") != revised.get("scene_id"):
                return None
            merged = dict(original)
            for key in editable_scene_fields:
                if key in original and isinstance(revised.get(key), str) and revised.get(key).strip():
                    merged[key] = revised[key]
            original_lines = [line for line in (original.get("dialogue") or []) if isinstance(line, dict)]
            revised_lines = [line for line in (revised.get("dialogue") or []) if isinstance(line, dict)]
            if len(original_lines) != len(revised_lines):
                return None
            new_lines = []
            for old_line, new_line in zip(original_lines, revised_lines):
                if str(old_line.get("character") or "").lower() != str(new_line.get("character") or "").lower():
                    return None
                line = dict(old_line)
                text = str(new_line.get("text") or "").strip()
                if text:
                    line["text"] = text
                new_lines.append(line)
            merged["dialogue"] = new_lines
            merged_scenes.append(merged)

        location = str(parsed.get("location") or script.get("location") or "Suburban Setting")
        set_lock = str(parsed.get("set_lock") or script.get("set_lock") or "")
        meta = {
            "episode_id": script.get("episode_id") or episode_id or "ep_generated",
            "episode_title": script.get("episode_title") or merch_hook,
            "location": location,
            "set_lock": set_lock,
            "merch_punchline_trigger": merch_hook,
            "source": script.get("source") or f"openai_{model}",
        }
        try:
            rebuilt = self._flatten_scenes(merged_scenes, meta, valid_ids=valid_ids)
        except Exception as exc:
            logger.warning("Agent 1 repetition repair could not rebuild prompts: %s", exc)
            return None
        rebuilt["merch_punchline_trigger"] = merch_hook
        scenes_out = list(rebuilt.get("scenes") or [])
        if scenes_out:
            for line in scenes_out[-1].get("dialogue") or []:
                if isinstance(line, dict):
                    line["text"] = rewrite_merch_colon_label(str(line.get("text") or ""), merch_hook)
        for row in rebuilt.get("dialogue_lines") or []:
            if isinstance(row, dict):
                row["text"] = rewrite_merch_colon_label(str(row.get("text") or ""), merch_hook)
        # Rebuild prompts if the merch label rewrite changed the last scene.
        if scenes_out:
            try:
                rebuilt = self._flatten_scenes(scenes_out, meta, valid_ids=valid_ids)
                rebuilt["merch_punchline_trigger"] = merch_hook
            except Exception as exc:
                logger.warning("Agent 1 repetition repair could not refresh prompts: %s", exc)
                return None

        if _script_structure_signature(rebuilt) != _script_structure_signature(script):
            logger.warning("Agent 1 repetition repair changed the script structure; keeping the earlier script")
            return None
        passed, qa_msg = orchestrator.validate_script_qa(rebuilt)
        if not passed:
            logger.warning("Agent 1 repetition repair failed script QA: %s", qa_msg)
            return None
        hook_spoken = merch_hook.lower() in _script_dialogue_text(rebuilt).lower()
        if merch_hook and not hook_spoken and merch_hook.lower() in _script_dialogue_text(script).lower():
            return None
        fidelity_gap = fidelity_gap_message(
            rebuilt,
            story_words=story_words,
            ending_words=ending_words,
        )
        original_fidelity = fidelity_gap_message(
            script,
            story_words=story_words,
            ending_words=ending_words,
        )
        if fidelity_gap and not original_fidelity:
            return None
        remaining = repetition_gap_message(
            rebuilt,
            pitch_text=pitch_text,
            previous_scripts=previous_scripts,
            merch_hook=merch_hook,
        )
        if remaining and len(remaining) >= len(repetition_gap):
            logger.warning("Agent 1 repetition repair did not reduce repeated wording: %s", remaining)
            return None
        if remaining:
            logger.warning("Agent 1 repetition repair reduced repeated wording; remaining: %s", remaining)
        return rebuilt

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
