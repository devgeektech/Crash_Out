"""Print preparation, previews, and the offline fallback design."""
from __future__ import annotations

import io
import os
from typing import List, Optional, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from app.paths import CHARACTER_MERCH_DIR, CHARACTERS_DIR, FONTS_DIR
from app.studio.characters import find_character, list_characters

# Character choices that stand for no character and for the whole cast.
NO_CHARACTER = "none"
ALL_CHARACTERS = "all"
# OpenAI accepts 16 reference images; one is kept for the height chart.
MAX_CAST = 15

PALETTE = {
    "ink": (11, 11, 15, 255),
    "pink": (255, 42, 133, 255),
    "cyan": (0, 240, 255, 255),
    "yellow": (255, 214, 0, 255),
    "white": (255, 255, 255, 255),
}

# Longest side of the stored print file.
PRINT_LONG_SIDE = 4500
PREVIEW_LONG_SIDE = 1000


def _font(size: int) -> ImageFont.ImageFont:
    for name in (os.path.join(FONTS_DIR, "Anton-Regular.ttf"), "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def pose_path(character_id: str) -> Optional[str]:
    cid = (character_id or "gary").strip().lower() or "gary"
    if cid in (NO_CHARACTER, ALL_CHARACTERS):
        return None
    merch_default = os.path.join(CHARACTER_MERCH_DIR, f"{cid}.png")
    if os.path.isfile(merch_default):
        return merch_default
    entry = find_character(cid) or {}
    portrait = os.path.join(CHARACTERS_DIR, entry.get("image_file") or f"{cid}_9x16.png")
    if os.path.isfile(portrait):
        return portrait
    source = os.path.join(CHARACTERS_DIR, "sources", f"{cid}.png")
    return source if os.path.isfile(source) else None


def cast() -> List[Tuple[str, str, str]]:
    """(id, name, reference image) of every character with a portrait."""
    rows = []
    for entry in list_characters():
        cid = str(entry.get("id") or "").strip().lower()
        path = pose_path(cid) if cid else None
        if path:
            rows.append((cid, str(entry.get("name") or cid.title()), path))
    return rows


def _group(width: int, height: int) -> Optional[Image.Image]:
    """The cast side by side, slightly overlapping."""
    from app.studio import character_display

    figures = []
    for cid, _name, path in cast()[:MAX_CAST]:
        art = character_display._build(cid, path)
        box = art.getchannel("A").getbbox()
        if box:
            art = art.crop(box)
        scale = height / art.height
        figures.append(art.resize((max(1, round(art.width * scale)), height), Image.Resampling.LANCZOS))
    if not figures:
        return None
    total = sum(f.width for f in figures)
    squeeze = min(1.0, width / total)
    offsets, x = [], 0.0
    for figure in figures:
        offsets.append(round(x))
        x += figure.width * squeeze
    right = max(o + f.width for o, f in zip(offsets, figures))
    group = Image.new("RGBA", (right, height), (0, 0, 0, 0))
    for offset, figure in zip(offsets, figures):
        group.alpha_composite(figure, (offset, 0))
    return group


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> List[str]:
    lines: List[str] = []
    current = ""
    for word in (text or "").upper().split():
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _draw_text(draw: ImageDraw.ImageDraw, text: str, box: Tuple[int, int, int, int]) -> None:
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    size = max(24, int(height * 0.5))
    while True:
        font = _font(size)
        lines = _wrap(draw, text, font, width)
        line_h = int(size * 1.25)
        widest = max((draw.textlength(line, font=font) for line in lines), default=0)
        if (line_h * len(lines) <= height and widest <= width) or size <= 24:
            break
        size = int(size * 0.9)
    y = top + (height - line_h * len(lines)) // 2
    colors = [PALETTE["white"], PALETTE["yellow"], PALETTE["pink"]]
    for idx, line in enumerate(lines):
        x = left + (width - draw.textlength(line, font=font)) / 2
        draw.text((x, y), line, fill=colors[idx % len(colors)], font=font)
        y += line_h


def compose_fallback(punchline: str, character_id: str) -> Image.Image:
    """Simple layout used when no OpenAI key is available."""
    width, height = 1500, 1800
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle([0, 0, width - 1, height - 1], radius=90, fill=PALETTE["pink"])
    draw.rounded_rectangle([30, 30, width - 31, height - 31], radius=70, fill=PALETTE["ink"])
    art = None
    path = pose_path(character_id)
    if character_id == ALL_CHARACTERS:
        art = _group(1300, 950)
    elif path:
        with Image.open(path) as im:
            art = im.convert("RGBA")
    if art and not punchline.strip():
        art.thumbnail((1300, 1560), Image.Resampling.LANCZOS)
        canvas.alpha_composite(art, ((width - art.width) // 2, (height - art.height) // 2))
        return canvas
    text_top = 200
    if art:
        art.thumbnail((1300 if character_id == ALL_CHARACTERS else 1100, 950), Image.Resampling.LANCZOS)
        canvas.alpha_composite(art, ((width - art.width) // 2, 110))
        text_top = 110 + art.height + 50
    _draw_text(draw, punchline, (110, text_top, width - 110, height - 110))
    return canvas


def has_transparency(image: Image.Image) -> bool:
    alpha = image.getchannel("A")
    histogram = alpha.histogram()
    total = image.width * image.height
    return sum(histogram[:16]) > total * 0.02


def remove_solid_background(image: Image.Image, tolerance: int = 40) -> Image.Image:
    """Clear a plain background connected to the image edges."""
    rgb = image.convert("RGB")
    work = rgb.copy()
    work.thumbnail((1024, 1024))
    w, h = work.size
    corners = [work.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    base = corners[0]
    if any(max(abs(a - b) for a, b in zip(base, c)) > tolerance for c in corners[1:]):
        return image.convert("RGBA")
    diff = ImageChops.difference(work, Image.new("RGB", work.size, base)).convert("L")
    mask = diff.point(lambda v: 255 if v <= tolerance else 0)
    for point in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        if mask.getpixel(point) == 255:
            ImageDraw.floodfill(mask, point, 128)
    keep = mask.point(lambda v: 0 if v == 128 else 255)
    keep = keep.resize(rgb.size, Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(1))
    out = rgb.convert("RGBA")
    out.putalpha(keep)
    return out


def clear_background(image: Image.Image) -> Image.Image:
    art = image.convert("RGBA")
    return art if has_transparency(art) else remove_solid_background(art)


def prepare_print(image: Image.Image) -> Image.Image:
    """Transparent, trimmed, and scaled up to print resolution."""
    art = clear_background(image)
    alpha = art.getchannel("A")
    box = alpha.point(lambda v: 255 if v > 24 else 0).getbbox()
    if box:
        art = art.crop(box)
    scale = PRINT_LONG_SIDE / max(art.size)
    if scale > 1:
        size = (max(1, round(art.width * scale)), max(1, round(art.height * scale)))
        # Resize premultiplied so transparent edges do not pick up dark fringes.
        art = art.convert("RGBa").resize(size, Image.Resampling.LANCZOS).convert("RGBA")
    return art


def resize_for_print(image: Image.Image, width: int, height: int, *, margin: float = 0.04) -> Image.Image:
    """Fit the design onto a transparent canvas of the product print size."""
    width, height = max(1, int(width or 1)), max(1, int(height or 1))
    art = image.convert("RGBA")
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    inset = min(0.2, max(0.0, float(margin)))
    inner_w = max(1, int(round(width * (1 - 2 * inset))))
    inner_h = max(1, int(round(height * (1 - 2 * inset))))
    scale = min(inner_w / max(1, art.width), inner_h / max(1, art.height))
    size = (max(1, round(art.width * scale)), max(1, round(art.height * scale)))
    fitted = art.convert("RGBa").resize(size, Image.Resampling.LANCZOS).convert("RGBA")
    canvas.paste(fitted, ((width - fitted.width) // 2, (height - fitted.height) // 2), fitted)
    return canvas


def encode(image: Image.Image, ext: str = "png") -> bytes:
    buffer = io.BytesIO()
    if ext == "webp":
        image.save(buffer, "WEBP", quality=88, method=4)
    else:
        image.save(buffer, "PNG", dpi=(300, 300))
    return buffer.getvalue()


def decode(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as im:
        return im.convert("RGBA")


def preview(image: Image.Image, long_side: int = PREVIEW_LONG_SIDE) -> Image.Image:
    small = image.copy()
    small.thumbnail((long_side, long_side), Image.Resampling.LANCZOS)
    return small
