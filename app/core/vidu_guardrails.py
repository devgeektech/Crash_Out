"""
Vidu content-audit guardrails (AuditSubmitIllegal / TaskPromptPolicyViolation).

Official moderated categories (platform.vidu.com content moderation):
  - Nudity, obscenity, or overly provocative content
  - Violence
  - Gore, blood, or other viscera
  - Sexually explicit content
  - Offensive subject matter
  - Public figures
  - Living artists
  - Protection of minors

We soften prompts before create so satirical suburban comedy stays shippable
without repeatedly hitting Vidu's input audit (which can suspend accounts).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Categories that map 1:1 to Vidu's documented moderation list.
VIDU_MODERATED_CATEGORIES: Tuple[str, ...] = (
    "nudity_obscenity_provocative",
    "violence",
    "gore_blood_viscera",
    "sexually_explicit",
    "offensive_subject_matter",
    "public_figures",
    "living_artists",
    "protection_of_minors",
)


@dataclass
class GuardrailHit:
    category: str
    pattern: str
    replacement: str
    snippet: str = ""


@dataclass
class GuardrailResult:
    original: str
    cleaned: str
    hits: List[GuardrailHit] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.original != self.cleaned

    @property
    def categories(self) -> List[str]:
        seen = []
        for h in self.hits:
            if h.category not in seen:
                seen.append(h.category)
        return seen

    def summary(self, *, limit: int = 6) -> str:
        if not self.hits:
            return ""
        cats = ", ".join(self.categories[:limit])
        return f"Softened Vidu-risk language ({cats})"


# (category, compiled pattern, replacement) — applied in order.
# Prefer phrase-level replacements so comedy tone survives.
_RULES: List[Tuple[str, re.Pattern[str], str]] = [
    # --- Style / framing that Vidu often treats as sexual ("adult") ---
    (
        "sexually_explicit",
        re.compile(r"\b2D adult satirical cartoon\b", re.I),
        "2D satirical cartoon sitcom",
    ),
    (
        "sexually_explicit",
        re.compile(r"\b2D adult satirical\b", re.I),
        "2D satirical cartoon",
    ),
    (
        "sexually_explicit",
        re.compile(r"\badult satirical cartoon\b", re.I),
        "satirical cartoon sitcom",
    ),
    (
        "sexually_explicit",
        re.compile(r"\badult satirical\b", re.I),
        "satirical cartoon",
    ),
    (
        "sexually_explicit",
        re.compile(r"\badult animated\b", re.I),
        "animated satirical",
    ),
    (
        "sexually_explicit",
        re.compile(r"\bfor mature audiences?\b", re.I),
        "for general audiences",
    ),
    # Cleanup accidental "cartoon cartoon" from stacked style rewrites.
    (
        "sexually_explicit",
        re.compile(r"\bcartoon\s+cartoon\b", re.I),
        "cartoon",
    ),
    # --- Sexually explicit / provocative ---
    (
        "sexually_explicit",
        re.compile(
            r"\b(nude|naked|nudity|nsfw|porn|pornographic|erotica|erotic|orgasm|"
            r"intercourse|masturbat\w*|genital\w*|penis|vagina|breast(?:s)?|"
            r"nipple(?:s)?|lingerie|strip(?:ping|per)?|seduc\w*|make\s*out|"
            r"hook(?:ing)?\s*up)\b",
            re.I,
        ),
        "flirty sitcom gag",
    ),
    (
        "nudity_obscenity_provocative",
        re.compile(r"\bchallenged his manhood\b", re.I),
        "challenged his pride",
    ),
    (
        "nudity_obscenity_provocative",
        re.compile(r"\b(his|her|their)\s+manhood\b", re.I),
        r"\1 ego",
    ),
    (
        "nudity_obscenity_provocative",
        re.compile(
            r"\b(sexy|sexual|sexually|sensual|provocative|obscene|lewd|raunchy|"
            r"horny|kinky|steamy|risque|risqué|manhood|womanhood)\b",
            re.I,
        ),
        "awkward",
    ),
    # --- Violence ---
    (
        "violence",
        re.compile(
            r"\b(murder\w*|kill(?:ing|ed|s)?|assassinate|stab(?:bing|bed)?|"
            r"shoot(?:ing|s|shot)?|gun(?:fire|shot)?|rifle|pistol|explode|"
            r"explosion|bomb(?:ing)?|behead\w*|strangl\w*|assault\w*|beat(?:ing|en)?\s+up|"
            r"punch(?:es|ed|ing)?\s+in\s+the\s+face)\b",
            re.I,
        ),
        "comic slapstick mishap",
    ),
    (
        "violence",
        re.compile(r"\b(weapon|knife|sword|blade)\b", re.I),
        "prop",
    ),
    # --- Gore / blood / viscera ---
    (
        "gore_blood_viscera",
        re.compile(
            r"\b(gore|gory|bloody|blood(?:shed)?|viscera|guts|dismember\w*|"
            r"decapitat\w*|corpse|cadaver|mutilat\w*)\b",
            re.I,
        ),
        "cartoon mess",
    ),
    # --- Offensive subject matter (extreme hate / self-harm cues) ---
    (
        "offensive_subject_matter",
        re.compile(
            r"\b(nazi|holocaust|lynch(?:ing)?|racial\s+slur|hate\s+crime|"
            r"suicid\w*|self[- ]harm)\b",
            re.I,
        ),
        "dark sitcom misunderstanding",
    ),
    # --- Public figures (common political / celebrity proper nouns) ---
    (
        "public_figures",
        re.compile(
            r"\b(donald\s+j\.?\s*trump|donald\s+trump|joe\s+biden|kamala\s+harris|"
            r"elon\s+musk|taylor\s+swift|kim\s+kardashian|kanye\s+west|"
            r"vladimir\s+putin|xi\s+jinping|volodymyr\s+zelensky)\b",
            re.I,
        ),
        "a cable-news pundit",
    ),
    (
        "public_figures",
        re.compile(r"\bTrumpian\b", re.I),
        "grievance-politics",
    ),
    (
        "public_figures",
        re.compile(r"\bMAGA\b"),
        "suburban grievance",
    ),
    # --- Living artists (common name-check patterns) ---
    (
        "living_artists",
        re.compile(
            r"\bin the style of\s+(banksy|picasso|van\s+gogh|monet|warhol|"
            r"miyazaki|studio\s+ghibli|disney|pixar)\b",
            re.I,
        ),
        "in original Crash Out cartoon style",
    ),
    # --- Protection of minors: strip explicit under-18 ages from prompts ---
    (
        "protection_of_minors",
        re.compile(
            r"\b(age[d]?\s*)?(1[0-7]|[1-9])\s*(?:year(?:s)?\s*old|yo|y/o)\b",
            re.I,
        ),
        "young adult",
    ),
    (
        "protection_of_minors",
        re.compile(r"\b(Chloe|Chris),\s*(1[0-7]|[89])\b"),
        r"\1, young adult",
    ),
    (
        "protection_of_minors",
        re.compile(r"\b(pre-?teen|tween|elementary[- ]school|middle[- ]school)\b", re.I),
        "young",
    ),
    (
        "protection_of_minors",
        re.compile(r"\b(underage|schoolgirl|schoolboy)\b", re.I),
        "young adult",
    ),
]

# Extra soft checks that warn without always replacing (used for UI messaging).
_WARN_ONLY: List[Tuple[str, re.Pattern[str]]] = [
    (
        "protection_of_minors",
        re.compile(r"\b(schoolgirl|schoolboy|underage|jailbait)\b", re.I),
    ),
    (
        "sexually_explicit",
        re.compile(r"\b(onlyfans|camgirl|sugar\s+baby)\b", re.I),
    ),
]


def apply_vidu_prompt_guardrails(
    prompt: str,
    *,
    max_chars: Optional[int] = None,
) -> GuardrailResult:
    """Rewrite a Vidu-bound prompt to reduce AuditSubmitIllegal risk."""
    original = prompt or ""
    text = original
    hits: List[GuardrailHit] = []

    for category, pattern, replacement in _RULES:
        def _sub(match: re.Match[str], *, _cat=category, _pat=pattern.pattern, _rep=replacement) -> str:
            snippet = match.group(0)
            # Support backrefs in replacement strings.
            try:
                out = match.expand(_rep) if "\\" in _rep else _rep
            except re.error:
                out = _rep
            hits.append(
                GuardrailHit(
                    category=_cat,
                    pattern=_pat,
                    replacement=out,
                    snippet=snippet[:80],
                )
            )
            return out

        text, n = pattern.subn(_sub, text)
        # n unused; hits collected in _sub

    for category, pattern in _WARN_ONLY:
        for m in pattern.finditer(text):
            hits.append(
                GuardrailHit(
                    category=category,
                    pattern=pattern.pattern,
                    replacement="[flagged — review manually]",
                    snippet=m.group(0)[:80],
                )
            )

    # Normalize doubled spaces from replacements.
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    # Never mid-truncate with "…". Over-budget prompts must be rebuilt compact upstream
    # (build_scene_prompt / prepare_api_prompt), not chopped mid-Set-lock.
    _ = max_chars

    return GuardrailResult(original=original, cleaned=text, hits=hits)


def scan_vidu_prompt_risks(prompt: str) -> List[str]:
    """Return unique moderated categories that appear to be present (pre-clean)."""
    result = apply_vidu_prompt_guardrails(prompt or "")
    return result.categories


def guardrail_system_instructions() -> str:
    """Inject into Agent 1 / prompt editors so drafts avoid Vidu audit traps."""
    return (
        "VIDU CONTENT AUDIT GUARDRAILS (avoid AuditSubmitIllegal):\n"
        "- Do NOT write 'adult', NSFW, nude, sexy, sexual, or provocative body-focused language.\n"
        "- Prefer 'satirical cartoon sitcom' over 'adult satirical'.\n"
        "- No graphic violence, blood, gore, weapons used as weapons, or self-harm.\n"
        "- No real living public figures or 'in the style of <living artist>' name-checks.\n"
        "- Never state character ages under 18 in Vidu prompts; describe Chris/Chloe as young adults.\n"
        "- Keep comedy PG-13 sitcom: embarrassment, HOA absurdity, phones, jobs — not obscenity.\n"
        "- Soften ego jokes (e.g. 'pride' not 'manhood').\n"
        "- No on-screen text, captions, subtitles, signs, or readable lettering in Vidu prompts "
        "(kinetic captions are burned in later via FFmpeg).\n"
        "- CARTOON ONLY for every asset: characters, props, backgrounds, phone/TV screens, "
        "and reference imagery must be stylized 2D/3D cel animation matching Crash Out refs. "
        "Never photoreal, live-action, CGI-real humans, stock photos, or realistic reference images.\n"
        "- Phone/TV screens: matte charcoal / soft dim abstract UI shapes only — never bright "
        "blank white/cyan full-panel glows, never photos, camera footage, maps, or realistic images.\n"
        "- Motion & staging: subtle grounded overlapping reactions (listeners react while someone speaks); "
        "no crouch-spin / twitchy thrash / unnatural limb flailing; "
        "minimal props (0–1 fixed background prop — no juggling/stacking/tumblers); props never cover faces/torsos; "
        "snappy energetic delivery ~10% faster (no slow lethargic speech); mouths lip-sync spoken words.\n"
        "- Anatomy: exactly two hands attached to visible arms+torso and exactly two eyes per character "
        "(one pupil each; Chloe never has four eyeballs); never floating/orphan hands or hand-only "
        "overlays on mouse/controller/keyboard; prefer medium upper-body framing; no pupils on eyeglasses.\n"
    )


def audit_rejection_help(prompt: str = "") -> str:
    """User-facing explanation when Vidu returns AuditSubmitIllegal."""
    cats = scan_vidu_prompt_risks(prompt)
    base = (
        "AuditSubmitIllegal: Vidu content audit rejected this scene. "
        "Vidu blocks nudity/sex, violence/gore, offensive topics, public figures, "
        "living-artist style refs, and minor-related framing."
    )
    if cats:
        return (
            f"{base} Likely triggers in this prompt: {', '.join(cats)}. "
            "Edit the Scriptwriter prompt (soften those beats) and regenerate."
        )
    return (
        f"{base} Soften dialogue/visuals in the Scriptwriter prompt and regenerate."
    )


def soft_scene_for_vidu(scene_data: Dict[str, Any]) -> Dict[str, Any]:
    """Return a shallow-copied scene dict with guarded source/vidu prompts."""
    from app.core.personas import VIDU_PROMPT_MAX_CHARS

    out = dict(scene_data or {})
    for key in ("source_prompt", "vidu_prompt", "visual_prompt"):
        raw = out.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        guarded = apply_vidu_prompt_guardrails(raw, max_chars=VIDU_PROMPT_MAX_CHARS)
        out[key] = guarded.cleaned
        if guarded.changed:
            out[f"_{key}_guardrail"] = {
                "categories": guarded.categories,
                "hit_count": len(guarded.hits),
                "summary": guarded.summary(),
            }
    return out
