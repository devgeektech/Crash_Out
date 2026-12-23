-- Migration: 003_public_website.sql
-- Description: Data behind the public website APIs (/api/v1/public/...):
-- episode web details, character page copy and newsletter subscribers.

CREATE TABLE IF NOT EXISTS website_episodes (
    episode_id VARCHAR(100) PRIMARY KEY REFERENCES episodes(id) ON DELETE CASCADE,
    number SERIAL UNIQUE,
    slug VARCHAR(180) NOT NULL UNIQUE,
    title VARCHAR(255) NOT NULL,
    synopsis TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    category VARCHAR(32) NOT NULL DEFAULT 'family-chaos'
        CHECK (category IN ('tech-burnout', 'family-chaos', 'wellness-scams', 'economy')),
    duration_sec INTEGER NOT NULL DEFAULT 0,
    view_count BIGINT NOT NULL DEFAULT 0,
    -- TRUE once the website copy has been written by OpenAI (otherwise it is the fallback text).
    ai_copy BOOLEAN NOT NULL DEFAULT FALSE,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_attempt_at TIMESTAMPTZ,
    last_error TEXT NOT NULL DEFAULT '',
    -- Set to FALSE to hide a finished episode from the website.
    is_visible BOOLEAN NOT NULL DEFAULT TRUE,
    published_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Hero banner and poster of an episode, made when its video is generated and
-- reviewed on the Animation & Rendering page. Files live in outputs/website/artwork/ and S3.
CREATE TABLE IF NOT EXISTS episode_artwork (
    episode_id VARCHAR(100) PRIMARY KEY REFERENCES episodes(id) ON DELETE CASCADE,
    hero_file VARCHAR(220) NOT NULL DEFAULT '',
    poster_file VARCHAR(220) NOT NULL DEFAULT '',
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'generating', 'ready', 'failed')),
    -- Fingerprint of the script's title and set; the images are redone when it changes.
    source_hash VARCHAR(64) NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS website_characters (
    id VARCHAR(40) PRIMARY KEY,
    tagline TEXT NOT NULL DEFAULT '',
    role_line TEXT NOT NULL DEFAULT '',
    signature_quote TEXT NOT NULL DEFAULT '',
    bio TEXT NOT NULL DEFAULT '',
    stress_level INTEGER NOT NULL DEFAULT 50 CHECK (stress_level BETWEEN 0 AND 100),
    stress_label VARCHAR(60) NOT NULL DEFAULT '',
    stress_caption TEXT NOT NULL DEFAULT '',
    stress_accent VARCHAR(10) NOT NULL DEFAULT 'pink' CHECK (stress_accent IN ('pink', 'cyan', 'yellow')),
    voice_line_quote TEXT NOT NULL DEFAULT '',
    family_dynamics JSONB NOT NULL DEFAULT '[]'::jsonb,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS newsletter_subscribers (
    id SERIAL PRIMARY KEY,
    email VARCHAR(255) NOT NULL,
    source VARCHAR(60) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_newsletter_subscribers_email
    ON newsletter_subscribers (lower(email));

INSERT INTO website_characters (
    id, tagline, role_line, signature_quote, bio, stress_level, stress_label,
    stress_caption, stress_accent, voice_line_quote, family_dynamics, sort_order
) VALUES
(
    'gary',
    'Holding space. Losing it.',
    'Dad · Middle management · Thermostat guardian',
    'I am holding space for your feelings, but touch that thermostat and I tariff the Wi-Fi!',
    'Gary is trying very hard to be a calm, gentle dad. Then the thermostat moves, the HOA sends a fine or his stress watch starts beeping, and the therapy voice turns into a campaign rally in the driveway.',
    85, 'Critical', 'One thermostat change away from a press conference.', 'cyan',
    'Nobody handles this household better.',
    '[{"title": "Gary vs. Chris", "accent": "cyan", "body": "Gary calls it laziness. Chris calls it math, and brought the numbers."},
      {"title": "Gary vs. Chloe", "accent": "yellow", "body": "Every meltdown is content, and she bills him for it."},
      {"title": "Gary & Linda", "accent": "pink", "body": "Two people using therapy words to avoid saying anything."}]'::jsonb,
    1
),
(
    'linda',
    'High vibrations. Hidden snacks.',
    'Mom · HOA and PTA climber · Wellness evangelist',
    'I am cleansed, I am light, I release judgment...',
    'Linda preaches clean living and inner peace while guarding a secret snack stash. Her calm lasts exactly until the neighbours might see something, and then the breathy affirmations become a shrill whisper.',
    90, 'Optics emergency', 'The group chat has screenshots.', 'pink',
    'The optics of this family are below threshold!',
    '[{"title": "Linda & Gary", "accent": "pink", "body": "A cold war fought entirely in soothing voices."},
      {"title": "Linda vs. Chris", "accent": "cyan", "body": "She wants to fix his posture with powders. He wants her to see the receipts."},
      {"title": "Linda & Chloe", "accent": "yellow", "body": "Mutual blackmail with a shared follower count."}]'::jsonb,
    2
),
(
    'chris',
    'Statistically, we are doomed.',
    'Son · Bedroom analyst · Professional chore avoider',
    'Statistically speaking, my chances of owning a house are zero.',
    'Chris is certain civilisation is ending and would like the Wi-Fi to stay on until it does. He takes family arguments apart with flat, first-principles logic, mostly to get out of chores.',
    35, 'Flatline', 'Nothing matters, so nothing spikes.', 'cyan',
    'Cleaning my room optimizes an asset I will never own.',
    '[{"title": "Chris vs. Gary", "accent": "cyan", "body": "Gary preaches hustle. Chris has a chart showing it is not working."},
      {"title": "Chris vs. Linda", "accent": "pink", "body": "Crystals, meet cost per calorie."},
      {"title": "Chris & Chloe", "accent": "yellow", "body": "Tech support, paid strictly in cash."}]'::jsonb,
    3
),
(
    'chloe',
    'Your meltdown is my content.',
    'Daughter · Family brand manager · Livestream host',
    'Keep going, this is great for engagement.',
    'Chloe runs the family like a brand deal. While everyone else is panicking she is polling her viewers, pricing the merch and working out which parent trends better.',
    55, 'Monetising', 'Perfectly calm while the viewer count climbs.', 'yellow',
    'Chat, the poll is live.',
    '[{"title": "Chloe vs. Gary", "accent": "yellow", "body": "His rants are her best performing series."},
      {"title": "Chloe & Linda", "accent": "pink", "body": "Business partners who do not trust each other."},
      {"title": "Chloe & Chris", "accent": "cyan", "body": "He fixes the stream. She keeps the profit."}]'::jsonb,
    4
)
ON CONFLICT (id) DO NOTHING;
