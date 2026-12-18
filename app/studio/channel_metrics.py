"""Live channel metrics + correct profile URLs for the dashboard cards."""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

import requests

from app.config import config

logger = logging.getLogger("app.studio.channel_metrics")


def _fmt_count(n: int) -> str:
    n = int(n or 0)
    if n >= 1_000_000:
        s = f"{n / 1_000_000:.2f}".rstrip("0").rstrip(".")
        return f"{s}M"
    if n >= 1_000:
        s = f"{n / 1_000:.1f}".rstrip("0").rstrip(".")
        return f"{s}K"
    return f"{n:,}"


def _fmt_delta(n: int) -> str:
    sign = "+" if n >= 0 else ""
    return f"{sign}{int(n):,}"


def _metric_block(
    *,
    views_delta: int = 0,
    followers_delta: int = 0,
    engagement_rate: str = "0%",
    secondary_label: str = "—",
    secondary_val: str = "0",
) -> Dict[str, Any]:
    return {
        "views_delta_count": _fmt_delta(views_delta),
        "views_delta_pct": "—",
        "views_up": views_delta >= 0,
        "followers_delta_count": _fmt_delta(followers_delta),
        "followers_delta_pct": "—",
        "followers_up": followers_delta >= 0,
        "avg_duration": "—",
        "engagement_rate": engagement_rate,
        "secondary_metric_label": secondary_label,
        "secondary_metric_val": secondary_val,
    }


def _handle(raw: str) -> str:
    return (raw or "").strip().lstrip("@")


def youtube_channel_handle() -> str:
    return _handle(
        os.getenv("YOUTUBE_CHANNEL_HANDLE")
        or getattr(config, "youtube_channel_handle", "")
        or ""
    )


def youtube_channel_id() -> str:
    return (
        os.getenv("YOUTUBE_CHANNEL_ID")
        or getattr(config, "youtube_channel_id", "")
        or ""
    ).strip()


def tiktok_username() -> str:
    return _handle(
        os.getenv("TIKTOK_USERNAME") or getattr(config, "tiktok_username", "") or ""
    )


def instagram_username() -> str:
    return _handle(
        getattr(config, "instagram_account_username", "")
        or os.getenv("INSTAGRAM_ACCOUNT_USERNAME")
        or ""
    )


def youtube_channel_url() -> str:
    cid = youtube_channel_id()
    if cid:
        return f"https://www.youtube.com/channel/{cid}"
    handle = youtube_channel_handle()
    if handle:
        return f"https://www.youtube.com/@{handle}"
    return "https://www.youtube.com"


def tiktok_channel_url() -> str:
    user = tiktok_username()
    if user:
        return f"https://www.tiktok.com/@{user}"
    return "https://www.tiktok.com"


def instagram_channel_url() -> str:
    user = instagram_username()
    if user:
        return f"https://www.instagram.com/{user}/"
    return "https://www.instagram.com/"


def _empty_channel(
    *,
    channel_id: str,
    name: str,
    sub_label: str,
    icon_type: str,
    brand_color: str,
    brand_bg: str,
    brand_border: str,
    channel_url: str,
    follower_label: str,
) -> Dict[str, Any]:
    block = _metric_block()
    return {
        "id": channel_id,
        "name": name,
        "sub_label": sub_label,
        "icon_type": icon_type,
        "brand_color": brand_color,
        "brand_bg": brand_bg,
        "brand_border": brand_border,
        "channel_url": channel_url,
        "total_views": 0,
        "total_views_fmt": "0",
        "total_followers": 0,
        "total_followers_fmt": "0",
        "follower_label": follower_label,
        "active_episodes": 0,
        "live": False,
        "metrics": {"24h": dict(block), "7d": dict(block), "30d": dict(block)},
    }


def _persist_youtube_handle(handle: str) -> None:
    handle = _handle(handle)
    if not handle:
        return
    config.youtube_channel_handle = handle
    try:
        from dotenv import set_key
        from app.config import ENV_PATH

        set_key(ENV_PATH, "YOUTUBE_CHANNEL_HANDLE", handle)
    except Exception:
        pass


def _youtube_card_from_item(item: Dict[str, Any], *, handle_hint: str = "") -> Dict[str, Any]:
    snippet = item.get("snippet") or {}
    stats = item.get("statistics") or {}
    custom = (
        ((item.get("brandingSettings") or {}).get("channel") or {}).get("customUrl")
        or snippet.get("customUrl")
        or ""
    )
    handle = _handle(custom) or _handle(handle_hint) or youtube_channel_handle()
    if handle:
        _persist_youtube_handle(handle)
    cid = str(item.get("id") or "").strip() or youtube_channel_id()
    if cid:
        try:
            config.youtube_channel_id = cid
            from dotenv import set_key
            from app.config import ENV_PATH

            set_key(ENV_PATH, "YOUTUBE_CHANNEL_ID", cid)
        except Exception:
            pass
    views = int(stats.get("viewCount") or 0)
    subs = int(stats.get("subscriberCount") or 0)
    videos = int(stats.get("videoCount") or 0)
    title = str(snippet.get("title") or "YouTube Shorts")
    if cid:
        url = f"https://www.youtube.com/channel/{cid}"
    elif handle:
        url = f"https://www.youtube.com/@{handle}"
    else:
        url = youtube_channel_url()
    block = _metric_block(secondary_label="Videos", secondary_val=f"{videos:,}")
    return {
        "id": "youtube_shorts",
        "name": "YouTube Shorts",
        "sub_label": f"@{handle} · live" if handle else f"{title} · live",
        "icon_type": "youtube",
        "brand_color": "#ef4444",
        "brand_bg": "#fee2e2",
        "brand_border": "#fca5a5",
        "channel_url": url,
        "total_views": views,
        "total_views_fmt": _fmt_count(views),
        "total_followers": subs,
        "total_followers_fmt": _fmt_count(subs),
        "follower_label": "Subscribers",
        "active_episodes": videos,
        "live": True,
        "metrics": {"24h": dict(block), "7d": dict(block), "30d": dict(block)},
    }


def fetch_youtube_channel_metrics() -> Optional[Dict[str, Any]]:
    """
    Live YouTube channel stats.
    Prefer public Data API via channel id or handle + API key
    (upload-only OAuth lacks channels.list). Fall back to OAuth mine=true.
    """
    handle = youtube_channel_handle()
    cid = youtube_channel_id()
    api_key = (getattr(config, "youtube_api_key", None) or os.getenv("YOUTUBE_API_KEY") or "").strip()

    # 1) Public stats by channel id (preferred) or handle
    if api_key and (cid or handle):
        try:
            params: Dict[str, Any] = {
                "part": "snippet,statistics,brandingSettings",
                "key": api_key,
            }
            if cid:
                params["id"] = cid
            else:
                params["forHandle"] = handle
            resp = requests.get(
                "https://www.googleapis.com/youtube/v3/channels",
                params=params,
                timeout=45,
            )
            data = resp.json() if resp.content else {}
            items = data.get("items") if isinstance(data.get("items"), list) else []
            if resp.status_code < 400 and items:
                return _youtube_card_from_item(items[0], handle_hint=handle)
        except Exception as exc:
            logger.warning("YouTube public channel lookup failed: %s", exc)

    # 2) OAuth mine=true (needs youtube.readonly / youtube scope — may fail with upload-only)
    try:
        from app.publish.credentials import youtube_publish_credentials_ready
        from app.publish.youtube import refresh_youtube_access_token

        if not youtube_publish_credentials_ready(require_refresh_token=True):
            return None
        access = refresh_youtube_access_token()
        resp = requests.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "snippet,statistics,brandingSettings", "mine": "true"},
            headers={"Authorization": f"Bearer {access}"},
            timeout=45,
        )
        data = resp.json() if resp.content else {}
        items = data.get("items") if isinstance(data.get("items"), list) else []
        if resp.status_code >= 400 or not items:
            logger.warning(
                "YouTube channels.list (mine) failed — set YOUTUBE_CHANNEL_ID / HANDLE for public stats: %s",
                data.get("error") or resp.text[:200],
            )
            return None
        return _youtube_card_from_item(items[0], handle_hint=handle)
    except Exception as exc:
        logger.warning("YouTube live metrics unavailable: %s", exc)
        return None


def fetch_tiktok_channel_metrics() -> Optional[Dict[str, Any]]:
    """Live TikTok creator stats via Login Kit user.info."""
    try:
        from app.publish.credentials import tiktok_credentials_ready
        from app.publish.tiktok import refresh_tiktok_access_token

        if not tiktok_credentials_ready(require_access_token=True):
            return None
        tokens = refresh_tiktok_access_token()
        access = tokens.get("access_token") or config.tiktok_access_token
        fields = "open_id,union_id,avatar_url,display_name,username,follower_count,following_count,likes_count,video_count"
        resp = requests.get(
            "https://open.tiktokapis.com/v2/user/info/",
            headers={"Authorization": f"Bearer {access}"},
            params={"fields": fields},
            timeout=45,
        )
        data = resp.json() if resp.content else {}
        if resp.status_code >= 400 or (data.get("error") or {}).get("code") not in (None, "ok", ""):
            # Retry with basic fields only
            resp = requests.get(
                "https://open.tiktokapis.com/v2/user/info/",
                headers={"Authorization": f"Bearer {access}"},
                params={"fields": "open_id,display_name,avatar_url"},
                timeout=45,
            )
            data = resp.json() if resp.content else {}
        user = ((data.get("data") or {}).get("user")) if isinstance(data.get("data"), dict) else {}
        if not user:
            logger.warning("TikTok user.info empty: %s", str(data)[:240])
            return None
        username = _handle(
            str(user.get("username") or "")
            or tiktok_username()
            or str(user.get("display_name") or "")
        )
        display = str(user.get("display_name") or username or "TikTok")
        if username:
            config.tiktok_username = username
            try:
                from dotenv import set_key
                from app.config import ENV_PATH

                set_key(ENV_PATH, "TIKTOK_USERNAME", username)
            except Exception:
                pass
        followers = int(user.get("follower_count") or 0)
        likes = int(user.get("likes_count") or 0)
        videos = int(user.get("video_count") or 0)
        # TikTok user.info does not always return view totals; use likes as secondary.
        url = f"https://www.tiktok.com/@{username}" if username else tiktok_channel_url()
        block = _metric_block(
            secondary_label="Likes",
            secondary_val=_fmt_count(likes) if likes else "0",
        )
        return {
            "id": "tiktok",
            "name": "TikTok",
            "sub_label": f"@{username} · live" if username else f"{display} · live",
            "icon_type": "tiktok",
            "brand_color": "#0284c7",
            "brand_bg": "#e0f2fe",
            "brand_border": "#7dd3fc",
            "channel_url": url,
            "total_views": likes,  # best available engagement proxy when views absent
            "total_views_fmt": _fmt_count(likes),
            "total_followers": followers,
            "total_followers_fmt": _fmt_count(followers),
            "follower_label": "Followers",
            "active_episodes": videos,
            "live": True,
            "metrics": {"24h": dict(block), "7d": dict(block), "30d": dict(block)},
            "views_label": "Total Likes",
        }
    except Exception as exc:
        logger.warning("TikTok live metrics unavailable: %s", exc)
        return None


def placeholder_youtube() -> Dict[str, Any]:
    handle = youtube_channel_handle()
    return _empty_channel(
        channel_id="youtube_shorts",
        name="YouTube Shorts",
        sub_label=f"@{handle} · connect for live stats" if handle else "Connect YouTube for live stats",
        icon_type="youtube",
        brand_color="#ef4444",
        brand_bg="#fee2e2",
        brand_border="#fca5a5",
        channel_url=youtube_channel_url(),
        follower_label="Subscribers",
    )


def placeholder_tiktok() -> Dict[str, Any]:
    user = tiktok_username()
    return _empty_channel(
        channel_id="tiktok",
        name="TikTok",
        sub_label=f"@{user} · connect for live stats" if user else "Connect TikTok for live stats",
        icon_type="tiktok",
        brand_color="#0284c7",
        brand_bg="#e0f2fe",
        brand_border="#7dd3fc",
        channel_url=tiktok_channel_url(),
        follower_label="Followers",
    )


def placeholder_instagram() -> Dict[str, Any]:
    user = instagram_username()
    return _empty_channel(
        channel_id="instagram_reels",
        name="Instagram Reels",
        sub_label=f"@{user} · connect for live stats" if user else "Connect Instagram for live stats",
        icon_type="instagram",
        brand_color="#db2777",
        brand_bg="#fce7f3",
        brand_border="#f472b6",
        channel_url=instagram_channel_url(),
        follower_label="Followers",
    )
