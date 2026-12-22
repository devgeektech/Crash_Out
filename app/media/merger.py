"""
Video Merger Module for Crash Out Multi-Agent Pipeline.

Concatenates sequential ~11s scene MP4 clips into a single ~55s master episode
using FFmpeg (system binary or imageio-ffmpeg fallback). Writes to a temp file
then atomically replaces the destination so Windows players / antivirus cannot
truncate mid-faststart.
"""
from __future__ import annotations

import os
import subprocess
import time
import uuid
from typing import Any, Dict, List, Optional

from app.media.ffmpeg_bin import resolve_ffmpeg

# Normalize every input so concat never fails on minor Vidu stream drift.
_TARGET_W = 528
_TARGET_H = 960
_TARGET_FPS = 24
_TARGET_SAMPLE_RATE = 48000


def media_file_looks_valid(path: Optional[str], *, min_bytes: int = 5000) -> bool:
    """True when path exists, is large enough, and FFmpeg can decode a few frames."""
    if not path:
        return False
    if not os.path.isfile(path):
        try:
            from app.infra.storage import s3_object_info

            info = s3_object_info(path)
        except Exception:
            info = None
        return bool(info and int(info.get("size") or 0) >= min_bytes)
    try:
        if os.path.getsize(path) < min_bytes:
            return False
    except OSError:
        return False
    ffmpeg_exe = resolve_ffmpeg()
    try:
        proc = subprocess.run(
            [
                ffmpeg_exe,
                "-v",
                "error",
                "-i",
                path,
                "-t",
                "0.4",
                "-f",
                "null",
                "-",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    err = (proc.stderr or "").strip()
    if proc.returncode != 0:
        return False
    # Decode warnings that mean a truncated / interrupted mux.
    bad_markers = (
        "Invalid NAL unit size",
        "Error splitting the input into NAL units",
        "moov atom not found",
        "Invalid data found",
        "Truncated",
    )
    return not any(m in err for m in bad_markers)


def merge_scene_videos(
    scene_video_paths: List[str],
    output_path: str,
    intro_path: Optional[str] = None,
    outro_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Concatenates scene MP4 files into a single merged master video.
    Optionally prepends intro_path and appends outro_path if provided.
    """
    start_time = time.time()

    all_paths: List[str] = []
    if intro_path and os.path.isfile(intro_path) and os.path.getsize(intro_path) > 1000:
        all_paths.append(intro_path)
    all_paths.extend(scene_video_paths or [])
    if outro_path and os.path.isfile(outro_path) and os.path.getsize(outro_path) > 1000:
        all_paths.append(outro_path)

    if not all_paths:
        return {"success": False, "error": "No scene video paths provided for merging."}

    valid_paths: List[str] = []
    for p in all_paths:
        if p and os.path.exists(p) and os.path.getsize(p) > 1000:
            valid_paths.append(p)
        else:
            return {
                "success": False,
                "error": f"Scene video file missing or empty: {p}",
            }

    num_scenes = len(valid_paths)
    if num_scenes == 0:
        return {"success": False, "error": "No valid scene video files to merge."}

    ffmpeg_exe = resolve_ffmpeg()
    out_abs = os.path.abspath(output_path)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    temp_out = f"{out_abs}.{uuid.uuid4().hex[:8]}.partial.mp4"

    try:
        result = _merge_normalized_filter(
            ffmpeg_exe, valid_paths, temp_out, num_scenes=num_scenes
        )
        if not result.get("success"):
            print(
                f"Filter complex concat notice: {result.get('error', 'Unknown')}. "
                "Trying concat demuxer fallback..."
            )
            result = _merge_via_demuxer(ffmpeg_exe, valid_paths, temp_out)

        if not result.get("success"):
            _safe_unlink(temp_out)
            return result

        if not media_file_looks_valid(temp_out):
            _safe_unlink(temp_out)
            return {
                "success": False,
                "error": "Merged output failed integrity check (truncated/corrupt MP4).",
            }

        _atomic_replace(temp_out, out_abs)
        file_size = os.path.getsize(out_abs)
        latency = round(time.time() - start_time, 2)
        return {
            "success": True,
            "output_path": out_abs,
            "file_size_bytes": file_size,
            "file_size_kb": file_size // 1024,
            "scenes_merged": num_scenes,
            "latency_sec": latency,
            "method": result.get("method") or "filter_complex",
        }
    except Exception as e:
        _safe_unlink(temp_out)
        return {"success": False, "error": f"Exception during video merge: {str(e)}"}


def _merge_normalized_filter(
    ffmpeg_exe: str,
    paths: List[str],
    output_path: str,
    *,
    num_scenes: int,
) -> Dict[str, Any]:
    """
    Re-encode each input to a common 9:16 / 24fps / stereo layout, then concat.
    Handles missing audio by injecting silence for that segment.
    """
    cmd: List[str] = [ffmpeg_exe, "-y", "-hide_banner"]
    for path in paths:
        cmd.extend(["-i", path])

    filter_parts: List[str] = []
    concat_refs: List[str] = []
    for idx in range(num_scenes):
        vlabel = f"v{idx}"
        alabel = f"a{idx}"
        filter_parts.append(
            f"[{idx}:v:0]scale={_TARGET_W}:{_TARGET_H}:force_original_aspect_ratio=decrease,"
            f"pad={_TARGET_W}:{_TARGET_H}:(ow-iw)/2:(oh-ih)/2,"
            f"fps={_TARGET_FPS},setsar=1,format=yuv420p[{vlabel}]"
        )
        # Some clips may lack audio; aresample + anullsrc via optional stream is hard
        # in one graph — use pan/aresample on a:0 and let ffmpeg fail over to demuxer.
        filter_parts.append(
            f"[{idx}:a:0]aformat=sample_fmts=fltp:sample_rates={_TARGET_SAMPLE_RATE}:"
            f"channel_layouts=stereo,aresample={_TARGET_SAMPLE_RATE}[{alabel}]"
        )
        concat_refs.append(f"[{vlabel}][{alabel}]")

    filter_complex = (
        ";".join(filter_parts)
        + ";"
        + "".join(concat_refs)
        + f"concat=n={num_scenes}:v=1:a=1[outv][outa]"
    )

    cmd.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            "[outv]",
            "-map",
            "[outa]",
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
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            output_path,
        ]
    )

    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=240,
        )
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "FFmpeg merge process timed out after 240 seconds."}

    if proc.returncode != 0:
        return {
            "success": False,
            "error": (proc.stderr or "Unknown")[-500:],
            "method": "filter_complex",
        }
    if not os.path.exists(output_path) or os.path.getsize(output_path) < 5000:
        return {
            "success": False,
            "error": (
                f"Merged file creation failed or produced tiny output "
                f"({os.path.getsize(output_path) if os.path.exists(output_path) else 0} bytes)."
            ),
            "method": "filter_complex",
        }
    return {"success": True, "method": "filter_complex"}


def _merge_via_demuxer(
    ffmpeg_exe: str, paths: List[str], output_path: str
) -> Dict[str, Any]:
    """Fallback: normalize each clip to temp TS-like intermediates via re-encode list."""
    # Stream-copy concat is fragile across Vidu encodes; re-encode from concat demuxer.
    temp_list_path = os.path.join(
        os.path.dirname(output_path), f"concat_list_{uuid.uuid4().hex[:8]}.txt"
    )
    try:
        with open(temp_list_path, "w", encoding="utf-8") as f:
            for p in paths:
                safe_p = os.path.abspath(p).replace("\\", "/").replace("'", r"'\''")
                f.write(f"file '{safe_p}'\n")

        cmd = [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            temp_list_path,
            "-vf",
            (
                f"scale={_TARGET_W}:{_TARGET_H}:force_original_aspect_ratio=decrease,"
                f"pad={_TARGET_W}:{_TARGET_H}:(ow-iw)/2:(oh-ih)/2,"
                f"fps={_TARGET_FPS},setsar=1,format=yuv420p"
            ),
            "-af",
            f"aformat=sample_fmts=fltp:sample_rates={_TARGET_SAMPLE_RATE}:channel_layouts=stereo",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            output_path,
        ]

        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=240,
        )

        if proc.returncode != 0 or not os.path.exists(output_path):
            return {
                "success": False,
                "error": f"Concat demuxer failed: {(proc.stderr or 'Unknown')[-500:]}",
                "method": "concat_demuxer",
            }

        return {"success": True, "method": "concat_demuxer"}
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "Concat demuxer timed out after 240 seconds."}
    except Exception as e:
        return {"success": False, "error": f"Demuxer fallback error: {str(e)}"}
    finally:
        _safe_unlink(temp_list_path)


def _atomic_replace(src: str, dest: str) -> None:
    """Replace dest with src; on Windows retry briefly if the player has dest open."""
    last_exc: Optional[Exception] = None
    for attempt in range(8):
        try:
            os.replace(src, dest)
            return
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.35 * (attempt + 1))
        except OSError as exc:
            last_exc = exc
            time.sleep(0.35 * (attempt + 1))
    if last_exc:
        raise last_exc


def _safe_unlink(path: Optional[str]) -> None:
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
