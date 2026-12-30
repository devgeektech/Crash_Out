-- Several merch images can be kept for one episode, and each product uses one of them.

ALTER TABLE merch_drops ADD COLUMN IF NOT EXISTS design_gallery JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE merch_drop_products ADD COLUMN IF NOT EXISTS design_id VARCHAR(64) NOT NULL DEFAULT '';
