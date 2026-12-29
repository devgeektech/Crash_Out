"""Transparent Characters Library portraits."""
import os
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from app.studio import character_display as display


def _art(color=(200, 30, 60, 255)):
    im = Image.new("RGBA", (180, 320), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([40, 40, 140, 280], fill=color)
    return im


def _flat(im):
    bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
    bg.alpha_composite(im)
    return bg.convert("RGB")


class CharacterDisplayTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.sources = os.path.join(self.root, "sources")
        os.makedirs(self.sources)
        for name, value in (("CHARACTERS_DIR", self.root), ("CHARACTER_SOURCES_DIR", self.sources),
                            ("CHARACTER_DISPLAY_DIR", os.path.join(self.root, "display"))):
            p = patch.object(display, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.portrait = os.path.join(self.root, "gary_9x16.png")

    def _alpha(self, path, point=(2, 2)):
        with Image.open(path) as im:
            return im.convert("RGBA").getpixel(point)[3]

    def test_white_background_is_removed(self):
        _flat(_art()).save(self.portrait)
        entry = display.with_display({"id": "gary", "image_file": "gary_9x16.png", "image_url": "/x"})
        self.assertTrue(entry["display_url"].startswith("/characters/display/gary--"))
        path = display.ensure("gary", self.portrait)
        self.assertEqual(self._alpha(path), 0)
        self.assertEqual(self._alpha(path, (90, 160)), 255)
        with Image.open(self.portrait) as stored:
            self.assertEqual(stored.mode, "RGB")

    def test_matching_source_is_preferred_and_stale_source_ignored(self):
        art = _art()
        art.putpixel((90, 160), (0, 0, 0, 0))
        art.save(os.path.join(self.sources, "gary.png"))
        _flat(art).save(self.portrait)
        self.assertEqual(self._alpha(display.ensure("gary", self.portrait), (90, 160)), 0)
        _flat(_art((20, 160, 40, 255))).save(self.portrait)
        path = display.ensure("gary", self.portrait)
        self.assertEqual(self._alpha(path, (90, 160)), 255)
        self.assertEqual(len(os.listdir(os.path.dirname(path))), 1)

    def test_transparent_upload_is_kept(self):
        art = _art()
        art.putpixel((90, 160), (0, 0, 0, 0))
        upload = os.path.join(self.root, "upload.png")
        art.save(upload)
        _flat(art).save(self.portrait)
        display.ensure("gary", self.portrait, upload=upload)
        self.assertEqual(self._alpha(display.ensure("gary", self.portrait), (90, 160)), 0)

    def test_missing_portrait_falls_back(self):
        self.assertEqual(display.with_display({"id": "nobody", "image_url": "/x"})["display_url"], "/x")


if __name__ == "__main__":
    unittest.main()
