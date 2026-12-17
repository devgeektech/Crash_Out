"""
Resolve an FFmpeg binary once for the whole app.

Preference order:
1. FFMPEG_PATH / FFMPEG_BINARY (explicit)
2. System `ffmpeg` on PATH (Docker / Linux hosts)
3. imageio-ffmpeg bundled binary (Windows / offline fallback)
"""
from __future__ import annotations

import os
import shutil
from functools import lru_cache
from typing import Optional


@lru_cache(maxsize=1)
def resolve_ffmpeg() -> str:
    for key in ("FFMPEG_PATH", "FFMPEG_BINARY"):
        configured = (os.getenv(key) or "").strip().strip('"').strip("'")
        if configured and os.path.isfile(configured):
            return configured

    which: Optional[str] = shutil.which("ffmpeg")
    if which:
        return which

    try:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and os.path.isfile(bundled):
            return bundled
    except Exception as exc:  # pragma: no cover - optional dep
        raise RuntimeError(
            "FFmpeg not found. Install system ffmpeg or imageio-ffmpeg, "
            "or set FFMPEG_PATH."
        ) from exc

    raise RuntimeError(
        "FFmpeg not found. Install system ffmpeg or imageio-ffmpeg, "
        "or set FFMPEG_PATH."
    )
