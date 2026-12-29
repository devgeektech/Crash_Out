-- Migration: 010_merch_design_choices.sql
-- Pose, template and description chosen before the merch image is generated.

ALTER TABLE merch_drops ADD COLUMN IF NOT EXISTS design_pose TEXT NOT NULL DEFAULT '';
ALTER TABLE merch_drops ADD COLUMN IF NOT EXISTS design_template TEXT NOT NULL DEFAULT '';
ALTER TABLE merch_drops ADD COLUMN IF NOT EXISTS design_description TEXT NOT NULL DEFAULT '';
