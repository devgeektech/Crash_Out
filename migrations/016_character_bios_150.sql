-- Stretch the nicer website bios toward the 150-character library cap.

UPDATE website_characters
SET bio = 'Gary holds space, barely. Then the thermostat moves, the HOA sends a fine, or his stress watch beeps, and gentle dad turns the driveway into a rally.'
WHERE id = 'gary';

UPDATE website_characters
SET bio = 'Linda preaches high vibrations while hiding the snacks. One neighbourly glance, and the breathy calm turns into a shrill HOA whisper about the optics.'
WHERE id = 'linda';

UPDATE website_characters
SET bio = 'Chris has already priced the apocalypse and needs the Wi-Fi left on. Family lectures get a flat statistical shrug, mostly so he can dodge the chores.'
WHERE id = 'chris';

UPDATE website_characters
SET bio = 'Chloe runs the house like a brand deal and a livestream. While others melt down, she polls the chat, prices the merch, and crowns the trending parent.'
WHERE id = 'chloe';
