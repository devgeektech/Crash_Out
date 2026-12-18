"""Instagram Reels publish via Meta Graph (Unified Login / system-user token)."""
from __future__ import annotations

import logging
import os
import time
import uuid
from typing import Any, Dict, Tuple

import requests

from app.config import config
from app.studio.naming import pitch_name_only

logger = logging.getLogger("app.publish.instagram")

GRAPH_BASE = "https://graph.facebook.com/v21.0"
CONTAINER_POLL_SEC = 5
CONTAINER_TIMEOUT_SEC = 300


def _nonempty(*values: str) -> bool:
    return all(bool((v or "").strip()) for v in values)


def _hydrate_instagram_from_db() -> None:
    """Push active DB Instagram account secrets into process config when present."""
    try:
        from app.publish.account_store import apply_account_to_runtime, get_active_account

        active = get_active_account("instagram", include_secrets=True)
        if active and (active.get("access_token") or active.get("external_user_id")):
            apply_account_to_runtime(active)
    except Exception:
        pass


def instagram_credentials_ready(*, require_token: bool = True) -> bool:
    """True when Meta app + IG user are configured (token required for live publish)."""
    def _check() -> bool:
        app_ok = _nonempty(
            getattr(config, "instagram_app_id", "") or os.getenv("INSTAGRAM_APP_ID", ""),
            getattr(config, "instagram_app_secret", "") or os.getenv("INSTAGRAM_APP_SECRET", ""),
        )
        user_ok = _nonempty(
            getattr(config, "instagram_user_id", "") or os.getenv("INSTAGRAM_USER_ID", ""),
        )
        if not require_token:
            return app_ok and user_ok
        token_ok = _nonempty(
            getattr(config, "instagram_access_token", "") or os.getenv("INSTAGRAM_ACCESS_TOKEN", ""),
        )
        return app_ok and user_ok and token_ok

    if _check():
        return True
    _hydrate_instagram_from_db()
    return _check()


def _access_token() -> str:
    token = (
        getattr(config, "instagram_access_token", None)
        or os.getenv("INSTAGRAM_ACCESS_TOKEN")
        or ""
    ).strip()
    if not token:
        _hydrate_instagram_from_db()
        token = (
            getattr(config, "instagram_access_token", None)
            or os.getenv("INSTAGRAM_ACCESS_TOKEN")
            or ""
        ).strip()
    if not token:
        raise RuntimeError(
            "Instagram access token missing. Generate a system-user token in Meta "
            "and set INSTAGRAM_ACCESS_TOKEN in .env."
        )
    return token


def _ig_user_id() -> str:
    uid = (
        getattr(config, "instagram_user_id", None) or os.getenv("INSTAGRAM_USER_ID") or ""
    ).strip()
    if not uid:
        _hydrate_instagram_from_db()
        uid = (
            getattr(config, "instagram_user_id", None) or os.getenv("INSTAGRAM_USER_ID") or ""
        ).strip()
    if not uid:
        raise RuntimeError("INSTAGRAM_USER_ID is not configured.")
    return uid


def verify_instagram_connection() -> Dict[str, Any]:
    """Validate SUAT against Graph; returns profile fields."""
    token = _access_token()
    uid = _ig_user_id()
    resp = requests.get(
        f"{GRAPH_BASE}/{uid}",
        params={
            "fields": "id,username,name,followers_count,media_count",
            "access_token": token,
        },
        timeout=45,
    )
    data = resp.json() if resp.content else {}
    if resp.status_code >= 400 or data.get("error"):
        err = data.get("error") if isinstance(data.get("error"), dict) else {}
        raise RuntimeError(
            err.get("message") or f"Instagram verify failed ({resp.status_code})"
        )
    return data


def _caption_from_meta(meta: Dict[str, Any]) -> str:
    raw = (
        str(meta.get("caption") or meta.get("description") or meta.get("title") or "")
        .strip()
    )
    title = pitch_name_only(raw) or raw or "Crash Out"
    return title[:2200]


def _public_video_url(video_path: str) -> Tuple[str, str]:
    """
    Upload master MP4 to S3 and return a long-lived HTTPS URL Meta can fetch.
    Returns (https_url, s3_key).
    """
    from app.infra.storage import get_s3_service

    s3 = get_s3_service()
    if not s3.is_configured or not s3._s3_client:
        raise RuntimeError(
            "Instagram Reels require a public HTTPS video URL. "
            "Configure AWS_S3_BUCKET (+ credentials) so the master MP4 can be uploaded."
        )
    key = f"publish/instagram/{uuid.uuid4().hex}.mp4"
    uri = s3.upload_file(video_path, key, content_type="video/mp4")
    if not uri:
        raise RuntimeError("Failed to upload Reel MP4 to S3 for Instagram.")
    # Meta's crawler needs a fetchable HTTPS URL; 48h presigned covers create+poll.
    url = s3.generate_presigned_url(key, expires_in=48 * 3600)
    if not url:
        raise RuntimeError("Failed to create HTTPS URL for Instagram video_url.")
    return url, key


def _create_reel_container(*, video_url: str, caption: str) -> str:
    token = _access_token()
    uid = _ig_user_id()
    resp = requests.post(
        f"{GRAPH_BASE}/{uid}/media",
        data={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true",
            "access_token": token,
        },
        timeout=120,
    )
    data = resp.json() if resp.content else {}
    if resp.status_code >= 400 or data.get("error"):
        raise RuntimeError(
            _graph_error_message(
                data,
                fallback=f"Instagram container create failed ({resp.status_code}): {data}",
            )
        )
    creation_id = str(data.get("id") or "").strip()
    if not creation_id:
        raise RuntimeError(f"Instagram container create returned no id: {data}")
    return creation_id


def _graph_error_message(payload: Dict[str, Any], *, fallback: str) -> str:
    err = payload.get("error") if isinstance(payload.get("error"), dict) else {}
    if not err:
        return fallback
    parts = [
        str(err.get("error_user_msg") or err.get("message") or "").strip(),
        f"subcode={err.get('error_subcode')}" if err.get("error_subcode") is not None else "",
        f"code={err.get('code')}" if err.get("code") is not None else "",
    ]
    return " · ".join(p for p in parts if p) or fallback


def _poll_container(creation_id: str) -> Dict[str, Any]:
    """Poll IG container until FINISHED. Meta only documents fields=status_code."""
    token = _access_token()
    deadline = time.time() + CONTAINER_TIMEOUT_SEC
    last: Dict[str, Any] = {}
    while time.time() < deadline:
        resp = requests.get(
            f"{GRAPH_BASE}/{creation_id}",
            params={
                # Invalid extra fields (status, video_status) return code 100 Invalid parameter.
                "fields": "status_code",
                "access_token": token,
            },
            timeout=45,
        )
        last = resp.json() if resp.content else {}
        if resp.status_code >= 400 or last.get("error"):
            raise RuntimeError(
                _graph_error_message(last, fallback=f"Instagram container poll failed: {last}")
            )
        code = str(last.get("status_code") or "").upper()
        if code == "FINISHED":
            return last
        if code in {"ERROR", "EXPIRED"}:
            raise RuntimeError(f"Instagram container failed ({code}): {last}")
        # IN_PROGRESS / empty — keep waiting (Meta: large reels can take several minutes).
        time.sleep(CONTAINER_POLL_SEC)
    raise RuntimeError(f"Instagram container timed out: {last}")


def _publish_container(creation_id: str) -> Dict[str, Any]:
    token = _access_token()
    uid = _ig_user_id()
    resp = requests.post(
        f"{GRAPH_BASE}/{uid}/media_publish",
        data={"creation_id": creation_id, "access_token": token},
        timeout=120,
    )
    data = resp.json() if resp.content else {}
    if resp.status_code >= 400 or data.get("error"):
        raise RuntimeError(
            _graph_error_message(
                data,
                fallback=f"Instagram media_publish failed ({resp.status_code}): {data}",
            )
        )
    return data


def upload_instagram_reel(*, video_path: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    """Create + publish a Reel. Requires INSTAGRAM_* credentials and S3 for video_url."""
    if not os.path.isfile(video_path):
        raise FileNotFoundError(f"Video not found: {video_path}")
    if not instagram_credentials_ready(require_token=True):
        raise RuntimeError(
            "Instagram credentials are not configured. "
            "Set INSTAGRAM_APP_ID / APP_SECRET / ACCESS_TOKEN / USER_ID in .env."
        )

    caption = _caption_from_meta(meta)
    video_url, s3_key = _public_video_url(video_path)
    logger.info("Instagram Reel video_url ready (s3_key=%s)", s3_key)

    creation_id = _create_reel_container(video_url=video_url, caption=caption)
    _poll_container(creation_id)
    published = _publish_container(creation_id)
    media_id = str(published.get("id") or "").strip()
    username = (
        getattr(config, "instagram_account_username", None)
        or os.getenv("INSTAGRAM_ACCOUNT_USERNAME")
        or "instagram"
    ).strip().lstrip("@")
    url = f"https://www.instagram.com/{username}/" if username else None
    if media_id:
        # Permalink fetch is best-effort.
        try:
            token = _access_token()
            pr = requests.get(
                f"{GRAPH_BASE}/{media_id}",
                params={"fields": "permalink,shortcode", "access_token": token},
                timeout=30,
            )
            pdata = pr.json() if pr.content else {}
            if pdata.get("permalink"):
                url = str(pdata["permalink"])
        except Exception:
            pass

    logger.info("Instagram Reel published media_id=%s", media_id)
    return {
        "status": "published",
        "mode": "live",
        "platform": "instagram_reels",
        "media_id": media_id,
        "creation_id": creation_id,
        "url": url,
        "message": f"Published Instagram Reel ({media_id or 'ok'})",
        "raw": {"publish": published, "s3_key": s3_key},
    }
