"""
Real-time mobile push notifications and Telegram Bot integration for Crash Out.
Dispatches instant alerts for HITL approval gates, system errors/SLA alerts, and live publishing confirmations.
Includes persistent storage in PostgreSQL and offline graceful fallbacks.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.request
import urllib.error
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from app.db import get_conn

logger = logging.getLogger("app.notifications")

# Base URL for deep links back to the admin portal
DEFAULT_ADMIN_BASE = "https://admin.crashout.tv"


def get_admin_base_url() -> str:
    """Return the base URL used for deep-links in mobile push notifications."""
    raw = (os.getenv("ADMIN_BASE_URL") or os.getenv("CRASHOUT_BASE_URL") or DEFAULT_ADMIN_BASE).strip()
    return raw.rstrip("/")


def build_full_deep_link(relative_path: str) -> str:
    """Format an absolute deep-link to the target admin screen."""
    path = relative_path.strip()
    if path.startswith("http://") or path.startswith("https://"):
        return path
    if not path.startswith("/"):
        path = "/" + path
    return f"{get_admin_base_url()}{path}"


# ---------------------------------------------------------------------------
# Telegram Bot API Dispatcher
# ---------------------------------------------------------------------------

def send_telegram_message_sync(
    bot_token: str,
    chat_id: str,
    text: str,
    reply_markup: Optional[Dict[str, Any]] = None,
    timeout_sec: float = 5.0,
) -> Tuple[bool, str]:
    """
    Send an HTML-formatted message to Telegram Bot API synchronously.
    Returns (success: bool, detail_message: str).
    """
    token = (bot_token or "").strip()
    cid = (chat_id or "").strip()

    if not token or not cid:
        return False, "Telegram bot token or chat ID is missing."

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload: Dict[str, Any] = {
        "chat_id": cid,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup

    try:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            resp_body = resp.read().decode("utf-8")
            res = json.loads(resp_body)
            if res.get("ok"):
                return True, "Telegram message delivered successfully."
            else:
                desc = res.get("description", "Unknown Telegram error")
                return False, f"Telegram API error: {desc}"
    except urllib.error.HTTPError as exc:
        err_msg = f"HTTP {exc.code}: {exc.reason}"
        try:
            body = exc.read().decode("utf-8")
            data = json.loads(body)
            if "description" in data:
                err_msg = data["description"]
        except Exception:
            pass
        logger.warning("Telegram HTTP error: %s", err_msg)
        return False, f"Telegram error: {err_msg}"
    except urllib.error.URLError as exc:
        logger.warning("Telegram network failure (offline fallback): %s", exc.reason)
        return False, f"Network connection failed: {exc.reason}"
    except Exception as exc:
        logger.warning("Telegram dispatch unexpected error: %s", exc)
        return False, f"Unexpected error: {exc}"


def parse_telegram_chat_ids(raw: str) -> List[str]:
    """Split a Chat ID field into unique IDs.

    Accepts comma / semicolon / pipe / whitespace separators, including
    full-width commas. Also splits bare numeric IDs separated only by spaces.
    """
    if not raw:
        return []
    import re

    normalized = (
        str(raw)
        .replace("\n", ",")
        .replace("\r", ",")
        .replace(";", ",")
        .replace("|", ",")
        .replace("，", ",")  # full-width comma
        .replace("、", ",")
        .replace("٫", ",")
    )
    # Turn whitespace between two numeric IDs into commas: "111 222" → "111,222"
    normalized = re.sub(r"(?<=\d)\s+(?=-?\d)", ",", normalized)

    parts: List[str] = []
    for chunk in normalized.split(","):
        cid = chunk.strip().strip("'\"")
        if cid and cid not in parts:
            parts.append(cid)
    return parts


def merge_telegram_chat_ids(existing: str, new_chat_id: str) -> str:
    """Keep existing recipients and append a newly detected chat ID if missing."""
    ids = parse_telegram_chat_ids(existing)
    for cid in parse_telegram_chat_ids(new_chat_id):
        if cid not in ids:
            ids.append(cid)
    return ", ".join(ids)


def test_telegram_connection(bot_token: str, chat_id: str) -> Tuple[bool, str]:
    """Send an immediate test alert to every Chat ID listed in the field.

    Returns success only when EVERY listed recipient accepts the message.
    Partial delivery is treated as failure so a bad second ID is visible in Settings.
    """
    admin_url = get_admin_base_url()
    test_text = (
        "🤖 <b>Crash Out Studio — Telegram Push Test</b>\n\n"
        "✅ <b>Connection Verified!</b>\n"
        "Your Telegram Bot integration is successfully linked to <b>admin.crashout.tv</b>.\n\n"
        "You will receive instant alerts for:\n"
        "• ✋ <b>HITL Approval Gates</b> (Pitches, Scripts, Video QA)\n"
        "• 🚨 <b>Critical Errors & SLA Breaches</b>\n"
        "• 🚀 <b>Live Episode Publishing</b> (YouTube, TikTok, IG)\n\n"
        f"🔗 <a href=\"{admin_url}/settings\">Open Settings</a>"
    )
    markup = {
        "inline_keyboard": [
            [{"text": "🖥️ Open Admin Dashboard", "url": admin_url}],
            [{"text": "🔔 View Notifications", "url": f"{admin_url}/notifications"}],
        ]
    }
    chat_ids = parse_telegram_chat_ids(chat_id)
    if not chat_ids:
        return False, "Telegram Chat ID is missing."

    ok_ids: List[str] = []
    errors: List[str] = []
    for cid in chat_ids:
        ok, detail = send_telegram_message_sync(
            bot_token, cid, test_text, reply_markup=markup, timeout_sec=6.0
        )
        if ok:
            ok_ids.append(cid)
        else:
            errors.append(f"{cid}: {detail}")

    if ok_ids and not errors:
        n = len(ok_ids)
        return True, f"Test push delivered to all {n} recipient{'s' if n != 1 else ''}: {', '.join(ok_ids)}"
    if ok_ids and errors:
        # Partial = failure. Common cause: 2nd user never pressed Start on this bot.
        return (
            False,
            f"Only {len(ok_ids)}/{len(chat_ids)} delivered ({', '.join(ok_ids)}). "
            f"Failed: {'; '.join(errors)}. "
            f"Fix: that user must open THIS bot, tap Start, then retest.",
        )
    return False, "; ".join(errors) or "Telegram delivery failed."


def detect_telegram_chat_ids(
    bot_token: str,
) -> Tuple[List[str], List[str], Optional[str]]:
    """
    Query getUpdates and collect every distinct private/group chat that messaged the bot.
    Returns (chat_ids newest-first, sender_labels aligned loosely, error_message).
    """
    token = (bot_token or "").strip()
    if not token:
        return [], [], "Telegram Bot Token is missing."

    url = f"https://api.telegram.org/bot{token}/getUpdates"
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "CrashOut/1.0"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if not data.get("ok"):
                return [], [], f"Telegram API error: {data.get('description', 'Unknown error')}"

            results = data.get("result") or []
            if not results:
                return (
                    [],
                    [],
                    "No messages found yet. Open your bot chat on Telegram, tap Start or send any message, then try again.",
                )

            chat_ids: List[str] = []
            senders: List[str] = []
            # Newest first so the latest messenger is preferred, but we keep everyone.
            for update in reversed(results):
                msg = update.get("message") or update.get("channel_post") or update.get("my_chat_member")
                if not (msg and "chat" in msg):
                    continue
                cid = str(msg["chat"]["id"]).strip()
                if not cid or cid in chat_ids:
                    continue
                sender = (
                    msg.get("from", {}).get("username")
                    or msg.get("from", {}).get("first_name")
                    or msg["chat"].get("title")
                    or "Telegram User"
                )
                chat_ids.append(cid)
                senders.append(str(sender))

            if not chat_ids:
                return [], [], "Could not locate chat details in Telegram updates. Send a message to the bot and try again."
            return chat_ids, senders, None
    except urllib.error.HTTPError as exc:
        return [], [], f"Telegram HTTP {exc.code}: {exc.reason}"
    except urllib.error.URLError as exc:
        return [], [], f"Network error connecting to Telegram: {exc.reason}"
    except Exception as exc:
        return [], [], f"Error detecting chat ID: {exc}"


def detect_telegram_chat_id(bot_token: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Backward-compatible wrapper: returns the most recent chat from getUpdates."""
    chat_ids, senders, err = detect_telegram_chat_ids(bot_token)
    if err or not chat_ids:
        return None, None, err
    return chat_ids[0], (senders[0] if senders else "Telegram User"), None


# ---------------------------------------------------------------------------
# Database Storage & Query Helpers
# ---------------------------------------------------------------------------

def create_notification(
    category: str,
    title: str,
    message: str,
    *,
    deep_link: str = "",
    user_id: Optional[int] = None,
    metadata: Optional[Dict[str, Any]] = None,
    telegram_sent: bool = False,
) -> Optional[int]:
    """Insert a notification entry into PostgreSQL."""
    try:
        meta_json = json.dumps(metadata or {})
        with get_conn() as conn:
            cursor = conn.execute(
                """
                INSERT INTO notifications (
                    user_id, category, title, message, deep_link, metadata,
                    is_read, telegram_sent, created_at
                ) VALUES (?, ?, ?, ?, ?, ?::jsonb, FALSE, ?, NOW())
                RETURNING id
                """,
                (user_id, category, title, message, deep_link, meta_json, bool(telegram_sent)),
            )
            row = cursor.fetchone()
            return int(row["id"]) if row else None
    except Exception as exc:
        logger.warning("Could not persist notification in PostgreSQL: %s", exc)
        return None


_GATE_IN_TITLE_RE = re.compile(r"Gate\s+(\d+)", re.IGNORECASE)
_EPISODE_IN_LINK_RE = re.compile(r"[?&]episode=([^&]+)")


def _notification_metadata(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _hitl_gateway_num(title: str, metadata: Dict[str, Any]) -> Optional[int]:
    raw = metadata.get("gateway_num")
    try:
        if raw is not None and str(raw).strip():
            return int(raw)
    except (TypeError, ValueError):
        pass
    match = _GATE_IN_TITLE_RE.search(title or "")
    return int(match.group(1)) if match else None


def _hitl_episode_id(episode_id: Any, metadata: Dict[str, Any], deep_link: str) -> str:
    for candidate in (episode_id, metadata.get("episode_id")):
        text = str(candidate or "").strip()
        if text:
            return text
    match = _EPISODE_IN_LINK_RE.search(deep_link or "")
    return unquote(match.group(1)).strip() if match else ""


def _hitl_notification_is_stale(episode_id: str, gateway_num: Optional[int]) -> bool:
    """True when the episode is gone, has already passed this gate, or is published."""
    if not episode_id:
        return False
    try:
        from app.state import state_manager
        from app.studio.generation import is_final_episode
    except Exception:
        return False
    episode = state_manager.episodes.get(episode_id)
    if episode is None:
        return True
    if is_final_episode(episode):
        return True
    if gateway_num is None:
        return False
    current = int(getattr(episode, "current_gateway", 1) or 1)
    return current > gateway_num


def _mark_notifications_read(notification_ids: List[int]) -> int:
    marked = 0
    if not notification_ids:
        return 0
    with get_conn() as conn:
        for notification_id in notification_ids:
            conn.execute(
                "UPDATE notifications SET is_read = TRUE WHERE id = ?",
                (int(notification_id),),
            )
            marked += 1
    return marked


def resolve_stale_hitl_notifications() -> int:
    """
    Mark leftover HITL alerts as read once that episode is gone, has moved past
    the gate, or reached Episode Management. Existing leftovers are cleaned on
    the next notifications load.
    """
    marked = 0
    try:
        with get_conn() as conn:
            rows = conn.execute(
                """
                SELECT id, title, deep_link, metadata, episode_id
                FROM notifications
                WHERE LOWER(category) = 'hitl' AND is_read = FALSE
                """
            ).fetchall()
        stale_ids = []
        for row in rows:
            item = dict(row)
            metadata = _notification_metadata(item.get("metadata"))
            episode_id = _hitl_episode_id(item.get("episode_id"), metadata, str(item.get("deep_link") or ""))
            gateway_num = _hitl_gateway_num(str(item.get("title") or ""), metadata)
            if _hitl_notification_is_stale(episode_id, gateway_num):
                stale_ids.append(int(item["id"]))
        marked = _mark_notifications_read(stale_ids)
    except Exception as exc:
        logger.warning("Could not resolve stale HITL notifications: %s", exc)
    return marked


def _low_credit_alert_is_stale(metadata: Dict[str, Any]) -> bool:
    """True when a low-credit alert is no longer current."""
    try:
        from app.engines.vidu_credits import fetch_vidu_credit_balance, low_credit_threshold
    except Exception:
        return False
    try:
        payload = fetch_vidu_credit_balance(force=False, maybe_alert=False)
    except Exception:
        return False
    if not payload.get("available") or payload.get("remaining") is None:
        return False
    threshold = int(metadata.get("threshold") or low_credit_threshold())
    return int(payload["remaining"]) >= threshold


def _error_matches_incident(item: Dict[str, Any], metadata: Dict[str, Any], incidents: List[Dict[str, Any]]) -> bool:
    episode_id = _hitl_episode_id(item.get("episode_id"), metadata, str(item.get("deep_link") or ""))
    task_name = str(metadata.get("task_name") or "").strip().lower()
    error_message = str(metadata.get("error_message") or item.get("message") or "").strip().lower()
    title = str(item.get("title") or "").strip().lower()
    for incident in incidents:
        inc_episode = str(incident.get("episode_id") or "").strip()
        inc_task = str(incident.get("task_name") or "").strip().lower()
        inc_error = str(incident.get("error_message") or "").strip().lower()
        if episode_id and inc_episode and episode_id == inc_episode:
            return True
        if task_name and inc_task and (task_name in inc_task or inc_task in task_name or task_name in title):
            return True
        if error_message and inc_error and (error_message[:48] in inc_error or inc_error[:48] in error_message):
            return True
    return False


def resolve_stale_error_notifications() -> int:
    """
    Mark leftover error alerts as read once the incident board no longer lists
    them, or once Vidu credits have recovered above the alert threshold.
    """
    marked = 0
    try:
        with get_conn() as conn:
            rows = conn.execute(
                """
                SELECT id, title, message, deep_link, metadata, episode_id
                FROM notifications
                WHERE LOWER(category) = 'error' AND is_read = FALSE
                """
            ).fetchall()
        incidents: Optional[List[Dict[str, Any]]] = None
        stale_ids = []
        for row in rows:
            item = dict(row)
            metadata = _notification_metadata(item.get("metadata"))
            if str(metadata.get("event") or "") == "VIDU_LOW_CREDITS":
                if _low_credit_alert_is_stale(metadata):
                    stale_ids.append(int(item["id"]))
                continue
            if incidents is None:
                from app.agents.agent_m_orchestrator import orchestrator

                incidents = orchestrator.get_system_incidents(limit=200)
            if not _error_matches_incident(item, metadata, incidents or []):
                stale_ids.append(int(item["id"]))
        marked = _mark_notifications_read(stale_ids)
    except Exception as exc:
        logger.warning("Could not resolve stale error notifications: %s", exc)
    return marked


def resolve_stale_notifications() -> int:
    """Clear unread HITL and error alerts that no longer need attention."""
    return resolve_stale_hitl_notifications() + resolve_stale_error_notifications()



def get_unread_notifications_count(user_id: Optional[int] = None) -> int:
    """Return count of unread notifications for a user (or system-wide if user_id is None)."""
    resolve_stale_notifications()
    try:
        with get_conn() as conn:
            if user_id:
                row = conn.execute(
                    "SELECT COUNT(*) as cnt FROM notifications WHERE (user_id = ? OR user_id IS NULL) AND is_read = FALSE",
                    (int(user_id),),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) as cnt FROM notifications WHERE is_read = FALSE"
                ).fetchone()
            return int(row["cnt"]) if row else 0
    except Exception as exc:
        logger.warning("Could not count unread notifications: %s", exc)
        return 0


def list_notifications(
    user_id: Optional[int] = None,
    category: Optional[str] = None,
    unread_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> Dict[str, Any]:
    """Retrieve paginated notifications with category filtering and unread count."""
    resolve_stale_notifications()
    page = max(1, int(page or 1))
    page_size = max(1, min(100, int(page_size or 20)))
    offset = (page - 1) * page_size

    filters = []
    params: List[Any] = []

    if user_id:
        filters.append("(user_id = ? OR user_id IS NULL)")
        params.append(int(user_id))

    if category and category.lower() != "all":
        filters.append("LOWER(category) = ?")
        params.append(category.lower().strip())

    if unread_only:
        filters.append("is_read = FALSE")

    where_clause = ("WHERE " + " AND ".join(filters)) if filters else ""

    try:
        with get_conn() as conn:
            # Total matching count
            count_query = f"SELECT COUNT(*) as cnt FROM notifications {where_clause}"
            c_row = conn.execute(count_query, tuple(params)).fetchone()
            total_items = int(c_row["cnt"]) if c_row else 0
            total_pages = max(1, (total_items + page_size - 1) // page_size)
            page = min(page, total_pages)  # an out-of-range page shows the last one
            offset = (page - 1) * page_size

            # Fetch page items
            query = f"""
                SELECT id, user_id, category, title, message, deep_link,
                       metadata, episode_id, is_read, telegram_sent, created_at
                FROM notifications
                {where_clause}
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
            """
            item_params = list(params) + [page_size, offset]
            rows = conn.execute(query, tuple(item_params)).fetchall()

            items = []
            now = time.time()
            for r in rows:
                item = dict(r)
                metadata = item.get("metadata")
                if isinstance(metadata, str):
                    try:
                        metadata = json.loads(metadata)
                    except Exception:
                        metadata = {}
                if not isinstance(metadata, dict):
                    metadata = {}
                if item.get("episode_id") and "episode_id" not in metadata:
                    metadata = dict(metadata)
                    metadata["episode_id"] = item["episode_id"]
                item["metadata"] = metadata
                # Parse created_at display
                ts = item.get("created_at")
                if hasattr(ts, "timestamp"):
                    created_sec = ts.timestamp()
                else:
                    created_sec = now
                diff = max(0, int(now - created_sec))
                if diff < 60:
                    time_ago = f"{diff}s ago"
                elif diff < 3600:
                    time_ago = f"{diff // 60}m ago"
                elif diff < 86400:
                    time_ago = f"{diff // 3600}h ago"
                else:
                    time_ago = f"{diff // 86400}d ago"
                item["time_ago"] = time_ago
                item["created_at_str"] = str(ts)[:19] if ts else time.strftime("%Y-%m-%d %H:%M:%S")
                items.append(item)

            from app.agents.agent_m_orchestrator import page_window

            unread_count = get_unread_notifications_count(user_id=user_id)

            return {
                "items": items,
                "total_items": total_items,
                "current_page": page,
                "total_pages": total_pages,
                "pages_list": page_window(page, total_pages),
                "range_str": f"{offset + 1}–{offset + len(items)}" if items else "0",
                "has_prev": page > 1,
                "has_next": page < total_pages,
                "prev_page": page - 1,
                "next_page": page + 1,
                "unread_count": unread_count,
            }
    except Exception as exc:
        logger.warning("Error listing notifications: %s", exc)
        return {
            "items": [],
            "total_items": 0,
            "current_page": 1,
            "total_pages": 1,
            "has_prev": False,
            "has_next": False,
            "unread_count": 0,
        }


def mark_notification_read(notification_id: int, user_id: Optional[int] = None) -> bool:
    """Mark a specific notification as read."""
    try:
        with get_conn() as conn:
            if user_id:
                conn.execute(
                    "UPDATE notifications SET is_read = TRUE WHERE id = ? AND (user_id = ? OR user_id IS NULL)",
                    (int(notification_id), int(user_id)),
                )
            else:
                conn.execute(
                    "UPDATE notifications SET is_read = TRUE WHERE id = ?",
                    (int(notification_id),),
                )
        return True
    except Exception as exc:
        logger.warning("Failed to mark notification %s read: %s", notification_id, exc)
        return False


def mark_all_notifications_read(user_id: Optional[int] = None) -> bool:
    """Mark all notifications as read."""
    try:
        with get_conn() as conn:
            if user_id:
                conn.execute(
                    "UPDATE notifications SET is_read = TRUE WHERE (user_id = ? OR user_id IS NULL)",
                    (int(user_id),),
                )
            else:
                conn.execute("UPDATE notifications SET is_read = TRUE")
        return True
    except Exception as exc:
        logger.warning("Failed to mark all notifications read: %s", exc)
        return False


# ---------------------------------------------------------------------------
# Notification Dispatcher with User Preferences & Async Telegram Trigger
# ---------------------------------------------------------------------------

def _append_recipient_chats(
    recipients: List[Tuple[int, str, str]],
    user_id: int,
    token: str,
    chat_id_field: str,
) -> None:
    """Expand a settings chat-id field into one recipient row per Chat ID."""
    for cid in parse_telegram_chat_ids(chat_id_field):
        recipients.append((user_id, token, cid))


def _resolve_telegram_recipients(
    category: str,
    explicit_user_id: Optional[int] = None,
) -> List[Tuple[int, str, str]]:
    """
    Find users who have Telegram enabled and have opted into this category.
    Returns list of (user_id, bot_token, chat_id).
    Multiple Chat IDs in one settings field (comma-separated) become multiple recipients.
    """
    from app.auth.users import get_settings

    recipients: List[Tuple[int, str, str]] = []

    # If specific user target
    if explicit_user_id:
        try:
            settings = get_settings(explicit_user_id)
            if settings.telegram_enabled and settings.telegram_chat_id:
                token = settings.decrypted_telegram_bot_token() or os.getenv("TELEGRAM_BOT_TOKEN", "")
                if token:
                    allowed = False
                    if category == "hitl" and settings.notify_hitl:
                        allowed = True
                    elif category == "error" and settings.notify_errors:
                        allowed = True
                    elif category == "published" and settings.notify_published:
                        allowed = True
                    elif category == "system":
                        allowed = True
                    if allowed:
                        _append_recipient_chats(
                            recipients, explicit_user_id, token, settings.telegram_chat_id
                        )
        except Exception as exc:
            logger.warning("Error resolving user %s settings: %s", explicit_user_id, exc)
        return recipients

    # Check database for all users with telegram_enabled
    try:
        with get_conn() as conn:
            rows = conn.execute(
                """
                SELECT user_id, telegram_bot_token_enc, telegram_chat_id,
                       notify_hitl, notify_errors, notify_published
                FROM user_settings
                WHERE telegram_enabled = TRUE AND telegram_chat_id != ''
                """
            ).fetchall()

            for row in rows:
                uid = int(row["user_id"])
                settings = get_settings(uid)
                token = settings.decrypted_telegram_bot_token() or os.getenv("TELEGRAM_BOT_TOKEN", "")
                cid_field = str(row["telegram_chat_id"] or "").strip()
                if not token or not cid_field:
                    continue

                allowed = False
                if category == "hitl" and row["notify_hitl"]:
                    allowed = True
                elif category == "error" and row["notify_errors"]:
                    allowed = True
                elif category == "published" and row["notify_published"]:
                    allowed = True
                elif category == "system":
                    allowed = True

                if allowed:
                    _append_recipient_chats(recipients, uid, token, cid_field)
    except Exception as exc:
        logger.warning("Error fetching telegram enabled users: %s", exc)

    # Fallback: Environment variable TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID
    if not recipients:
        env_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        env_cid = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        if env_token and env_cid:
            _append_recipient_chats(recipients, 0, env_token, env_cid)

    return recipients


def dispatch_push_notification(
    category: str,
    title: str,
    message: str,
    *,
    deep_link: str = "",
    user_id: Optional[int] = None,
    metadata: Optional[Dict[str, Any]] = None,
    telegram_html: Optional[str] = None,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> Optional[int]:
    """
    Main dispatch entry point:
    1. Persists notification to PostgreSQL.
    2. Resolves eligible Telegram users according to their notification toggles.
    3. Asynchronously sends push notification to Telegram so it never blocks the caller.
    """
    full_deep_link = build_full_deep_link(deep_link) if deep_link else ""
    meta = metadata or {}
    meta["full_deep_link"] = full_deep_link

    # 1. Persist notification to DB first
    notif_id = create_notification(
        category=category,
        title=title,
        message=message,
        deep_link=deep_link,
        user_id=user_id,
        metadata=meta,
        telegram_sent=False,
    )

    # 2. Check if Telegram recipients exist
    recipients = _resolve_telegram_recipients(category, explicit_user_id=user_id)
    if not recipients:
        return notif_id

    # 3. Format Telegram text
    if not telegram_html:
        cat_tag = "🔔 <b>NOTIFICATION</b>"
        if category == "hitl":
            cat_tag = "✋ <b>HITL APPROVAL GATE</b>"
        elif category == "error":
            cat_tag = "🚨 <b>CRITICAL ERROR & SLA ALERT</b>"
        elif category == "published":
            cat_tag = "🚀 <b>EPISODE PUBLISHED LIVE</b>"

        telegram_html = (
            f"{cat_tag}\n\n"
            f"<b>{title}</b>\n\n"
            f"{message}\n\n"
        )
        if full_deep_link:
            telegram_html += f"🔗 <a href=\"{full_deep_link}\">Open in Crash Out Studio</a>"

    # Default button if not provided and deep link exists
    if not reply_markup and full_deep_link:
        btn_label = "Open Screen 👉"
        if category == "hitl":
            btn_label = "Review Approval Gate 👉"
        elif category == "error":
            btn_label = "Inspect Error Board 👉"
        elif category == "published":
            btn_label = "View Episode Live 👉"

        reply_markup = {
            "inline_keyboard": [
                [{"text": btn_label, "url": full_deep_link}]
            ]
        }

    # 4. Dispatch asynchronously in background thread
    def _async_send():
        sent_any = False
        for uid, tok, cid in recipients:
            ok, err = send_telegram_message_sync(tok, cid, telegram_html, reply_markup=reply_markup)
            if ok:
                sent_any = True
            else:
                logger.warning("Telegram failed for user %s: %s", uid, err)

        if sent_any and notif_id:
            try:
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE notifications SET telegram_sent = TRUE WHERE id = ?",
                        (int(notif_id),),
                    )
            except Exception:
                pass

    thread = threading.Thread(target=_async_send, daemon=True, name="telegram-push-worker")
    thread.start()

    return notif_id


# ---------------------------------------------------------------------------
# High-Level Automatic Pipeline Triggers
# ---------------------------------------------------------------------------

def notify_hitl_gate(
    episode_id: str,
    gateway_num: int,
    title: str,
    *,
    summary: str = "",
    user_id: Optional[int] = None,
) -> Optional[int]:
    """
    Trigger 1: HITL Approval Gate alert when an episode is waiting for manual approval.
    (Pitch Card batch, Script/Audio, Video QA, Merch, Publishing Sign-Off).
    """
    gw_names = {
        1: "Gate 1: Trend Pitch Selection",
        2: "Gate 2: Script & Audio Review",
        3: "Gate 3: Master 9:16 Video Review",
        4: "Gate 4: Merch & Distribution Package",
        5: "Gate 5: Guerrilla Seeding Sign-Off",
    }
    stage_map = {1: 0, 2: 2, 3: 3, 4: 4, 5: 5}
    gw_title = gw_names.get(gateway_num, f"Gateway {gateway_num}")
    stage = stage_map.get(gateway_num, 1)

    heading = f"✋ {gw_title} Waiting for Approval"
    msg_body = (
        f"Episode: <b>\"{title}\"</b> (ID: <code>{episode_id}</code>)\n"
        f"Stage: <b>Stage {stage}</b>\n"
        f"Details: {summary or 'New assets generated and waiting for your manual review and approval.'}"
    )

    deep_link = f"/studio?stage={stage}&episode={episode_id}"
    full_url = build_full_deep_link(deep_link)

    tg_html = (
        f"✋ <b>HITL APPROVAL GATE REQUIRED</b>\n\n"
        f"<b>{gw_title}</b>\n"
        f"🎬 Episode: <b>\"{title}\"</b>\n\n"
        f"📝 <i>{summary or 'Assets are ready for your review.'}</i>\n\n"
        f"⏱️ SLA timer running. Tap below to review & approve:"
    )

    markup = {
        "inline_keyboard": [
            [{"text": f"Review {gw_title} 👉", "url": full_url}],
            [{"text": "Agent M Overview", "url": build_full_deep_link("/agent-m")}],
        ]
    }

    return dispatch_push_notification(
        category="hitl",
        title=heading,
        message=f"Episode '{title}' is waiting for sign-off at {gw_title}. {summary}",
        deep_link=deep_link,
        user_id=user_id,
        metadata={"episode_id": episode_id, "gateway_num": gateway_num, "stage": stage},
        telegram_html=tg_html,
        reply_markup=markup,
    )


def notify_critical_error(
    task_name: str,
    error_message: str,
    *,
    episode_id: Optional[str] = None,
    category: str = "System Incident",
    retry_count: int = 0,
    user_id: Optional[int] = None,
) -> Optional[int]:
    """
    Trigger 2: Critical Errors & SLA Alerts when an agent fails, API outage occurs,
    or a task exceeds retry limits.
    """
    heading = f"🚨 Critical Error: {task_name}"
    msg_body = (
        f"Task: <b>{task_name}</b>\n"
        f"Component: <b>{category}</b>\n"
        f"Retries: <b>{retry_count}/3</b>\n"
        f"Error: <code>{error_message}</code>"
    )

    deep_link = "/agent-m#system-log-board"
    full_url = build_full_deep_link(deep_link)

    tg_html = (
        f"🚨 <b>CRITICAL SYSTEM ALERT / SLA BREACH</b>\n\n"
        f"⚠️ <b>{task_name}</b>\n"
        f"Component: <b>{category}</b>\n"
        f"Retries Exceeded: <b>{retry_count} attempt(s)</b>\n\n"
        f"❌ <b>Error:</b> <code>{error_message}</code>\n\n"
        f"Action required immediately to restore automated workflow."
    )

    markup = {
        "inline_keyboard": [
            [{"text": "🛠️ Open Incident Log & Retry 👉", "url": full_url}],
            [{"text": "📋 Per-Agent Tasks & Schedule", "url": build_full_deep_link("/tasks")}],
        ]
    }

    return dispatch_push_notification(
        category="error",
        title=heading,
        message=f"{task_name} failed: {error_message} (Retries: {retry_count})",
        deep_link=deep_link,
        user_id=user_id,
        metadata={
            "task_name": task_name,
            "error_message": error_message,
            "category": category,
            "retry_count": retry_count,
            "episode_id": episode_id,
        },
        telegram_html=tg_html,
        reply_markup=markup,
    )


def notify_low_vidu_credits(
    remaining: int,
    *,
    threshold: int = 5000,
    user_id: Optional[int] = None,
) -> Optional[int]:
    """Alert when Vidu account balance drops below the configured threshold."""
    heading = f"Vidu credits low: {remaining:,} remaining"
    message = (
        f"Vidu account balance is {remaining:,} credits "
        f"(below the {threshold:,} alert threshold). "
        f"Top up credits to keep video generation running."
    )
    deep_link = "/credits"
    full_url = build_full_deep_link(deep_link)
    tg_html = (
        f"🚨 <b>VIDU CREDITS LOW</b>\n\n"
        f"Remaining: <b>{remaining:,}</b>\n"
        f"Alert threshold: <b>{threshold:,}</b>\n\n"
        f"Top up Vidu credits to avoid failed clip renders."
    )
    markup = {
        "inline_keyboard": [
            [{"text": "Open Credits page", "url": full_url}],
            [{"text": "Open Settings (Vidu key)", "url": build_full_deep_link("/settings")}],
        ]
    }
    return dispatch_push_notification(
        category="error",
        title=heading,
        message=message,
        deep_link=deep_link,
        user_id=user_id,
        metadata={
            "task_name": "Vidu Account Credits",
            "category": "Vidu Q4 Credits",
            "remaining": int(remaining),
            "threshold": int(threshold),
            "event": "VIDU_LOW_CREDITS",
        },
        telegram_html=tg_html,
        reply_markup=markup,
    )


def notify_episode_published(
    episode_id: str,
    title: str,
    *,
    youtube_url: str = "",
    tiktok_url: str = "",
    instagram_url: str = "",
    user_id: Optional[int] = None,
) -> Optional[int]:
    """
    Trigger 3: Confirmation alert with live links once an episode goes live on
    YouTube Shorts, TikTok, and Instagram Reels.
    """
    heading = f"🚀 Episode Published: \"{title}\""
    deep_link = f"/studio?stage=5&episode={episode_id}"

    tg_html = (
        f"🚀 <b>EPISODE PUBLISHED LIVE!</b>\n\n"
        f"🎉 <b>\"{title}\"</b> is now live across all platforms!\n\n"
        f"📺 <b>Live Distribution Links:</b>\n"
        f"• YouTube Shorts: {youtube_url or 'Live in Studio'}\n"
        f"• TikTok: {tiktok_url or 'Live in Studio'}\n"
        f"• Instagram Reels: {instagram_url or 'Live in Studio'}\n\n"
        f"Check engagement metrics and comments in the Studio."
    )

    buttons = []
    if youtube_url:
        buttons.append([{"text": "🔴 Watch on YouTube Shorts", "url": youtube_url}])
    if tiktok_url:
        buttons.append([{"text": "🎵 Watch on TikTok", "url": tiktok_url}])
    if instagram_url:
        buttons.append([{"text": "📸 Watch on Instagram Reels", "url": instagram_url}])
    buttons.append([{"text": "🎬 Open in Studio", "url": build_full_deep_link(deep_link)}])

    markup = {"inline_keyboard": buttons}

    return dispatch_push_notification(
        category="published",
        title=heading,
        message=f"Episode '{title}' was successfully published to YouTube Shorts, TikTok, and Instagram Reels.",
        deep_link=deep_link,
        user_id=user_id,
        metadata={
            "episode_id": episode_id,
            "title": title,
            "youtube_url": youtube_url,
            "tiktok_url": tiktok_url,
            "instagram_url": instagram_url,
        },
        telegram_html=tg_html,
        reply_markup=markup,
    )
