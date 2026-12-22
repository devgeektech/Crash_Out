-- Migration: 001_initial_schema.sql
-- Description: Single schema migration for Crash Out.
-- Creates the current schema on a new database and brings an existing database
-- created by the earlier migrations up to the same structure without dropping stored rows.

-- pgvector is optional. When its files are installed, embeddings use vector(1536).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
        CREATE EXTENSION IF NOT EXISTS vector;
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- Tables
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    email VARCHAR(255) NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    display_name VARCHAR(255) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    vidu_api_key_enc TEXT NOT NULL DEFAULT '',
    vidu_email VARCHAR(255) NOT NULL DEFAULT '',
    vidu_model VARCHAR(100) NOT NULL DEFAULT '',
    vidu_reference_model VARCHAR(100) NOT NULL DEFAULT '',
    vidu_resolution VARCHAR(50) NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    telegram_bot_token_enc TEXT NOT NULL DEFAULT '',
    telegram_chat_id TEXT NOT NULL DEFAULT ''::character varying,
    telegram_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    notify_hitl BOOLEAN NOT NULL DEFAULT TRUE,
    notify_errors BOOLEAN NOT NULL DEFAULT TRUE,
    notify_published BOOLEAN NOT NULL DEFAULT TRUE,
    openai_api_key_enc TEXT NOT NULL DEFAULT '',
    openai_model VARCHAR(100) NOT NULL DEFAULT ''
);

ALTER TABLE user_settings
    ADD COLUMN IF NOT EXISTS telegram_bot_token_enc TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS telegram_chat_id TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS telegram_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS notify_hitl BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS notify_errors BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS notify_published BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS openai_api_key_enc TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS openai_model VARCHAR(100) NOT NULL DEFAULT '';

ALTER TABLE user_settings
    ALTER COLUMN telegram_chat_id TYPE TEXT;

CREATE TABLE IF NOT EXISTS episodes (
    id VARCHAR(100) PRIMARY KEY,
    title VARCHAR(255) NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'DRAFT',
    current_gateway INTEGER NOT NULL DEFAULT 1,
    cultural_hook TEXT DEFAULT '',
    merch_punchline TEXT DEFAULT '',
    payload JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    tokens INTEGER NOT NULL DEFAULT 0,
    episode_number INTEGER DEFAULT 0,
    user_id INTEGER
);

ALTER TABLE episodes ADD COLUMN IF NOT EXISTS tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE episodes ADD COLUMN IF NOT EXISTS episode_number INTEGER DEFAULT 0;
ALTER TABLE episodes ADD COLUMN IF NOT EXISTS user_id INTEGER;

CREATE TABLE IF NOT EXISTS system_audit_logs (
    id SERIAL PRIMARY KEY,
    event_type VARCHAR(100) NOT NULL,
    actor VARCHAR(100) DEFAULT 'system',
    details JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    episode_id VARCHAR
);

ALTER TABLE system_audit_logs ADD COLUMN IF NOT EXISTS episode_id VARCHAR;

CREATE TABLE IF NOT EXISTS agent0_pitch_runs (
    id SERIAL PRIMARY KEY,
    run_date DATE NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS agent0_raw_items (
    id SERIAL PRIMARY KEY,
    run_date DATE NOT NULL,
    layer TEXT,
    title TEXT,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS agent0_episode_topics (
    episode_id TEXT PRIMARY KEY,
    title TEXT,
    embedding TEXT,
    label_text TEXT,
    approved_at TIMESTAMPTZ DEFAULT NOW()
);

ALTER TABLE agent0_episode_topics DROP COLUMN IF EXISTS label;

CREATE TABLE IF NOT EXISTS generated_pitches (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_date DATE NOT NULL,
    rank INT,
    headline TEXT NOT NULL,
    youth_sentiment_summary TEXT,
    crash_out_angle TEXT NOT NULL,
    proposed_merch_hook TEXT,
    sensitivity_flag TEXT DEFAULT 'SAFE',
    consensus_score FLOAT DEFAULT 0.0,
    sources JSONB,
    score_breakdown JSONB,
    embedding TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS pitches (
    id SERIAL PRIMARY KEY,
    episode_id VARCHAR(100) NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    pitch_number INTEGER NOT NULL,
    title VARCHAR(255) NOT NULL,
    hook TEXT DEFAULT '',
    synopsis TEXT DEFAULT '',
    target_audience VARCHAR(255) DEFAULT '',
    merch_idea TEXT DEFAULT '',
    is_selected BOOLEAN NOT NULL DEFAULT FALSE,
    payload JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS scripts (
    id SERIAL PRIMARY KEY,
    episode_id VARCHAR(100) NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    video_number INTEGER NOT NULL,
    scene_title VARCHAR(255) NOT NULL DEFAULT '',
    character VARCHAR(100) DEFAULT '',
    dialogue TEXT DEFAULT '',
    visual_prompt TEXT DEFAULT '',
    audio_prompt TEXT DEFAULT '',
    duration_sec INTEGER DEFAULT 11,
    payload JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

ALTER TABLE scripts ALTER COLUMN duration_sec SET DEFAULT 11;

CREATE TABLE IF NOT EXISTS notifications (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    category VARCHAR(50) NOT NULL,
    title VARCHAR(255) NOT NULL,
    message TEXT NOT NULL,
    deep_link VARCHAR(500) NOT NULL DEFAULT '',
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    telegram_sent BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    episode_id VARCHAR
);

ALTER TABLE notifications ADD COLUMN IF NOT EXISTS episode_id VARCHAR;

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
    published_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS schema_migrations (
    version VARCHAR(100) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    applied_at TIMESTAMPTZ DEFAULT NOW(),
    execution_time_ms INTEGER NOT NULL DEFAULT 0
);

-- Compatibility view and redundant indexes from the earlier schema.
DROP VIEW IF EXISTS script;
DROP INDEX IF EXISTS idx_users_email;
DROP INDEX IF EXISTS idx_scripts_episode;

-- ---------------------------------------------------------------------------
-- Column types used by earlier databases
-- ---------------------------------------------------------------------------

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'users'
          AND column_name = 'created_at' AND data_type = 'double precision'
    ) THEN
        ALTER TABLE users
            ALTER COLUMN created_at TYPE TIMESTAMPTZ USING to_timestamp(created_at),
            ALTER COLUMN updated_at TYPE TIMESTAMPTZ USING to_timestamp(updated_at);
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'user_settings'
          AND column_name = 'updated_at' AND data_type = 'double precision'
    ) THEN
        ALTER TABLE user_settings
            ALTER COLUMN updated_at TYPE TIMESTAMPTZ USING to_timestamp(updated_at);
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'agent0_pitch_runs'
          AND column_name = 'run_date' AND data_type = 'text'
    ) THEN
        ALTER TABLE agent0_pitch_runs
            ALTER COLUMN run_date TYPE DATE USING run_date::date;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'agent0_raw_items'
          AND column_name = 'run_date' AND data_type = 'text'
    ) THEN
        ALTER TABLE agent0_raw_items
            ALTER COLUMN run_date TYPE DATE USING run_date::date;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'generated_pitches'
          AND column_name = 'run_date' AND data_type = 'text'
    ) THEN
        ALTER TABLE generated_pitches
            ALTER COLUMN run_date TYPE DATE USING run_date::date;
    END IF;
END $$;

ALTER TABLE users
    ALTER COLUMN created_at SET DEFAULT NOW(),
    ALTER COLUMN updated_at SET DEFAULT NOW();
ALTER TABLE user_settings
    ALTER COLUMN updated_at SET DEFAULT NOW();

-- ---------------------------------------------------------------------------
-- Data cleanup needed before constraints and unique indexes
-- ---------------------------------------------------------------------------

UPDATE episodes e
SET user_id = NULL
WHERE user_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = e.user_id);

DELETE FROM pitches WHERE episode_id IS NULL;
DELETE FROM pitches p
USING pitches newer
WHERE p.episode_id = newer.episode_id
  AND p.pitch_number = newer.pitch_number
  AND p.id < newer.id;

ALTER TABLE pitches ALTER COLUMN episode_id SET NOT NULL;

WITH ranked AS (
    SELECT id,
           row_number() OVER (PARTITION BY episode_id ORDER BY updated_at DESC NULLS LAST, id DESC) AS rn
    FROM pitches
    WHERE is_selected
)
UPDATE pitches p
SET is_selected = FALSE
FROM ranked r
WHERE p.id = r.id AND r.rn > 1;

DELETE FROM generated_pitches g
USING (
    SELECT id,
           row_number() OVER (
               PARTITION BY run_date, lower(btrim(headline))
               ORDER BY (embedding IS NOT NULL AND btrim(embedding::text) <> '') DESC,
                        created_at DESC NULLS LAST,
                        id
           ) AS rn
    FROM generated_pitches
) d
WHERE g.id = d.id
  AND d.rn > 1;

DELETE FROM agent0_raw_items WHERE upper(coalesce(layer, '')) = 'C';

WITH ranked AS (
    SELECT id,
           row_number() OVER (
               PARTITION BY user_id, platform
               ORDER BY connected DESC, updated_at DESC, id DESC
           ) AS rn
    FROM social_accounts
    WHERE is_active
)
UPDATE social_accounts s
SET is_active = FALSE
FROM ranked r
WHERE s.id = r.id AND r.rn > 1;

ALTER TABLE publish_jobs DROP CONSTRAINT IF EXISTS publish_jobs_platform_chk;
UPDATE publish_jobs SET platform = 'youtube' WHERE platform = 'youtube_shorts';
UPDATE publish_jobs SET platform = 'instagram' WHERE platform = 'instagram_reels';

DELETE FROM publish_jobs p
WHERE NOT EXISTS (SELECT 1 FROM episodes e WHERE e.id = p.episode_id);

UPDATE notifications n
SET user_id = NULL
WHERE user_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = n.user_id);

DELETE FROM agent0_episode_topics t
WHERE NOT EXISTS (SELECT 1 FROM episodes e WHERE e.id = t.episode_id);

-- Repeated raw trend items: same date, layer, title, and content. Only fetched_at differs.
DELETE FROM agent0_raw_items r
USING (
    SELECT id,
           row_number() OVER (
               PARTITION BY run_date, coalesce(layer, ''), coalesce(title, ''), payload - 'fetched_at'
               ORDER BY id
           ) AS rn
    FROM agent0_raw_items
) d
WHERE r.id = d.id
  AND d.rn > 1;

-- Repeated pitch runs: same date and content. Only generated_at differs.
DELETE FROM agent0_pitch_runs r
USING (
    SELECT id,
           row_number() OVER (
               PARTITION BY run_date, payload - 'generated_at' - 'run_date'
               ORDER BY id
           ) AS rn
    FROM agent0_pitch_runs
) d
WHERE r.id = d.id
  AND d.rn > 1;

-- ---------------------------------------------------------------------------
-- JSON fields that repeat stored columns or child rows
-- ---------------------------------------------------------------------------

UPDATE episodes
SET payload = payload
    - 'id'
    - 'title'
    - 'status'
    - 'current_gateway'
    - 'cultural_hook'
    - 'merch_punchline'
    - 'created_at'
    - 'updated_at'
    - 'episode_number'
    - 'user_id'
    - 'available_concepts'
    - 'script'
    - 'selected_concept'
WHERE jsonb_typeof(payload) = 'object';

UPDATE pitches
SET payload = payload
    - CASE WHEN payload->>'title' = title OR payload->>'headline' = title THEN 'title' ELSE '' END
    - CASE WHEN payload->>'headline' = title THEN 'headline' ELSE '' END
    - CASE WHEN coalesce(payload->>'hook', payload->>'cultural_hook') = hook THEN 'hook' ELSE '' END
    - CASE WHEN coalesce(payload->>'hook', payload->>'cultural_hook') = hook THEN 'cultural_hook' ELSE '' END
    - CASE WHEN coalesce(payload->>'synopsis', payload->>'premise') = synopsis THEN 'synopsis' ELSE '' END
    - CASE WHEN coalesce(payload->>'synopsis', payload->>'premise') = synopsis THEN 'premise' ELSE '' END
    - CASE WHEN coalesce(payload->>'target_audience', payload->>'youth_sentiment_summary') = target_audience THEN 'target_audience' ELSE '' END
    - CASE WHEN coalesce(payload->>'target_audience', payload->>'youth_sentiment_summary') = target_audience THEN 'youth_sentiment_summary' ELSE '' END
    - CASE WHEN coalesce(payload->>'merch_idea', payload->>'proposed_merch_hook', payload->>'suggested_merch') = merch_idea THEN 'merch_idea' ELSE '' END
    - CASE WHEN coalesce(payload->>'merch_idea', payload->>'proposed_merch_hook', payload->>'suggested_merch') = merch_idea THEN 'proposed_merch_hook' ELSE '' END
    - CASE WHEN coalesce(payload->>'merch_idea', payload->>'proposed_merch_hook', payload->>'suggested_merch') = merch_idea THEN 'suggested_merch' ELSE '' END
    - CASE WHEN coalesce(payload->>'pitch_number', payload->>'rank') = pitch_number::text THEN 'pitch_number' ELSE '' END
    - CASE WHEN coalesce(payload->>'pitch_number', payload->>'rank') = pitch_number::text THEN 'rank' ELSE '' END
WHERE jsonb_typeof(payload) = 'object';

CREATE OR REPLACE FUNCTION try_parse_jsonb(value TEXT)
RETURNS JSONB AS $$
BEGIN
    RETURN value::jsonb;
EXCEPTION WHEN others THEN
    RETURN NULL;
END;
$$ LANGUAGE plpgsql IMMUTABLE;

-- Older rows stored dialogue as a Python literal, which is not valid JSON.
CREATE OR REPLACE FUNCTION dialogue_text_is_in_column(payload_dialogue JSONB, column_dialogue TEXT)
RETURNS BOOLEAN AS $$
    SELECT CASE
        WHEN jsonb_typeof(payload_dialogue) = 'array' THEN NOT EXISTS (
            SELECT 1
            FROM jsonb_array_elements(payload_dialogue) AS item
            WHERE jsonb_typeof(item) = 'object'
              AND coalesce(item->>'text', '') <> ''
              AND position(
                    replace(replace(item->>'text', '''', ''), '"', '')
                    IN replace(replace(replace(coalesce(column_dialogue, ''), '\', ''), '''', ''), '"', '')
                  ) = 0
        )
        ELSE FALSE
    END;
$$ LANGUAGE sql IMMUTABLE;

UPDATE scripts
SET payload = payload
    - CASE WHEN coalesce(payload->>'scene_title', payload->>'title') = scene_title THEN 'scene_title' ELSE '' END
    - CASE WHEN coalesce(payload->>'scene_title', payload->>'title') = scene_title THEN 'title' ELSE '' END
    - CASE
        WHEN jsonb_typeof(payload->'dialogue') IN ('array', 'object')
             AND left(btrim(dialogue), 1) IN ('[', '{')
             AND (
                 payload->'dialogue' = try_parse_jsonb(dialogue)
                 OR dialogue_text_is_in_column(payload->'dialogue', dialogue)
             )
        THEN 'dialogue'
        WHEN payload->>'dialogue' = dialogue THEN 'dialogue'
        ELSE ''
      END
    - CASE WHEN coalesce(payload->>'visual_prompt', payload->>'vidu_prompt') = visual_prompt THEN 'visual_prompt' ELSE '' END
    - CASE WHEN coalesce(payload->>'visual_prompt', payload->>'vidu_prompt') = visual_prompt THEN 'vidu_prompt' ELSE '' END
    - CASE WHEN coalesce(payload->>'audio_prompt', payload->>'sfx') = audio_prompt THEN 'audio_prompt' ELSE '' END
    - CASE WHEN coalesce(payload->>'audio_prompt', payload->>'sfx') = audio_prompt THEN 'sfx' ELSE '' END
    - CASE WHEN payload->>'duration_sec' = duration_sec::text THEN 'duration_sec' ELSE '' END
    - CASE WHEN coalesce(payload->>'video_number', payload->>'scene_id') = video_number::text THEN 'video_number' ELSE '' END
    - CASE WHEN coalesce(payload->>'video_number', payload->>'scene_id') = video_number::text THEN 'scene_id' ELSE '' END
    - CASE WHEN payload ? 'characters' THEN 'characters' ELSE '' END
WHERE jsonb_typeof(payload) = 'object';

UPDATE agent0_raw_items
SET payload = payload
    - CASE WHEN payload->>'title' = title THEN 'title' ELSE '' END
    - CASE WHEN payload->>'layer' = layer THEN 'layer' ELSE '' END
WHERE jsonb_typeof(payload) = 'object';

UPDATE agent0_pitch_runs
SET payload = payload - 'run_date'
WHERE jsonb_typeof(payload) = 'object'
  AND payload->>'run_date' = run_date::text;

UPDATE scripts
SET payload = payload
    - CASE WHEN payload->>'vidu_duration_sec' = duration_sec::text THEN 'vidu_duration_sec' ELSE '' END
    - CASE WHEN payload->>'source_prompt' = visual_prompt THEN 'source_prompt' ELSE '' END
WHERE jsonb_typeof(payload) = 'object';

UPDATE pitches
SET merch_idea = payload->>'merch_punchline'
WHERE coalesce(merch_idea, '') = ''
  AND coalesce(payload->>'merch_punchline', '') <> '';

UPDATE pitches
SET payload = payload
    - CASE WHEN payload->>'episode_name' = title THEN 'episode_name' ELSE '' END
    - CASE WHEN payload->>'merch_punchline' = merch_idea THEN 'merch_punchline' ELSE '' END
WHERE jsonb_typeof(payload) = 'object';

UPDATE agent0_raw_items
SET payload = jsonb_set(payload, '{raw}', (payload->'raw') - 'layer')
WHERE jsonb_typeof(payload->'raw') = 'object'
  AND payload->'raw'->>'layer' = layer;

UPDATE publish_jobs
SET result = result
    - CASE WHEN result->>'status' = status THEN 'status' ELSE '' END
    - CASE WHEN result->>'platform' = platform THEN 'platform' ELSE '' END
    - CASE WHEN result->>'channel' = platform THEN 'channel' ELSE '' END
WHERE jsonb_typeof(result) = 'object';

UPDATE episodes
SET payload = payload - 'publish_results'
WHERE jsonb_typeof(payload->'publish_results') = 'object'
  AND (
      payload->'publish_results' = '{}'::jsonb
      OR NOT EXISTS (
          SELECT 1
          FROM jsonb_object_keys(payload->'publish_results') AS channel
          WHERE NOT EXISTS (
              SELECT 1 FROM publish_jobs j
              WHERE j.episode_id = episodes.id
                AND (
                    j.platform = CASE channel
                        WHEN 'youtube_shorts' THEN 'youtube'
                        WHEN 'instagram_reels' THEN 'instagram'
                        ELSE channel
                    END
                    OR j.result->>'channel' = channel
                )
          )
      )
  );

-- Episode references stored in notification and audit-log JSON become columns.
UPDATE notifications n
SET episode_id = n.metadata->>'episode_id'
WHERE jsonb_typeof(n.metadata) = 'object'
  AND n.metadata->>'episode_id' IS NOT NULL
  AND n.episode_id IS NULL
  AND EXISTS (SELECT 1 FROM episodes e WHERE e.id = n.metadata->>'episode_id');

UPDATE system_audit_logs a
SET episode_id = a.details->>'episode_id'
WHERE jsonb_typeof(a.details) = 'object'
  AND a.details->>'episode_id' IS NOT NULL
  AND a.episode_id IS NULL
  AND EXISTS (SELECT 1 FROM episodes e WHERE e.id = a.details->>'episode_id');

UPDATE notifications
SET metadata = metadata - 'episode_id'
WHERE jsonb_typeof(metadata) = 'object'
  AND metadata ? 'episode_id';

UPDATE system_audit_logs
SET details = details - 'episode_id'
WHERE jsonb_typeof(details) = 'object'
  AND details ? 'episode_id';

UPDATE notifications n
SET episode_id = NULL
WHERE episode_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM episodes e WHERE e.id = n.episode_id);

UPDATE system_audit_logs a
SET episode_id = NULL
WHERE episode_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM episodes e WHERE e.id = a.episode_id);

-- ---------------------------------------------------------------------------
-- Constraints
-- ---------------------------------------------------------------------------

ALTER TABLE agent0_raw_items DROP CONSTRAINT IF EXISTS agent0_raw_items_layer_chk;
ALTER TABLE agent0_raw_items
    ADD CONSTRAINT agent0_raw_items_layer_chk
    CHECK (layer IS NULL OR upper(layer) IN ('A', 'B'));

ALTER TABLE publish_jobs
    ADD CONSTRAINT publish_jobs_platform_chk
    CHECK (platform IN ('youtube', 'tiktok', 'instagram', 'shopify'));

ALTER TABLE episodes DROP CONSTRAINT IF EXISTS episodes_status_chk;
ALTER TABLE episodes
    ADD CONSTRAINT episodes_status_chk
    CHECK (status IN (
        'DRAFT',
        'WAITING_GATEWAY_1',
        'WAITING_GATEWAY_2',
        'WAITING_GATEWAY_3',
        'WAITING_GATEWAY_4',
        'WAITING_GATEWAY_5',
        'CONCEPT_APPROVED',
        'SCRIPT_APPROVED',
        'VIDEO_APPROVED',
        'PUBLISHED',
        'COMPLETED'
    ));

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'episodes_user_id_fkey') THEN
        ALTER TABLE episodes
            ADD CONSTRAINT episodes_user_id_fkey
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'publish_jobs_episode_id_fkey') THEN
        ALTER TABLE publish_jobs
            ADD CONSTRAINT publish_jobs_episode_id_fkey
            FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'notifications_user_id_fkey') THEN
        ALTER TABLE notifications
            ADD CONSTRAINT notifications_user_id_fkey
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'agent0_episode_topics_episode_id_fkey') THEN
        ALTER TABLE agent0_episode_topics
            ADD CONSTRAINT agent0_episode_topics_episode_id_fkey
            FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE CASCADE;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'notifications_episode_id_fkey') THEN
        ALTER TABLE notifications
            ADD CONSTRAINT notifications_episode_id_fkey
            FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE SET NULL;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'system_audit_logs_episode_id_fkey') THEN
        ALTER TABLE system_audit_logs
            ADD CONSTRAINT system_audit_logs_episode_id_fkey
            FOREIGN KEY (episode_id) REFERENCES episodes(id) ON DELETE SET NULL;
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- Indexes
-- ---------------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_episodes_status ON episodes(status);
CREATE INDEX IF NOT EXISTS idx_episodes_created_at ON episodes(created_at);
CREATE INDEX IF NOT EXISTS idx_episodes_user_id ON episodes(user_id);

CREATE INDEX IF NOT EXISTS idx_audit_event_type ON system_audit_logs(event_type);
CREATE INDEX IF NOT EXISTS idx_audit_created_at ON system_audit_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_audit_episode_id ON system_audit_logs(episode_id);

CREATE INDEX IF NOT EXISTS idx_agent0_pitch_runs_date ON agent0_pitch_runs(run_date);
CREATE INDEX IF NOT EXISTS idx_agent0_pitch_runs_created ON agent0_pitch_runs(created_at);
CREATE INDEX IF NOT EXISTS idx_agent0_raw_items_date ON agent0_raw_items(run_date);
CREATE INDEX IF NOT EXISTS idx_agent0_topics_approved ON agent0_episode_topics(approved_at);

CREATE INDEX IF NOT EXISTS idx_pitches_episode ON pitches(episode_id);
CREATE INDEX IF NOT EXISTS idx_pitches_selected ON pitches(is_selected);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pitches_episode_number ON pitches (episode_id, pitch_number);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pitches_one_selected ON pitches (episode_id) WHERE is_selected;

CREATE UNIQUE INDEX IF NOT EXISTS idx_scripts_ep_video ON scripts(episode_id, video_number);

CREATE INDEX IF NOT EXISTS idx_notifications_user_created ON notifications(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_category ON notifications(category);
CREATE INDEX IF NOT EXISTS idx_notifications_is_read ON notifications(is_read);
CREATE INDEX IF NOT EXISTS idx_notifications_episode_id ON notifications(episode_id);

CREATE INDEX IF NOT EXISTS idx_social_accounts_user_platform ON social_accounts (user_id, platform);
CREATE INDEX IF NOT EXISTS idx_social_accounts_active
    ON social_accounts (user_id, platform, is_active)
    WHERE is_active = TRUE;
CREATE UNIQUE INDEX IF NOT EXISTS uq_social_accounts_user_platform_external
    ON social_accounts (user_id, platform, external_user_id)
    WHERE external_user_id <> '';
CREATE UNIQUE INDEX IF NOT EXISTS uq_social_accounts_one_active
    ON social_accounts (user_id, platform)
    WHERE is_active;

CREATE INDEX IF NOT EXISTS idx_publish_jobs_episode ON publish_jobs (episode_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_publish_jobs_user_platform ON publish_jobs (user_id, platform, created_at DESC);

CREATE UNIQUE INDEX IF NOT EXISTS uq_generated_pitches_run_headline
    ON generated_pitches (run_date, lower(btrim(headline)));

CREATE UNIQUE INDEX IF NOT EXISTS uq_agent0_raw_items_content
    ON agent0_raw_items (
        run_date,
        coalesce(layer, ''),
        coalesce(title, ''),
        md5((payload - 'fetched_at')::text)
    );

CREATE UNIQUE INDEX IF NOT EXISTS uq_agent0_pitch_runs_content
    ON agent0_pitch_runs (
        run_date,
        md5((payload - 'generated_at' - 'run_date')::text)
    );

-- ---------------------------------------------------------------------------
-- pgvector storage
-- ---------------------------------------------------------------------------

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'generated_pitches'
              AND column_name = 'embedding' AND data_type = 'text'
        ) THEN
            ALTER TABLE generated_pitches
                ALTER COLUMN embedding TYPE vector(1536)
                USING CASE WHEN embedding IS NULL OR btrim(embedding) = '' THEN NULL ELSE embedding::vector END;
        END IF;

        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'agent0_episode_topics'
              AND column_name = 'embedding' AND data_type = 'text'
        ) THEN
            ALTER TABLE agent0_episode_topics
                ALTER COLUMN embedding TYPE vector(1536)
                USING CASE WHEN embedding IS NULL OR btrim(embedding) = '' THEN NULL ELSE embedding::vector END;
        END IF;

        CREATE INDEX IF NOT EXISTS idx_pitches_embedding
            ON generated_pitches USING hnsw (embedding vector_cosine_ops);
        CREATE INDEX IF NOT EXISTS idx_agent0_topics_embedding
            ON agent0_episode_topics USING hnsw (embedding vector_cosine_ops);
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- Triggers that keep repeated JSON fields and episode references consistent
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION clean_agent0_pitch_run_payload()
RETURNS trigger AS $$
BEGIN
    IF jsonb_typeof(NEW.payload) = 'object' AND NEW.payload->>'run_date' = NEW.run_date::text THEN
        NEW.payload := NEW.payload - 'run_date';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_clean_agent0_pitch_run_payload ON agent0_pitch_runs;
CREATE TRIGGER trg_clean_agent0_pitch_run_payload
    BEFORE INSERT OR UPDATE ON agent0_pitch_runs
    FOR EACH ROW EXECUTE FUNCTION clean_agent0_pitch_run_payload();

CREATE OR REPLACE FUNCTION clean_agent0_raw_item_payload()
RETURNS trigger AS $$
BEGIN
    IF jsonb_typeof(NEW.payload) = 'object' THEN
        IF NEW.payload->>'title' = NEW.title THEN
            NEW.payload := NEW.payload - 'title';
        END IF;
        IF NEW.payload->>'layer' = NEW.layer THEN
            NEW.payload := NEW.payload - 'layer';
        END IF;
        IF jsonb_typeof(NEW.payload->'raw') = 'object' AND NEW.payload->'raw'->>'layer' = NEW.layer THEN
            NEW.payload := jsonb_set(NEW.payload, '{raw}', (NEW.payload->'raw') - 'layer');
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_clean_agent0_raw_item_payload ON agent0_raw_items;
CREATE TRIGGER trg_clean_agent0_raw_item_payload
    BEFORE INSERT OR UPDATE ON agent0_raw_items
    FOR EACH ROW EXECUTE FUNCTION clean_agent0_raw_item_payload();

CREATE OR REPLACE FUNCTION clean_script_payload()
RETURNS trigger AS $$
BEGIN
    IF jsonb_typeof(NEW.payload) = 'object' THEN
        IF NEW.payload->>'vidu_duration_sec' = NEW.duration_sec::text THEN
            NEW.payload := NEW.payload - 'vidu_duration_sec';
        END IF;
        IF NEW.payload->>'source_prompt' = NEW.visual_prompt THEN
            NEW.payload := NEW.payload - 'source_prompt';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_clean_script_payload ON scripts;
CREATE TRIGGER trg_clean_script_payload
    BEFORE INSERT OR UPDATE ON scripts
    FOR EACH ROW EXECUTE FUNCTION clean_script_payload();

CREATE OR REPLACE FUNCTION clean_pitch_payload()
RETURNS trigger AS $$
BEGIN
    IF jsonb_typeof(NEW.payload) = 'object' THEN
        IF coalesce(NEW.merch_idea, '') = '' AND coalesce(NEW.payload->>'merch_punchline', '') <> '' THEN
            NEW.merch_idea := NEW.payload->>'merch_punchline';
        END IF;
        IF NEW.payload->>'episode_name' = NEW.title THEN
            NEW.payload := NEW.payload - 'episode_name';
        END IF;
        IF NEW.payload->>'merch_punchline' = NEW.merch_idea THEN
            NEW.payload := NEW.payload - 'merch_punchline';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_clean_pitch_payload ON pitches;
CREATE TRIGGER trg_clean_pitch_payload
    BEFORE INSERT OR UPDATE ON pitches
    FOR EACH ROW EXECUTE FUNCTION clean_pitch_payload();

CREATE OR REPLACE FUNCTION clean_publish_job_result()
RETURNS trigger AS $$
BEGIN
    IF jsonb_typeof(NEW.result) = 'object' THEN
        IF NEW.result->>'status' = NEW.status THEN
            NEW.result := NEW.result - 'status';
        END IF;
        IF NEW.result->>'platform' = NEW.platform THEN
            NEW.result := NEW.result - 'platform';
        END IF;
        IF NEW.result->>'channel' = NEW.platform THEN
            NEW.result := NEW.result - 'channel';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_clean_publish_job_result ON publish_jobs;
CREATE TRIGGER trg_clean_publish_job_result
    BEFORE INSERT OR UPDATE ON publish_jobs
    FOR EACH ROW EXECUTE FUNCTION clean_publish_job_result();

CREATE OR REPLACE FUNCTION episode_publish_results_are_stored(target_episode TEXT, results JSONB)
RETURNS boolean AS $$
    SELECT jsonb_typeof(results) = 'object'
       AND (
           results = '{}'::jsonb
           OR NOT EXISTS (
               SELECT 1
               FROM jsonb_object_keys(results) AS channel
               WHERE NOT EXISTS (
                   SELECT 1 FROM publish_jobs j
                   WHERE j.episode_id = target_episode
                     AND (
                         j.platform = CASE channel
                             WHEN 'youtube_shorts' THEN 'youtube'
                             WHEN 'instagram_reels' THEN 'instagram'
                             ELSE channel
                         END
                         OR j.result->>'channel' = channel
                     )
               )
           )
       );
$$ LANGUAGE sql STABLE;

CREATE OR REPLACE FUNCTION clean_episode_publish_results()
RETURNS trigger AS $$
BEGIN
    IF jsonb_typeof(NEW.payload) = 'object'
       AND NEW.payload ? 'publish_results'
       AND episode_publish_results_are_stored(NEW.id, NEW.payload->'publish_results') THEN
        NEW.payload := NEW.payload - 'publish_results';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_clean_episode_publish_results ON episodes;
CREATE TRIGGER trg_clean_episode_publish_results
    BEFORE INSERT OR UPDATE ON episodes
    FOR EACH ROW EXECUTE FUNCTION clean_episode_publish_results();

CREATE OR REPLACE FUNCTION remove_stored_episode_publish_results()
RETURNS trigger AS $$
BEGIN
    UPDATE episodes
    SET payload = payload - 'publish_results'
    WHERE id = NEW.episode_id
      AND payload ? 'publish_results'
      AND episode_publish_results_are_stored(id, payload->'publish_results');
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_remove_stored_episode_publish_results ON publish_jobs;
CREATE TRIGGER trg_remove_stored_episode_publish_results
    AFTER INSERT OR UPDATE ON publish_jobs
    FOR EACH ROW EXECUTE FUNCTION remove_stored_episode_publish_results();

CREATE OR REPLACE FUNCTION link_notification_episode()
RETURNS trigger AS $$
DECLARE
    ref TEXT;
BEGIN
    IF jsonb_typeof(NEW.metadata) = 'object' AND NEW.metadata ? 'episode_id' THEN
        ref := nullif(NEW.metadata->>'episode_id', '');
        IF ref IS NOT NULL AND EXISTS (SELECT 1 FROM episodes e WHERE e.id = ref) THEN
            NEW.episode_id := ref;
        ELSE
            NEW.episode_id := NULL;
        END IF;
        NEW.metadata := NEW.metadata - 'episode_id';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_link_notification_episode ON notifications;
CREATE TRIGGER trg_link_notification_episode
    BEFORE INSERT OR UPDATE ON notifications
    FOR EACH ROW EXECUTE FUNCTION link_notification_episode();

CREATE OR REPLACE FUNCTION link_audit_log_episode()
RETURNS trigger AS $$
DECLARE
    ref TEXT;
BEGIN
    IF jsonb_typeof(NEW.details) = 'object' AND NEW.details ? 'episode_id' THEN
        ref := nullif(NEW.details->>'episode_id', '');
        IF ref IS NOT NULL AND EXISTS (SELECT 1 FROM episodes e WHERE e.id = ref) THEN
            NEW.episode_id := ref;
        ELSE
            NEW.episode_id := NULL;
        END IF;
        NEW.details := NEW.details - 'episode_id';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_link_audit_log_episode ON system_audit_logs;
CREATE TRIGGER trg_link_audit_log_episode
    BEFORE INSERT OR UPDATE ON system_audit_logs
    FOR EACH ROW EXECUTE FUNCTION link_audit_log_episode();

DROP FUNCTION IF EXISTS try_parse_jsonb(TEXT);
DROP FUNCTION IF EXISTS dialogue_text_is_in_column(JSONB, TEXT);

-- Keep migration history limited to this single migration.
DELETE FROM schema_migrations
WHERE NOT (version = '001' AND name = '001_initial_schema.sql');
