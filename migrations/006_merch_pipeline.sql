-- Migration: 006_merch_pipeline.sql
-- Admin merch Drops: Printify blanks, punchline candidates, multi-product Drops.

CREATE TABLE IF NOT EXISTS merch_connections (
    id INTEGER PRIMARY KEY DEFAULT 1,
    shopify_shop VARCHAR(255) NOT NULL DEFAULT '',
    shopify_store_domain VARCHAR(255) NOT NULL DEFAULT '',
    shopify_client_id_enc TEXT NOT NULL DEFAULT '',
    shopify_client_secret_enc TEXT NOT NULL DEFAULT '',
    printify_token_enc TEXT NOT NULL DEFAULT '',
    printify_shop_id VARCHAR(64) NOT NULL DEFAULT '',
    shopify_connected BOOLEAN NOT NULL DEFAULT FALSE,
    printify_connected BOOLEAN NOT NULL DEFAULT FALSE,
    last_error TEXT NOT NULL DEFAULT '',
    shop_name VARCHAR(255) NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT merch_connections_singleton CHECK (id = 1)
);

INSERT INTO merch_connections (id) VALUES (1)
ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS merch_blanks (
    id VARCHAR(64) PRIMARY KEY,
    label VARCHAR(255) NOT NULL,
    product_type VARCHAR(128) NOT NULL DEFAULT '',
    printify_blueprint_id INTEGER,
    printify_provider_id INTEGER,
    variant_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    colors TEXT NOT NULL DEFAULT '',
    sizes TEXT NOT NULL DEFAULT '',
    print_width INTEGER NOT NULL DEFAULT 4500,
    print_height INTEGER NOT NULL DEFAULT 5400,
    retail_price_usd NUMERIC(10, 2) NOT NULL DEFAULT 0,
    collection_under_15 BOOLEAN NOT NULL DEFAULT FALSE,
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS merch_candidates (
    id VARCHAR(64) PRIMARY KEY,
    episode_id VARCHAR(128) NOT NULL,
    punchline TEXT NOT NULL,
    character_id VARCHAR(64) NOT NULL DEFAULT '',
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    source VARCHAR(32) NOT NULL DEFAULT 'generated',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_merch_candidates_episode
    ON merch_candidates (episode_id, status);

CREATE TABLE IF NOT EXISTS merch_drops (
    id VARCHAR(64) PRIMARY KEY,
    episode_id VARCHAR(128) NOT NULL,
    candidate_id VARCHAR(64) NOT NULL DEFAULT '',
    punchline TEXT NOT NULL,
    character_id VARCHAR(64) NOT NULL DEFAULT '',
    pose_id VARCHAR(128) NOT NULL DEFAULT 'portrait',
    status VARCHAR(32) NOT NULL DEFAULT 'approved',
    shopify_collection_handle VARCHAR(255) NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_merch_drops_episode
    ON merch_drops (episode_id, status);

CREATE TABLE IF NOT EXISTS merch_drop_products (
    id VARCHAR(64) PRIMARY KEY,
    drop_id VARCHAR(64) NOT NULL REFERENCES merch_drops(id) ON DELETE CASCADE,
    blank_id VARCHAR(64) NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    retail_price_usd NUMERIC(10, 2) NOT NULL DEFAULT 0,
    print_file_url TEXT NOT NULL DEFAULT '',
    mockup_url TEXT NOT NULL DEFAULT '',
    printify_image_id VARCHAR(128) NOT NULL DEFAULT '',
    printify_product_id VARCHAR(128) NOT NULL DEFAULT '',
    shopify_product_id VARCHAR(128) NOT NULL DEFAULT '',
    shopify_handle VARCHAR(255) NOT NULL DEFAULT '',
    shopify_url TEXT NOT NULL DEFAULT '',
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    error_message TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_merch_drop_products_drop
    ON merch_drop_products (drop_id);
