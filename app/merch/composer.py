"""Compose print-ready merch art and a simple local mockup."""
from __future__ import annotations

import os
from typing import Any, Dict, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from app.paths import CHARACTER_MERCH_DIR, CHARACTERS_DIR, episode_dir, public_url
from app.studio.characters import get_character

PALETTE = {
    "ink": (11, 11, 15, 255),
    "pink": (255, 42, 133, 255),
    "cyan": (0, 240, 255, 255),
    "yellow": (255, 214, 0, 255),
    "white": (255, 255, 255, 255),
}


def _font(size: int) -> ImageFont.ImageFont:
    for name in ("arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def pose_path(character_id: str, pose_id: str = "portrait") -> Optional[str]:
    cid = (character_id or "gary").strip().lower() or "gary"
    pose = (pose_id or "portrait").strip() or "portrait"
    merch_named = os.path.join(CHARACTER_MERCH_DIR, f"{cid}_{pose}.png")
    merch_default = os.path.join(CHARACTER_MERCH_DIR, f"{cid}.png")
    if pose != "portrait" and os.path.isfile(merch_named):
        return merch_named
    if os.path.isfile(merch_default):
        return merch_default
    try:
        entry = get_character(cid)
        image_file = entry.get("image_file") or f"{cid}_9x16.png"
    except Exception:
        image_file = f"{cid}_9x16.png"
    portrait = os.path.join(CHARACTERS_DIR, image_file)
    if os.path.isfile(portrait):
        return portrait
    source = os.path.join(CHARACTERS_DIR, "sources", f"{cid}.png")
    return source if os.path.isfile(source) else None


def save_pose_upload(character_id: str, data: bytes) -> str:
    cid = (character_id or "").strip().lower()
    if not cid:
        raise ValueError("Character is required.")
    os.makedirs(CHARACTER_MERCH_DIR, exist_ok=True)
    path = os.path.join(CHARACTER_MERCH_DIR, f"{cid}.png")
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list:
    words = (text or "").upper().split()
    lines = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        bbox = draw.textbbox((0, 0), trial, font=font)
        if bbox[2] - bbox[0] <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines[:4]


def compose_print_file(
    *,
    punchline: str,
    character_id: str,
    pose_id: str,
    width: int,
    height: int,
    out_path: str,
) -> str:
    canvas = Image.new("RGBA", (max(width, 600), max(height, 600)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    pose = pose_path(character_id, pose_id)
    top = int(height * 0.06)
    if pose:
        art = Image.open(pose).convert("RGBA")
        max_w = int(width * 0.72)
        max_h = int(height * 0.58)
        art.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
        x = (width - art.width) // 2
        canvas.alpha_composite(art, (x, top))
        text_top = top + art.height + int(height * 0.04)
    else:
        text_top = int(height * 0.35)

    font = _font(max(36, width // 16))
    lines = _wrap(draw, punchline, font, int(width * 0.86))
    y = text_top
    colors = [PALETTE["white"], PALETTE["yellow"], PALETTE["cyan"], PALETTE["pink"]]
    for idx, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        draw.text(((width - tw) // 2, y), line, fill=colors[idx % len(colors)], font=font)
        y += int((bbox[3] - bbox[1]) * 1.25)

    badge = _font(max(18, width // 40))
    label = "CRASH OUT"
    bbox = draw.textbbox((0, 0), label, font=badge)
    draw.text(((width - (bbox[2] - bbox[0])) // 2, height - int(height * 0.08)), label, fill=PALETTE["pink"], font=badge)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    canvas.save(out_path, "PNG")
    return out_path


def compose_mockup(print_path: str, out_path: str, label: str) -> str:
    mock = Image.new("RGBA", (900, 1100), PALETTE["ink"])
    draw = ImageDraw.Draw(mock)
    draw.rounded_rectangle([70, 70, 830, 980], radius=28, outline=PALETTE["pink"], width=4)
    if os.path.isfile(print_path):
        art = Image.open(print_path).convert("RGBA")
        art.thumbnail((680, 760), Image.Resampling.LANCZOS)
        mock.alpha_composite(art, ((900 - art.width) // 2, 120))
    font = _font(28)
    text = (label or "Drop").upper()
    bbox = draw.textbbox((0, 0), text, font=font)
    draw.text(((900 - (bbox[2] - bbox[0])) // 2, 1010), text, fill=PALETTE["yellow"], font=font)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    mock.save(out_path, "PNG")
    return out_path


def drop_dir(ep: Any, drop_id: str) -> Tuple[str, str]:
    from app.paths import ensure_episode_output_folder

    folder = ensure_episode_output_folder(ep)
    rel = f"{folder}/merch/{drop_id}"
    path = os.path.join(episode_dir(folder), "merch", drop_id)
    os.makedirs(path, exist_ok=True)
    return path, rel


def public_merch_url(rel: str) -> str:
    return public_url(rel)
