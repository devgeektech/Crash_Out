"""Persist OAuth tokens into .env + in-memory config."""
from __future__ import annotations

from typing import Optional

from dotenv import set_key

from app.config import ENV_PATH, config


def save_youtube_refresh_token(refresh_token: str, *, access_token: Optional[str] = None) -> None:
    token = (refresh_token or "").strip()
    if not token:
        raise ValueError("Empty YouTube refresh token.")
    config.youtube_publish_refresh_token = token
    set_key(ENV_PATH, "YOUTUBE_PUBLISH_REFRESH_TOKEN", token)
    if access_token:
        set_key(ENV_PATH, "YOUTUBE_PUBLISH_ACCESS_TOKEN", access_token.strip())


def save_tiktok_tokens(
    *,
    access_token: str,
    refresh_token: str = "",
    open_id: str = "",
) -> None:
    access = (access_token or "").strip()
    if not access:
        raise ValueError("Empty TikTok access token.")
    config.tiktok_access_token = access
    set_key(ENV_PATH, "TIKTOK_ACCESS_TOKEN", access)
    if refresh_token:
        config.tiktok_refresh_token = refresh_token.strip()
        set_key(ENV_PATH, "TIKTOK_REFRESH_TOKEN", refresh_token.strip())
    if open_id:
        config.tiktok_open_id = open_id.strip()
        set_key(ENV_PATH, "TIKTOK_OPEN_ID", open_id.strip())
