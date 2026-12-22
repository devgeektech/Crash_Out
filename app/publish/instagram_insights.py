"""Fetch Instagram account insights for the dashboard Reels card."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

import requests

from app.config import config
from app.publish.instagram import GRAPH_BASE, instagram_credentials_ready

logger = logging.getLogger("app.publish.instagram_insights")


def _fmt_count(n: int) -> str:
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M".rstrip("0").rstrip(".")
    if n >= 1_000:
        val = n / 1_000
        return f"{val:.1f}K" if val < 100 else f"{int(val)}K"
    return f"{n:,}"


def _fmt_delta(n: int) -> str:
    sign = "+" if n >= 0 else ""
    return f"{sign}{n:,}"


def _token_and_uid() -> Tuple[str, str]:
    from app.publish.instagram import _access_token, _ig_user_id

    token = (_access_token() or "").strip()
    uid = (_ig_user_id() or "").strip()
    if not token or not uid:
        raise RuntimeError("Instagram credentials missing for insights.")
    return token, uid


def _insight_total(items: List[Dict[str, Any]], name: str) -> int:
    for item in items:
        if str(item.get("name") or "") != name:
            continue
        total = item.get("total_value")
        if isinstance(total, dict) and "value" in total:
            try:
                return int(total.get("value") or 0)
            except (TypeError, ValueError):
                return 0
        values = item.get("values")
        if isinstance(values, list) and values:
            try:
                return int((values[-1] or {}).get("value") or 0)
            except (TypeError, ValueError):
                return 0
    return 0


def _fetch_day_totals(token: str, uid: str) -> Dict[str, int]:
    resp = requests.get(
        f"{GRAPH_BASE}/{uid}/insights",
        params={
            "metric": "views,reach,total_interactions,likes,comments,shares,saves",
            "period": "day",
            "metric_type": "total_value",
            "access_token": token,
        },
        timeout=45,
    )
    data = resp.json() if resp.content else {}
    if resp.status_code >= 400 or data.get("error"):
        err = data.get("error") if isinstance(data.get("error"), dict) else {}
        raise RuntimeError(err.get("message") or f"insights failed ({resp.status_code})")
    items = data.get("data") if isinstance(data.get("data"), list) else []
    return {
        "views": _insight_total(items, "views"),
        "reach": _insight_total(items, "reach"),
        "total_interactions": _insight_total(items, "total_interactions"),
        "likes": _insight_total(items, "likes"),
        "comments": _insight_total(items, "comments"),
        "shares": _insight_total(items, "shares"),
        "saves": _insight_total(items, "saves"),
    }


def _media_insight_value(payload: Dict[str, Any], name: str) -> Optional[int]:
    items = payload.get("data") if isinstance(payload.get("data"), list) else []
    for item in items:
        if str(item.get("name") or "") != name:
            continue
        total = item.get("total_value")
        if isinstance(total, dict) and "value" in total:
            try:
                return int(total.get("value") or 0)
            except (TypeError, ValueError):
                return 0
        values = item.get("values")
        if isinstance(values, list) and values and isinstance(values[0], dict):
            try:
                return int(values[0].get("value") or 0)
            except (TypeError, ValueError):
                return 0
    return None


def _fetch_lifetime_media_totals(token: str, uid: str) -> Dict[str, int]:
    """
    Sum lifetime views and interactions across the account's media.
    Account insights with period=day only cover the last 24 hours.
    """
    views = 0
    likes = 0
    comments = 0
    saves = 0
    shares = 0
    counted = 0
    reels = 0
    url: Optional[str] = f"{GRAPH_BASE}/{uid}/media"
    params: Optional[Dict[str, Any]] = {
        "fields": "id,media_type,media_product_type,like_count,comments_count",
        "limit": 50,
        "access_token": token,
    }
    pages = 0
    while url and pages < 20:
        resp = requests.get(url, params=params, timeout=45)
        data = resp.json() if resp.content else {}
        if resp.status_code >= 400 or data.get("error"):
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            raise RuntimeError(err.get("message") or f"media list failed ({resp.status_code})")
        items = data.get("data") if isinstance(data.get("data"), list) else []
        for item in items:
            media_id = str(item.get("id") or "").strip()
            if not media_id:
                continue
            product = str(item.get("media_product_type") or "").upper()
            media_type = str(item.get("media_type") or "").upper()
            if product == "REELS" or (not product and media_type == "VIDEO"):
                reels += 1
            likes += int(item.get("like_count") or 0)
            comments += int(item.get("comments_count") or 0)
            ins = requests.get(
                f"{GRAPH_BASE}/{media_id}/insights",
                params={"metric": "views,saved,shares", "access_token": token},
                timeout=45,
            )
            ij = ins.json() if ins.content else {}
            if ins.status_code >= 400 or ij.get("error"):
                # Older media may reject one metric; retry views alone.
                ins = requests.get(
                    f"{GRAPH_BASE}/{media_id}/insights",
                    params={"metric": "views", "access_token": token},
                    timeout=45,
                )
                ij = ins.json() if ins.content else {}
                if ins.status_code >= 400 or ij.get("error"):
                    err = ij.get("error") if isinstance(ij.get("error"), dict) else {}
                    logger.warning(
                        "Instagram media insights unavailable for %s: %s",
                        media_id,
                        err.get("message") or ins.status_code,
                    )
                    continue
            media_views = _media_insight_value(ij, "views")
            if media_views is not None:
                views += media_views
                counted += 1
            media_saves = _media_insight_value(ij, "saved")
            if media_saves is not None:
                saves += media_saves
            media_shares = _media_insight_value(ij, "shares")
            if media_shares is not None:
                shares += media_shares
        paging = data.get("paging") if isinstance(data.get("paging"), dict) else {}
        url = paging.get("next") or None
        params = None
        pages += 1
    return {
        "views": views,
        "likes": likes,
        "comments": comments,
        "saves": saves,
        "shares": shares,
        "media_with_views": counted,
        "reels": reels,
        "total_interactions": likes + comments + saves + shares,
    }


def _fetch_profile(token: str, uid: str) -> Dict[str, Any]:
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
        raise RuntimeError(err.get("message") or f"profile failed ({resp.status_code})")
    return data


def _engagement_rate(interactions: int, views: int) -> str:
    if views <= 0:
        return "0%"
    return f"{(interactions / views) * 100:.1f}%"


def build_instagram_reels_channel(timeframe: str = "24h") -> Optional[Dict[str, Any]]:
    """
    Live Instagram Reels card payload, or None if credentials unavailable / API error
    (caller keeps placeholder fallback).
    """
    if not instagram_credentials_ready(require_token=True):
        return None
    try:
        token, uid = _token_and_uid()
        profile = _fetch_profile(token, uid)
        lifetime = _fetch_lifetime_media_totals(token, uid)
    except Exception as exc:
        logger.warning("Instagram insights unavailable: %s", exc)
        return None

    username = str(profile.get("username") or config.instagram_account_username or "instagram").lstrip("@")
    followers = int(profile.get("followers_count") or 0)
    media_count = int(profile.get("media_count") or 0)
    views = int(lifetime.get("views") or 0)
    likes = int(lifetime.get("likes") or 0)
    reels = int(lifetime.get("reels") or 0)
    interactions = int(lifetime.get("total_interactions") or 0)
    eng = _engagement_rate(interactions, views)

    from app.studio.metrics_snapshots import apply_growth_to_block, record_and_growth

    # Lifetime media totals + follower snapshot history for growth %.
    growth = record_and_growth("instagram_reels_lifetime", views=views, followers=followers)
    metric_block = apply_growth_to_block(
        {
            "views_delta_count": _fmt_delta(views),
            "views_delta_pct": "—",
            "views_up": True,
            "followers_delta_count": _fmt_delta(0),
            "followers_delta_pct": "—",
            "followers_up": True,
            "avg_duration": "—",
            "engagement_rate": eng,
            "secondary_metric_label": "Reels",
            "secondary_metric_val": f"{reels:,}",
        },
        growth,
    )
    if username:
        try:
            config.instagram_account_username = username
            from dotenv import set_key
            from app.config import ENV_PATH

            set_key(ENV_PATH, "INSTAGRAM_ACCOUNT_USERNAME", username)
        except Exception:
            pass

    return {
        "id": "instagram_reels",
        "name": "Instagram Reels",
        "sub_label": f"@{username} · live Meta insights",
        "icon_type": "instagram",
        "brand_color": "#db2777",
        "brand_bg": "#fce7f3",
        "brand_border": "#f472b6",
        "channel_url": f"https://www.instagram.com/{username}/",
        "total_views": views,
        "total_views_fmt": _fmt_count(views),
        "total_likes": likes,
        "total_likes_fmt": _fmt_count(likes),
        "total_followers": followers,
        "total_followers_fmt": _fmt_count(followers),
        "follower_label": "Followers",
        "active_episodes": media_count,
        "live": True,
        "metrics": {
            "24h": dict(metric_block),
            "7d": dict(metric_block),
            "30d": dict(metric_block),
        },
        "views_label": "Total Views",
        "selected_hint": timeframe,
    }
