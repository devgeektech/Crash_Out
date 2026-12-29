"""Choices offered before a merch image is generated."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

from app.merch import composer
from app.merch.composer import ALL_CHARACTERS, NO_CHARACTER
from app.paths import MERCH_OPTIONS_DIR, MERCH_OPTIONS_PREFIX

CUSTOM = "custom"
_CUSTOM_PREFIX = "custom:"
MAX_CUSTOM = 200
MAX_DESCRIPTION = 600

# (id, label, instruction for the image model)
POSES = [
    ("auto", "Automatic", ""),
    ("arms-crossed", "Arms crossed, unimpressed", "arms crossed, looking unimpressed"),
    ("pointing", "Pointing at the viewer", "pointing straight at the viewer with a confident look"),
    ("shrug", "Shrugging", "shrugging with both palms up"),
    ("facepalm", "Facepalm", "doing a facepalm with one hand over the forehead, the rest of the face visible"),
    ("thumbs-up", "Thumbs up", "giving a big thumbs up with a wide grin"),
    ("meltdown", "Full meltdown", "in a full comic meltdown, hands on the head and mouth wide open"),
    ("smug", "Smug smirk", "smirking smugly with one eyebrow raised"),
    ("shocked", "Shocked", "shocked, eyes wide and jaw dropped"),
    ("phone", "Looking at a phone", "holding a phone and staring at it, unbothered"),
    ("celebrating", "Celebrating", "celebrating with both fists in the air"),
]

TEMPLATES = [
    ("auto", "Automatic", ""),
    ("comic-burst", "Comic burst", "a jagged comic explosion burst behind the character, with the lettering below"),
    ("round-badge", "Round badge", "a round badge emblem with the character in the centre and the lettering on a banner across the bottom"),
    ("sticker", "Die-cut sticker", "a die-cut sticker shape that follows the outline of the character and lettering"),
    ("text-top", "Text on top", "the lettering stacked above the character on a solid backing shape"),
    ("text-bottom", "Text below", "the character on top and the lettering stacked below on a solid backing shape"),
    ("speech-bubble", "Speech bubble", "the lettering inside a large comic speech bubble next to the character"),
    ("retro", "Retro 80s", "a retro 1980s layout with a striped sunset circle behind the character and chunky retro lettering"),
    ("varsity", "Varsity", "a collegiate varsity layout with arched block lettering above the character on a crest shape"),
]


# The same templates laid out for a design that is only lettering.
TEXT_TEMPLATES = {
    "comic-burst": "a jagged comic explosion burst behind the stacked lettering",
    "round-badge": "a round badge emblem with the lettering stacked in the centre",
    "sticker": "a die-cut sticker shape that follows the outline of the lettering",
    "text-top": "the lettering stacked in tight lines on a solid backing shape",
    "text-bottom": "the lettering stacked in tight lines on a solid backing shape",
    "speech-bubble": "the lettering inside a large comic speech bubble",
    "retro": "a retro 1980s layout with a striped sunset circle behind chunky retro lettering",
    "varsity": "a collegiate varsity layout with arched block lettering on a crest shape",
}


# The same templates for a character-only design.
ART_TEMPLATES = {
    "comic-burst": "a jagged comic explosion burst behind the character",
    "round-badge": "a round badge emblem with the character in the centre",
    "sticker": "a die-cut sticker shape that follows the outline of the character",
    "text-top": "the character centred on a solid backing shape",
    "text-bottom": "the character centred on a solid backing shape",
    "speech-bubble": "the character inside a large comic speech bubble shape",
    "retro": "a retro 1980s layout with a striped sunset circle behind the character",
    "varsity": "a collegiate varsity layout with the character on a crest shape",
}


def clean(text: Any, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def characters() -> List[Dict[str, str]]:
    return [{"id": cid, "label": name} for cid, name, _ in composer.cast()]


def character_choices() -> List[Dict[str, str]]:
    """None, All, and each character."""
    rows = characters()
    special = [{"id": NO_CHARACTER, "label": "None"}]
    if rows:
        special.append({"id": ALL_CHARACTERS, "label": "All"})
    return special + rows


def template_for(character_id: str, stored: str, *, wordless: bool = False) -> str:
    """The template instruction worded for the chosen characters."""
    choice, _custom = decode(TEMPLATES, stored)
    if character_id == NO_CHARACTER and choice in TEXT_TEMPLATES:
        return TEXT_TEMPLATES[choice]
    text = ART_TEMPLATES[choice] if wordless and choice in ART_TEMPLATES else instruction(TEMPLATES, stored)
    if character_id == ALL_CHARACTERS and choice != CUSTOM:
        return text.replace("the character", "the group")
    return text


IMAGE_KINDS = {"pose": POSES, "template": TEMPLATES}


def image_path(kind: str, oid: str) -> str:
    return os.path.join(MERCH_OPTIONS_DIR, kind, f"{oid}.webp")


def choices(options: List[Tuple[str, str, str]]) -> List[Dict[str, str]]:
    kind = next((k for k, rows in IMAGE_KINDS.items() if rows is options), "")
    out = []
    for oid, label, _ in options:
        path = image_path(kind, oid) if kind else ""
        image = ""
        if path and os.path.isfile(path):
            image = f"/static/{MERCH_OPTIONS_PREFIX}/{kind}/{oid}.webp?v={int(os.path.getmtime(path))}"
        out.append({"id": oid, "label": label, "image": image})
    return out


def encode(options: List[Tuple[str, str, str]], choice: str, custom: str, what: str) -> str:
    """The stored value for a preset or a custom entry."""
    choice = (choice or "auto").strip()
    if choice == CUSTOM:
        text = clean(custom, MAX_CUSTOM)
        if not text:
            raise ValueError(f"Describe the custom {what}.")
        return _CUSTOM_PREFIX + text
    if choice not in {oid for oid, _, _ in options}:
        raise ValueError(f"Choose a {what} from the list.")
    return "" if choice == "auto" else choice


def decode(options: List[Tuple[str, str, str]], stored: str) -> Tuple[str, str]:
    """(choice, custom text) from a stored value."""
    stored = stored or ""
    if stored.startswith(_CUSTOM_PREFIX):
        return CUSTOM, stored[len(_CUSTOM_PREFIX):]
    return (stored if stored in {oid for oid, _, _ in options} else "auto"), ""


def instruction(options: List[Tuple[str, str, str]], stored: str) -> str:
    choice, custom = decode(options, stored)
    if choice == CUSTOM:
        return custom
    return next((text for oid, _, text in options if oid == choice), "")
