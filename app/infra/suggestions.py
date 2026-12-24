"""Storage for submissions from the public website's suggestion form."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.db import get_conn, init_db

MAX_NAME_CHARS = 100
MAX_EMAIL_CHARS = 255
MAX_CATEGORY_CHARS = 60
MAX_MESSAGE_CHARS = 20000
MAX_POLICY_VERSION_CHARS = 40

# Recorded on each accepted submission. Bump when the website consent text changes.
CONSENT_POLICY_VERSION = (
    os.getenv("SUGGESTION_CONSENT_POLICY_VERSION") or "2026-12-24"
).strip()[:MAX_POLICY_VERSION_CHARS] or "2026-12-24"

# The choices in the website form's "Category" dropdown.
CATEGORIES = (
    "Tech Burnout",
    "Work Drama",
    "School Stress",
    "Family Chaos",
    "Dating & Relationships",
    "Roommate Wars",
    "Neighbor & HOA Beef",
    "Money Problems",
    "Customer Service",
    "Everything Else",
)

# Set by what happens to a suggestion, never picked by hand:
# New (on submit, the column default), Reviewed (pitch created), Used (pitch
# approved) and Rejected (rejected by the admin).
STATUSES = ("New", "Reviewed", "Used", "Rejected")
_DISPLAY_TZ = ZoneInfo("America/New_York")


def create_suggestion(
    *,
    name: str,
    email: str,
    category: str,
    message: str,
    consent_accepted: bool,
    consent_policy_version: str = CONSENT_POLICY_VERSION,
) -> int:
    init_db()
    with get_conn() as conn:
        row = conn.execute(
            """
            INSERT INTO website_suggestions (
                name, email, category, message,
                consent_accepted, consent_accepted_at, consent_policy_version
            )
            VALUES (?, ?, ?, ?, ?, NOW(), ?)
            RETURNING id
            """,
            (name, email, category, message, bool(consent_accepted), consent_policy_version),
        ).fetchone()
    return int(row["id"])


def list_suggestions(
    *,
    page: int = 1,
    page_size: int = 15,
    category: str = "",
    search: str = "",
    status: str = "",
) -> Dict[str, Any]:
    """Newest first, with optional category/status filters and text search."""
    init_db()
    filters: List[str] = []
    params: List[Any] = []
    category = (category or "").strip()
    search = (search or "").strip()
    if category:
        filters.append("category = ?")
        params.append(category)
    if status in STATUSES:
        filters.append("status = ?")
        params.append(status)
    if search:
        # Escape LIKE wildcards so the search text is matched literally.
        literal = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        filters.append("(name ILIKE ? OR email ILIKE ? OR message ILIKE ?)")
        params.extend([f"%{literal}%"] * 3)
    where = f"WHERE {' AND '.join(filters)}" if filters else ""

    with get_conn() as conn:
        total = int(
            conn.execute(f"SELECT COUNT(*) AS n FROM website_suggestions {where}", tuple(params)).fetchone()["n"]
        )
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = min(max(1, int(page or 1)), total_pages)
        offset = (page - 1) * page_size
        rows = conn.execute(
            f"""
            SELECT id, name, email, category, message, status, pitch_signal_id, created_at,
                   consent_accepted, consent_accepted_at, consent_policy_version
            FROM website_suggestions {where}
            ORDER BY created_at DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            tuple(params) + (page_size, offset),
        ).fetchall()
        saved = [
            r["category"]
            for r in conn.execute(
                "SELECT DISTINCT category FROM website_suggestions ORDER BY category"
            ).fetchall()
        ]

    items = [dict(r) for r in rows]
    for item in items:
        item["created_at"] = item["created_at"].astimezone(_DISPLAY_TZ)
        if item.get("consent_accepted_at") is not None:
            item["consent_accepted_at"] = item["consent_accepted_at"].astimezone(_DISPLAY_TZ)

    return {
        "items": items,
        # Anything saved outside the list stays filterable.
        "categories": [*CATEGORIES, *(c for c in saved if c not in CATEGORIES)],
        "total_items": total,
        "total_pages": total_pages,
        "current_page": page,
    }


def get_suggestion(suggestion_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT id, category, message, status, pitch_signal_id
            FROM website_suggestions WHERE id = ?
            """,
            (int(suggestion_id),),
        ).fetchone()
    return dict(row) if row else None


def reject_suggestion(suggestion_id: int) -> bool:
    """Reject a suggestion whose pitch has not been approved."""
    init_db()
    with get_conn() as conn:
        row = conn.execute(
            """
            UPDATE website_suggestions SET status = 'Rejected'
            WHERE id = ? AND status IN ('New', 'Reviewed') RETURNING id
            """,
            (int(suggestion_id),),
        ).fetchone()
    return row is not None


def mark_suggestion_pitched(suggestion_id: int, signal_id: str) -> None:
    init_db()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE website_suggestions SET status = 'Reviewed', pitch_signal_id = ?
            WHERE id = ? AND status = 'New'
            """,
            (signal_id, int(suggestion_id)),
        )


def mark_suggestion_used(signal_id: str) -> None:
    """Called when the pitch for this topic is approved."""
    if not signal_id:
        return
    init_db()
    with get_conn() as conn:
        conn.execute(
            "UPDATE website_suggestions SET status = 'Used' WHERE pitch_signal_id = ?",
            (signal_id,),
        )


def is_suggestion_signal(signal_id: str) -> bool:
    """True when this Trend Research topic was created from a suggestion."""
    if not signal_id:
        return False
    init_db()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 AS found FROM website_suggestions WHERE pitch_signal_id = ? LIMIT 1",
            (signal_id,),
        ).fetchone()
    return row is not None


def list_reviewed_pitches() -> List[Dict[str, Any]]:
    init_db()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, pitch_signal_id FROM website_suggestions WHERE status = 'Reviewed'"
        ).fetchall()
    return [dict(r) for r in rows]


def reset_to_new(suggestion_id: int) -> None:
    """Used when a pitch was deleted before approval."""
    init_db()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE website_suggestions SET status = 'New', pitch_signal_id = NULL
            WHERE id = ? AND status = 'Reviewed'
            """,
            (int(suggestion_id),),
        )


def delete_suggestion(suggestion_id: int) -> bool:
    init_db()
    with get_conn() as conn:
        row = conn.execute(
            "DELETE FROM website_suggestions WHERE id = ? RETURNING id",
            (int(suggestion_id),),
        ).fetchone()
    return row is not None
