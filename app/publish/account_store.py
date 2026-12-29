"""
Encrypted social publishing accounts in Postgres (Settings UI).

Clients manage tokens here without server .env access.
Falls back to legacy .env values when no DB row exists (bootstrap / offline).
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List, Optional

from app.access import studio_owner_id
from app.auth.security import decrypt_secret, encrypt_secret, mask_secret
from app.config import config
from app.db import get_conn, is_postgres

logger = logging.getLogger("app.publish.account_store")

PLATFORMS = ("youtube", "tiktok", "instagram", "shopify")


def _enc(value: str) -> str:
    raw = (value or "").strip()
    return encrypt_secret(raw) if raw else ""


def _dec(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    try:
        return decrypt_secret(raw) or ""
    except Exception:
        return ""


def _row_public(row: Dict[str, Any], *, include_secrets: bool = False) -> Dict[str, Any]:
    access = _dec(row.get("access_token_enc") or "")
    refresh = _dec(row.get("refresh_token_enc") or "")
    client_id = _dec(row.get("client_id_enc") or "")
    client_secret = _dec(row.get("client_secret_enc") or "")
    meta = row.get("metadata") or {}
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except Exception:
            meta = {}
    out: Dict[str, Any] = {
        "id": row.get("id"),
        "user_id": row.get("user_id"),
        "platform": row.get("platform"),
        "account_label": row.get("account_label") or "",
        "external_user_id": row.get("external_user_id") or "",
        "username": row.get("username") or "",
        "scopes": row.get("scopes") or "",
        "redirect_uri": row.get("redirect_uri") or "",
        "metadata": meta if isinstance(meta, dict) else {},
        "is_active": bool(row.get("is_active")),
        "connected": bool(row.get("connected")),
        "has_access_token": bool(access),
        "has_refresh_token": bool(refresh),
        "has_client_id": bool(client_id),
        "has_client_secret": bool(client_secret),
        "access_token_masked": mask_secret(access) if access else "",
        "updated_at": str(row.get("updated_at") or ""),
    }
    if include_secrets:
        out.update(
            {
                "access_token": access,
                "refresh_token": refresh,
                "client_id": client_id,
                "client_secret": client_secret,
            }
        )
    return out


def list_accounts(
    user_id: Optional[int],
    *,
    platform: Optional[str] = None,
) -> List[Dict[str, Any]]:
    if not is_postgres() or not user_id:
        return []
    user_id = studio_owner_id(user_id)
    try:
        with get_conn() as conn:
            if platform:
                rows = conn.execute(
                    """
                    SELECT * FROM social_accounts
                    WHERE user_id = ? AND platform = ?
                    ORDER BY is_active DESC, updated_at DESC, id DESC
                    """,
                    (int(user_id), platform),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM social_accounts
                    WHERE user_id = ?
                    ORDER BY platform ASC, is_active DESC, updated_at DESC, id DESC
                    """,
                    (int(user_id),),
                ).fetchall()
        return [_row_public(dict(r)) for r in rows]
    except Exception as exc:
        logger.warning("list_accounts failed: %s", exc)
        return []


def get_account(account_id: int, user_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    if not is_postgres():
        return None
    user_id = studio_owner_id(user_id)
    try:
        with get_conn() as conn:
            if user_id:
                row = conn.execute(
                    "SELECT * FROM social_accounts WHERE id = ? AND user_id = ?",
                    (int(account_id), int(user_id)),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM social_accounts WHERE id = ?",
                    (int(account_id),),
                ).fetchone()
        return _row_public(dict(row), include_secrets=True) if row else None
    except Exception as exc:
        logger.warning("get_account failed: %s", exc)
        return None


def get_active_account(
    platform: str,
    *,
    user_id: Optional[int] = None,
    include_secrets: bool = True,
) -> Optional[Dict[str, Any]]:
    """Return the active connected account for a platform (DB first)."""
    platform = (platform or "").strip().lower()
    if platform not in PLATFORMS or not is_postgres():
        return None
    user_id = studio_owner_id(user_id)
    try:
        with get_conn() as conn:
            if user_id:
                row = conn.execute(
                    """
                    SELECT * FROM social_accounts
                    WHERE user_id = ? AND platform = ? AND is_active = TRUE AND connected = TRUE
                    ORDER BY updated_at DESC
                    LIMIT 1
                    """,
                    (int(user_id), platform),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM social_accounts
                    WHERE platform = ? AND is_active = TRUE AND connected = TRUE
                    ORDER BY updated_at DESC
                    LIMIT 1
                    """,
                    (platform,),
                ).fetchone()
            if not row and user_id:
                # Fall back to any connected row for that user/platform
                row = conn.execute(
                    """
                    SELECT * FROM social_accounts
                    WHERE user_id = ? AND platform = ? AND connected = TRUE
                    ORDER BY is_active DESC, updated_at DESC
                    LIMIT 1
                    """,
                    (int(user_id), platform),
                ).fetchone()
        return _row_public(dict(row), include_secrets=include_secrets) if row else None
    except Exception as exc:
        logger.warning("get_active_account failed: %s", exc)
        return None


def set_active(account_id: int, user_id: int) -> Optional[Dict[str, Any]]:
    if not is_postgres():
        raise RuntimeError("Database is not configured.")
    user_id = studio_owner_id(user_id)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM social_accounts WHERE id = ? AND user_id = ?",
            (int(account_id), int(user_id)),
        ).fetchone()
        if not row:
            raise ValueError("Account not found.")
        platform = row["platform"]
        conn.execute(
            """
            UPDATE social_accounts
            SET is_active = FALSE, updated_at = NOW()
            WHERE user_id = ? AND platform = ?
            """,
            (int(user_id), platform),
        )
        conn.execute(
            """
            UPDATE social_accounts
            SET is_active = TRUE, connected = TRUE, updated_at = NOW()
            WHERE id = ? AND user_id = ?
            """,
            (int(account_id), int(user_id)),
        )
        conn.commit()
        fresh = conn.execute(
            "SELECT * FROM social_accounts WHERE id = ?",
            (int(account_id),),
        ).fetchone()
    acct = _row_public(dict(fresh), include_secrets=True) if fresh else None
    if acct:
        apply_account_to_runtime(acct)
    return acct


def disconnect_account(account_id: int, user_id: int) -> None:
    if not is_postgres():
        raise RuntimeError("Database is not configured.")
    user_id = studio_owner_id(user_id)
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE social_accounts
            SET connected = FALSE, is_active = FALSE, updated_at = NOW()
            WHERE id = ? AND user_id = ?
            """,
            (int(account_id), int(user_id)),
        )
        conn.commit()


def clear_instagram_tokens() -> None:
    """Drop every stored Instagram access token. The Meta app credentials stay."""
    if not is_postgres():
        return
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE social_accounts
            SET access_token_enc = '', refresh_token_enc = '',
                connected = FALSE, is_active = FALSE, updated_at = NOW()
            WHERE platform = 'instagram'
            """
        )
        conn.commit()


def stored_instagram_app_credentials() -> Dict[str, str]:
    """Meta app ID and secret saved on an Instagram row, connected or not."""
    if not is_postgres():
        return {}
    try:
        with get_conn() as conn:
            row = conn.execute(
                """
                SELECT client_id_enc, client_secret_enc FROM social_accounts
                WHERE platform = 'instagram' AND client_id_enc <> '' AND client_secret_enc <> ''
                ORDER BY is_active DESC, updated_at DESC, id DESC
                LIMIT 1
                """
            ).fetchone()
    except Exception as exc:
        logger.warning("stored_instagram_app_credentials failed: %s", exc)
        return {}
    if not row:
        return {}
    return {"app_id": _dec(row["client_id_enc"]), "app_secret": _dec(row["client_secret_enc"])}


def delete_account(account_id: int, user_id: int) -> None:
    if not is_postgres():
        raise RuntimeError("Database is not configured.")
    user_id = studio_owner_id(user_id)
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM social_accounts WHERE id = ? AND user_id = ?",
            (int(account_id), int(user_id)),
        )
        conn.commit()


def upsert_account(
    *,
    user_id: int,
    platform: str,
    username: str = "",
    external_user_id: str = "",
    account_label: str = "",
    access_token: str = "",
    refresh_token: str = "",
    client_id: str = "",
    client_secret: str = "",
    scopes: str = "",
    redirect_uri: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    connected: bool = True,
    make_active: bool = True,
    account_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Create or update a social account; encrypts secrets with Fernet."""
    platform = (platform or "").strip().lower()
    if platform not in PLATFORMS:
        raise ValueError(f"Unsupported platform: {platform}")
    if not is_postgres():
        raise RuntimeError("Database is not configured. Set DATABASE_URL to store credentials.")

    user_id = studio_owner_id(user_id)
    username = (username or "").strip().lstrip("@")
    external_user_id = (external_user_id or "").strip()
    account_label = (account_label or username or platform).strip()
    meta_json = json.dumps(metadata or {})

    with get_conn() as conn:
        existing = None
        if account_id:
            existing = conn.execute(
                "SELECT * FROM social_accounts WHERE id = ? AND user_id = ?",
                (int(account_id), int(user_id)),
            ).fetchone()
        elif external_user_id:
            existing = conn.execute(
                """
                SELECT * FROM social_accounts
                WHERE user_id = ? AND platform = ? AND external_user_id = ?
                """,
                (int(user_id), platform, external_user_id),
            ).fetchone()

        if make_active:
            conn.execute(
                """
                UPDATE social_accounts
                SET is_active = FALSE, updated_at = NOW()
                WHERE user_id = ? AND platform = ?
                """,
                (int(user_id), platform),
            )

        if existing:
            eid = int(existing["id"])
            # Keep previous secrets when new fields are blank
            access_enc = (
                _enc(access_token)
                if (access_token or "").strip()
                else (existing.get("access_token_enc") or "")
            )
            refresh_enc = (
                _enc(refresh_token)
                if (refresh_token or "").strip()
                else (existing.get("refresh_token_enc") or "")
            )
            client_id_enc = (
                _enc(client_id)
                if (client_id or "").strip()
                else (existing.get("client_id_enc") or "")
            )
            client_secret_enc = (
                _enc(client_secret)
                if (client_secret or "").strip()
                else (existing.get("client_secret_enc") or "")
            )
            conn.execute(
                """
                UPDATE social_accounts SET
                    account_label = ?,
                    external_user_id = COALESCE(NULLIF(?, ''), external_user_id),
                    username = COALESCE(NULLIF(?, ''), username),
                    client_id_enc = ?,
                    client_secret_enc = ?,
                    access_token_enc = ?,
                    refresh_token_enc = ?,
                    scopes = COALESCE(NULLIF(?, ''), scopes),
                    redirect_uri = COALESCE(NULLIF(?, ''), redirect_uri),
                    metadata = CAST(? AS jsonb),
                    is_active = ?,
                    connected = ?,
                    updated_at = NOW()
                WHERE id = ? AND user_id = ?
                """,
                (
                    account_label or existing.get("account_label") or platform,
                    external_user_id,
                    username,
                    client_id_enc,
                    client_secret_enc,
                    access_enc,
                    refresh_enc,
                    scopes,
                    redirect_uri,
                    meta_json,
                    bool(make_active),
                    bool(connected),
                    eid,
                    int(user_id),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM social_accounts WHERE id = ?", (eid,)).fetchone()
        else:
            if platform == "instagram" and not (access_token or "").strip():
                raise ValueError("Instagram access token is required.")
            if platform == "instagram" and not external_user_id:
                raise ValueError("Instagram user id is required.")
            cur = conn.execute(
                """
                INSERT INTO social_accounts (
                    user_id, platform, account_label, external_user_id, username,
                    client_id_enc, client_secret_enc, access_token_enc, refresh_token_enc,
                    scopes, redirect_uri, metadata, is_active, connected, created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, CAST(? AS jsonb), ?, ?, NOW(), NOW()
                )
                RETURNING id
                """,
                (
                    int(user_id),
                    platform,
                    account_label,
                    external_user_id,
                    username,
                    _enc(client_id),
                    _enc(client_secret),
                    _enc(access_token),
                    _enc(refresh_token),
                    scopes or "",
                    redirect_uri or "",
                    meta_json,
                    bool(make_active),
                    bool(connected),
                ),
            )
            new_id = cur.fetchone()
            conn.commit()
            rid = int(new_id["id"] if isinstance(new_id, dict) else new_id[0])
            row = conn.execute("SELECT * FROM social_accounts WHERE id = ?", (rid,)).fetchone()

    acct = _row_public(dict(row), include_secrets=True)
    if make_active and connected:
        apply_account_to_runtime(acct)
    return acct


def apply_account_to_runtime(acct: Dict[str, Any]) -> None:
    """Push active account secrets into process config for publish engines."""
    platform = (acct.get("platform") or "").strip().lower()
    if platform == "instagram":
        if acct.get("access_token"):
            config.instagram_access_token = acct["access_token"]
            os.environ["INSTAGRAM_ACCESS_TOKEN"] = acct["access_token"]
        if acct.get("external_user_id"):
            config.instagram_user_id = acct["external_user_id"]
            os.environ["INSTAGRAM_USER_ID"] = acct["external_user_id"]
        if acct.get("username"):
            config.instagram_account_username = acct["username"]
            os.environ["INSTAGRAM_ACCOUNT_USERNAME"] = acct["username"]
        if acct.get("client_id"):
            config.instagram_app_id = acct["client_id"]
            os.environ["INSTAGRAM_APP_ID"] = acct["client_id"]
        if acct.get("client_secret"):
            config.instagram_app_secret = acct["client_secret"]
            os.environ["INSTAGRAM_APP_SECRET"] = acct["client_secret"]
        config.instagram_publish_connected = "1" if acct.get("connected") else ""
        os.environ["INSTAGRAM_PUBLISH_CONNECTED"] = config.instagram_publish_connected
    elif platform == "youtube":
        if acct.get("refresh_token"):
            config.youtube_publish_refresh_token = acct["refresh_token"]
            os.environ["YOUTUBE_PUBLISH_REFRESH_TOKEN"] = acct["refresh_token"]
        if acct.get("access_token"):
            os.environ["YOUTUBE_PUBLISH_ACCESS_TOKEN"] = acct["access_token"]
        if acct.get("client_id"):
            config.youtube_publish_client_id = acct["client_id"]
        if acct.get("client_secret"):
            config.youtube_publish_client_secret = acct["client_secret"]
        if acct.get("username"):
            config.youtube_channel_handle = acct["username"]
            os.environ["YOUTUBE_CHANNEL_HANDLE"] = acct["username"]
    elif platform == "tiktok":
        if acct.get("access_token"):
            config.tiktok_access_token = acct["access_token"]
            os.environ["TIKTOK_ACCESS_TOKEN"] = acct["access_token"]
        if acct.get("refresh_token"):
            config.tiktok_refresh_token = acct["refresh_token"]
            os.environ["TIKTOK_REFRESH_TOKEN"] = acct["refresh_token"]
        if acct.get("external_user_id"):
            config.tiktok_open_id = acct["external_user_id"]
            os.environ["TIKTOK_OPEN_ID"] = acct["external_user_id"]
        if acct.get("username"):
            config.tiktok_username = acct["username"]
            os.environ["TIKTOK_USERNAME"] = acct["username"]
        # App client key/secret stay on the current .env values. A saved
        # account can still hold an older sandbox app and must not replace them.


def bootstrap_from_env(user_id: int) -> List[str]:
    """
    One-time import of legacy .env publish credentials into social_accounts
    when the user has no rows yet for that platform.
    """
    imported: List[str] = []
    if not is_postgres() or not user_id:
        return imported

    existing = {a["platform"] for a in list_accounts(user_id)}

    # Instagram
    if "instagram" not in existing:
        token = (getattr(config, "instagram_access_token", None) or os.getenv("INSTAGRAM_ACCESS_TOKEN") or "").strip()
        uid = (getattr(config, "instagram_user_id", None) or os.getenv("INSTAGRAM_USER_ID") or "").strip()
        flag = (getattr(config, "instagram_publish_connected", "") or "").strip().lower()
        if token and uid and flag in {"1", "true", "yes", "on", "connected"}:
            try:
                upsert_account(
                    user_id=user_id,
                    platform="instagram",
                    username=(config.instagram_account_username or os.getenv("INSTAGRAM_ACCOUNT_USERNAME") or ""),
                    external_user_id=uid,
                    account_label="Instagram (from .env)",
                    access_token=token,
                    client_id=(config.instagram_app_id or os.getenv("INSTAGRAM_APP_ID") or ""),
                    client_secret=(config.instagram_app_secret or os.getenv("INSTAGRAM_APP_SECRET") or ""),
                    redirect_uri=(config.instagram_redirect_uri or ""),
                    connected=True,
                    make_active=True,
                )
                imported.append("instagram")
            except Exception as exc:
                logger.warning("bootstrap instagram failed: %s", exc)

    # YouTube
    if "youtube" not in existing:
        refresh = (config.youtube_publish_refresh_token or os.getenv("YOUTUBE_PUBLISH_REFRESH_TOKEN") or "").strip()
        if refresh:
            try:
                upsert_account(
                    user_id=user_id,
                    platform="youtube",
                    username=(config.youtube_channel_handle or os.getenv("YOUTUBE_CHANNEL_HANDLE") or ""),
                    account_label="YouTube (from .env)",
                    refresh_token=refresh,
                    access_token=(os.getenv("YOUTUBE_PUBLISH_ACCESS_TOKEN") or ""),
                    client_id=(config.youtube_publish_client_id or os.getenv("YOUTUBE_PUBLISH_CLIENT_ID") or ""),
                    client_secret=(config.youtube_publish_client_secret or os.getenv("YOUTUBE_PUBLISH_CLIENT_SECRET") or ""),
                    scopes=(config.youtube_publish_scopes or ""),
                    redirect_uri=(config.youtube_publish_redirect_uri or ""),
                    connected=True,
                    make_active=True,
                )
                imported.append("youtube")
            except Exception as exc:
                logger.warning("bootstrap youtube failed: %s", exc)

    # TikTok
    if "tiktok" not in existing:
        access = (config.tiktok_access_token or os.getenv("TIKTOK_ACCESS_TOKEN") or "").strip()
        open_id = (config.tiktok_open_id or os.getenv("TIKTOK_OPEN_ID") or "").strip()
        if access and open_id:
            try:
                upsert_account(
                    user_id=user_id,
                    platform="tiktok",
                    username=(config.tiktok_username or os.getenv("TIKTOK_USERNAME") or ""),
                    external_user_id=open_id,
                    account_label="TikTok (from .env)",
                    access_token=access,
                    refresh_token=(config.tiktok_refresh_token or os.getenv("TIKTOK_REFRESH_TOKEN") or ""),
                    client_id=(config.tiktok_client_key or os.getenv("TIKTOK_CLIENT_KEY") or ""),
                    client_secret=(config.tiktok_client_secret or os.getenv("TIKTOK_CLIENT_SECRET") or ""),
                    scopes=(config.tiktok_scopes or ""),
                    redirect_uri=(config.tiktok_redirect_uri or ""),
                    connected=True,
                    make_active=True,
                )
                imported.append("tiktok")
            except Exception as exc:
                logger.warning("bootstrap tiktok failed: %s", exc)

    return imported


def record_publish_job(
    *,
    episode_id: str,
    platform: str,
    status: str,
    user_id: Optional[int] = None,
    social_account_id: Optional[int] = None,
    external_media_id: str = "",
    external_url: str = "",
    error_message: str = "",
    result: Optional[Dict[str, Any]] = None,
) -> None:
    """Best-effort insert into publish_jobs (ignored if table/DB unavailable)."""
    if not is_postgres():
        return
    from app.studio.episode_db import platform_for_channel

    channel = str(platform or "").strip().lower()
    platform = platform_for_channel(channel)
    stored_result = dict(result or {})
    stored_result.setdefault("channel", channel)
    if str(stored_result.get("status") or "") == str(status or "")[:32]:
        stored_result.pop("status", None)
    if str(stored_result.get("platform") or "") == platform:
        stored_result.pop("platform", None)
    if str(stored_result.get("channel") or "") == platform:
        stored_result.pop("channel", None)
    try:
        with get_conn() as conn:
            if social_account_id is None and user_id:
                account = conn.execute(
                    """
                    SELECT id FROM social_accounts
                    WHERE user_id = ? AND platform = ? AND is_active = TRUE
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (int(user_id), platform),
                ).fetchone()
                if account:
                    social_account_id = int(account["id"])
            if not conn.execute("SELECT id FROM episodes WHERE id = ?", (str(episode_id or ""),)).fetchone():
                return
            conn.execute(
                """
                INSERT INTO publish_jobs (
                    episode_id, user_id, platform, social_account_id, status,
                    external_media_id, external_url, error_message, result,
                    created_at, published_at
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, CAST(? AS jsonb),
                    NOW(), CASE WHEN ? = 'published' THEN NOW() ELSE NULL END
                )
                """,
                (
                    str(episode_id or ""),
                    int(user_id) if user_id else None,
                    platform,
                    int(social_account_id) if social_account_id else None,
                    status,
                    external_media_id or "",
                    external_url or "",
                    error_message or "",
                    json.dumps(stored_result, default=str),
                    status,
                ),
            )
            conn.commit()
    except Exception as exc:
        logger.debug("record_publish_job skipped: %s", exc)


def social_accounts_status(user_id: Optional[int]) -> Dict[str, Any]:
    """Public status blob for Settings / Gate 4."""
    accounts = list_accounts(user_id) if user_id else []
    by_platform: Dict[str, List[Dict[str, Any]]] = {p: [] for p in PLATFORMS}
    for a in accounts:
        by_platform.setdefault(a["platform"], []).append(a)

    def _active(platform: str) -> Optional[Dict[str, Any]]:
        rows = by_platform.get(platform) or []
        for r in rows:
            if r.get("is_active") and r.get("connected"):
                return r
        for r in rows:
            if r.get("connected"):
                return r
        return None

    out: Dict[str, Any] = {}
    for platform in PLATFORMS:
        active = _active(platform)
        out[platform] = {
            "connected": bool(active and active.get("connected")),
            "accounts": by_platform.get(platform) or [],
            "active": active,
            "username": (active or {}).get("username") or None,
            "db_backed": bool(by_platform.get(platform)),
        }
    return out
