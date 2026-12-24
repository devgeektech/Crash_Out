-- Migration: 006_suggestion_consent.sql
-- Record website form consent, the time it was accepted, and the policy version.

ALTER TABLE website_suggestions
    ADD COLUMN IF NOT EXISTS consent_accepted BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE website_suggestions
    ADD COLUMN IF NOT EXISTS consent_accepted_at TIMESTAMPTZ;

ALTER TABLE website_suggestions
    ADD COLUMN IF NOT EXISTS consent_policy_version VARCHAR(40);
