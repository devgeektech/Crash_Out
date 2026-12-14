"""
Gate 4 publishing orchestrator.

YouTube Shorts and TikTok always run the live API pipeline (credentials required).
Instagram Reels and Shopify remain stub/dummy until live credentials exist.

PUBLISH_MODE (affects stubs only):
  auto / dummy — IG + Shopify return simulated success
  live         — IG + Shopify fail until configured
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict

from app.publish.credentials import (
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
LIVE_REQUIRED_CHANNELS = frozenset({"youtube_shorts", "tiktok"})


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
            raise RuntimeError(
                "TikTok OAuth is not connected. Click Connect TikTok on Gate 4, "
                "then try Publish again."
            )


def publish_channel(ep: Episode, channel: str) -> Dict[str, Any]:
    """
    Publish one Gate 4 channel. Returns a result dict stored on episode.publish_results.
    YouTube/TikTok always call live APIs; raise RuntimeError if not ready or upload fails.
    """
    key = str(channel or "").strip().lower()
    if key not in CHANNEL_LABELS:
        raise ValueError(f"Unknown publish channel: {channel}")

    mode = publish_mode()

    if key == "shopify":
        listing = ep.merch_listing if isinstance(ep.merch_listing, dict) else {}
        if mode == "live":
            raise RuntimeError("Shopify live publish is not configured.")
        result = publish_shopify_listing(
            listing=listing,
            punchline=str(ep.merch_punchline or ""),
        )
        result["published_at"] = time.time()
        return result

    video_path, path_err = resolve_master_video_path(ep)
    if not video_path:
        raise RuntimeError(path_err or "Master video missing.")

    meta = social_payload(ep, key)

    if key in LIVE_REQUIRED_CHANNELS:
        _assert_live_ready(key)
        if key == "youtube_shorts":
            result = upload_youtube_short(
                video_path=video_path,
                meta=meta,
                episode_title=str(ep.title or ""),
            )
        else:
            result = upload_tiktok_video(video_path=video_path, meta=meta)
        result["published_at"] = time.time()
        return result

    # Instagram Reels — stub until Meta credentials are wired.
    if key == "instagram_reels":
        if mode == "live":
            raise RuntimeError("Instagram live publish is not configured.")
        result = upload_instagram_reel(video_path=video_path, meta=meta)
        result["published_at"] = time.time()
        return result

    raise RuntimeError(f"Unsupported channel: {key}")
