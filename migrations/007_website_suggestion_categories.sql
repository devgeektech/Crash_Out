-- Migration: 007_website_suggestion_categories.sql
-- Episode website categories now use the same labels as the suggestion form.

ALTER TABLE website_episodes DROP CONSTRAINT IF EXISTS website_episodes_category_check;
ALTER TABLE website_episodes ALTER COLUMN category TYPE VARCHAR(60);
ALTER TABLE website_episodes ALTER COLUMN category SET DEFAULT 'Family Chaos';

UPDATE website_episodes SET category = 'Tech Burnout' WHERE category = 'tech-burnout';
UPDATE website_episodes SET category = 'Family Chaos' WHERE category = 'family-chaos';
UPDATE website_episodes SET category = 'Money Problems' WHERE category = 'economy';
UPDATE website_episodes SET category = 'Everything Else' WHERE category = 'wellness-scams';

ALTER TABLE website_episodes
    ADD CONSTRAINT website_episodes_category_check
    CHECK (category IN (
        'Tech Burnout',
        'Work Drama',
        'School Stress',
        'Family Chaos',
        'Dating & Relationships',
        'Roommate Wars',
        'Neighbor & HOA Beef',
        'Money Problems',
        'Customer Service',
        'Everything Else'
    ));
