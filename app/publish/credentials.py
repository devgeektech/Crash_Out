"""
Gate 4 publishing credential checks.

YouTube OAuth web client defaults live in app.publish.youtube.
Channel owner tokens (YOUTUBE_PUBLISH_REFRESH_TOKEN, TIKTOK_ACCESS_TOKEN)
are filled after consent. Never store platform account passwords — OAuth only.
"""
from __future__ import annotations

from typing import Any, Dict

from app.config import config


def _nonempty(*values: str) -> bool:
    return all(bool((v or "").strip()) for v in values)


def youtube_publish_credentials_ready(*, require_refresh_token: bool = False) -> bool:
    """True when YouTube OAuth client credentials are configured."""
    from app.publish.youtube import _client_pair

    cid, secret = _client_pair()
    client_ok = _nonempty(cid, secret)
    if require_refresh_token:
        return client_ok and _nonempty(config.youtube_publish_refresh_token)
    return client_ok


def tiktok_credentials_ready(*, require_access_token: bool = False) -> bool:
    """True when TikTok Content Posting client credentials are configured."""
    client_ok = _nonempty(config.tiktok_client_key, config.tiktok_client_secret)
    if require_access_token:
        return client_ok and _nonempty(config.tiktok_access_token, config.tiktok_open_id)
    return client_ok


def instagram_credentials_ready(*, require_token: bool = True) -> bool:
    """True when Meta Unified Login Instagram credentials are configured."""
    from app.publish.instagram import instagram_credentials_ready as _ig_ready

    return _ig_ready(require_token=require_token)


def publishing_credentials_status() -> Dict[str, Any]:
    """Public status for Settings / Gate 4 (no secret values)."""
    from app.publish.tokens import instagram_is_connected, shopify_is_connected

    yt_connected = youtube_publish_credentials_ready(require_refresh_token=True)
    tt_connected = tiktok_credentials_ready(require_access_token=True)
    ig_client = instagram_credentials_ready(require_token=False)
    ig_connected = instagram_is_connected()
    shop_connected = shopify_is_connected()
    return {
        "youtube": {
            "connected": yt_connected,
            "client_configured": youtube_publish_credentials_ready(require_refresh_token=False),
            "oauth_complete": yt_connected,
            "account_email": (config.youtube_publish_account_email or "").strip() or None,
            "client_secrets_file_present": False,
            "scopes": (config.youtube_publish_scopes or "").strip(),
        },
        "tiktok": {
            "connected": tt_connected,
            "client_configured": tiktok_credentials_ready(require_access_token=False),
            "oauth_complete": tt_connected,
            "redirect_uri": (config.tiktok_redirect_uri or "").strip() or None,
            "scopes": (config.tiktok_scopes or "").strip(),
        },
        "instagram": {
            "connected": ig_connected,
            "client_configured": ig_client,
            "oauth_complete": ig_connected,
            "stub": False,
            "account_username": (config.instagram_account_username or "").strip() or None,
            "redirect_uri": (config.instagram_redirect_uri or "").strip() or None,
        },
        "shopify": {
            "connected": shop_connected,
            "client_configured": True,
            "oauth_complete": shop_connected,
            "stub": True,
        },
    }
