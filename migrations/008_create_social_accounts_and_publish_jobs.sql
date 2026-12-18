-- Migration: 008_create_social_accounts_and_publish_jobs.sql
-- Encrypted social publishing accounts (Settings UI; no .env required for clients)
-- + durable publish job history for Gate 4.

CREATE TABLE IF NOT EXISTS social_accounts (
    id BIGSERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    platform VARCHAR(32) NOT NULL,
    account_label VARCHAR(255) NOT NULL DEFAULT '',
    external_user_id VARCHAR(255) NOT NULL DEFAULT '',
    username VARCHAR(255) NOT NULL DEFAULT '',
    client_id_enc TEXT NOT NULL DEFAULT '',
    client_secret_enc TEXT NOT NULL DEFAULT '',
    access_token_enc TEXT NOT NULL DEFAULT '',
    refresh_token_enc TEXT NOT NULL DEFAULT '',
    scopes TEXT NOT NULL DEFAULT '',
    redirect_uri TEXT NOT NULL DEFAULT '',
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    connected BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT social_accounts_platform_chk
        CHECK (platform IN ('youtube', 'tiktok', 'instagram', 'shopify'))
);

CREATE INDEX IF NOT EXISTS idx_social_accounts_user_platform
    ON social_accounts (user_id, platform);

CREATE INDEX IF NOT EXISTS idx_social_accounts_active
    ON social_accounts (user_id, platform, is_active)
    WHERE is_active = TRUE;

CREATE UNIQUE INDEX IF NOT EXISTS uq_social_accounts_user_platform_external
    ON social_accounts (user_id, platform, external_user_id)
    WHERE external_user_id <> '';

CREATE TABLE IF NOT EXISTS publish_jobs (
    id BIGSERIAL PRIMARY KEY,
    episode_id VARCHAR(128) NOT NULL,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    platform VARCHAR(32) NOT NULL,
    social_account_id BIGINT REFERENCES social_accounts(id) ON DELETE SET NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    external_media_id VARCHAR(255) NOT NULL DEFAULT '',
    external_url TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    result JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    published_at TIMESTAMPTZ,
    CONSTRAINT publish_jobs_platform_chk
        CHECK (platform IN ('youtube_shorts', 'tiktok', 'instagram_reels', 'shopify'))
);

CREATE INDEX IF NOT EXISTS idx_publish_jobs_episode
    ON publish_jobs (episode_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_publish_jobs_user_platform
    ON publish_jobs (user_id, platform, created_at DESC);
