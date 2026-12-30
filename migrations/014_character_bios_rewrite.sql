-- Nicer short website bios, still within the 134-character library cap.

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
