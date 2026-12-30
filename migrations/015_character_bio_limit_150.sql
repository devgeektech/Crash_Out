-- Raise the character website bio cap from 134 to 150 characters.

ALTER TABLE website_characters
    DROP CONSTRAINT IF EXISTS website_characters_bio_len;

ALTER TABLE website_characters
    ADD CONSTRAINT website_characters_bio_len CHECK (char_length(bio) <= 150);
