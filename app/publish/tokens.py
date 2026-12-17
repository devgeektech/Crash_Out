"""Persist OAuth tokens into .env + in-memory config."""
from __future__ import annotations

from typing import Optional

from dotenv import set_key

from app.config import ENV_PATH, config


def _clear_env_key(key: str) -> None:
    set_key(ENV_PATH, key, "")


def save_youtube_refresh_token(refresh_token: str, *, access_token: Optional[str] = None) -> None:
    token = (refresh_token or "").strip()
    if not token:
        raise ValueError("Empty YouTube refresh token.")
    config.youtube_publish_refresh_token = token
    set_key(ENV_PATH, "YOUTUBE_PUBLISH_REFRESH_TOKEN", token)
    if access_token:
        set_key(ENV_PATH, "YOUTUBE_PUBLISH_ACCESS_TOKEN", access_token.strip())


def clear_youtube_tokens() -> None:
    """Drop YouTube channel OAuth tokens so Gate 4 shows Disconnected."""
    config.youtube_publish_refresh_token = ""
    _clear_env_key("YOUTUBE_PUBLISH_REFRESH_TOKEN")
    _clear_env_key("YOUTUBE_PUBLISH_ACCESS_TOKEN")


def save_tiktok_tokens(
    *,
    access_token: str,
    refresh_token: str = "",
    open_id: str = "",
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


def clear_tiktok_tokens() -> None:
    """Drop TikTok creator OAuth tokens so Gate 4 shows Disconnected."""
    config.tiktok_access_token = ""
    config.tiktok_refresh_token = ""
    config.tiktok_open_id = ""
    _clear_env_key("TIKTOK_ACCESS_TOKEN")
    _clear_env_key("TIKTOK_REFRESH_TOKEN")
    _clear_env_key("TIKTOK_OPEN_ID")


def _truthy_flag(value: str) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on", "connected"}


def set_instagram_connected(connected: bool = True) -> None:
    """Mark Instagram connected after SUAT verify (Settings Connect)."""
    flag = "1" if connected else ""
    config.instagram_publish_connected = flag
    if connected:
        set_key(ENV_PATH, "INSTAGRAM_PUBLISH_CONNECTED", "1")
    else:
        _clear_env_key("INSTAGRAM_PUBLISH_CONNECTED")


def clear_instagram_connection() -> None:
    """Disconnect Instagram for Gate 4 (keeps App ID/Secret/User ID; clears token + flag)."""
    config.instagram_access_token = ""
    config.instagram_publish_connected = ""
    _clear_env_key("INSTAGRAM_ACCESS_TOKEN")
    _clear_env_key("INSTAGRAM_PUBLISH_CONNECTED")


def connect_instagram_from_env() -> dict:
    """
    Verify Meta SUAT in .env, persist username if returned, set connected flag.
    Raises RuntimeError when credentials missing or Graph verify fails.
    """
    from app.publish.instagram import instagram_credentials_ready, verify_instagram_connection

    if not instagram_credentials_ready(require_token=True):
        raise RuntimeError(
            "Add INSTAGRAM_APP_ID, INSTAGRAM_APP_SECRET, INSTAGRAM_ACCESS_TOKEN, "
            "and INSTAGRAM_USER_ID to .env first."
        )
    profile = verify_instagram_connection()
    username = str(profile.get("username") or "").strip().lstrip("@")
    if username:
        config.instagram_account_username = username
        set_key(ENV_PATH, "INSTAGRAM_ACCOUNT_USERNAME", username)
    set_instagram_connected(True)
    return profile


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
    """Connected when SUAT + user id are present (auto) or Settings flag is set."""
    from app.publish.instagram import instagram_credentials_ready

    if instagram_credentials_ready(require_token=True):
        return True
    return _truthy_flag(getattr(config, "instagram_publish_connected", "") or "")


def shopify_is_connected() -> bool:
    return _truthy_flag(getattr(config, "shopify_publish_connected", "") or "")
