"""
Crash Out configuration — Vidu Q4 Preview credentials + persona re-exports.
"""
import os
from typing import Optional
from pydantic import BaseModel
from dotenv import load_dotenv, set_key

from app.core.personas import (  # noqa: F401 — re-exported for existing imports
    CHARACTERS,
    EPISODE_HOA_VIOLATION,
    SCENE_COUNT,
    SCENE_DURATION_SEC,
    EPISODE_DURATION_SEC,
    SCRIPTWRITER_PROMPT_MAX_TOKENS,
    SCRIPTWRITER_PROMPT_TARGET_TOKENS,
    VIDU_PROMPT_MAX_CHARS,
    VIDU_PROMPT_MAX_TOKENS,
    VIDU_PROMPT_TARGET_TOKENS,
    get_vidu_system_style_prefix,
    get_vidu_character_persona_prompt,
)

ENV_PATH = os.path.join(os.path.dirname(__file__), "..", ".env")
load_dotenv(ENV_PATH)


class PlatformCredentials(BaseModel):
    vidu_email: str = os.getenv("VIDU_EMAIL", "")
    vidu_api_key: str = os.getenv("VIDU_API_KEY", "")
    vidu_base_url: str = os.getenv("VIDU_BASE_URL", "https://api.vidu.com")
    vidu_model: str = os.getenv("VIDU_MODEL", "viduq4-preview")
    vidu_reference_model: str = os.getenv("VIDU_REFERENCE_MODEL", "viduq4-preview")
    vidu_resolution: str = os.getenv("VIDU_RESOLUTION", "540p")
    vidu_poll_timeout_sec: int = int(os.getenv("VIDU_POLL_TIMEOUT_SEC", "1800"))
    vidu_prompt_max_tokens: int = int(
        os.getenv("VIDU_PROMPT_MAX_TOKENS", str(VIDU_PROMPT_MAX_TOKENS))
    )
    vidu_prompt_target_tokens: int = int(
        os.getenv("VIDU_PROMPT_TARGET_TOKENS", str(VIDU_PROMPT_TARGET_TOKENS))
    )
    # Per-scene Vidu prompt stays character-budgeted (1980 target / 2000 hard).
    vidu_prompt_max_chars: int = int(
        os.getenv("VIDU_PROMPT_MAX_CHARS", str(VIDU_PROMPT_MAX_CHARS))
    )
    # Agent 1 scriptwriter SYSTEM prompt budget (tokens); user pitch message is separate.
    scriptwriter_prompt_max_tokens: int = int(
        os.getenv("SCRIPTWRITER_PROMPT_MAX_TOKENS", str(SCRIPTWRITER_PROMPT_MAX_TOKENS))
    )
    scriptwriter_prompt_target_tokens: int = int(
        os.getenv(
            "SCRIPTWRITER_PROMPT_TARGET_TOKENS",
            str(SCRIPTWRITER_PROMPT_TARGET_TOKENS),
        )
    )

    # Agent 0 — friction scoring / embeddings (optional; heuristic fallback)
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    # Org Admin key (sk-admin-…) for live Costs / Usage APIs — not for model calls
    openai_admin_key: str = os.getenv("OPENAI_ADMIN_KEY", "")
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-6-luna")
    openai_embed_model: str = os.getenv("OPENAI_EMBED_MODEL", "text-embedding-3-small")

    # Agent 0 Layer A
    newsapi_api_key: str = os.getenv("NEWSAPI_API_KEY", "")
    gnews_api_key: str = os.getenv("GNEWS_API_KEY", "")
    serpapi_api_key: str = os.getenv("SERPAPI_API_KEY", "")

    # Agent 0 Layer B
    reddit_client_id: str = os.getenv("REDDIT_CLIENT_ID", "")
    reddit_client_secret: str = os.getenv("REDDIT_CLIENT_SECRET", "")
    reddit_user_agent: str = os.getenv("REDDIT_USER_AGENT", "CrashOutAgent0/1.0")
    youtube_api_key: str = os.getenv("YOUTUBE_API_KEY", "")

    # Gate 4 — IG/Shopify stub mode only (YT/TT always live): auto | live | dummy
    publish_mode: str = os.getenv("PUBLISH_MODE", "auto").strip().lower() or "auto"

    # Gate 4 — YouTube Shorts publishing (OAuth; not the public Data API key above)
    youtube_publish_client_id: str = os.getenv("YOUTUBE_PUBLISH_CLIENT_ID", "")
    youtube_publish_client_secret: str = os.getenv("YOUTUBE_PUBLISH_CLIENT_SECRET", "")
    # Optional override path; defaults live in app.publish.youtube.YOUTUBE_OAUTH_WEB_CLIENT
    youtube_publish_client_secrets_file: str = os.getenv(
        "YOUTUBE_PUBLISH_CLIENT_SECRETS_FILE", ""
    )
    youtube_publish_account_email: str = os.getenv("YOUTUBE_PUBLISH_ACCOUNT_EMAIL", "")
    # Public channel handle / id for dashboard Channel links (without @)
    youtube_channel_handle: str = os.getenv("YOUTUBE_CHANNEL_HANDLE", "")
    youtube_channel_id: str = os.getenv("YOUTUBE_CHANNEL_ID", "")
    youtube_publish_scopes: str = os.getenv(
        "YOUTUBE_PUBLISH_SCOPES", "https://www.googleapis.com/auth/youtube.upload"
    )
    youtube_publish_refresh_token: str = os.getenv("YOUTUBE_PUBLISH_REFRESH_TOKEN", "")
    youtube_publish_redirect_uri: str = os.getenv(
        "YOUTUBE_PUBLISH_REDIRECT_URI", "http://localhost:8000/oauth/youtube/callback"
    )

    # Gate 4 — TikTok Content Posting API
    tiktok_client_key: str = os.getenv("TIKTOK_CLIENT_KEY", "")
    tiktok_client_secret: str = os.getenv("TIKTOK_CLIENT_SECRET", "")
    tiktok_redirect_uri: str = os.getenv(
        "TIKTOK_REDIRECT_URI", "http://localhost:8000/oauth/tiktok/callback"
    )
    tiktok_scopes: str = os.getenv(
        "TIKTOK_SCOPES",
        "user.info.basic,user.info.profile,user.info.stats,video.upload,video.publish",
    )
    tiktok_access_token: str = os.getenv("TIKTOK_ACCESS_TOKEN", "")
    tiktok_refresh_token: str = os.getenv("TIKTOK_REFRESH_TOKEN", "")
    tiktok_open_id: str = os.getenv("TIKTOK_OPEN_ID", "")
    # Public TikTok @username for dashboard Channel links (without @)
    tiktok_username: str = os.getenv("TIKTOK_USERNAME", "")

    # Gate 4 — Instagram Reels (Meta Unified Login OAuth / system-user token)
    instagram_app_id: str = os.getenv("INSTAGRAM_APP_ID", "")
    instagram_app_secret: str = os.getenv("INSTAGRAM_APP_SECRET", "")
    instagram_config_id: str = os.getenv("INSTAGRAM_CONFIG_ID", "")
    instagram_access_token: str = os.getenv("INSTAGRAM_ACCESS_TOKEN", "")
    instagram_user_id: str = os.getenv("INSTAGRAM_USER_ID", "")
    instagram_account_username: str = os.getenv("INSTAGRAM_ACCOUNT_USERNAME", "")
    instagram_system_user_id: str = os.getenv("INSTAGRAM_SYSTEM_USER_ID", "")
    instagram_redirect_uri: str = os.getenv(
        "INSTAGRAM_REDIRECT_URI", "https://admin.crashout.tv/oauth/instagram/callback"
    )
    # Set after a successful Instagram OAuth connection
    instagram_local_redirect_uri: str = os.getenv(
        "INSTAGRAM_LOCAL_REDIRECT_URI", "https://localhost:8443/oauth/instagram/callback"
    )
    instagram_publish_connected: str = os.getenv("INSTAGRAM_PUBLISH_CONNECTED", "")
    shopify_publish_connected: str = os.getenv("SHOPIFY_PUBLISH_CONNECTED", "")

    # Agent 0 ops
    database_url: str = os.getenv("DATABASE_URL", "")
    telegram_bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    telegram_chat_id: str = os.getenv("TELEGRAM_CHAT_ID", "")
    agent0_schedule_enabled: str = os.getenv("AGENT0_SCHEDULE_ENABLED", "false")
    # Live OpenAI Agent M take + Top-10 AI summaries (default on; set AGENT0_LIVE_TAKE=0 to disable)
    agent0_live_take: str = os.getenv("AGENT0_LIVE_TAKE", "true")

    # AWS S3 Storage
    aws_s3_bucket: str = os.getenv("AWS_S3_BUCKET", "")
    aws_region: str = os.getenv("AWS_REGION", "us-east-1")
    aws_access_key_id: str = os.getenv("AWS_ACCESS_KEY_ID", "")
    aws_secret_access_key: str = os.getenv("AWS_SECRET_ACCESS_KEY", "")
    aws_endpoint_url: str = os.getenv("AWS_ENDPOINT_URL", "")

    # Temporal Workflow Orchestration
    temporal_host: str = os.getenv("TEMPORAL_HOST", "localhost:7233")
    temporal_namespace: str = os.getenv("TEMPORAL_NAMESPACE", "default")
    temporal_task_queue: str = os.getenv("TEMPORAL_TASK_QUEUE", "crash-out-production-queue")

    # mock = never call Vidu; vidu = live API (requires key + credits)
    video_engine: str = os.getenv("VIDEO_ENGINE", "vidu").strip().lower() or "vidu"
    # Alert when GET /ent/v2/credits remaining falls below this value
    vidu_low_credit_threshold: int = int(os.getenv("VIDU_LOW_CREDIT_THRESHOLD", "5000") or 5000)

    video_aspect_ratio: str = "9:16"
    scene_duration_seconds: int = SCENE_DURATION_SEC
    total_scenes: int = SCENE_COUNT
    # Fixed attached script runtime (~55s); keep 60 as merge target ceiling.
    total_duration_seconds: int = 55
    fps: int = 24
    active_video_engine: str = os.getenv("VIDEO_ENGINE", "vidu").strip().lower() or "vidu"


config = PlatformCredentials()


def update_vidu_credentials(
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    reference_model: Optional[str] = None,
    resolution: Optional[str] = None,
) -> None:
    """Update in-memory config and persist selected values to .env."""
    if api_key is not None:
        cleaned = api_key.strip()
        config.vidu_api_key = cleaned
        set_key(ENV_PATH, "VIDU_API_KEY", cleaned)
    if model is not None:
        cleaned = model.strip()
        config.vidu_model = cleaned
        set_key(ENV_PATH, "VIDU_MODEL", cleaned)
    if reference_model is not None:
        cleaned = reference_model.strip()
        config.vidu_reference_model = cleaned
        set_key(ENV_PATH, "VIDU_REFERENCE_MODEL", cleaned)
    if resolution is not None:
        cleaned = resolution.strip()
        config.vidu_resolution = cleaned
        set_key(ENV_PATH, "VIDU_RESOLUTION", cleaned)
