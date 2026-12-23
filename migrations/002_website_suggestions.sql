-- Migration: 002_website_suggestions.sql
-- Description: Submissions from the public website's "What made you crash out today?" form.

CREATE TABLE IF NOT EXISTS website_suggestions (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    email VARCHAR(255) NOT NULL,
    category VARCHAR(60) NOT NULL,
    message TEXT NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'New',
    -- Trend Research topic id of the pitch created from this suggestion.
    pitch_signal_id VARCHAR(40),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_website_suggestions_created_at
    ON website_suggestions (created_at DESC);
