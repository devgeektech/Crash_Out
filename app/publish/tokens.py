"""Persist OAuth tokens into .env + in-memory config."""
from __future__ import annotations

from typing import Optional

from dotenv import set_key

from app.config import ENV_PATH, config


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
    """Mark Instagram connected after SUAT verify (Settings Connect)."""
    import os

    flag = "1" if connected else ""
    config.instagram_publish_connected = flag
    os.environ["INSTAGRAM_PUBLISH_CONNECTED"] = flag
    if connected:
        set_key(ENV_PATH, "INSTAGRAM_PUBLISH_CONNECTED", "1")
    else:
        _clear_env_key("INSTAGRAM_PUBLISH_CONNECTED")


def clear_instagram_connection(*, user_id: Optional[int] = None) -> None:
    """
    Disconnect Instagram in Settings / Gate 4.
    Prefers DB social_accounts (active row); also clears legacy .env flag.
    """
    import os

    if user_id:
        try:
            from app.publish.account_store import disconnect_account, get_active_account

            active = get_active_account("instagram", user_id=int(user_id), include_secrets=False)
            if active and active.get("id"):
                disconnect_account(int(active["id"]), int(user_id))
        except Exception:
            pass

    config.instagram_publish_connected = ""
    os.environ["INSTAGRAM_PUBLISH_CONNECTED"] = ""
    _clear_env_key("INSTAGRAM_PUBLISH_CONNECTED")


def connect_instagram_from_env(*, user_id: Optional[int] = None) -> dict:
    """
    Verify Meta SUAT (DB active account or .env), mark connected.
    Raises RuntimeError when credentials missing or Graph verify fails.
    """
    from app.publish.instagram import instagram_credentials_ready, verify_instagram_connection

    if user_id:
        try:
            from app.publish.account_store import (
                apply_account_to_runtime,
                get_active_account,
                list_accounts,
                set_active,
            )

            accounts = list_accounts(int(user_id), platform="instagram")
            if accounts:
                # Prefer active; else first with token
                target = next((a for a in accounts if a.get("is_active")), None) or accounts[0]
                set_active(int(target["id"]), int(user_id))
                full = get_active_account("instagram", user_id=int(user_id), include_secrets=True)
                if full:
                    apply_account_to_runtime(full)
        except Exception:
            pass

    if not instagram_credentials_ready(require_token=True):
        raise RuntimeError(
            "Add Instagram credentials in Settings (App ID, App Secret, Access Token, User ID) "
            "or set INSTAGRAM_* in .env."
        )
    profile = verify_instagram_connection()
    username = str(profile.get("username") or "").strip().lstrip("@")
    if username:
        config.instagram_account_username = username
        set_key(ENV_PATH, "INSTAGRAM_ACCOUNT_USERNAME", username)
        if user_id:
            try:
                from app.publish.account_store import get_active_account, upsert_account

                active = get_active_account("instagram", user_id=int(user_id), include_secrets=True)
                if active:
                    upsert_account(
                        user_id=int(user_id),
                        platform="instagram",
                        account_id=int(active["id"]),
                        username=username,
                        external_user_id=active.get("external_user_id") or config.instagram_user_id,
                        access_token=active.get("access_token") or config.instagram_access_token,
                        client_id=active.get("client_id") or config.instagram_app_id,
                        client_secret=active.get("client_secret") or config.instagram_app_secret,
                        connected=True,
                        make_active=True,
                    )
            except Exception:
                pass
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
    """Connected when Settings flag is set and a usable SUAT is available."""
    if not _truthy_flag(getattr(config, "instagram_publish_connected", "") or ""):
        return False
    try:
        from app.publish.instagram import instagram_credentials_ready

        return instagram_credentials_ready(require_token=True)
    except Exception:
        return False


def shopify_is_connected() -> bool:
    return _truthy_flag(getattr(config, "shopify_publish_connected", "") or "")
