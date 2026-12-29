-- Migration: 011_merch_color_mockups.sql
-- One Printify preview image for each selected product color.

ALTER TABLE merch_drop_products ADD COLUMN IF NOT EXISTS mockup_urls JSONB NOT NULL DEFAULT '[]'::jsonb;
