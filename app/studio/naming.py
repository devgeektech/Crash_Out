"""Studio queue episode naming: EP_YYYY-Mon-DD → EP_YYYY-Mon-DD (2) for same-day episodes."""
from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any, Iterable, Optional

# English month abbreviations (locale-independent).
_MONTH_ABBR = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)

# New: EP_2026-Nov-23 / EP_2026-Nov-23 (2)
# Previous: EP-1-20261118
# Legacy: Episode_20261118_153318
_STAMP_RE = re.compile(
    r"^(?:"
    r"EP_\d{4}-[A-Za-z]{3}-\d{2}(?: \(\d+\))?"
    r"|EP-\d+-\d{8}"
    r"|Episode_\d{8}_\d{6}"
    r")$"
)

# Match day stamp + optional sequence from a full title (with or without pitch suffix).
_DAY_SEQ_RE = re.compile(
    r"^EP_(\d{4}-[A-Za-z]{3}-\d{2})(?: \((\d+)\))?(?: - .*)?$",
    re.IGNORECASE,
)


def episode_day_stamp(*, when: Optional[float] = None) -> str:
    """Canonical day stamp: EP_2026-Nov-23."""
    dt = datetime.fromtimestamp(when if when is not None else time.time())
    return f"EP_{dt.year}-{_MONTH_ABBR[dt.month - 1]}-{dt.day:02d}"


def _day_key_and_seq(title: Optional[str]) -> Optional[tuple[str, int]]:
    """Parse (EP_YYYY-Mon-DD, sequence) from a title. Bare stamp => seq 1."""
    text = (title or "").strip()
    if not text:
        return None
    m = _DAY_SEQ_RE.match(text)
    if not m:
        return None
    day_key = f"EP_{m.group(1)}"
    # Normalize month casing to Title case (Nov, not NOV/nov).
    parts = day_key.split("-")
    if len(parts) == 3:
        day_key = f"{parts[0]}-{parts[1].title()}-{parts[2]}"
    seq = int(m.group(2)) if m.group(2) else 1
    return day_key, seq


def _existing_titles(existing_titles: Optional[Iterable[str]] = None) -> list[str]:
    if existing_titles is not None:
        return [str(t or "") for t in existing_titles]
    try:
        from app.state import state_manager

        return [str(getattr(ep, "title", "") or "") for ep in state_manager.episodes.values()]
    except Exception:
        return []


def make_studio_episode_name(
    *,
    serial_number: Optional[int] = None,
    when: Optional[float] = None,
    existing_titles: Optional[Iterable[str]] = None,
) -> str:
    """
    Queue name: EP_YYYY-Mon-DD for the first episode of the day,
    then EP_YYYY-Mon-DD (2), (3), … for later episodes the same day.

    serial_number is accepted for call-site compatibility but is not part of the title.
    """
    del serial_number  # kept for API compatibility with existing callers
    base = episode_day_stamp(when=when)
    used: set[int] = set()
    for title in _existing_titles(existing_titles):
        parsed = _day_key_and_seq(title)
        if parsed and parsed[0] == base:
            used.add(parsed[1])
    if 1 not in used:
        return base
    n = 2
    while n in used:
        n += 1
    return f"{base} ({n})"


def studio_base_name(title: Optional[str], *, serial_number: Optional[int] = None) -> str:
    """Extract day stamp (with optional same-day sequence) from a title."""
    text = (title or "").strip()
    if not text:
        return make_studio_episode_name(serial_number=serial_number)
    if " - " in text:
        head = text.split(" - ", 1)[0].strip()
        if _STAMP_RE.match(head):
            return head
    if _STAMP_RE.match(text):
        return text
    # Legacy / catalog titles: mint a fresh stamp for queue convention.
    return make_studio_episode_name(serial_number=serial_number)


def is_pre_pitch_studio_name(title: Optional[str]) -> bool:
    return bool(_STAMP_RE.match((title or "").strip()))


def apply_confirmed_pitch_title(ep: Any, pitch_title: str) -> str:
    """
    After Gateway 1 pitch confirm:
    EP_YYYY-Mon-DD [(N)] - {pitch title}
    """
    ep_num = getattr(ep, "episode_number", None)
    base = studio_base_name(getattr(ep, "title", None), serial_number=ep_num)
    clean = re.sub(r"\s+", " ", (pitch_title or "").strip())
    # Avoid nesting if already confirmed with same pitch.
    if clean and getattr(ep, "title", "") == f"{base} - {clean}":
        return ep.title
    new_title = f"{base} - {clean}" if clean else base
    ep.title = new_title
    return new_title


def display_studio_title(ep: Any) -> str:
    """Title shown in Studio queue / meta everywhere."""
    ep_num = getattr(ep, "episode_number", None)
    return str(getattr(ep, "title", None) or make_studio_episode_name(serial_number=ep_num))


_UNTITLED = "Untitled episode"
_DAY_PREFIX_RE = re.compile(r"^EP_(\d{4})-([A-Za-z]{3})-(\d{2})")
_LEGACY_DATE_RE = re.compile(r"^(?:EP-\d+-|Episode_)(\d{4})(\d{2})(\d{2})")
# A queue stamp anywhere in a sentence, but not inside a file or folder name.
_STAMP_IN_TEXT_RE = re.compile(
    r"(?<![\w/\\])EP_\d{4}-[A-Za-z]{3}-\d{2}(?: \(\d+\))?( - |(?![\w-]))"
)
# Trailing "(Test Copy)" / "(copy)" / "(copy 2)" left on duplicated episode titles.
_COPY_SUFFIX_RE = re.compile(
    r"(?:\s*\((?:test\s+)?copy(?:\s*\d+)?\))+\s*$",
    re.IGNORECASE,
)
_COPY_IN_TEXT_RE = re.compile(
    r"\s*\((?:test\s+)?copy(?:\s*\d+)?\)",
    re.IGNORECASE,
)


def strip_copy_suffix(title: Optional[str]) -> str:
    """Drop a trailing (Test Copy) / (copy) marker from a title."""
    text = str(title or "").strip()
    cleaned = _COPY_SUFFIX_RE.sub("", text).strip()
    return cleaned or text


def episode_title_only(title: Optional[str]) -> str:
    """The title as the dashboard shows it, without the queue stamp."""
    text = pitch_name_only(title)
    return _UNTITLED if not text or is_pre_pitch_studio_name(text) else text


def episode_date(title: Optional[str], created_at: Optional[float] = None) -> str:
    """'Dec 23, 2026' from the queue stamp, else from the creation time."""
    text = (title or "").strip()
    day = None
    stamp = _DAY_PREFIX_RE.match(text)
    legacy = _LEGACY_DATE_RE.match(text)
    try:
        if stamp:
            month = _MONTH_ABBR.index(stamp.group(2).title()) + 1
            day = datetime(int(stamp.group(1)), month, int(stamp.group(3)))
        elif legacy:
            day = datetime(*(int(part) for part in legacy.groups()))
    except ValueError:
        day = None
    if day is None and created_at:
        day = datetime.fromtimestamp(float(created_at))
    return f"{_MONTH_ABBR[day.month - 1]} {day.day:02d}, {day.year}" if day else ""


def strip_stamps(text: Optional[str]) -> str:
    """Remove queue stamps and (Test Copy) markers from a message that mentions episodes."""
    cleaned = _STAMP_IN_TEXT_RE.sub(
        lambda m: "" if m.group(1) else _UNTITLED, str(text or "")
    )
    cleaned = _COPY_IN_TEXT_RE.sub("", cleaned)
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


def keep_stamp(old_title: Optional[str], new_title: str) -> str:
    """Renaming edits only the title; the stored queue stamp (date and order) stays."""
    head = (old_title or "").split(" - ", 1)[0].strip()
    if not _STAMP_RE.match(head) or _STAMP_RE.match(new_title.split(" - ", 1)[0].strip()):
        return new_title
    if new_title == _UNTITLED:
        return str(old_title)
    return f"{head} - {new_title}"


def pitch_name_only(title: Optional[str]) -> str:
    """
    Strip the EP_YYYY-Mon-DD [(N)] - prefix when present.
    'EP_2026-Dec-08 (2) - Show Us the Safety Budget' → 'Show Us the Safety Budget'
    """
    text = (title or "").strip()
    if not text:
        return ""
    if " - " in text:
        head, tail = text.split(" - ", 1)
        if _STAMP_RE.match(head.strip()) and tail.strip():
            text = tail.strip()
    return strip_copy_suffix(text)


_HASHTAG_TOKEN_RE = re.compile(r"#\S+")


def youtube_title_only(title: Optional[str]) -> str:
    """YouTube title is the episode name only. Hashtags belong in description/tags."""
    text = pitch_name_only(title) or (title or "").strip()
    text = _HASHTAG_TOKEN_RE.sub(" ", text)
    return " ".join(text.split())
