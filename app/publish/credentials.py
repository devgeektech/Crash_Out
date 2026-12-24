"""
Gate 4 publishing credential checks.

YouTube OAuth web client defaults live in app.publish.youtube.
Channel owner tokens (YOUTUBE_PUBLISH_REFRESH_TOKEN, TIKTOK_ACCESS_TOKEN)
are filled after consent. Never store platform account passwords — OAuth only.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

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


def _instagram_form_defaults(user_id: Optional[int], ig_status: Dict[str, Any]) -> Dict[str, Any]:
    """
    Prefill Settings Instagram form: App ID in clear (editable), App Secret masked.
    Blank secret on save keeps the existing encrypted value.
    """
    from app.auth.security import mask_secret

    app_id = (config.instagram_app_id or "").strip()
    app_secret = (config.instagram_app_secret or "").strip()
    user_ig = (config.instagram_user_id or "").strip()
    username = (config.instagram_account_username or "").strip()
    has_token = bool((config.instagram_access_token or "").strip())

    try:
        from app.publish.account_store import get_active_account

        if user_id:
            active = get_active_account("instagram", user_id=int(user_id), include_secrets=True)
            if active:
                app_id = (active.get("client_id") or app_id or "").strip()
                app_secret = (active.get("client_secret") or app_secret or "").strip()
                user_ig = (active.get("external_user_id") or user_ig or "").strip()
                username = (active.get("username") or username or "").strip()
                has_token = bool(active.get("access_token") or has_token)
    except Exception:
        pass

    # Fallback: first DB account if nothing active yet
    if not app_id:
        for acct in ig_status.get("accounts") or []:
            # public rows lack secrets; still prefer username/id for form
            user_ig = user_ig or (acct.get("external_user_id") or "")
            username = username or (acct.get("username") or "")
            break

    return {
        "form_app_id": app_id,
        "form_app_secret_masked": mask_secret(app_secret) if app_secret else "",
        "form_has_app_secret": bool(app_secret),
        "form_user_id": user_ig,
        "form_username": username,
        "form_has_access_token": has_token,
        "form_access_token_masked": "••••saved" if has_token else "",
    }


def publishing_credentials_status(user_id: Optional[int] = None) -> Dict[str, Any]:
    """Public status for Settings / Gate 4 (no secret values)."""
    from app.publish.tokens import instagram_is_connected, shopify_is_connected

    yt_connected = youtube_publish_credentials_ready(require_refresh_token=True)
    tt_connected = tiktok_credentials_ready(require_access_token=True)
    ig_client = instagram_credentials_ready(require_token=False)
    ig_token = instagram_credentials_ready(require_token=True)
    ig_connected = instagram_is_connected()
    try:
        from app.merch.store import get_connections

        merch_conn = get_connections()
        shop_connected = bool(merch_conn.get("shopify_connected") and merch_conn.get("printify_connected"))
    except Exception:
        merch_conn = {}
        shop_connected = shopify_is_connected()

    db_status: Dict[str, Any] = {}
    try:
        from app.publish.account_store import social_accounts_status

        db_status = social_accounts_status(user_id) if user_id else {}
    except Exception:
        db_status = {}

    def _merge(platform: str, base: Dict[str, Any]) -> Dict[str, Any]:
        extra = db_status.get(platform) or {}
        # YouTube / TikTok: runtime tokens are source of truth. A stale DB
        # "connected" row must not keep the Settings pill Connected after Disconnect.
        if platform in ("youtube", "tiktok"):
            if base.get("connected") and extra.get("connected"):
                base["oauth_complete"] = True
            elif not base.get("connected"):
                base["oauth_complete"] = False
        elif platform != "shopify" and extra.get("connected"):
            base["connected"] = True
            base["oauth_complete"] = True
        if extra.get("username"):
            base["account_username"] = extra.get("username")
        base["accounts"] = extra.get("accounts") or []
        base["db_backed"] = bool(extra.get("db_backed"))
        return base

    return {
        "youtube": _merge(
            "youtube",
            {
                "connected": yt_connected,
                "client_configured": youtube_publish_credentials_ready(require_refresh_token=False),
                "oauth_complete": yt_connected,
                "account_email": (config.youtube_publish_account_email or "").strip() or None,
                "client_secrets_file_present": False,
                "scopes": (config.youtube_publish_scopes or "").strip(),
            },
        ),
        "tiktok": _merge(
            "tiktok",
            {
                "connected": tt_connected,
                "client_configured": tiktok_credentials_ready(require_access_token=False),
                "oauth_complete": tt_connected,
                "redirect_uri": (config.tiktok_redirect_uri or "").strip() or None,
                "scopes": (config.tiktok_scopes or "").strip(),
            },
        ),
        "instagram": _merge(
            "instagram",
            {
                "connected": ig_connected or bool((db_status.get("instagram") or {}).get("connected")),
                "client_configured": ig_client and ig_token,
                "oauth_complete": ig_connected,
                "stub": False,
                "account_username": (config.instagram_account_username or "").strip() or None,
                "redirect_uri": (config.instagram_redirect_uri or "").strip() or None,
                **_instagram_form_defaults(user_id, db_status.get("instagram") or {}),
            },
        ),
        "shopify": _merge(
            "shopify",
            {
                "connected": shop_connected,
                "client_configured": bool(
                    merch_conn.get("has_shopify_client_id") and merch_conn.get("has_printify_token")
                ),
                "oauth_complete": shop_connected,
                "stub": False,
                "shopify_shop": merch_conn.get("shopify_shop") or "",
                "shopify_store_domain": merch_conn.get("shopify_store_domain") or "",
                "printify_shop_id": merch_conn.get("printify_shop_id") or "",
                "shop_name": merch_conn.get("shop_name") or "",
                "last_error": merch_conn.get("last_error") or "",
                "has_shopify_client_id": bool(merch_conn.get("has_shopify_client_id")),
                "has_shopify_client_secret": bool(merch_conn.get("has_shopify_client_secret")),
                "has_printify_token": bool(merch_conn.get("has_printify_token")),
            },
        ),
    }
