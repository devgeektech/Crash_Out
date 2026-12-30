-- Character website bios are capped at 134 characters, the length of Gary's short bio.

UPDATE website_characters
SET bio = 'Gary holds space, barely. Then the thermostat moves, the HOA sends a fine, or his stress watch beeps, and gentle dad becomes a rally.'
WHERE id = 'gary';

UPDATE website_characters
SET bio = 'Linda preaches high vibrations while hiding the snacks. One neighbourly glance, and the breathy calm turns into a shrill HOA whisper.'
WHERE id = 'linda';

UPDATE website_characters
SET bio = 'Chris has already priced the apocalypse and needs the Wi-Fi on. Family lectures get a flat statistical shrug, mostly to dodge chores.'
WHERE id = 'chris';

UPDATE website_characters
SET bio = 'Chloe runs the house like a brand deal. While others melt down, she polls the chat, prices the merch, and crowns the trending parent.'
WHERE id = 'chloe';

UPDATE website_characters
SET bio = left(bio, 134)
WHERE char_length(bio) > 134;

ALTER TABLE website_characters
    DROP CONSTRAINT IF EXISTS website_characters_bio_len;

ALTER TABLE website_characters
    ADD CONSTRAINT website_characters_bio_len CHECK (char_length(bio) <= 134);
