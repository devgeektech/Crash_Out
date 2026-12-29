"""Which users may open episodes created by other users."""
from __future__ import annotations

import os
import time
from typing import Dict, Optional, Set, Tuple

_TTL_SEC = 30.0
_cache: Dict[int, Tuple[float, bool]] = {}


def all_episode_emails() -> Set[str]:
    raw = os.getenv("ALL_EPISODES_USER_EMAILS") or ""
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def sees_all_episodes(user_id: Optional[int]) -> bool:
    """True for accounts listed in ALL_EPISODES_USER_EMAILS."""
    emails = all_episode_emails()
    if user_id is None or not emails:
        return False
    uid = int(user_id)
    now = time.time()
    hit = _cache.get(uid)
    if hit and now - hit[0] < _TTL_SEC:
        return hit[1]
    try:
        from app.db import get_conn

        with get_conn() as conn:
            row = conn.execute("SELECT email FROM users WHERE id = ?", (uid,)).fetchone()
        allowed = bool(row) and str(row["email"] or "").strip().lower() in emails
    except Exception:
        return False
    _cache[uid] = (now, allowed)
    return allowed


def can_access_episode(owner_id: Optional[int], user_id: Optional[int]) -> bool:
    if user_id is None:
        return True
    if owner_id is not None and int(owner_id) == int(user_id):
        return True
    return sees_all_episodes(user_id)


def studio_owner_id(user_id: Optional[int]) -> Optional[int]:
    """All-access accounts share the main studio account's keys and social connections."""
    if not sees_all_episodes(user_id):
        return user_id
    try:
        from app.db import get_conn

        emails = all_episode_emails()
        with get_conn() as conn:
            rows = conn.execute("SELECT id, email FROM users ORDER BY id").fetchall()
        for row in rows:
            if str(row["email"] or "").strip().lower() not in emails:
                return int(row["id"])
    except Exception:
        pass
    return user_id
