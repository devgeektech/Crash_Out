"""Text excerpts from news and social feeds."""
from __future__ import annotations

import re


def whole_sentences(text: str, limit: int = 400) -> str:
    """Leading sentences up to about ``limit`` characters. A sentence is never cut."""
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    kept = ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if kept and len(kept) + len(sentence) >= limit:
            break
        kept = f"{kept} {sentence}".strip()
    return kept
