"""Storage for submissions from the public website's suggestion form."""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

from app.db import get_conn, init_db

logger = logging.getLogger("app.infra.suggestions")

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
DEFAULT_SORT = "newest"
SORT_OPTIONS = (
    ("newest", "Newest first"),
    ("oldest", "Oldest first"),
    ("status_asc", "Status: New first"),
    ("status_desc", "Status: Rejected first"),
)
_SORT_SQL = {
    "newest": "created_at DESC, id DESC",
    "oldest": "created_at ASC, id ASC",
    "status_asc": (
        "CASE status WHEN 'New' THEN 1 WHEN 'Reviewed' THEN 2 "
        "WHEN 'Used' THEN 3 WHEN 'Rejected' THEN 4 ELSE 5 END ASC, "
        "created_at DESC, id DESC"
    ),
    "status_desc": (
        "CASE status WHEN 'New' THEN 1 WHEN 'Reviewed' THEN 2 "
        "WHEN 'Used' THEN 3 WHEN 'Rejected' THEN 4 ELSE 5 END DESC, "
        "created_at DESC, id DESC"
    ),
}
_DISPLAY_TZ = ZoneInfo("America/New_York")
SUGGESTION_RETENTION_DAYS = 30
_PURGE_INTERVAL_SEC = 60 * 60
_purge_lock = threading.Lock()
_purge_started = False
_SEARCH_STOPWORDS = {
    "a", "an", "the", "and", "or", "to", "of", "in", "on", "for", "with",
    "my", "me", "i", "was", "is", "it", "at", "by", "from",
}
_SYNONYM_GROUPS = (
    frozenset({"wifi", "internet", "router", "network", "broadband", "connection", "online", "offline"}),
    frozenset({"manager", "boss", "supervisor", "lead"}),
    frozenset({"meeting", "standup", "sync", "call"}),
    frozenset({"laptop", "computer", "pc", "notebook"}),
    frozenset({"fired", "terminated", "layoff", "sacked"}),
    frozenset({"email", "mail", "inbox"}),
    frozenset({"outage", "out", "down", "dead"}),
    frozenset({"crash", "crashed", "meltdown", "burnout"}),
)
_SYNONYMS: Dict[str, frozenset] = {}
for _group in _SYNONYM_GROUPS:
    for _word in _group:
        _SYNONYMS[_word] = _group
_SEMANTIC_MATCH = 0.40
_embed_cache: Dict[int, tuple] = {}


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


def purge_expired_suggestions(*, days: int = SUGGESTION_RETENTION_DAYS) -> int:
    """Delete suggestions submitted more than ``days`` ago."""
    init_db()
    keep_days = max(1, int(days or SUGGESTION_RETENTION_DAYS))
    with get_conn() as conn:
        rows = conn.execute(
            """
            DELETE FROM website_suggestions
            WHERE created_at < NOW() - (? * INTERVAL '1 day')
            RETURNING id
            """,
            (keep_days,),
        ).fetchall()
    removed = len(rows or [])
    if removed:
        logger.info("Removed %s suggestion(s) older than %s days", removed, keep_days)
    return removed


def start_suggestion_purge() -> None:
    """Purge expired suggestions now, then once an hour while the app runs."""
    global _purge_started
    with _purge_lock:
        if _purge_started:
            return
        _purge_started = True

    def _run() -> None:
        while True:
            time.sleep(_PURGE_INTERVAL_SEC)
            try:
                purge_expired_suggestions()
            except Exception:
                logger.exception("Suggestion purge failed")

    try:
        purge_expired_suggestions()
    except Exception:
        logger.exception("Suggestion purge failed")
    threading.Thread(target=_run, daemon=True, name="suggestion-purge").start()


def normalize_sort(sort: str = "") -> str:
    value = (sort or "").strip().lower()
    return value if value in _SORT_SQL else DEFAULT_SORT


def _search_tokens(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _stem(token: str) -> str:
    if len(token) <= 4:
        return token
    for suffix in ("ingly", "edly", "ing", "ies", "ied", "ed", "es", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            stem = token[: -len(suffix)]
            if suffix in {"ies", "ied"}:
                stem += "y"
            return stem
    return token


def _related_words(token: str) -> set:
    related = {token, _stem(token)}
    related.update(_SYNONYMS.get(token, ()))
    related.update(_SYNONYMS.get(_stem(token), ()))
    return related


def _word_matches(query_word: str, doc_tokens: set, doc_stems: set) -> bool:
    if query_word in doc_tokens or _stem(query_word) in doc_stems:
        return True
    related = _related_words(query_word)
    if related & doc_tokens or {_stem(word) for word in related} & doc_stems:
        return True
    if len(query_word) < 2:
        return False
    stem = _stem(query_word)
    return any(token.startswith(query_word) or _stem(token).startswith(stem) for token in doc_tokens)


def _suggestion_haystack(row: Dict[str, Any]) -> str:
    return " ".join(
        str(row.get(key) or "")
        for key in ("name", "email", "category", "message")
    )


def suggestion_matches_query(query: str, row: Dict[str, Any], semantic: Optional[float] = None) -> bool:
    """True when the row matches the query by words, related meaning, or embeddings."""
    query = (query or "").strip()
    if not query:
        return True
    haystack = _suggestion_haystack(row)
    if query.lower() in haystack.lower():
        return True
    words = [word for word in _search_tokens(query) if word not in _SEARCH_STOPWORDS]
    if not words:
        words = _search_tokens(query)
    if words:
        doc_tokens = set(_search_tokens(haystack))
        doc_stems = {_stem(token) for token in doc_tokens}
        if all(_word_matches(word, doc_tokens, doc_stems) for word in words):
            return True
    return semantic is not None and semantic >= _SEMANTIC_MATCH


def _semantic_scores(query: str, rows: Sequence[Dict[str, Any]]) -> Dict[int, float]:
    """Cosine scores for rows that word matching did not already accept."""
    if not query or not rows:
        return {}
    try:
        from app.trends.cluster import cosine, embed_texts
    except Exception:
        return {}

    pending: List[Dict[str, Any]] = []
    texts: List[str] = []
    cached: Dict[int, List[float]] = {}
    for row in rows:
        row_id = int(row["id"])
        text = f"{row.get('category') or ''}. {row.get('message') or ''}".strip()
        hit = _embed_cache.get(row_id)
        if hit and hit[0] == text:
            cached[row_id] = hit[1]
        else:
            pending.append(row)
            texts.append(text[:4000])

    vectors = embed_texts([query[:4000], *texts]) if texts else embed_texts([query[:4000]])
    if not vectors or not vectors[0]:
        return {}
    query_vec = vectors[0]
    if pending:
        for row, vector in zip(pending, vectors[1:]):
            if not vector:
                continue
            row_id = int(row["id"])
            text = f"{row.get('category') or ''}. {row.get('message') or ''}".strip()
            _embed_cache[row_id] = (text, vector)
            cached[row_id] = vector
    return {
        row_id: cosine(query_vec, vector)
        for row_id, vector in cached.items()
    }


def list_suggestions(
    *,
    page: int = 1,
    page_size: int = 15,
    category: str = "",
    search: str = "",
    status: str = "",
    sort: str = DEFAULT_SORT,
) -> Dict[str, Any]:
    """Paged list with optional category/status filters, text search, and sort."""
    try:
        purge_expired_suggestions()
    except Exception:
        logger.exception("Suggestion purge failed")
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
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    sort = normalize_sort(sort)
    order_by = _SORT_SQL[sort]
    select_sql = f"""
            SELECT id, name, email, category, message, status, pitch_signal_id, created_at,
                   consent_accepted, consent_accepted_at, consent_policy_version
            FROM website_suggestions {where}
            ORDER BY {order_by}
            """

    with get_conn() as conn:
        if search:
            rows = [dict(r) for r in conn.execute(select_sql, tuple(params)).fetchall()]
        else:
            total = int(
                conn.execute(f"SELECT COUNT(*) AS n FROM website_suggestions {where}", tuple(params)).fetchone()["n"]
            )
            total_pages = max(1, (total + page_size - 1) // page_size)
            page = min(max(1, int(page or 1)), total_pages)
            offset = (page - 1) * page_size
            rows = [
                dict(r)
                for r in conn.execute(
                    select_sql + " LIMIT ? OFFSET ?",
                    tuple(params) + (page_size, offset),
                ).fetchall()
            ]
        saved = [
            r["category"]
            for r in conn.execute(
                "SELECT DISTINCT category FROM website_suggestions ORDER BY category"
            ).fetchall()
        ]

    if search:
        unmatched = [row for row in rows if not suggestion_matches_query(search, row)]
        semantic = _semantic_scores(search, unmatched) if unmatched else {}
        rows = [
            row
            for row in rows
            if suggestion_matches_query(search, row, semantic.get(int(row["id"])))
        ]
        total = len(rows)
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = min(max(1, int(page or 1)), total_pages)
        offset = (page - 1) * page_size
        rows = rows[offset : offset + page_size]

    items = rows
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
        "page_size": page_size,
        "sort": sort,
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
