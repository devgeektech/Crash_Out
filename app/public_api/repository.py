"""Database access for the public website tables (see migrations/003_public_website.sql)."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

import psycopg2

from app.db import database_url, get_conn, init_db

_EPISODE_UPDATE_COLUMNS = {
    "title",
    "slug",
    "synopsis",
    "description",
    "category",
    "character_ids",
    "is_visible",
    "published_at",
    "duration_sec",
    "ai_copy",
    "attempts",
    "last_error",
}
_CHARACTER_COLUMNS = (
    "tagline",
    "role_line",
    "signature_quote",
    "bio",
    "stress_level",
    "stress_label",
    "stress_caption",
    "stress_accent",
    "voice_line_quote",
    "family_dynamics",
    "is_visible",
)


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


def update_episode_record(
    episode_id: str, *, mark_attempt: bool = False, only_without_copy: bool = False, **fields: Any
) -> None:
    """``only_without_copy`` leaves a row alone once its copy is written or edited by hand."""
    unknown = set(fields) - _EPISODE_UPDATE_COLUMNS
    if unknown:
        raise ValueError(f"Unknown website episode columns: {sorted(unknown)}")
    sets = [f"{name} = ?" for name in fields]
    sets.append("updated_at = NOW()")
    if mark_attempt:
        sets.append("last_attempt_at = NOW()")
    where = "episode_id = ?" + (" AND ai_copy = FALSE" if only_without_copy else "")
    init_db()
    with get_conn() as conn:
        conn.execute(
            f"UPDATE website_episodes SET {', '.join(sets)} WHERE {where}",
            (*fields.values(), episode_id),
        )


def save_character_profile(character_id: str, fields: Dict[str, Any]) -> None:
    """Create or update a character's website page. New ones go to the end of the list."""
    columns = [c for c in _CHARACTER_COLUMNS if c in fields]
    init_db()
    with get_conn() as conn:
        conn.execute(
            f"""
            INSERT INTO website_characters (id, sort_order, {", ".join(columns)})
            VALUES (?, (SELECT COALESCE(MAX(sort_order), 0) + 1 FROM website_characters),
                    {", ".join("?" * len(columns))})
            ON CONFLICT (id) DO UPDATE SET {", ".join(f"{c} = EXCLUDED.{c}" for c in columns)}
            """,
            (character_id, *(fields[c] for c in columns)),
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


def list_subscribers(*, search: str = "", limit: Optional[int] = None, offset: int = 0) -> List[Dict[str, Any]]:
    """Newsletter signups, newest first."""
    where, params = _subscriber_filter(search)
    page = ""
    if limit is not None:
        page = "LIMIT ? OFFSET ?"
        params += (limit, offset)
    init_db()
    with get_conn() as conn:
        return conn.execute(
            f"SELECT id, email, source, created_at FROM newsletter_subscribers {where} "
            f"ORDER BY created_at DESC, id DESC {page}",
            params,
        ).fetchall()


def count_subscribers(search: str = "") -> int:
    where, params = _subscriber_filter(search)
    init_db()
    with get_conn() as conn:
        return int(conn.execute(f"SELECT COUNT(*) AS n FROM newsletter_subscribers {where}", params).fetchone()["n"])


def _subscriber_filter(search: str) -> tuple:
    search = (search or "").strip()
    if not search:
        return "", ()
    # Escape LIKE wildcards so the search text is matched literally.
    literal = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return "WHERE (email ILIKE ? OR source ILIKE ?)", (f"%{literal}%",) * 2


def delete_subscriber(subscriber_id: int) -> bool:
    init_db()
    with get_conn() as conn:
        row = conn.execute(
            "DELETE FROM newsletter_subscribers WHERE id = ? RETURNING id", (int(subscriber_id),)
        ).fetchone()
    return row is not None


def find_character_profile(character_id: str) -> Optional[Dict[str, Any]]:
    return next((p for p in list_character_profiles() if p["id"] == character_id), None)


def latest_youtube_publish(episode_id: str) -> Optional[Dict[str, Any]]:
    """Most recent successful YouTube publish_jobs row for this episode, if any."""
    init_db()
    with get_conn() as conn:
        return conn.execute(
            """
            SELECT external_media_id, external_url
            FROM publish_jobs
            WHERE episode_id = ? AND platform = 'youtube' AND status = 'published'
            ORDER BY published_at DESC NULLS LAST, created_at DESC
            LIMIT 1
            """,
            (episode_id,),
        ).fetchone()
