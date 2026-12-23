"""Database access for ``episode_artwork`` (see migrations/003_public_website.sql)."""
from __future__ import annotations

from typing import Any, Dict, Optional

from app.db import get_conn, init_db

KINDS = ("hero", "poster")
# A "generating" row older than this was left behind by a restart and may be retried.
STALE_AFTER_MIN = 15


def get(episode_id: str) -> Optional[Dict[str, Any]]:
    init_db()
    with get_conn() as conn:
        return conn.execute(
            f"""
            SELECT *, (status = 'generating'
                       AND started_at > NOW() - INTERVAL '{STALE_AFTER_MIN} minutes') AS busy,
                   (status = 'failed' AND updated_at > NOW() - INTERVAL '1 hour') AS just_failed
            FROM episode_artwork WHERE episode_id = ?
            """,
            (episode_id,),
        ).fetchone()


def claim(episode_id: str) -> bool:
    """Mark the episode as generating. False when another run already has it."""
    init_db()
    with get_conn() as conn:
        row = conn.execute(
            f"""
            INSERT INTO episode_artwork (episode_id, status, started_at)
            VALUES (?, 'generating', NOW())
            ON CONFLICT (episode_id) DO UPDATE
                SET status = 'generating', error = '', started_at = NOW(), updated_at = NOW()
                WHERE episode_artwork.status <> 'generating'
                   OR episode_artwork.started_at < NOW() - INTERVAL '{STALE_AFTER_MIN} minutes'
            RETURNING episode_id
            """,
            (episode_id,),
        ).fetchone()
    return row is not None


def save_file(episode_id: str, kind: str, filename: str) -> None:
    if kind not in KINDS:
        raise ValueError(f"Unknown artwork kind: {kind}")
    with get_conn() as conn:
        conn.execute(
            f"UPDATE episode_artwork SET {kind}_file = ?, updated_at = NOW() WHERE episode_id = ?",
            (filename, episode_id),
        )


def finish(episode_id: str, source_hash: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE episode_artwork
            SET status = 'ready', source_hash = ?, attempts = 0, error = '', updated_at = NOW()
            WHERE episode_id = ?
            """,
            (source_hash, episode_id),
        )


def fail(episode_id: str, error: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE episode_artwork
            SET status = 'failed', attempts = attempts + 1, error = ?, updated_at = NOW()
            WHERE episode_id = ?
            """,
            (error[:500], episode_id),
        )
