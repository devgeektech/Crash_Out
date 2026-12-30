"""Transparent portraits for the Characters Library.

The stored portraits are transparent for the website. These copies are shrunk for display.
"""
from __future__ import annotations

import glob
import logging
import os
import threading
from typing import Any, Dict, Optional

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from app.paths import CHARACTER_DISPLAY_DIR, CHARACTER_SOURCES_DIR, CHARACTERS_DIR

logger = logging.getLogger("app.studio.character_display")

_MAX_SIDE = 1024
_lock = threading.Lock()


def _transparent(image: Image.Image) -> bool:
    histogram = image.getchannel("A").histogram()
    return sum(histogram[:16]) > image.width * image.height * 0.02


def _shrink(image: Image.Image) -> Image.Image:
    if max(image.size) <= _MAX_SIDE:
        return image
    scale = _MAX_SIDE / max(image.size)
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    if image.mode == "RGBA":
        return image.convert("RGBa").resize(size, Image.Resampling.LANCZOS).convert("RGBA")
    return image.resize(size, Image.Resampling.LANCZOS)


def _matches(source: Image.Image, portrait: Image.Image) -> bool:
    """True when the source is the same art as the stored portrait."""
    if source.size != portrait.size:
        return False
    flat = Image.new("RGBA", source.size, (255, 255, 255, 255))
    flat.alpha_composite(source)
    size = (128, 228)
    diff = ImageChops.difference(flat.convert("RGB").resize(size), portrait.convert("RGB").resize(size)).convert("L")
    return sum(diff.histogram()[24:]) < size[0] * size[1] * 0.01


def clear_plain_background(image: Image.Image) -> Image.Image:
    """Clear a plain light background that touches the edges of the image."""
    rgb = image.convert("RGB")
    w, h = rgb.size
    r, g, b = rgb.split()
    darkest = ImageChops.darker(ImageChops.darker(r, g), b)
    lightest = ImageChops.lighter(ImageChops.lighter(r, g), b)
    plain = ImageChops.subtract(lightest, darkest).point(lambda v: 255 if v <= 24 else 0)
    light = darkest.point(lambda v: 255 if v >= 225 else 0)
    mask = ImageChops.multiply(plain, light)
    edge = [(x, y) for x in range(0, w, 8) for y in (0, h - 1)] + [(x, y) for y in range(0, h, 8) for x in (0, w - 1)]
    if sum(mask.getpixel(p) == 255 for p in edge) < len(edge) * 0.6:
        return rgb.convert("RGBA")
    for point in edge:
        if mask.getpixel(point) == 255:
            ImageDraw.floodfill(mask, point, 128)
    keep = mask.point(lambda v: 0 if v == 128 else 255)
    # Pull the edge in slightly so no white fringe is left around the outline.
    keep = keep.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(0.7))
    out = rgb.convert("RGBA")
    out.putalpha(keep)
    return out


def cut_out(image: Image.Image) -> Image.Image:
    """Clear a plain light background, then shrink the display copy."""
    return _shrink(clear_plain_background(image))


def _load(path: str) -> Image.Image:
    with Image.open(path) as im:
        return im.convert("RGBA")


def _build(cid: str, portrait_path: str, upload: Optional[str] = None) -> Image.Image:
    portrait = _load(portrait_path)
    if _transparent(portrait):
        return _shrink(portrait)
    for candidate in (upload, os.path.join(CHARACTER_SOURCES_DIR, f"{cid}.png")):
        if candidate and os.path.isfile(candidate):
            source = _load(candidate)
            if _transparent(source) and _matches(source, portrait):
                return _shrink(source)
    return cut_out(portrait)


def _stamp(path: str) -> str:
    stat = os.stat(path)
    return f"{stat.st_mtime_ns:x}{stat.st_size:x}"


def ensure(cid: str, portrait_path: str, upload: Optional[str] = None) -> str:
    """Path of the transparent copy for this portrait, made on first use."""
    stamp = _stamp(portrait_path)
    target = os.path.join(CHARACTER_DISPLAY_DIR, f"{cid}--{stamp}.webp")
    if os.path.isfile(target) and not upload:
        return target
    with _lock:
        if os.path.isfile(target) and not upload:
            return target
        os.makedirs(CHARACTER_DISPLAY_DIR, exist_ok=True)
        temp = f"{target}.tmp"
        _build(cid, portrait_path, upload).save(temp, "WEBP", quality=90, method=4)
        os.replace(temp, target)
        for old in glob.glob(os.path.join(glob.escape(CHARACTER_DISPLAY_DIR), f"{glob.escape(cid)}--*.webp")):
            if old != target:
                try:
                    os.remove(old)
                except OSError:
                    pass
    return target


def with_display(entry: Dict[str, Any]) -> Dict[str, Any]:
    """The character with `display_url`, falling back to the stored portrait."""
    cid = str(entry.get("id") or "")
    url = entry.get("image_url") or ""
    portrait = os.path.join(CHARACTERS_DIR, entry.get("image_file") or f"{cid}_9x16.png")
    if cid and os.path.isfile(portrait):
        try:
            url = f"/characters/display/{os.path.basename(ensure(cid, portrait))}"
        except Exception:
            logger.warning("Could not make a transparent portrait for %s", cid, exc_info=True)
    return {**entry, "display_url": url}
