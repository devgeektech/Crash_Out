-- Migration: 005_website_draft_episodes.sql
-- A website row can exist before its episode is finished, so the text can be checked on the
-- Publishing & Merchandising page. published_at stays empty until the episode goes live.

ALTER TABLE website_episodes ALTER COLUMN published_at DROP NOT NULL;
