"""Live channel metrics + correct profile URLs for the dashboard cards."""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional, Tuple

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
    views_delta_pct: str = "—",
    followers_delta_pct: str = "—",
    engagement_rate: str = "0%",
    secondary_label: str = "—",
    secondary_val: str = "0",
) -> Dict[str, Any]:
    return {
        "views_delta_count": _fmt_delta(views_delta),
        "views_delta_pct": views_delta_pct,
        "views_up": views_delta >= 0,
        "followers_delta_count": _fmt_delta(followers_delta),
        "followers_delta_pct": followers_delta_pct,
        "followers_up": followers_delta >= 0,
        "avg_duration": "—",
        "engagement_rate": engagement_rate,
        "secondary_metric_label": secondary_label,
        "secondary_metric_val": secondary_val,
    }


def _engagement_pct(interactions: int, views: int) -> str:
    if views <= 0:
        return "0%"
    return f"{(interactions / views) * 100:.1f}%"


def _with_growth(
    platform: str,
    *,
    views: int,
    followers: int,
    engagement_rate: str,
    secondary_label: str,
    secondary_val: str,
) -> Dict[str, Any]:
    from app.studio.metrics_snapshots import apply_growth_to_block, record_and_growth

    block = _metric_block(
        engagement_rate=engagement_rate,
        secondary_label=secondary_label,
        secondary_val=secondary_val,
    )
    growth = record_and_growth(platform, views=views, followers=followers)
    return apply_growth_to_block(block, growth)


def _youtube_upload_totals(api_key: str, channel_id: str) -> Optional[Dict[str, int]]:
    """Sum likes, comments, and views across every upload on the channel."""
    try:
        meta = requests.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "contentDetails", "id": channel_id, "key": api_key},
            timeout=30,
        )
        mdata = meta.json() if meta.content else {}
        items = mdata.get("items") if isinstance(mdata.get("items"), list) else []
        if meta.status_code >= 400 or not items:
            return None
        uploads = (
            ((items[0].get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
            or ""
        )
        if not uploads:
            return None

        ids = []
        page_token = ""
        for _ in range(20):
            params: Dict[str, Any] = {
                "part": "contentDetails",
                "playlistId": uploads,
                "maxResults": 50,
                "key": api_key,
            }
            if page_token:
                params["pageToken"] = page_token
            pl = requests.get(
                "https://www.googleapis.com/youtube/v3/playlistItems",
                params=params,
                timeout=30,
            )
            pdata = pl.json() if pl.content else {}
            if pl.status_code >= 400:
                return None
            for it in pdata.get("items") or []:
                vid = str((it.get("contentDetails") or {}).get("videoId") or "").strip()
                if vid:
                    ids.append(vid)
            page_token = str(pdata.get("nextPageToken") or "")
            if not page_token:
                break

        likes = comments = views = 0
        for start in range(0, len(ids), 50):
            batch = ids[start : start + 50]
            vids = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "statistics", "id": ",".join(batch), "key": api_key},
                timeout=30,
            )
            vdata = vids.json() if vids.content else {}
            if vids.status_code >= 400:
                return None
            for it in vdata.get("items") or []:
                st = it.get("statistics") or {}
                likes += int(st.get("likeCount") or 0)
                comments += int(st.get("commentCount") or 0)
                views += int(st.get("viewCount") or 0)
        return {"likes": likes, "comments": comments, "views": views, "videos": len(ids)}
    except Exception as exc:
        logger.debug("YouTube upload totals failed: %s", exc)
        return None


def _youtube_recent_engagement(api_key: str, channel_id: str) -> Tuple[str, int, int]:
    """
    Engagement ≈ (likes + comments) / views across recent uploads.
    Returns (rate_str, interactions, recent_views).
    """
    try:
        meta = requests.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "contentDetails", "id": channel_id, "key": api_key},
            timeout=30,
        )
        mdata = meta.json() if meta.content else {}
        items = mdata.get("items") if isinstance(mdata.get("items"), list) else []
        if meta.status_code >= 400 or not items:
            return "0%", 0, 0
        uploads = (
            ((items[0].get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
            or ""
        )
        if not uploads:
            return "0%", 0, 0
        pl = requests.get(
            "https://www.googleapis.com/youtube/v3/playlistItems",
            params={
                "part": "contentDetails",
                "playlistId": uploads,
                "maxResults": 15,
                "key": api_key,
            },
            timeout=30,
        )
        pdata = pl.json() if pl.content else {}
        pitems = pdata.get("items") if isinstance(pdata.get("items"), list) else []
        ids = [
            str((it.get("contentDetails") or {}).get("videoId") or "").strip()
            for it in pitems
        ]
        ids = [i for i in ids if i][:15]
        if not ids:
            return "0%", 0, 0
        vids = requests.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={
                "part": "statistics",
                "id": ",".join(ids),
                "key": api_key,
            },
            timeout=30,
        )
        vdata = vids.json() if vids.content else {}
        vitems = vdata.get("items") if isinstance(vdata.get("items"), list) else []
        likes = comments = views = 0
        for it in vitems:
            st = it.get("statistics") or {}
            likes += int(st.get("likeCount") or 0)
            comments += int(st.get("commentCount") or 0)
            views += int(st.get("viewCount") or 0)
        interactions = likes + comments
        return _engagement_pct(interactions, views), interactions, views
    except Exception as exc:
        logger.debug("YouTube engagement sample failed: %s", exc)
        return "0%", 0, 0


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


PUBLISH_CONNECT_URL = "/settings?focus=publishing#publishing"


def _empty_channel(
    *,
    channel_id: str,
    name: str,
    sub_label: str,
    icon_type: str,
    brand_color: str,
    brand_bg: str,
    brand_border: str,
    channel_url: str = "",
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
        # No outbound Channel link until Settings shows Connected.
        "channel_url": (channel_url or "").strip(),
        "connect_url": PUBLISH_CONNECT_URL,
        "connected": False,
        "total_views": 0,
        "total_views_fmt": "0",
        "total_likes": 0,
        "total_likes_fmt": "0",
        "views_label": "Total Views",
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
    api_key = (getattr(config, "youtube_api_key", None) or os.getenv("YOUTUBE_API_KEY") or "").strip()
    eng = "0%"
    likes: Optional[int] = None
    if api_key and cid:
        eng, _, _ = _youtube_recent_engagement(api_key, cid)
        totals = _youtube_upload_totals(api_key, cid)
        if totals is not None:
            likes = int(totals.get("likes") or 0)
    block = _with_growth(
        "youtube_shorts",
        views=views,
        followers=subs,
        engagement_rate=eng,
        secondary_label="Videos",
        secondary_val=f"{videos:,}",
    )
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
        "total_likes": likes if likes is not None else 0,
        "total_likes_fmt": _fmt_count(likes) if likes is not None else "—",
        "total_followers": subs,
        "total_followers_fmt": _fmt_count(subs),
        "follower_label": "Subscribers",
        "views_label": "Total Views",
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
            logger.warning(
                "YouTube public channels.list failed (key/id path) — check YOUTUBE_API_KEY + Data API v3: %s",
                data.get("error") or resp.text[:240],
            )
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


def _tiktok_video_totals(access_token: str) -> Optional[Dict[str, int]]:
    """Sum view and like counts from the creator's TikTok videos. Requires video.list."""
    if not access_token:
        return None
    views = 0
    likes = 0
    count = 0
    cursor = None
    try:
        for _ in range(20):
            body: Dict[str, Any] = {"max_count": 20}
            if cursor is not None:
                body["cursor"] = cursor
            resp = requests.post(
                "https://open.tiktokapis.com/v2/video/list/",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                params={"fields": "id,view_count,like_count"},
                json=body,
                timeout=30,
            )
            data = resp.json() if resp.content else {}
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            if resp.status_code >= 400 or str(err.get("code") or "").lower() not in {"", "ok"}:
                logger.info(
                    "TikTok video list unavailable for view counts: %s",
                    err.get("code") or resp.status_code,
                )
                return None
            payload = data.get("data") if isinstance(data.get("data"), dict) else {}
            for video in payload.get("videos") or []:
                views += int(video.get("view_count") or 0)
                likes += int(video.get("like_count") or 0)
                count += 1
            if not payload.get("has_more"):
                break
            cursor = payload.get("cursor")
            if cursor is None:
                break
        return {"views": views, "likes": likes, "videos": count}
    except Exception as exc:
        logger.warning("TikTok video list failed: %s", exc)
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
        # user.info.stats fields need that scope on the TikTok app + Connect grant.
        fields = (
            "open_id,union_id,avatar_url,display_name,username,"
            "follower_count,following_count,likes_count,video_count"
        )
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
                params={"fields": "open_id,display_name,avatar_url,username"},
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
        # Video view counts come from /v2/video/list/, which requires the video.list scope.
        video_totals = _tiktok_video_totals(access)
        views = video_totals.get("views") if video_totals is not None else None
        url = f"https://www.tiktok.com/@{username}" if username else tiktok_channel_url()
        if views is not None:
            eng = _engagement_pct(likes, views)
        else:
            eng = _engagement_pct(likes, followers) if followers > 0 else ("0%" if likes <= 0 else "new")
        block = _with_growth(
            "tiktok" if views is not None else "tiktok_likes",
            views=views if views is not None else likes,
            followers=followers,
            engagement_rate=eng,
            secondary_label="Videos",
            secondary_val=f"{videos:,}",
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
            "total_views": views if views is not None else 0,
            "total_views_fmt": _fmt_count(views) if views is not None else "—",
            "views_available": views is not None,
            "total_likes": likes,
            "total_likes_fmt": _fmt_count(likes),
            "total_followers": followers,
            "total_followers_fmt": _fmt_count(followers),
            "follower_label": "Followers",
            "active_episodes": videos,
            "live": True,
            "metrics": {"24h": dict(block), "7d": dict(block), "30d": dict(block)},
            "views_label": "Total Views",
        }
    except Exception as exc:
        logger.warning("TikTok live metrics unavailable: %s", exc)
        return None


def placeholder_youtube() -> Dict[str, Any]:
    return _empty_channel(
        channel_id="youtube_shorts",
        name="YouTube Shorts",
        sub_label="Connect YouTube for live stats",
        icon_type="youtube",
        brand_color="#ef4444",
        brand_bg="#fee2e2",
        brand_border="#fca5a5",
        channel_url="",
        follower_label="Subscribers",
    )


def placeholder_tiktok() -> Dict[str, Any]:
    return _empty_channel(
        channel_id="tiktok",
        name="TikTok",
        sub_label="Connect TikTok for live stats",
        icon_type="tiktok",
        brand_color="#0284c7",
        brand_bg="#e0f2fe",
        brand_border="#7dd3fc",
        channel_url="",
        follower_label="Followers",
    )


def placeholder_instagram() -> Dict[str, Any]:
    return _empty_channel(
        channel_id="instagram_reels",
        name="Instagram Reels",
        sub_label="Connect Instagram for live stats",
        icon_type="instagram",
        brand_color="#db2777",
        brand_bg="#fce7f3",
        brand_border="#f472b6",
        channel_url="",
        follower_label="Followers",
    )
