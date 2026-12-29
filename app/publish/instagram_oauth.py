"""Instagram OAuth through Meta's Instagram API with Unified Login."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import requests

from app.config import config

logger = logging.getLogger("app.publish.instagram_oauth")

OAUTH_DIALOG = "https://www.facebook.com/dialog/oauth"
GRAPH_BASE = "https://graph.facebook.com/v27.0"
CALLBACK_PATH = "/oauth/instagram/callback"
STATE_TTL_SEC = 900

# "Instagram API (Unified Login)" configuration of the Crash Out Meta app. Not a secret.
KNOWN_CONFIG_IDS = {"1877136729970201": "1155736340715465"}

_RELAY_PREFIX = "local"
_RELAY_HOSTS = {"l": "localhost", "i": "127.0.0.1"}


class InstagramOAuthError(RuntimeError):
    """A connection failure that is safe to show to the user."""


def instagram_app_credentials() -> Tuple[str, str, str]:
    """Meta app ID, app secret and login configuration ID."""
    app_id = (config.instagram_app_id or os.getenv("INSTAGRAM_APP_ID", "")).strip()
    app_secret = (config.instagram_app_secret or os.getenv("INSTAGRAM_APP_SECRET", "")).strip()
    config_id = (config.instagram_config_id or os.getenv("INSTAGRAM_CONFIG_ID", "")).strip()
    if not (app_id and app_secret):
        from app.publish.account_store import stored_instagram_app_credentials

        stored = stored_instagram_app_credentials()
        if stored.get("app_id") and stored.get("app_secret") and app_id in ("", stored["app_id"]):
            app_id, app_secret = stored["app_id"], stored["app_secret"]
    return app_id, app_secret, config_id or KNOWN_CONFIG_IDS.get(app_id, "")


def instagram_oauth_ready() -> bool:
    return all(instagram_app_credentials())


def _relay_signature(payload: str, app_secret: str) -> str:
    return hmac.new(app_secret.encode(), f"ig-relay:{payload}".encode(), hashlib.sha256).hexdigest()[:32]


def new_instagram_state(local_host: str = "", local_port: int = 0) -> str:
    """OAuth state. A local server signs its own address into it for the local HTTPS listener."""
    nonce = secrets.token_urlsafe(24)
    code = next((k for k, v in _RELAY_HOSTS.items() if v == local_host), "")
    if not code:
        return nonce
    _, app_secret, _ = instagram_app_credentials()
    payload = ".".join((_RELAY_PREFIX, code, str(int(local_port or 80)), str(int(time.time()) + STATE_TTL_SEC), nonce))
    return f"{payload}.{_relay_signature(payload, app_secret)}"


def local_relay_target(state: Optional[str]) -> Optional[str]:
    """Loopback callback address carried by a valid, unexpired relay state."""
    parts = (state or "").split(".")
    if len(parts) != 6 or parts[0] != _RELAY_PREFIX:
        return None
    _, code, port, expires, _, signature = parts
    if code not in _RELAY_HOSTS or not (port.isascii() and port.isdigit() and expires.isascii() and expires.isdigit()):
        return None
    if not 0 < int(port) < 65536 or int(expires) < time.time():
        return None
    _, app_secret, _ = instagram_app_credentials()
    if not app_secret:
        return None
    expected = _relay_signature(".".join(parts[:5]), app_secret)
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        return None
    return f"http://{_RELAY_HOSTS[code]}:{int(port)}{CALLBACK_PATH}"


def build_instagram_auth_url(*, redirect_uri: str, state: str) -> str:
    app_id, app_secret, config_id = instagram_app_credentials()
    if not (app_id and app_secret and config_id):
        raise InstagramOAuthError(
            "Instagram is not set up. Add INSTAGRAM_APP_ID, INSTAGRAM_APP_SECRET and the login "
            "configuration ID (INSTAGRAM_CONFIG_ID) to .env."
        )
    params = {
        "client_id": app_id,
        "config_id": config_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "override_default_response_type": "true",
        # Always show the Instagram and Facebook login choices.
        "prompt": "login",
        "state": state,
    }
    return f"{OAUTH_DIALOG}?{urlencode(params)}"


def _graph_get(path: str, params: Dict[str, str], *, what: str) -> Dict[str, Any]:
    try:
        resp = requests.get(f"{GRAPH_BASE}/{path}", params=params, timeout=45)
    except requests.RequestException:
        # The original error can contain the request URL with secrets in it.
        raise InstagramOAuthError(f"Could not reach Meta to {what}. Try again.") from None
    try:
        data = resp.json() if resp.content else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    err = data.get("error") if isinstance(data.get("error"), dict) else {}
    if resp.status_code >= 400 or err:
        detail = str(err.get("message") or f"HTTP {resp.status_code}")
        raise InstagramOAuthError(f"Meta could not {what}: {detail}")
    return data


def exchange_instagram_code(code: str, *, redirect_uri: str) -> Dict[str, Any]:
    """Exchange the OAuth code and look up the Instagram accounts that were shared."""
    app_id, app_secret, _ = instagram_app_credentials()
    params = {"client_id": app_id, "client_secret": app_secret, "code": code}
    try:
        token_data = _graph_get(
            "oauth/access_token", {**params, "redirect_uri": redirect_uri}, what="issue an access token"
        )
    except InstagramOAuthError as exc:
        # Meta's Unified Login guide documents this exchange without redirect_uri.
        if "redirect_uri" not in str(exc).lower():
            raise
        token_data = _graph_get("oauth/access_token", params, what="issue an access token")
    token = str(token_data.get("access_token") or "").strip()
    if not token:
        raise InstagramOAuthError("Meta did not return an access token. Connect again.")

    shared = _graph_get(
        "me/assigned_instagram_accounts",
        {"fields": "id,username", "limit": "100", "access_token": token},
        what="list the shared Instagram accounts",
    )
    accounts: List[Dict[str, str]] = [
        {"id": str(row["id"]), "username": str(row.get("username") or "").lstrip("@")}
        for row in shared.get("data") or []
        if isinstance(row, dict) and row.get("id")
    ]
    if not accounts:
        raise InstagramOAuthError(
            "No Instagram account was shared. Connect again and select an Instagram professional account."
        )

    scopes: List[str] = []
    try:
        info = _graph_get(
            "debug_token",
            {"input_token": token, "access_token": f"{app_id}|{app_secret}"},
            what="check the granted permissions",
        ).get("data") or {}
        scopes = [str(s) for s in info.get("scopes") or []]
    except InstagramOAuthError:
        logger.info("Instagram permission check skipped")
    if scopes and "instagram_content_publish" not in scopes:
        raise InstagramOAuthError(
            "The instagram_content_publish permission was not granted. Add it to the Meta login "
            "configuration and connect again."
        )

    me: Dict[str, Any] = {}
    try:
        me = _graph_get("me", {"fields": "client_business_id", "access_token": token}, what="read the business ID")
    except InstagramOAuthError:
        logger.info("Instagram business ID lookup skipped")

    return {
        "access_token": token,
        "accounts": accounts,
        "app_id": app_id,
        "app_secret": app_secret,
        "scopes": ",".join(scopes),
        "system_user_id": str(me.get("id") or ""),
        "client_business_id": str(me.get("client_business_id") or ""),
    }
