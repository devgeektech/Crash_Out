"""Normalize MP4s so Chromium / Edge / Safari can always play them."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from typing import Any, Dict, Optional

from app.media.ffmpeg_bin import resolve_ffmpeg


def _probe_duration_sec(ffmpeg: str, path: str) -> Optional[float]:
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )
        err = proc.stderr or ""
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
        if not match:
            return None
        hh, mm, ss = match.groups()
        return int(hh) * 3600 + int(mm) * 60 + float(ss)
    except Exception:
        return None


def ensure_browser_playable(
    video_path: str,
    *,
    replace: bool = True,
    output_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Re-encode to H.264 Main + yuv420p + AAC + faststart when needed.

    Vidu downloads often arrive as yuvj420p / High profile, which some
    Chromium builds refuse to decode even though FFmpeg plays them fine.
    Refuses to replace the source if duration shrinks by more than 5%.
    """
    if not video_path or not os.path.isfile(video_path):
        return {"success": False, "error": f"Missing video: {video_path}"}

    dest = output_path or video_path
    work_dir = os.path.dirname(os.path.abspath(dest)) or os.path.dirname(os.path.abspath(video_path))
    os.makedirs(work_dir, exist_ok=True)
    ffmpeg = resolve_ffmpeg()
    src_dur = _probe_duration_sec(ffmpeg, video_path)
    tmp_out = os.path.join(
        work_dir, f"browser_tmp_{os.getpid()}_{int(time.time() * 1000)}.mp4"
    )

    cmd = [
        ffmpeg,
        "-y",
        "-fflags",
        "+genpts",
        "-i",
        video_path,
        "-vf",
        "format=yuv420p",
        "-c:v",
        "libx264",
        "-profile:v",
        "main",
        "-level",
        "4.0",
        "-preset",
        "fast",
        "-crf",
        "20",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-ac",
        "2",
        "-ar",
        "48000",
        "-movflags",
        "+faststart",
        tmp_out,
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=240,
        )
        if proc.returncode != 0 or not os.path.isfile(tmp_out) or os.path.getsize(tmp_out) < 5000:
            err = (proc.stderr or "")[-400:]
            if os.path.isfile(tmp_out):
                try:
                    os.remove(tmp_out)
                except OSError:
                    pass
            return {"success": False, "error": f"Browser remux failed: {err or 'unknown'}"}

        out_dur = _probe_duration_sec(ffmpeg, tmp_out)
        if src_dur and out_dur and out_dur < src_dur * 0.95:
            try:
                os.remove(tmp_out)
            except OSError:
                pass
            return {
                "success": False,
                "error": (
                    f"Browser remux shortened clip ({src_dur:.2f}s → {out_dur:.2f}s); "
                    "kept original"
                ),
                "output_path": video_path,
                "skipped": True,
            }

        final_path = dest
        if replace and os.path.abspath(dest) == os.path.abspath(video_path):
            backup = video_path + ".pre_browser.bak"
            try:
                if os.path.isfile(backup):
                    os.remove(backup)
                os.replace(video_path, backup)
                os.replace(tmp_out, video_path)
                try:
                    os.remove(backup)
                except OSError:
                    pass
                final_path = video_path
            except OSError:
                shutil.copy2(tmp_out, video_path)
                try:
                    os.remove(tmp_out)
                except OSError:
                    pass
                final_path = video_path
        else:
            os.replace(tmp_out, dest)
            final_path = dest

        return {
            "success": True,
            "output_path": final_path,
            "file_size_bytes": os.path.getsize(final_path),
            "duration_sec": out_dur or src_dur,
        }
    except subprocess.TimeoutExpired:
        if os.path.isfile(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass
        return {"success": False, "error": "Browser remux timed out"}
    except Exception as exc:
        if os.path.isfile(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass
        return {"success": False, "error": str(exc)}
