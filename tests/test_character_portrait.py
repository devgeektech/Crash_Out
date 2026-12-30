"""Public character portraits stay transparent; generation refs flatten onto white."""
import io
import os
import tempfile
import unittest

from PIL import Image, ImageDraw

from app.studio.character_media import flatten_portrait_on_white, prepare_vidu_portrait_png


def _transparent_art():
    im = Image.new("RGBA", (180, 320), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([40, 40, 140, 280], fill=(200, 30, 60, 255))
    return im


def _white_art():
    im = Image.new("RGB", (180, 320), (255, 255, 255))
    ImageDraw.Draw(im).ellipse([40, 40, 140, 280], fill=(200, 30, 60))
    return im


class CharacterPortraitTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def _alpha(self, path, point=(2, 2)):
        with Image.open(path) as im:
            return im.convert("RGBA").getpixel(point)[3]

    def test_transparent_upload_stays_transparent(self):
        src = os.path.join(self.root, "upload.png")
        dest = os.path.join(self.root, "gary_9x16.png")
        _transparent_art().save(src)
        prepare_vidu_portrait_png(src, dest)
        self.assertEqual(self._alpha(dest), 0)
        self.assertEqual(self._alpha(dest, (90, 160)), 255)

    def test_white_background_is_removed(self):
        src = os.path.join(self.root, "upload.png")
        dest = os.path.join(self.root, "gary_9x16.png")
        _white_art().save(src)
        prepare_vidu_portrait_png(src, dest)
        self.assertEqual(self._alpha(dest), 0)
        self.assertEqual(self._alpha(dest, (90, 160)), 255)

    def test_vidu_flatten_puts_the_portrait_on_white(self):
        src = os.path.join(self.root, "gary_9x16.png")
        _transparent_art().save(src)
        flat = Image.open(io.BytesIO(flatten_portrait_on_white(src)))
        self.assertEqual(flat.mode, "RGB")
        self.assertEqual(flat.getpixel((2, 2)), (255, 255, 255))
        self.assertEqual(flat.getpixel((90, 160)), (200, 30, 60))


if __name__ == "__main__":
    unittest.main()
