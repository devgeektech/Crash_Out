"""Database access for the public website tables (see migrations/003_public_website.sql)."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

import psycopg2

from app.db import database_url, get_conn, init_db

_EPISODE_UPDATE_COLUMNS = {
    "synopsis",
    "description",
    "category",
    "duration_sec",
    "ai_copy",
    "attempts",
    "last_error",
}


@contextmanager
def worker_lock() -> Iterator[bool]:
    """
    Database-wide lock so two server processes never pay for the same website copy.

    Yields False when another process holds it. It has its own connection because
    ``get_conn`` would block every other query while an image is being generated.
    """
    init_db()
    conn = psycopg2.connect(database_url())
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(hashtext('crashout.website_sync'))")
            owned = bool(cur.fetchone()[0])
        yield owned
    finally:
        conn.close()  # releases the lock


def list_episode_records() -> List[Dict[str, Any]]:
    """Every website episode, newest first (hidden ones included)."""
    init_db()
    with get_conn() as conn:
        return conn.execute(
            """
            SELECT w.*, COALESCE(a.poster_file, '') AS poster_file, COALESCE(a.hero_file, '') AS hero_file
            FROM website_episodes w
            LEFT JOIN episode_artwork a ON a.episode_id = w.episode_id
            ORDER BY w.published_at DESC, w.number DESC
            """
        ).fetchall()


def insert_episode_record(record: Dict[str, Any]) -> None:
    init_db()
    columns = (
        "episode_id",
        "slug",
        "title",
        "synopsis",
        "description",
        "category",
        "duration_sec",
        "published_at",
    )
    with get_conn() as conn:
        conn.execute(
            f"""
            INSERT INTO website_episodes ({", ".join(columns)})
            VALUES ({", ".join("?" * len(columns))})
            ON CONFLICT (episode_id) DO NOTHING
            """,
            tuple(record[c] for c in columns),
        )


def update_episode_record(episode_id: str, *, mark_attempt: bool = False, **fields: Any) -> None:
    unknown = set(fields) - _EPISODE_UPDATE_COLUMNS
    if unknown:
        raise ValueError(f"Unknown website episode columns: {sorted(unknown)}")
    sets = [f"{name} = ?" for name in fields]
    sets.append("updated_at = NOW()")
    if mark_attempt:
        sets.append("last_attempt_at = NOW()")
    init_db()
    with get_conn() as conn:
        conn.execute(
            f"UPDATE website_episodes SET {', '.join(sets)} WHERE episode_id = ?",
            (*fields.values(), episode_id),
        )


def list_character_profiles() -> List[Dict[str, Any]]:
    init_db()
    with get_conn() as conn:
        return conn.execute("SELECT * FROM website_characters ORDER BY sort_order, id").fetchall()


def add_subscriber(email: str, source: str) -> bool:
    """Store a newsletter signup. False when the address is already there."""
    init_db()
    with get_conn() as conn:
        row = conn.execute(
            """
            INSERT INTO newsletter_subscribers (email, source)
            VALUES (?, ?)
            ON CONFLICT (lower(email)) DO NOTHING
            RETURNING id
            """,
            (email.lower(), source),
        ).fetchone()
    return row is not None


def find_character_profile(character_id: str) -> Optional[Dict[str, Any]]:
    return next((p for p in list_character_profiles() if p["id"] == character_id), None)
