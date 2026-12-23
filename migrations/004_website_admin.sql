-- Migration: 004_website_admin.sql
-- Description: Website settings an admin can change from the dashboard.

-- NULL means "the characters in the script"; otherwise the admin's own list.
ALTER TABLE website_episodes ADD COLUMN IF NOT EXISTS character_ids JSONB;

ALTER TABLE website_characters ADD COLUMN IF NOT EXISTS is_visible BOOLEAN NOT NULL DEFAULT TRUE;
