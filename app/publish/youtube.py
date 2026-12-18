"""YouTube Shorts upload via YouTube Data API v3 (resumable)."""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional, Tuple

import requests

from app.config import config
from app.studio.naming import pitch_name_only

logger = logging.getLogger("app.publish.youtube")

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
YOUTUBE_REDIRECT_DEFAULT = "http://localhost:8000/oauth/youtube/callback"

# Non-secret OAuth metadata only. client_id / client_secret come from .env
# (YOUTUBE_PUBLISH_CLIENT_ID / YOUTUBE_PUBLISH_CLIENT_SECRET) — never commit them.
YOUTUBE_OAUTH_WEB_CLIENT: Dict[str, Any] = {
    "project_id": "crash-out-publishing",
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token",
    "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
    "redirect_uris": [
        "http://localhost:8000/oauth/youtube/callback",
        "http://127.0.0.1:8000/oauth/youtube/callback",
        "https://admin.crashout.tv/oauth/youtube/callback",
    ],
    "javascript_origins": [
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "https://admin.crashout.tv",
    ],
}


def youtube_redirect_uri(*, override: Optional[str] = None) -> str:
    if override and override.strip():
        return override.strip()
    return (
        (getattr(config, "youtube_publish_redirect_uri", None) or "")
        or os.getenv("YOUTUBE_PUBLISH_REDIRECT_URI")
        or YOUTUBE_REDIRECT_DEFAULT
    ).strip()


def _client_pair() -> Tuple[str, str]:
    cid = (config.youtube_publish_client_id or os.getenv("YOUTUBE_PUBLISH_CLIENT_ID") or "").strip()
    secret = (
        config.youtube_publish_client_secret or os.getenv("YOUTUBE_PUBLISH_CLIENT_SECRET") or ""
    ).strip()
    return cid, secret


def build_youtube_auth_url(
    *,
    state: str = "crashout-yt",
    redirect_uri: Optional[str] = None,
) -> str:
    cid, _ = _client_pair()
    if not cid:
        raise RuntimeError("YouTube OAuth client id is missing.")
    scopes = (config.youtube_publish_scopes or "https://www.googleapis.com/auth/youtube.upload").strip()
    from urllib.parse import urlencode

    params = {
        "client_id": cid,
        "redirect_uri": youtube_redirect_uri(override=redirect_uri),
        "response_type": "code",
        "scope": scopes,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return f"{AUTH_URL}?{urlencode(params)}"


def exchange_youtube_code(code: str, *, redirect_uri: Optional[str] = None) -> Dict[str, Any]:
    cid, secret = _client_pair()
    if not cid or not secret:
        raise RuntimeError("YouTube OAuth client credentials are missing.")
    resp = requests.post(
        TOKEN_URL,
        data={
            "code": code,
            "client_id": cid,
            "client_secret": secret,
            "redirect_uri": youtube_redirect_uri(override=redirect_uri),
            "grant_type": "authorization_code",
        },
        timeout=45,
    )
    data = resp.json() if resp.content else {}
    if resp.status_code >= 400 or not data.get("access_token"):
        raise RuntimeError(
            f"YouTube token exchange failed: {data.get('error_description') or data.get('error') or resp.text}"
        )
    return data


def refresh_youtube_access_token(refresh_token: Optional[str] = None) -> str:
    cid, secret = _client_pair()
    token = (refresh_token or config.youtube_publish_refresh_token or "").strip()
    if not cid or not secret or not token:
        raise RuntimeError(
            "YouTube refresh token missing. Connect the channel via /oauth/youtube/start first."
        )
    resp = requests.post(
        TOKEN_URL,
        data={
            "client_id": cid,
            "client_secret": secret,
            "refresh_token": token,
            "grant_type": "refresh_token",
        },
        timeout=45,
    )
    data = resp.json() if resp.content else {}
    access = str(data.get("access_token") or "").strip()
    if resp.status_code >= 400 or not access:
        raise RuntimeError(
            f"YouTube token refresh failed: {data.get('error_description') or data.get('error') or resp.text}"
        )
    return access


def _youtube_privacy_status(meta: Dict[str, Any]) -> str:
    """Resolve upload visibility: public | unlisted | private (default public)."""
    raw = (
        str(meta.get("privacy_status") or "").strip()
        or (os.getenv("YOUTUBE_PUBLISH_PRIVACY") or "").strip()
        or "public"
    )
    value = raw.lower()
    if value not in {"public", "unlisted", "private"}:
        logger.warning("Invalid YOUTUBE privacy %r — using public", raw)
        return "public"
    return value


def _build_snippet(meta: Dict[str, Any], episode_title: str) -> Dict[str, Any]:
    raw_title = str(meta.get("title") or "").strip()
    title = pitch_name_only(raw_title) or pitch_name_only(episode_title) or "Crash Out"
    if "#Shorts" not in title and "#shorts" not in title.lower():
        title = f"{title} #Shorts"
    title = title[:100]
    description = str(meta.get("description") or "").strip() or title
    tags = meta.get("tags") if isinstance(meta.get("tags"), list) else []
    tags = [str(t).strip() for t in tags if str(t).strip()][:15]
    return {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": str(meta.get("category_id") or "23"),
        },
        "status": {
            # Default public so Gate 4 channel uploads are viewable; override via
            # meta.privacy_status or YOUTUBE_PUBLISH_PRIVACY=private|unlisted|public.
            "privacyStatus": _youtube_privacy_status(meta),
            "selfDeclaredMadeForKids": False,
        },
    }


def upload_youtube_short(
    *,
    video_path: str,
    meta: Dict[str, Any],
    episode_title: str,
) -> Dict[str, Any]:
    """Resumable upload of a vertical Shorts MP4. Returns result dict."""
    if not os.path.isfile(video_path):
        raise FileNotFoundError(f"Video not found: {video_path}")

    access = refresh_youtube_access_token()
    body = _build_snippet(meta, episode_title)
    size = os.path.getsize(video_path)

    init = requests.post(
        f"{UPLOAD_URL}?uploadType=resumable&part=snippet,status",
        headers={
            "Authorization": f"Bearer {access}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": "video/mp4",
        },
        json=body,
        timeout=60,
    )
    if init.status_code not in (200, 201):
        raise RuntimeError(f"YouTube upload init failed ({init.status_code}): {init.text[:500]}")
    session_uri = init.headers.get("Location") or init.headers.get("location")
    if not session_uri:
        raise RuntimeError("YouTube upload init did not return a session URI.")

    with open(video_path, "rb") as fh:
        put = requests.put(
            session_uri,
            data=fh,
            headers={
                "Authorization": f"Bearer {access}",
                "Content-Type": "video/mp4",
                "Content-Length": str(size),
            },
            timeout=600,
        )
    data = put.json() if put.content else {}
    if put.status_code not in (200, 201):
        raise RuntimeError(f"YouTube upload failed ({put.status_code}): {put.text[:500]}")

    video_id = str(data.get("id") or "").strip()
    url = f"https://youtube.com/shorts/{video_id}" if video_id else None
    logger.info("YouTube Short uploaded id=%s", video_id)
    return {
        "status": "published",
        "mode": "live",
        "platform": "youtube_shorts",
        "video_id": video_id,
        "url": url,
        "message": f"Uploaded to YouTube Shorts ({video_id or 'ok'})",
        "raw": {"id": video_id, "privacy": body["status"]["privacyStatus"]},
    }
