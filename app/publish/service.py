"""
Gate 4 publishing orchestrator.

YouTube Shorts, TikTok, and Instagram Reels run live APIs when credentials exist.
Shopify remains stub/dummy until live credentials exist.

PUBLISH_MODE (Shopify stubs):
  auto / dummy — Shopify returns simulated success
  live         — Shopify fails until configured
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict

from app.publish.credentials import (
    instagram_credentials_ready,
    tiktok_credentials_ready,
    youtube_publish_credentials_ready,
)
from app.publish.instagram import upload_instagram_reel
from app.publish.media import resolve_master_video_path, social_payload
from app.publish.shopify import publish_shopify_listing
from app.publish.tiktok import upload_tiktok_video
from app.publish.youtube import upload_youtube_short
from app.state import Episode

logger = logging.getLogger("app.publish.service")

CHANNEL_LABELS = {
    "youtube_shorts": "YouTube Shorts",
    "tiktok": "TikTok",
    "instagram_reels": "Instagram Reels",
    "shopify": "Shopify listing",
}

# Always use real APIs — never dummy-success these channels.
LIVE_REQUIRED_CHANNELS = frozenset({"youtube_shorts", "tiktok", "instagram_reels"})


def publish_mode() -> str:
    raw = (os.getenv("PUBLISH_MODE") or "auto").strip().lower()
    return raw if raw in {"auto", "live", "dummy"} else "auto"


def _dummy_result(channel: str, *, reason: str = "") -> Dict[str, Any]:
    label = CHANNEL_LABELS.get(channel, channel)
    msg = f"Dummy publish complete · {label}"
    if reason:
        msg = f"{msg} ({reason})"
    return {
        "status": "published",
        "mode": "dummy",
        "platform": channel,
        "message": msg,
        "url": None,
        "published_at": time.time(),
    }


def _assert_live_ready(channel: str) -> None:
    if channel == "youtube_shorts":
        if not youtube_publish_credentials_ready(require_refresh_token=True):
            raise RuntimeError(
                "YouTube OAuth is not connected. Click Connect YouTube on Gate 4, "
                "then try Publish again."
            )
        return
    if channel == "tiktok":
        if not tiktok_credentials_ready(require_access_token=True):
            from app.publish.tiktok import TikTokReconnectRequired

            if tiktok_credentials_ready():
                raise TikTokReconnectRequired(
                    "TikTok OAuth is not connected. Reconnect TikTok to continue publishing."
                )
            raise RuntimeError(
                "TikTok OAuth is not connected. Click Connect TikTok on Gate 4, "
                "then try Publish again."
            )
        return
    if channel == "instagram_reels":
        from app.publish.tokens import instagram_is_connected

        if not instagram_credentials_ready(require_token=True) or not instagram_is_connected():
            raise RuntimeError(
                "Instagram is not connected. Add Meta SUAT credentials to .env "
                "and click Connect Instagram in Settings."
            )


def publish_channel(ep: Episode, channel: str) -> Dict[str, Any]:
    """
    Publish one Gate 4 channel. Returns a result dict stored on episode.publish_results.
    YouTube/TikTok/Instagram call live APIs; raise RuntimeError if not ready or upload fails.
    """
    key = str(channel or "").strip().lower()
    if key not in CHANNEL_LABELS:
        raise ValueError(f"Unknown publish channel: {channel}")

    mode = publish_mode()

    if key == "shopify":
        from app.merch.store import episode_drop_summary

        summary = episode_drop_summary(ep.id)
        latest = summary.get("latest") or {}
        url = (summary.get("urls") or [None])[0]
        return {
            "status": "published" if summary.get("status") == "live" else "skipped",
            "mode": "merch",
            "platform": "shopify",
            "message": (
                "Merch Drop is live."
                if summary.get("status") == "live"
                else "Merch is optional. Open Merch Drops to design and publish a Drop."
            ),
            "url": url,
            "published_at": time.time(),
            "raw": {"drop_id": latest.get("id"), "status": summary.get("status")},
        }

    video_path, path_err = resolve_master_video_path(ep)
    if not video_path:
        raise RuntimeError(path_err or "Master video missing.")

    meta = social_payload(ep, key)

    from app.infra.storage import release_video

    try:
        if key in LIVE_REQUIRED_CHANNELS:
            _assert_live_ready(key)
            if key == "youtube_shorts":
                result = upload_youtube_short(
                    video_path=video_path,
                    meta=meta,
                    episode_title=str(ep.title or ""),
                )
            elif key == "tiktok":
                result = upload_tiktok_video(video_path=video_path, meta=meta)
            else:
                result = upload_instagram_reel(video_path=video_path, meta=meta)
            result["published_at"] = time.time()
            return result

        raise RuntimeError(f"Unsupported channel: {key}")
    finally:
        release_video(video_path)
