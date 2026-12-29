"""Persist OAuth tokens into .env + in-memory config."""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from dotenv import set_key

from app.config import ENV_PATH, config

logger = logging.getLogger("app.publish.tokens")


def _clear_env_key(key: str) -> None:
    set_key(ENV_PATH, key, "")


def save_youtube_refresh_token(
    refresh_token: str,
    *,
    access_token: Optional[str] = None,
    user_id: Optional[int] = None,
) -> None:
    token = (refresh_token or "").strip()
    if not token:
        raise ValueError("Empty YouTube refresh token.")
    config.youtube_publish_refresh_token = token
    set_key(ENV_PATH, "YOUTUBE_PUBLISH_REFRESH_TOKEN", token)
    if access_token:
        set_key(ENV_PATH, "YOUTUBE_PUBLISH_ACCESS_TOKEN", access_token.strip())
    if user_id:
        try:
            from app.publish.account_store import upsert_account

            upsert_account(
                user_id=int(user_id),
                platform="youtube",
                account_label="YouTube Shorts",
                username=(config.youtube_channel_handle or "").strip(),
                refresh_token=token,
                access_token=(access_token or "").strip(),
                client_id=(config.youtube_publish_client_id or "").strip(),
                client_secret=(config.youtube_publish_client_secret or "").strip(),
                scopes=(config.youtube_publish_scopes or "").strip(),
                redirect_uri=(config.youtube_publish_redirect_uri or "").strip(),
                connected=True,
                make_active=True,
            )
        except Exception:
            pass


def clear_youtube_tokens(*, user_id: Optional[int] = None) -> None:
    """Drop YouTube channel OAuth tokens so Settings / Gate 4 show Disconnected."""
    import os

    if user_id:
        try:
            from app.publish.account_store import disconnect_account, get_active_account, list_accounts

            active = get_active_account("youtube", user_id=int(user_id), include_secrets=False)
            if active and active.get("id"):
                disconnect_account(int(active["id"]), int(user_id))
            else:
                for row in list_accounts(int(user_id), platform="youtube") or []:
                    if row.get("id") and row.get("connected"):
                        disconnect_account(int(row["id"]), int(user_id))
        except Exception:
            pass
    config.youtube_publish_refresh_token = ""
    os.environ["YOUTUBE_PUBLISH_REFRESH_TOKEN"] = ""
    os.environ["YOUTUBE_PUBLISH_ACCESS_TOKEN"] = ""
    _clear_env_key("YOUTUBE_PUBLISH_REFRESH_TOKEN")
    _clear_env_key("YOUTUBE_PUBLISH_ACCESS_TOKEN")


def save_tiktok_tokens(
    *,
    access_token: str,
    refresh_token: str = "",
    open_id: str = "",
    user_id: Optional[int] = None,
) -> None:
    access = (access_token or "").strip()
    if not access:
        raise ValueError("Empty TikTok access token.")
    config.tiktok_access_token = access
    set_key(ENV_PATH, "TIKTOK_ACCESS_TOKEN", access)
    if refresh_token:
        config.tiktok_refresh_token = refresh_token.strip()
        set_key(ENV_PATH, "TIKTOK_REFRESH_TOKEN", refresh_token.strip())
    if open_id:
        config.tiktok_open_id = open_id.strip()
        set_key(ENV_PATH, "TIKTOK_OPEN_ID", open_id.strip())
    if user_id:
        try:
            from app.publish.account_store import upsert_account

            upsert_account(
                user_id=int(user_id),
                platform="tiktok",
                account_label="TikTok",
                username=(config.tiktok_username or "").strip(),
                external_user_id=(open_id or config.tiktok_open_id or "").strip(),
                access_token=access,
                refresh_token=(refresh_token or "").strip(),
                client_id=(config.tiktok_client_key or "").strip(),
                client_secret=(config.tiktok_client_secret or "").strip(),
                scopes=(config.tiktok_scopes or "").strip(),
                redirect_uri=(config.tiktok_redirect_uri or "").strip(),
                connected=True,
                make_active=True,
            )
        except Exception:
            pass


def clear_tiktok_tokens(*, user_id: Optional[int] = None) -> None:
    """Drop TikTok creator OAuth tokens so Settings / Gate 4 show Disconnected."""
    import os

    if user_id:
        try:
            from app.publish.account_store import disconnect_account, get_active_account, list_accounts

            active = get_active_account("tiktok", user_id=int(user_id), include_secrets=False)
            if active and active.get("id"):
                disconnect_account(int(active["id"]), int(user_id))
            else:
                for row in list_accounts(int(user_id), platform="tiktok") or []:
                    if row.get("id") and row.get("connected"):
                        disconnect_account(int(row["id"]), int(user_id))
        except Exception:
            pass
    config.tiktok_access_token = ""
    config.tiktok_refresh_token = ""
    config.tiktok_open_id = ""
    os.environ["TIKTOK_ACCESS_TOKEN"] = ""
    os.environ["TIKTOK_REFRESH_TOKEN"] = ""
    os.environ["TIKTOK_OPEN_ID"] = ""
    _clear_env_key("TIKTOK_ACCESS_TOKEN")
    _clear_env_key("TIKTOK_REFRESH_TOKEN")
    _clear_env_key("TIKTOK_OPEN_ID")


def _truthy_flag(value: str) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on", "connected"}


def set_instagram_connected(connected: bool = True) -> None:
    """Mark Instagram connected after OAuth (Settings Connect)."""
    flag = "1" if connected else ""
    config.instagram_publish_connected = flag
    os.environ["INSTAGRAM_PUBLISH_CONNECTED"] = flag
    if connected:
        set_key(ENV_PATH, "INSTAGRAM_PUBLISH_CONNECTED", "1")
    else:
        _clear_env_key("INSTAGRAM_PUBLISH_CONNECTED")


_INSTAGRAM_ACCOUNT_KEYS = (
    ("instagram_access_token", "INSTAGRAM_ACCESS_TOKEN"),
    ("instagram_user_id", "INSTAGRAM_USER_ID"),
    ("instagram_account_username", "INSTAGRAM_ACCOUNT_USERNAME"),
    ("instagram_system_user_id", "INSTAGRAM_SYSTEM_USER_ID"),
)


def _set_runtime(attr: str, key: str, value: str) -> None:
    setattr(config, attr, value)
    os.environ[key] = value


def _clear_instagram_env() -> None:
    for _, key in _INSTAGRAM_ACCOUNT_KEYS:
        _clear_env_key(key)


def _invalidate_social_metrics() -> None:
    try:
        from app.studio.analytics import _SOCIAL_CACHE

        _SOCIAL_CACHE["payload"] = None
    except Exception:
        pass


def clear_instagram_connection(*, user_id: Optional[int] = None) -> None:
    """Disconnect Instagram and remove its access token. The Meta app setup stays."""
    from app.publish.account_store import clear_instagram_tokens

    clear_instagram_tokens()
    for attr, key in _INSTAGRAM_ACCOUNT_KEYS:
        _set_runtime(attr, key, "")
    _clear_instagram_env()
    set_instagram_connected(False)
    _invalidate_social_metrics()


def save_instagram_connection(
    *,
    access_token: str,
    accounts: List[Dict[str, Any]],
    user_id: Optional[int],
    app_id: str,
    app_secret: str,
    redirect_uri: str = "",
    scopes: str = "",
    system_user_id: str = "",
    client_business_id: str = "",
) -> Dict[str, Any]:
    """
    Store the Instagram accounts shared through OAuth, encrypted in the database
    (or in .env when Postgres is unavailable). Returns the active account.
    """
    from app.db import is_postgres

    token = (access_token or "").strip()
    if not token or not accounts:
        raise ValueError("Instagram did not return an access token and account.")

    previous = (config.instagram_user_id or "").strip()
    active = next((a for a in accounts if a["id"] == previous), accounts[0])

    _set_runtime("instagram_app_id", "INSTAGRAM_APP_ID", app_id)
    _set_runtime("instagram_app_secret", "INSTAGRAM_APP_SECRET", app_secret)

    stored = False
    if user_id and is_postgres():
        from app.publish.account_store import clear_instagram_tokens, upsert_account

        try:
            clear_instagram_tokens()
            metadata = {
                "source": "oauth",
                "system_user_id": system_user_id,
                "client_business_id": client_business_id,
            }
            # Save the active account last so it ends up as the active row.
            for acct in [a for a in accounts if a is not active] + [active]:
                upsert_account(
                    user_id=int(user_id),
                    platform="instagram",
                    account_label=acct.get("username") or "Instagram",
                    username=acct.get("username") or "",
                    external_user_id=acct["id"],
                    access_token=token,
                    client_id=app_id,
                    client_secret=app_secret,
                    scopes=scopes,
                    redirect_uri=redirect_uri,
                    metadata=metadata,
                    connected=True,
                    make_active=acct is active,
                )
            stored = True
        except Exception as exc:
            logger.warning("Instagram token could not be stored in the database: %s", type(exc).__name__)
            try:
                clear_instagram_tokens()
            except Exception:
                pass

    values = (token, active["id"], (active.get("username") or "").lstrip("@"), system_user_id)
    for (attr, key), value in zip(_INSTAGRAM_ACCOUNT_KEYS, values):
        _set_runtime(attr, key, value)
        set_key(ENV_PATH, key, "" if stored else value)
    set_instagram_connected(True)
    _invalidate_social_metrics()
    return active


def set_shopify_connected(connected: bool = True) -> None:
    """Stub Shopify connection flag until Shopify OAuth is wired."""
    flag = "1" if connected else ""
    config.shopify_publish_connected = flag
    if connected:
        set_key(ENV_PATH, "SHOPIFY_PUBLISH_CONNECTED", "1")
    else:
        _clear_env_key("SHOPIFY_PUBLISH_CONNECTED")


def clear_shopify_connection() -> None:
    set_shopify_connected(False)


def instagram_is_connected() -> bool:
    """Connected when an OAuth connection is active and its token is available."""
    try:
        from app.publish.instagram import _hydrate_instagram_from_db, instagram_credentials_ready

        if not _truthy_flag(getattr(config, "instagram_publish_connected", "") or ""):
            _hydrate_instagram_from_db()
            if not _truthy_flag(getattr(config, "instagram_publish_connected", "") or ""):
                return False
        return instagram_credentials_ready(require_token=True)
    except Exception:
        return False


def shopify_is_connected() -> bool:
    return _truthy_flag(getattr(config, "shopify_publish_connected", "") or "")
