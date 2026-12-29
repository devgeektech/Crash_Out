"""TikTok Content Posting API — FILE_UPLOAD direct post (fallback: inbox upload)."""
from __future__ import annotations

import hashlib
import logging
import math
import os
import secrets
import string
import threading
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlencode, urlparse

import requests
from dotenv import dotenv_values

from app.config import ENV_PATH, config

logger = logging.getLogger("app.publish.tiktok")

TIKTOK_AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TIKTOK_TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
TIKTOK_API = "https://open.tiktokapis.com"
CREATOR_INFO_URL = f"{TIKTOK_API}/v2/post/publish/creator_info/query/"
DIRECT_INIT_URL = f"{TIKTOK_API}/v2/post/publish/video/init/"
INBOX_INIT_URL = f"{TIKTOK_API}/v2/post/publish/inbox/video/init/"
STATUS_URL = f"{TIKTOK_API}/v2/post/publish/status/fetch/"
PKCE_COOKIE = "tt_code_verifier"
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1"}


def _clean_env_value(value: Optional[str]) -> str:
    return (value or "").strip().strip("'\"")


def use_env_tiktok_app_credentials() -> None:
    """Keep the TikTok app key/secret on the current .env values.

    A previously connected account can leave an older sandbox client key in
    process memory. Connect must use the app credentials configured now.
    """
    values = dotenv_values(ENV_PATH)
    key = _clean_env_value(values.get("TIKTOK_CLIENT_KEY") or os.getenv("TIKTOK_CLIENT_KEY"))
    secret = _clean_env_value(values.get("TIKTOK_CLIENT_SECRET") or os.getenv("TIKTOK_CLIENT_SECRET"))
    scopes = _clean_env_value(values.get("TIKTOK_SCOPES"))
    if scopes:
        config.tiktok_scopes = scopes
        os.environ["TIKTOK_SCOPES"] = scopes
    if key:
        config.tiktok_client_key = key
        os.environ["TIKTOK_CLIENT_KEY"] = key
    if secret:
        config.tiktok_client_secret = secret
        os.environ["TIKTOK_CLIENT_SECRET"] = secret


def tiktok_redirect_uri(*, override: Optional[str] = None) -> str:
    if override and override.strip():
        return override.strip()
    return (config.tiktok_redirect_uri or "http://localhost:8000/oauth/tiktok/callback").strip()


def generate_tiktok_pkce() -> Tuple[str, str]:
    """
    TikTok desktop/local Login Kit requires PKCE.
    code_challenge = hex(SHA256(code_verifier)), method S256.
    """
    alphabet = string.ascii_letters + string.digits + "-._~"
    verifier = "".join(secrets.choice(alphabet) for _ in range(64))
    challenge = hashlib.sha256(verifier.encode("ascii")).hexdigest()
    return verifier, challenge


def tiktok_uses_pkce(redirect_uri: Optional[str] = None) -> bool:
    """Desktop/local Login Kit requires PKCE. Web Login Kit does not use it."""
    host = (urlparse(tiktok_redirect_uri(override=redirect_uri)).hostname or "").lower()
    return host in _LOOPBACK_HOSTS


def build_tiktok_auth_url(
    *,
    state: str = "crashout-tt",
    code_challenge: Optional[str] = None,
    redirect_uri: Optional[str] = None,
) -> Tuple[str, str]:
    """
    Build authorize URL. Returns (url, code_verifier).
    Caller must persist code_verifier until the callback token exchange.
    Web redirects return an empty verifier.
    """
    use_env_tiktok_app_credentials()
    key = (config.tiktok_client_key or "").strip()
    if not key:
        raise RuntimeError("TikTok client key is missing.")
    # TikTok expects comma-separated scopes that are enabled on the app.
    # Login Kit: user.info.*; Content Posting: video.upload / video.publish.
    # Requesting a scope the app has not been approved for leaves TikTok's page loading.
    scopes = (
        config.tiktok_scopes
        or "user.info.basic,video.upload,video.publish"
    ).replace(" ", ",")
    scopes = ",".join(s for s in scopes.split(",") if s)
    resolved_redirect = tiktok_redirect_uri(override=redirect_uri)
    params = {
        "client_key": key,
        "scope": scopes,
        "response_type": "code",
        "redirect_uri": resolved_redirect,
        "state": state,
    }
    verifier = ""
    if tiktok_uses_pkce(resolved_redirect):
        verifier, challenge = generate_tiktok_pkce()
        if code_challenge:
            challenge = code_challenge
        params["code_challenge"] = challenge
        params["code_challenge_method"] = "S256"
    return f"{TIKTOK_AUTH_URL}?{urlencode(params)}", verifier


def exchange_tiktok_code(
    code: str,
    *,
    code_verifier: Optional[str] = None,
    redirect_uri: Optional[str] = None,
) -> Dict[str, Any]:
    use_env_tiktok_app_credentials()
    key = (config.tiktok_client_key or "").strip()
    secret = (config.tiktok_client_secret or "").strip()
    if not key or not secret:
        raise RuntimeError("TikTok client credentials are missing.")
    data = {
        "client_key": key,
        "client_secret": secret,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": tiktok_redirect_uri(override=redirect_uri),
    }
    if code_verifier:
        data["code_verifier"] = code_verifier
    resp = requests.post(
        TIKTOK_TOKEN_URL,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data=data,
        timeout=45,
    )
    data = resp.json() if resp.content else {}
    # TikTok wraps some responses; normalize.
    payload = data.get("data") if isinstance(data.get("data"), dict) else data
    if resp.status_code >= 400 or not payload.get("access_token"):
        err = data.get("error_description") or data.get("error") or data.get("message") or resp.text
        raise RuntimeError(f"TikTok token exchange failed: {err}")
    return payload


_REFRESH_LOCK = threading.Lock()
RECONNECT_MESSAGE = (
    "TikTok authorization is no longer valid. Reconnect TikTok in Settings, then publish again."
)


class TikTokReconnectRequired(RuntimeError):
    """TikTok cannot renew the saved authorization, so a new OAuth connection is required."""

    def __init__(self, message: str = RECONNECT_MESSAGE):
        super().__init__(message)


def _load_stored_tiktok_account() -> Optional[Dict[str, Any]]:
    """Load the active connected TikTok account so publishing uses the latest saved tokens."""
    try:
        from app.publish.account_store import apply_account_to_runtime, get_active_account

        acct = get_active_account("tiktok", include_secrets=True)
        if acct and acct.get("connected"):
            apply_account_to_runtime(acct)
            return acct
    except Exception as exc:
        logger.warning("Could not load stored TikTok account: %s", exc)
    return None


def _persist_refreshed_tiktok_tokens(
    *,
    access_token: str,
    refresh_token: str,
    open_id: str,
    account: Optional[Dict[str, Any]],
) -> None:
    """
    Save tokens returned by a refresh.

    TikTok can return a new refresh token. If that replacement is discarded,
    the stored refresh token stops working and later uploads fail with an
    invalid access token.
    """
    access = (access_token or "").strip()
    refresh = (refresh_token or "").strip()
    oid = (open_id or "").strip()
    config.tiktok_access_token = access
    os.environ["TIKTOK_ACCESS_TOKEN"] = access
    if refresh:
        config.tiktok_refresh_token = refresh
        os.environ["TIKTOK_REFRESH_TOKEN"] = refresh
    if oid:
        config.tiktok_open_id = oid
        os.environ["TIKTOK_OPEN_ID"] = oid

    try:
        from dotenv import set_key
        from app.config import ENV_PATH

        set_key(ENV_PATH, "TIKTOK_ACCESS_TOKEN", access)
        if refresh:
            set_key(ENV_PATH, "TIKTOK_REFRESH_TOKEN", refresh)
        if oid:
            set_key(ENV_PATH, "TIKTOK_OPEN_ID", oid)
    except Exception as exc:
        logger.warning("Could not write refreshed TikTok tokens to .env: %s", exc)

    if not account or not account.get("id"):
        return
    try:
        from app.auth.security import encrypt_secret
        from app.db import get_conn, is_postgres

        if not is_postgres():
            return
        with get_conn() as conn:
            conn.execute(
                """
                UPDATE social_accounts
                SET access_token_enc = ?,
                    refresh_token_enc = CASE WHEN ? <> '' THEN ? ELSE refresh_token_enc END,
                    external_user_id = COALESCE(NULLIF(?, ''), external_user_id),
                    updated_at = NOW()
                WHERE id = ? AND platform = 'tiktok'
                """,
                (
                    encrypt_secret(access),
                    refresh,
                    encrypt_secret(refresh) if refresh else "",
                    oid,
                    int(account["id"]),
                ),
            )
            conn.commit()
    except Exception as exc:
        logger.warning("Could not save refreshed TikTok tokens to the account store: %s", exc)


def _stored_access_token_rejected(access_token: str) -> bool:
    """True only when TikTok explicitly rejects this access token."""
    if not access_token:
        return True
    try:
        resp = requests.get(
            f"{TIKTOK_API}/v2/user/info/",
            headers={"Authorization": f"Bearer {access_token}"},
            params={"fields": "open_id"},
            timeout=30,
        )
        data = resp.json() if resp.content else {}
        err = data.get("error") if isinstance(data.get("error"), dict) else {}
        return str(err.get("code") or "").lower() == "access_token_invalid"
    except Exception as exc:
        logger.warning("TikTok access token check failed: %s", exc)
        return False


def refresh_tiktok_access_token(refresh_token: Optional[str] = None) -> Dict[str, str]:
    with _REFRESH_LOCK:
        account = _load_stored_tiktok_account()
        use_env_tiktok_app_credentials()
        key = (config.tiktok_client_key or "").strip()
        secret = (config.tiktok_client_secret or "").strip()
        rtok = (refresh_token or config.tiktok_refresh_token or "").strip()
        refresh_rejected = False
        if rtok and key and secret:
            try:
                resp = requests.post(
                    TIKTOK_TOKEN_URL,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    data={
                        "client_key": key,
                        "client_secret": secret,
                        "grant_type": "refresh_token",
                        "refresh_token": rtok,
                    },
                    timeout=45,
                )
                data = resp.json() if resp.content else {}
            except Exception as exc:
                logger.warning("TikTok token refresh request failed: %s", exc)
                data = {}
            payload = data.get("data") if isinstance(data.get("data"), dict) else data
            access = str(payload.get("access_token") or "").strip()
            if access:
                new_refresh = str(payload.get("refresh_token") or rtok).strip()
                open_id = str(payload.get("open_id") or config.tiktok_open_id or "").strip()
                _persist_refreshed_tiktok_tokens(
                    access_token=access,
                    refresh_token=new_refresh,
                    open_id=open_id,
                    account=account,
                )
                return {
                    "access_token": access,
                    "refresh_token": new_refresh,
                    "open_id": open_id,
                }
            error = str(data.get("error") or "").strip().lower()
            if error in {"invalid_grant", "invalid_request"}:
                refresh_rejected = True
                logger.warning(
                    "TikTok refresh token rejected: %s",
                    data.get("error_description") or error,
                )

        access = (config.tiktok_access_token or "").strip()
        open_id = (config.tiktok_open_id or "").strip()
        if not access:
            raise TikTokReconnectRequired(
                "TikTok access token missing. Connect the creator via /oauth/tiktok/start first."
            )
        if refresh_rejected and _stored_access_token_rejected(access):
            raise TikTokReconnectRequired()
        return {"access_token": access, "refresh_token": rtok, "open_id": open_id}


def _chunk_plan(size: int) -> Tuple[int, int]:
    """Return (chunk_size, total_chunk_count) per TikTok FILE_UPLOAD rules."""
    if size <= 0:
        raise ValueError("Video file is empty.")
    if size < 5 * 1024 * 1024:
        return size, 1
    chunk = 10 * 1024 * 1024  # 10 MB
    if size <= 64 * 1024 * 1024:
        # single chunk allowed up to 64MB; prefer one shot when small enough
        if size <= chunk:
            return size, 1
    count = max(1, math.ceil(size / chunk))
    return chunk, count


def _headers(access_token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=UTF-8",
    }


def _query_creator_privacy(access_token: str) -> str:
    try:
        resp = requests.post(CREATOR_INFO_URL, headers=_headers(access_token), json={}, timeout=30)
        data = resp.json() if resp.content else {}
        options = (
            ((data.get("data") or {}).get("privacy_level_options"))
            if isinstance(data.get("data"), dict)
            else None
        )
        if isinstance(options, list) and options:
            preferred = os.getenv("TIKTOK_PRIVACY_LEVEL", "SELF_ONLY").strip()
            if preferred in options:
                return preferred
            return str(options[0])
    except Exception as exc:
        logger.warning("TikTok creator_info query failed: %s", exc)
    return os.getenv("TIKTOK_PRIVACY_LEVEL", "SELF_ONLY").strip() or "SELF_ONLY"


def _put_chunks(upload_url: str, video_path: str, chunk_size: int, total_size: int) -> None:
    with open(video_path, "rb") as fh:
        start = 0
        while start < total_size:
            end = min(start + chunk_size, total_size) - 1
            length = end - start + 1
            chunk = fh.read(length)
            resp = requests.put(
                upload_url,
                data=chunk,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(length),
                    "Content-Range": f"bytes {start}-{end}/{total_size}",
                },
                timeout=300,
            )
            if resp.status_code not in (200, 201, 206):
                raise RuntimeError(
                    f"TikTok chunk upload failed ({resp.status_code}): {resp.text[:400]}"
                )
            start = end + 1


def _poll_status(access_token: str, publish_id: str, *, timeout_sec: int = 180) -> Dict[str, Any]:
    deadline = time.time() + timeout_sec
    last: Dict[str, Any] = {}
    while time.time() < deadline:
        resp = requests.post(
            STATUS_URL,
            headers=_headers(access_token),
            json={"publish_id": publish_id},
            timeout=30,
        )
        data = resp.json() if resp.content else {}
        last = data.get("data") if isinstance(data.get("data"), dict) else data
        status = str(last.get("status") or "").upper()
        if status in {"PUBLISH_COMPLETE", "SEND_TO_USER_INBOX", "FAILED", "PUBLISH_FAILED"}:
            return last
        time.sleep(2.5)
    return last or {"status": "TIMEOUT"}


def upload_tiktok_video(
    *,
    video_path: str,
    meta: Dict[str, Any],
    prefer_direct: bool = True,
    token_retry: bool = False,
) -> Dict[str, Any]:
    if not os.path.isfile(video_path):
        raise FileNotFoundError(f"Video not found: {video_path}")

    tokens = refresh_tiktok_access_token()
    access = tokens["access_token"]
    size = os.path.getsize(video_path)
    chunk_size, chunk_count = _chunk_plan(size)
    caption = str(meta.get("caption") or meta.get("title") or "Crash Out").strip()[:2200]
    privacy = _query_creator_privacy(access)

    source_info = {
        "source": "FILE_UPLOAD",
        "video_size": size,
        "chunk_size": chunk_size if chunk_count > 1 else size,
        "total_chunk_count": chunk_count,
    }
    if chunk_count == 1:
        source_info["chunk_size"] = size
        source_info["total_chunk_count"] = 1

    init_url = DIRECT_INIT_URL if prefer_direct else INBOX_INIT_URL
    body: Dict[str, Any]
    mode = "direct"
    if prefer_direct:
        body = {
            "post_info": {
                "title": caption,
                "privacy_level": privacy,
                "disable_duet": False,
                "disable_comment": False,
                "disable_stitch": False,
            },
            "source_info": source_info,
        }
    else:
        mode = "inbox"
        body = {"source_info": source_info}

    resp = requests.post(init_url, headers=_headers(access), json=body, timeout=60)
    data = resp.json() if resp.content else {}
    err = data.get("error") if isinstance(data.get("error"), dict) else {}
    err_code = str(err.get("code") or "").lower()
    if err_code == "access_token_invalid":
        # The token was renewed just before this request. If TikTok still rejects it,
        # renew once more and retry the same initialization before asking for OAuth.
        if not token_retry:
            logger.warning("TikTok rejected the access token during publish init; renewing and retrying once.")
            refresh_tiktok_access_token()
            return upload_tiktok_video(
                video_path=video_path,
                meta=meta,
                prefer_direct=prefer_direct,
                token_retry=True,
            )
        raise TikTokReconnectRequired()
    if prefer_direct and (
        resp.status_code >= 400
        or (err and err_code not in {"", "ok"})
    ):
        # Fall back to inbox upload when direct post scope/audit blocks.
        logger.warning("TikTok direct post init failed; falling back to inbox upload: %s", data)
        return upload_tiktok_video(video_path=video_path, meta=meta, prefer_direct=False)

    if resp.status_code >= 400 or (err and str(err.get("code") or "").lower() not in {"", "ok"}):
        msg = err.get("message") if err else resp.text
        raise RuntimeError(f"TikTok publish init failed: {msg}")

    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    publish_id = str(payload.get("publish_id") or "").strip()
    upload_url = str(payload.get("upload_url") or "").strip()
    if not upload_url:
        raise RuntimeError("TikTok init did not return upload_url.")

    _put_chunks(upload_url, video_path, int(source_info["chunk_size"]), size)
    status = _poll_status(access, publish_id) if publish_id else {"status": "UPLOADED"}
    final = str(status.get("status") or "UPLOADED").upper()
    ok = final in {"PUBLISH_COMPLETE", "SEND_TO_USER_INBOX", "UPLOADED", "PROCESSING_UPLOAD"}
    if not ok and final not in {"TIMEOUT"}:
        raise RuntimeError(f"TikTok publish ended with status={final}")

    message = (
        "Posted to TikTok"
        if final == "PUBLISH_COMPLETE"
        else "Uploaded to TikTok inbox (finish in TikTok app)"
        if final == "SEND_TO_USER_INBOX" or mode == "inbox"
        else f"TikTok upload status: {final}"
    )
    return {
        "status": "published" if ok or final == "TIMEOUT" else "failed",
        "mode": "live",
        "platform": "tiktok",
        "publish_id": publish_id,
        "tiktok_status": final,
        "upload_mode": mode,
        "message": message,
        "url": None,
        "raw": {"publish_id": publish_id, "status": status},
    }
