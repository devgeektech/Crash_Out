"""
CRASH OUT character bible + production episode templates.

Visuals are locked to the official 9:16 reference PNGs used by Vidu Q4 Preview.
Behavior / relationships follow the CRASH OUT Personas specification.
"""
import hashlib
import random
from typing import Any, Dict, List, Optional, Tuple

# Hard limit for per-scene Vidu prompt text (chars — unchanged).
VIDU_PROMPT_MAX_CHARS = 2000
# Soft build target for scene prompts (chars). Leave headroom under the hard cap.
VIDU_PROMPT_TARGET_CHARS = 1980
# Optional token aliases for config/env compatibility — scene prompts stay char-budgeted.
VIDU_PROMPT_MAX_TOKENS = 500
VIDU_PROMPT_TARGET_TOKENS = 480
# Agent 1 OpenAI scriptwriter SYSTEM prompt budget (tokens) — user pitch message is separate.
# Warning threshold only — the prompt is always sent in full (~3900 tokens today).
SCRIPTWRITER_PROMPT_MAX_TOKENS = 6000
SCRIPTWRITER_PROMPT_TARGET_TOKENS = 4000
# ~10s Vidu clips (API duration 3–16). Five clips → ~55s master after FFmpeg merge.
# Vidu reference2video allows max 3 audio refs per request — keep ≤3 speakers per clip.
SCENE_DURATION_SEC = 11
SCENE_COUNT = 5
EPISODE_DURATION_SEC = SCENE_DURATION_SEC * SCENE_COUNT  # 55s target
MAX_VIDU_SOUNDS = 3

# Canonical look for every generated asset: refs, props, screens, backgrounds, Vidu frames.
# Keep compact — STYLE_SHORT is prepended to every Vidu clip and must leave room for Dialogue.
# Spaces around / — = are dropped to save chars without hurting readability.
CARTOON_STYLE_LOCK = (
    "Stylized 2D/3D cartoon/cel-shaded only—bold outlines, flat color, sitcom faces; "
    "never photoreal, live-action, or realistic refs."
)

STYLE_SHORT = (
    f"{CARTOON_STYLE_LOCK} "
    "Exactly 2 hands+2 eyes/character(1 pupil/eye—never 4). "
    "No on-screen text; screens=matte/dim; lip-sync; minimal props. "
    "Solid flat walls—never ruled/height-chart lines."
)


def ensure_cartoon_visual_prompt(text: str) -> str:
    """Prefix character/portrait prompts so generators never drift into photoreal."""
    raw = (text or "").strip()
    lower = raw.lower()
    if "stylized 2d/3d cartoon" in lower or "cel-shaded" in lower or "cel shading" in lower:
        if "never photoreal" in lower or "no photoreal" in lower:
            return raw
    prefix = (
        "Stylized 2D/3D cartoon character portrait, bold black outlines, flat cel-shading, "
        "never photoreal or live-action. "
    )
    if not raw:
        return prefix.strip()
    return f"{prefix}{raw}"

# Hard rules for every writer / Vidu staging path (behavior — wardrobe stays on reference PNGs).
PERSONA_DIRECTIVES: Tuple[str, ...] = (
    "SoT: VISUAL = Character Library reference PNG bound in Vidu (exact face/clothes — never invent wardrobe). "
    "NON-VISUAL = Character Library craft (identity, psychology, inner conflict, behavior, style, tone, pacing, relationships).",
    "No Real Healing: empathy instantly subverts into selfish fixation / parody-guru bit (no real names) / money-status agenda.",
    "Dialect + behavior follow each roster line from the Character Library (tone/pacing/relationships), in natural conversation about the current pitch.",
    "Speech: natural conversational American English — short spoken clauses, contractions, easy words. "
    "Never bookish/essay diction. Keep each character's vibe (Gary therapist→rally, Linda faux-zen panic, "
    "Chris deadpan teen, Chloe Gen-Z slang / momager) without sounding like a textbook.",
    "Visible: every dialogue.action + silent cast in scene_action shows that character's Library visible_traits — never generic nods.",
    "Escalation: suburban decorum → unhinged crash-out by scene end.",
    "Props: ≤1 attached signature prop (wrist-watch flash / chest phone matte-dim / earbuds); ban tumbler/ring-light juggling / orphan hands.",
)

# Short gesture strings injected into Vidu Action / empty dialogue.action.
# Energetic but Vidu-safe: face + one simple hand/head beat — no accordion/snap/thrash.
VISIBLE_GESTURE_SHORT: Dict[str, str] = {
    "gary": "firm nod; jaw set; open hands near chest",
    "linda": "smile tightens; eyes widen; palms on chest",
    "chris": "small shrug; flat stare aside; earbuds stay on",
    "chloe": "one finger up; sharp smile; phone still at chest",
}

# Per-character gesture variants — pick by scene/episode seed so clips don't clone one pose.
VISIBLE_GESTURE_VARIANTS: Dict[str, Tuple[str, ...]] = {
    "gary": (
        "firm nod; jaw set; open hands near chest",
        "lean in; brows knit; one palm flat on table",
        "point down for emphasis; tight smile; shoulders square",
        "step half forward; chin up; fists unclench near hips",
        "slow head shake; mouth flat; hands stay empty at sides",
    ),
    "linda": (
        "smile tightens; eyes widen; palms on chest",
        "soft gasp; brows up; one hand near collarbone",
        "polite lean; warm eyes; fingers steeple then drop",
        "quick head tilt; reassuring smile; palms open low",
        "chin dip; concerned eyes; hands fold at waist",
    ),
    "chris": (
        "small shrug; flat stare aside; earbuds stay on",
        "deadpan blink; mouth barely moves; hands in pockets vibe",
        "sideways glance; tiny nod; shoulders stay loose",
        "look past speaker; dry smirk; arms hang empty",
        "slow exhale look; eyebrow twitch; earbuds untouched",
    ),
    "chloe": (
        "one finger up; sharp smile; phone still at chest",
        "eyebrow flick; phone hugged close; quick chin jut",
        "smirk aside; two-finger point; phone stays pocketed at chest",
        "eye roll soft; phone glow dim; hip cock half-step",
        "fast nod-cut; phone still; finger taps air once",
    ),
}


CHARACTERS: Dict[str, Dict[str, Any]] = {
    "gary": {
        "id": "gary",
        "name": "Gary",
        "image_file": "gary.png",
        "age": 44,
        "role": "Father, suburban breadwinner, corporate middle-management drone",
        "archetype": "The Cracking Gentle Parent / Suburban MAGA Disciple",
        "guru": "Donald J. Trump",
        # Compact visual locked to reference PNG — do not invent fleece/cap/Yeti over the ref.
        "visual_short": (
            "Gary 44 pear dad-bod, receding light-brown hair, huge tired eyes with dark bags, blotchy flush when ranting, "
            "navy polo tucked into khaki pants, brown belt/shoes, phone + cyan stress-watch on wrist, puffed then slumped posture."
        ),
        "visual_prompt": (
            "Stylized 2D/3D cartoon character portrait, bold black outlines, flat cel-shading, never photoreal. "
            "Gary, pear-shaped dad build, receding light-brown hair, wide circular eyes with heavy dark bags, "
            "shocked open mouth. Navy short-sleeve polo tucked into khaki trousers, brown belt, dark brown loafers. "
            "Holds glowing smartphone; cyan-glow smartwatch on wrist."
        ),
        "psychological_profile": (
            "Wants to be an enlightened gentle parent who broke generational trauma, but lacks bandwidth — "
            "under pressure shatters into grandiose grievance-rally politics. Terrified of irrelevance, "
            "financial ruin, and losing domestic control while grinding Jira/Slack tickets to fund the smart home."
        ),
        "inner_conflict": (
            "Desperate to be the regulated modern dad who broke the trauma cycle, but under stress becomes "
            "the aggrieved grievance-rally patriarch he claims to reject."
        ),
        "style": "Performative gentle-parenting that ruptures into suburban grievance-rally comedy.",
        "pacing": "Starts soft/slow therapist cadence then snaps to rapid abrasive rally hyperbole (~1.25x).",
        "trigger": "Thermostat off 72F, open garage, utility waste, HOA fines, kids challenging authority, stress-watch alerts.",
        "mannerisms": (
            "Starts airy patronizing therapist voice → rapid abrasive rally cadence; accordion palms "
            "(facing each other, expand/contract); forced empathy nods → violent jaw-clench; watch beeps red."
        ),
        "visible_traits": (
            "ON-SCREEN: soft therapist nod collapses into jaw-clench; accordion-hand chopping while ranting; "
            "wrist stress-watch flashes/beeps red; blotchy face flush; puffed 'alpha' posture that slumps."
        ),
        "lexicon": [
            "Holding space", "Emotional regulation", "Co-regulation", "Setting a boundary",
            "Tremendous", "Witch hunt", "Rigged", "Tariffs", "Fake news", "Total failure",
            "Jira tickets", "Sprint retro", "Stakeholder alignment",
        ],
        "voice": {
            "tone": "Soft therapist voice that spikes into nasal high-volume grievance-rally hyperbole.",
            "speed": "1.25x",
            "audio_tag": "[Gary, stressed suburban dad]:",
        },
        "catchphrases": [
            "I am holding space for your feelings, but touch that thermostat and I tariff the Wi-Fi!",
            "The HOA fine is a total witch hunt!",
            "Nobody handles this household better — tremendous deals.",
        ],
        "relations": {
            "chris": "Power struggle; Gary calls Chris lazy/no hustle; Chris dismantles him with cold stats.",
            "chloe": "Gary fears Chloe; she records tantrums and extracts beauty-product funding.",
            "linda": "Cold-war mutual delusion; therapy jargon instead of honesty about the stalemate.",
        },
    },
    "linda": {
        "id": "linda",
        "name": "Linda",
        "image_file": "linda.png",
        "age": 42,
        "role": "Mother, HOA/PTA social climber",
        "archetype": "The Secret Junk-Food Goopist / Status-Anxious Wellness Hypocrite",
        "guru": "Gwyneth Paltrow / Goop",
        "visual_short": (
            "Linda 42 razor-thin upright silhouette, wavy honey-blonde hair, manic wide eyes, forced effortless smile, "
            "mauve/pink matching athleisure, white sneakers; signature panic = smile crack + palms to sternum "
            "(empty hands — never stage a tumbler/cup/bottle)."
        ),
        "visual_prompt": (
            "Stylized 2D/3D cartoon character portrait, bold black outlines, flat cel-shading, never photoreal. "
            "Linda, slim athletic build, shoulder-length wavy honey-blonde hair, large eyes with tired lines, "
            "wide toothy smile, white stud earrings. Matching mauve-pink sports bra and high-waisted leggings, "
            "white sneakers. Both hands empty and attached to arms — no tumbler, cup, bottle, or straw."
        ),
        "psychological_profile": (
            "Preaches clean living, nontoxic purity, and high vibration while secretly bingeing junk food and wine. "
            "Self-worth tied entirely to neighborhood optics, Nextdoor reputation, and PTA standing."
        ),
        "inner_conflict": (
            "Sells herself as pure high-vibration wellness while privately surviving on junk food, wine, and status terror."
        ),
        "style": "Faux-serene Goopist social climber whose zen collapses into optics hysteria.",
        "pacing": "Breathy melodic faux-zen that fractures into shrill rapid panic whispers (~1.15x).",
        "trigger": "Public aesthetic breaches, mud/driveway mess, uncoordinated kids, HOA judgment, group-chat screenshots.",
        "mannerisms": (
            "Breathy melodic faux-zen → shrill panic whisper; secret carb scarf with eyes shut affirmations; "
            "palms press flat to sternum when optics crack; empty hands stay attached."
        ),
        "visible_traits": (
            "ON-SCREEN: taut zen smile trembles then cracks; deer-in-headlights eyes; palms press flat to sternum; "
            "white-knuckle empty hands attached to arms — never stage tumbler/cup/bottle or sleeve-wipe thrash."
        ),
        "lexicon": [
            "Vibrational frequency", "Cellular detox", "Palo Santo", "Grounding", "Micro-dosing",
            "Optics", "Nextdoor", "PTA", "Property value", "Toxic energy", "Abundance chakra",
        ],
        "voice": {
            "tone": "Breathy faux-zen that fractures into shrill status panic.",
            "speed": "1.15x",
            "audio_tag": "[Linda, breathy wellness panic]:",
        },
        "catchphrases": [
            "The optics of this family are below median HOA threshold!",
            "I am cleansed, I am light, I release judgment...",
            "Your abundance chakra is congested by this neighborhood dispute.",
        ],
        "relations": {
            "gary": "Hates his loud political bluster; weaponizes wellness critiques ('I can smell your cortisol').",
            "chris": "Mortified by his posture/gloom; tries to 'cure' him with powders.",
            "chloe": "Mutual blackmail — Chloe holds binge drafts; Linda needs Chloe's social reach.",
        },
    },
    "chris": {
        "id": "chris",
        "name": "Chris",
        "image_file": "chris.png",
        "age": 15,
        "role": "Son, high-school sophomore, bedroom quantitative cynic",
        "archetype": "The Techno-Gospel Doomer / First Principles Bro",
        "guru": "Elon Musk / Simulation Theory",
        "visual_short": (
            "Chris 15 skinny tech-neck hunch, oversized charcoal hoodie hood up, messy brown fringe over eyes, "
            "half-lidded deadpan, wired white earbuds always on, hands in kangaroo pocket, baggy black sweatpants, flat mouth."
        ),
        "visual_prompt": (
            "Stylized 2D/3D cartoon character portrait, bold black outlines, flat cel-shading, never photoreal. "
            "Chris, slim teen, hood up on oversized charcoal hoodie, messy brown hair, heavy-lidded circular eyes, "
            "flat mouth. White wired earbuds, hands in front pocket, baggy black sweatpants, black-and-white sneakers. "
            "Completely deadpan."
        ),
        "psychological_profile": (
            "Anti-work and apocalyptic about civilization yet totally dependent on dad's salary, GPU power, and wifi. "
            "Masks dread of AI/housing/no-future behind detached statistical nihilism and first-principles excuses."
        ),
        "inner_conflict": (
            "Black-pilled anti-capitalist doomer who still needs dad's salary, wifi, and compute to exist."
        ),
        "style": "Deadpan techno-gospel nihilism; first-principles excuses for avoiding chores/hygiene.",
        "pacing": "Flat monotone drawl; rapid only when explaining systems/probability (~1.25x, zero warmth).",
        "trigger": "Boomer life advice, adults using outdated slang, chore lectures, interruptions during crypto/doomscroll.",
        "mannerisms": (
            "Monotone low-energy drawl; never makes eye contact; speaks to wall/table; absolute indifferent shrug "
            "while dismantling adults with cold probability."
        ),
        "visible_traits": (
            "ON-SCREEN: severe tech-neck hunch; fringe over eyes; flat deadpan mouth; earbuds stay on; "
            "shrugs at wall/floor not faces; phone/tablet at chest only as matte dim UI (never bright glow)."
        ),
        "lexicon": [
            "Late-stage capitalism", "NPC behavior", "Black-pilled", "Simulation", "Entropy",
            "First principles", "Compute constraints", "Sub-optimal friction", "Scalability",
        ],
        "voice": {
            "tone": "Flat monotone teen drawl with zero emotional inflection.",
            "speed": "1.25x",
            "audio_tag": "[Chris, brisk deadpan monotone]:",
        },
        "catchphrases": [
            "Statistically speaking, Gary, my chances of owning a house are zero.",
            "Human communication is a bandwidth-constrained legacy protocol.",
            "Cleaning my room optimizes an asset I will never own.",
        ],
        "relations": {
            "gary": "Techno-nihilism vs MAGA hustle; proves Gary is getting poorer with data.",
            "linda": "Treats crystals/wellness as superstition; mocks calorie-to-cost ratios.",
            "chloe": "Despises her vanity but trades tech help for cash liquidity.",
        },
    },
    "chloe": {
        "id": "chloe",
        "name": "Chloe",
        "image_file": "chloe.png",
        "age": 11,
        "role": "Daughter, middle-schooler, de facto domestic business manager",
        "archetype": "The Pre-Teen Momager / Digital Monetization Shark",
        "guru": "Kris Jenner / Kardashian Dynasty",
        "visual_short": (
            "Chloe 11 petite with oversized executive stride, brown pigtails with orange tips (ref lock), "
            "exactly two eyes (never four), mischievous smirk ↔ icy glare, color-block hoodie, black joggers, "
            "rainbow charm Crocs; phone at chest when capturing content."
        ),
        "visual_prompt": (
            "Stylized 2D/3D cartoon character portrait, bold black outlines, flat cel-shading, never photoreal. "
            "Chloe, brown middle-part pigtails with orange-pink tips, mischievous smirk. "
            "STRICT FACE LOCK: exactly TWO eyeballs total — one left, one right — each with a single solid black pupil "
            "(never three eyes, never four eyes, never double pupils, never mirrored eye pairs). No glasses. "
            "Color-block zip hoodie (purple/green/teal/pink/red), white tee, black joggers, rainbow Crocs with charms. "
            "Optional one simple phone at chest height only when needed; screen is matte charcoal with soft dim UI "
            "(never bright blank glow); keep phone clear of her face and eyes."
        ),
        "psychological_profile": (
            "Cutthroat 45-year-old talent-manager instincts in an 11-year-old body. Family meltdowns are raw IP "
            "to package and monetize. Crashes into irrational child rage if algorithm downranks her or skincare runs out."
        ),
        "inner_conflict": (
            "Hollywood momager brain in a middle-schooler body — monetizes family pain, then melts down like a child when the algorithm slips."
        ),
        "style": "Pre-teen momager / monetization shark; suffering is only content, retention, and sponsorships.",
        "pacing": "Rapid vocal-fry influencer cadence flipping mid-line into cold corporate negotiation (~1.25x).",
        "trigger": "Account strikes, shadowbans, bad lighting, clipped audio, interrupted content capture.",
        "mannerisms": (
            "Pause-finger silences arguing parents, repositions phone at chest, checks reflection, "
            "commands them to restart the fight for the mix; flips sugary toddler sweetness → cold PR shark."
        ),
        "visible_traits": (
            "ON-SCREEN: index pause-finger to freeze adults; phone held at chest (matte dim UI, never bright glow, "
            "never ring-light / juggling); sugary influencer smile snaps to icy glare; exactly TWO eyes only; "
            "aggressive little-executive stride."
        ),
        "lexicon": [
            "Cooked", "Major L", "Delulu", "Rizzless", "Brand safety", "Retention drop-off",
            "Content pillar", "Monetize the breakdown", "Sponsored segment", "Link in bio",
        ],
        "voice": {
            "tone": "Sugary influencer vocal fry flipping into corporate PR cadence.",
            "speed": "1.25x",
            "audio_tag": "[Chloe, influencer smirk]:",
        },
        "catchphrases": [
            "Lower your voice, Gary, you're clipping my sponsored reel.",
            "Poll is live — link in bio for the merch drop!",
            "Normalize not talking until my routine generates engagement.",
        ],
        "relations": {
            "gary": "Treats him as high-yield content; triggers stress-watch for FYP gold.",
            "linda": "Mutual assured destruction via binge drafts vs beauty funding.",
            "chris": "Packages his doomer aesthetic for trends while ignoring collapse lectures.",
        },
    },
}


def get_visible_traits(char_id: str) -> str:
    cid = (char_id or "").lower().strip()
    c = CHARACTERS.get(cid) or {}
    return str(c.get("visible_traits") or VISIBLE_GESTURE_SHORT.get(cid) or c.get("mannerisms") or "").strip()


def get_visible_gesture_short(char_id: str) -> str:
    cid = (char_id or "").lower().strip()
    return str(VISIBLE_GESTURE_SHORT.get(cid) or get_visible_traits(cid) or "").strip()


def pick_visible_gesture(
    char_id: str,
    *,
    scene_id: int = 1,
    variety_seed: str = "",
    line_index: int = 0,
) -> str:
    """
    Pick a Vidu-safe on-screen gesture for this character.

    Uses scene/episode seed so clips and episodes don't stamp the same pose every time.
    """
    cid = (char_id or "").lower().strip()
    variants = list(VISIBLE_GESTURE_VARIANTS.get(cid) or ())
    if not variants:
        return get_visible_gesture_short(cid)
    digest = hashlib.md5(
        f"{variety_seed}|{cid}|{int(scene_id or 1)}|{int(line_index or 0)}".encode("utf-8")
    ).hexdigest()
    rng = random.Random(int(digest[:16], 16))
    return rng.choice(variants)


# Fixed production script from EPISODE SCRIPT: THE HOA VIOLATION (attached PDF).
# No LLM script model yet — Agent 1 always returns this package.
# Runtime ~55s across 4 beats. Vidu duration clamped to 3–16s per clip.
EPISODE_HOA_VIOLATION: Dict[str, Any] = {
    "episode_id": "hoa_violation_master",
    "episode_title": "The HOA Violation",
    "total_duration_sec": 55,
    "scene_count": SCENE_COUNT,
    "location": "The Pearson Family Kitchen, Suburban Home",
    "merch_punchline_trigger": "Capitalism broke my dad",
    "source": "EPISODE_SCRIPT__1_.pdf",
    "notes": [
        "Primary merch slogan: Capitalism broke my dad",
        "Chris secondary quote: It’s not gaslighting if I’m historically correct.",
        "Visual anchor: Chloe livestream UI → cracked-screen glitch → CRASH OUT logo",
    ],
    "scenes": [
        {
            "scene_id": 1,
            "title": "Hook & Setup",
            "time_range": "00:00 - 00:08",
            "time_start_sec": 0,
            "time_end_sec": 8,
            "duration_sec": 8,
            "primary_character": "gary",
            "characters": ["gary", "linda"],
            "camera_cue": (
                "WIDE SHOT on the kitchen. Gary front and center with laptop and tablet. "
                "Smartwatch flashes neon-red and beeps. Linda by fridge, half face frozen in Botox, "
                "gripping oversized Stanley Cup."
            ),
            "scene_action": (
                "Gary stands stressed with laptop/tablet as watch alarms. "
                "Linda plasters a strained frozen smile and sips through Stanley straw."
            ),
            "dialogue": [
                {
                    "character": "gary",
                    "text": (
                        "Linda, the HOA just hit us with a five-hundred-dollar fine. Five hundred! "
                        "I had to endure an extra hour of daily stand-ups with a 23-year-old engineering "
                        "manager just to fund this!"
                    ),
                    "voice_tag": "[Gary, voice trembling, sleep-deprived eyes wide]:",
                },
                {
                    "character": "linda",
                    "text": "Gary, deep breaths. We are operating in gratitude. What could they have possibly done?",
                    "voice_tag": "[Linda, strained frozen smile, sipping Stanley straw]:",
                },
                {
                    "character": "gary",
                    "text": (
                        "They spray-painted a massive mural on our garage door of me weeping over my bank account, "
                        'tagged with: "Capitalism broke my dad."'
                    ),
                    "voice_tag": "[Gary, cracking humiliation]:",
                },
            ],
            "sfx": "smartwatch neon-red alarm beeps, Stanley straw sip",
        },
        {
            "scene_id": 2,
            "title": "Conflict & Escalation",
            "time_range": "00:09 - 00:22",
            "time_start_sec": 9,
            "time_end_sec": 22,
            "duration_sec": 14,
            "primary_character": "chloe",
            "characters": ["chloe", "chris", "gary"],
            "camera_cue": (
                "Kitchen door swings open. Chris in oversized hoodie eats dry cereal from the box. "
                "Chloe walks in with phone mounted on an active ring light pointed at Gary."
            ),
            "scene_action": (
                "Chloe livestreams Gary with glowing ring light. Gary hysterically screams at camera. "
                "Chris deadpan-crunches cereal without blinking."
            ),
            "dialogue": [
                {
                    "character": "chloe",
                    "text": (
                        "What's up, guys! Today we're testing how fast an over-leveraged suburban dad develops "
                        "a live-streamed stroke. Tap that plus button to see if the forehead vein pops!"
                    ),
                    "voice_tag": "[Chloe, angelic breathy influencer voice into phone]:",
                },
                {
                    "character": "gary",
                    "text": (
                        "Chloe! Kill the camera! Chris, did you breach the neighborhood Wi-Fi network and leak "
                        "your mother's therapy session transcripts directly into the HOA Facebook group?!"
                    ),
                    "voice_tag": "[Gary, hysterical scream]:",
                },
                {
                    "character": "chris",
                    "text": (
                        "First off, that wasn't a leak; it was open-sourcing mental wellness. Second, your current "
                        "reaction just spiked our engagement by 40%. It's not gaslighting if I'm historically correct."
                    ),
                    "voice_tag": "[Chris, completely deadpan, crunching cereal]:",
                },
            ],
            "sfx": "cereal crunch, livestream chimes, ring-light hum",
        },
        {
            "scene_id": 3,
            "title": "The Crack / Breakdown",
            "time_range": "00:23 - 00:38",
            "time_start_sec": 23,
            "time_end_sec": 38,
            "duration_sec": 16,
            "primary_character": "linda",
            "characters": ["gary", "linda"],
            "camera_cue": (
                "CLOSE-UP on Gary's smartwatch flashing 185 BPM CRITICAL STRESS. "
                "Cut to Linda's neurotic blinking with paralyzed Botox forehead, then pantry cabinet."
            ),
            "scene_action": (
                "Gary clutches his head. Linda panics, yanks a hidden bottom cabinet, rips open a family-size "
                "junk-food bag, shoves a massive handful into her mouth, and mumbles affirmations."
            ),
            "dialogue": [
                {
                    "character": "gary",
                    "text": (
                        "Open-sourcing?! I work myself into the ground funding your lives just for you to turn "
                        "this family's clinical depression into a TikTok trend?!"
                    ),
                    "voice_tag": "[Gary, clutching head, choked up]:",
                },
                {
                    "character": "linda",
                    "text": (
                        "Mrs. Higgins already sent me a screenshot on WhatsApp... Our optics are completely "
                        "shattered. The energetic frequency is poisoned."
                    ),
                    "voice_tag": "[Linda, rapid neurotic blinking, lips twitching]:",
                },
                {
                    "character": "linda",
                    "text": "I am aligned. I am worthy. Universe, absorb the carbs.",
                    "voice_tag": "[Linda, mouth full, manic whisper]:",
                },
            ],
            "sfx": "heart-monitor critical alert, cabinet yank, snack-bag crinkle, frantic chewing",
        },
        {
            "scene_id": 4,
            "title": "Merch Punchline & Outro",
            "time_range": "00:39 - 00:55",
            "time_start_sec": 39,
            "time_end_sec": 55,
            "duration_sec": 16,
            "primary_character": "chloe",
            "characters": ["chloe", "chris", "gary", "linda"],
            "camera_cue": (
                "Chloe pans livestream smoothly from Linda binging junk food to Gary clutching his skull. "
                "Chris peeks over her shoulder. End on violent glitch crack into bold CRASH OUT logo."
            ),
            "scene_action": (
                "Chloe delivers merch poll with sinister grin. Chris deadpans Shopify jab. "
                "Gary silent agonized scream in background. Screen glitches/cracks to CRASH OUT logo sting."
            ),
            "dialogue": [
                {
                    "character": "chloe",
                    "text": (
                        "Alright chat, poll is live: What gives out first? Mom's Botox, or Dad's mortgage? "
                        'Link in bio for the official "Capitalism broke my dad" drop!'
                    ),
                    "voice_tag": "[Chloe, directly to camera, sinister grin]:",
                },
                {
                    "character": "chris",
                    "text": "Cop it now, before Gary realizes his checking account is wired straight to Shopify.",
                    "voice_tag": "[Chris, peeking over shoulder, deadpan stare]:",
                },
            ],
            "sfx": "heart flatline monitor tone, harsh digital glass shatter, glitch static",
        },
    ],
}


def is_known_character(char_id: str) -> bool:
    """True if id exists in the active Character Library (respects deleted_ids)."""
    cid = (char_id or "").lower().strip()
    if not cid:
        return False
    try:
        from app.studio.characters import CHAR_IDS, load_library

        lib = load_library()
        deleted = {str(x).lower().strip() for x in (lib.get("deleted_ids") or [])}
        if cid in deleted:
            return False
        chars = lib.get("characters") or {}
        if cid in chars:
            return True
        # Founding IDs remain known unless deleted.
        return cid in CHAR_IDS
    except Exception:
        return cid in CHARACTERS


def default_cast_id() -> str:
    """First available library character — never force a deleted Gary."""
    try:
        from app.studio.characters import list_characters

        available = list_characters() or []
        if available:
            return str(available[0].get("id") or "").lower().strip() or "gary"
    except Exception:
        pass
    return "gary"


def characters_in_scene(scene: Dict[str, Any]) -> List[str]:
    """Ordered unique cast for a scene (primary first). Supports dynamic character library."""
    ordered: List[str] = []
    primary = str(scene.get("primary_character", "")).lower().strip()
    if primary and is_known_character(primary):
        ordered.append(primary)
    for cid in scene.get("characters", []) or []:
        c = str(cid).lower().strip()
        if c and is_known_character(c) and c not in ordered:
            ordered.append(c)
    for line in scene.get("dialogue", []) or []:
        c = str(line.get("character", "")).lower().strip()
        if c and is_known_character(c) and c not in ordered:
            ordered.append(c)
    return ordered or [default_cast_id()]


def get_vidu_system_style_prefix() -> str:
    return STYLE_SHORT


def get_vidu_character_persona_prompt(char_id: str, script_text: str = "") -> str:
    c = CHARACTERS.get(char_id.lower(), CHARACTERS["gary"])
    tag = c["voice"]["audio_tag"]
    gesture = get_visible_gesture_short(char_id) or c.get("mannerisms") or ""
    base = f"{STYLE_SHORT} {c['visual_short']} Action: {gesture}"
    if script_text:
        return f'{base} Native audio: {tag} "{script_text}"'[:VIDU_PROMPT_MAX_CHARS]
    return base[:VIDU_PROMPT_MAX_CHARS]
