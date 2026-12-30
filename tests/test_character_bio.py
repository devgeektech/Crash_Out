"""Character website bios stay within the Characters library limit."""
from unittest.mock import patch
import unittest

from app.public_api.services import admin as website_admin
from app.studio.characters import BIO_MAX_CHARS


LIMIT_BIO = "x" * BIO_MAX_CHARS


class CharacterBioLimitTest(unittest.TestCase):
    def test_library_cap_is_150(self):
        self.assertEqual(BIO_MAX_CHARS, 150)

    def test_save_rejects_a_longer_bio(self):
        with patch.object(website_admin.repository, "save_character_profile") as save:
            with self.assertRaises(ValueError) as raised:
                website_admin.save_character_page(
                    "gary",
                    {"bio": LIMIT_BIO + "x", "signature_quote": "Hold.", "stress_level": 50},
                    [],
                )
        self.assertIn("150 characters", str(raised.exception))
        save.assert_not_called()

    def test_save_accepts_the_limit(self):
        with patch.object(website_admin.repository, "save_character_profile") as save:
            website_admin.save_character_page(
                "gary",
                {"bio": LIMIT_BIO, "signature_quote": "Hold.", "stress_level": 50},
                [],
            )
        save.assert_called_once()
        self.assertEqual(save.call_args[0][1]["bio"], LIMIT_BIO)
