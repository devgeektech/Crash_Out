"""
Social cover: the episode's 9:16 poster with its title, as a 1080x1920 JPEG.

The title is drawn here rather than by the image model so it is always spelled
correctly. Building it costs nothing. Publishing does not send it yet; when it
does, use:

- ``cover_path(ep)`` for an upload (YouTube ``thumbnails.set``, after the video has
  finished processing; TikTok first frame, with ``video_cover_timestamp_ms=0``).
- ``cover_url(ep)`` for a public link (Instagram ``cover_url`` on the Reel container).
"""
from __future__ import annotations

import hashlib
import logging
import os
from typing import Any, List, Optional

from app.paths import PROJECT_ROOT
from app.studio import artwork_store as store
from app.studio.artwork import ARTWORK_DIR, S3_PREFIX, artwork_path
from app.studio.episode_info import public_title

logger = logging.getLogger("app.studio.artwork_cover")

COVER_SIZE = (1080, 1920)
TITLE_FONT = os.path.join(PROJECT_ROOT, "app", "static", "fonts", "Anton-Regular.ttf")
_TITLE_COLOUR = (255, 210, 31)
# The title stays inside the middle square (Instagram feed) and above the app
# captions that Reels, Shorts and TikTok draw over the bottom of the screen.
_TITLE_BOTTOM = 0.76
_MAX_LINES = 3


def cover_name(poster_file: str, title: str) -> str:
    """Changes with the poster or the title, so an outdated cover is never reused."""
    stem = os.path.splitext(poster_file)[0].replace("-poster-", "-cover-")
    return f"{stem}-{hashlib.sha1(title.encode('utf-8')).hexdigest()[:6]}.jpg"


def _wrap(draw: Any, words: List[str], font: Any, max_width: int) -> List[str]:
    lines: List[str] = []
    for word in words:
        candidate = f"{lines[-1]} {word}" if lines else word
        if lines and draw.textlength(candidate, font=font) <= max_width:
            lines[-1] = candidate
        else:
            lines.append(word)
    return lines


def render_cover(poster_path: str, title: str, out_path: str) -> None:
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    with Image.open(poster_path) as im:
        cover = ImageOps.fit(im.convert("RGB"), COVER_SIZE)
    width, height = COVER_SIZE

    # Darken towards the bottom so the title stands out.
    fade = Image.new("L", (1, height), 0)
    for y in range(height):
        fade.putpixel((0, y), int(185 * min(1.0, max(0.0, (y / height - 0.52) / 0.2))))
    cover.paste((0, 0, 0), (0, 0), fade.resize(COVER_SIZE))

    draw = ImageDraw.Draw(cover)
    words = title.upper().split()
    max_width = int(width * 0.86)
    for size in range(160, 59, -6):
        font = ImageFont.truetype(TITLE_FONT, size)
        lines = _wrap(draw, words, font, max_width)
        if len(lines) <= _MAX_LINES and all(draw.textlength(line, font=font) <= max_width for line in lines):
            break
    lines = lines[:_MAX_LINES]

    line_height = int(size * 1.18)
    y = int(height * _TITLE_BOTTOM) - line_height * len(lines)
    for line in lines:
        draw.text(
            (width // 2, y), line, font=font, fill=_TITLE_COLOUR, anchor="ma",
            stroke_width=max(6, size // 14), stroke_fill=(0, 0, 0),
        )
        y += line_height

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    cover.save(out_path, format="JPEG", quality=92, optimize=True)


def cover_path(ep: Any) -> Optional[str]:
    """Local JPEG of the current cover, built and stored in S3 if needed."""
    row = store.get(ep.id)
    if not row or not row["poster_file"]:
        return None
    title = public_title(ep)
    name = cover_name(row["poster_file"], title)
    path = artwork_path(name)
    if path:
        return path
    poster = artwork_path(row["poster_file"])
    if not poster:
        return None
    path = os.path.join(ARTWORK_DIR, name)
    render_cover(poster, title, path)

    from app.infra.storage import s3_service

    s3_service.upload_file(path, f"{S3_PREFIX}{name}", "image/jpeg")
    return path


def cover_url(ep: Any, expires_in: int = 48 * 3600) -> Optional[str]:
    """Temporary HTTPS link to the cover, for platforms that fetch it themselves."""
    path = cover_path(ep)
    if not path:
        return None
    from app.infra.storage import s3_service

    if not s3_service.is_configured:
        return None
    return s3_service.generate_presigned_url(f"{S3_PREFIX}{os.path.basename(path)}", expires_in=expires_in)
