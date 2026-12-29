"""Choices offered before a merch image is generated."""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from app.merch import composer
from app.studio.characters import list_characters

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


def clean(text: Any, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def characters() -> List[Dict[str, str]]:
    rows = []
    for entry in list_characters():
        cid = str(entry.get("id") or "").strip().lower()
        if cid and composer.pose_path(cid):
            rows.append({"id": cid, "label": str(entry.get("name") or cid.title())})
    return rows


def choices(options: List[Tuple[str, str, str]]) -> List[Dict[str, str]]:
    return [{"id": oid, "label": label} for oid, label, _ in options]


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
