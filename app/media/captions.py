"""
Kinetic captions for Crash Out scene clips and masters.

Builds ASS dialogue from Agent 1 script dialogue_lines and burns them onto
9:16 MP4s with FFmpeg. Vidu has no role — captions are a local post-process
only (Vidu prompts must not request on-screen text; the model lags / garbles lettering).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from typing import Any, Dict, List, Optional, Sequence

from app.media.ffmpeg_bin import resolve_ffmpeg

try:
    from app.core.personas import SCENE_DURATION_SEC
except Exception:  # pragma: no cover
    SCENE_DURATION_SEC = 11

# ASS PlayRes for 9:16 Shorts masters (Vidu / pipeline output).
_PLAY_RES_X = 1080
_PLAY_RES_Y = 1920

# Kinetic caption fill colour (ASS &HAABBGGRR) — fixed white for every speaker.
_CAPTION_COLOR_WHITE = "&H00FFFFFF"
# Legacy map kept for reference; burn-in always uses white.
_SPEAKER_COLORS: Dict[str, str] = {
    "gary": _CAPTION_COLOR_WHITE,
    "linda": _CAPTION_COLOR_WHITE,
    "chris": _CAPTION_COLOR_WHITE,
    "chloe": _CAPTION_COLOR_WHITE,
}
_DEFAULT_COLOR = _CAPTION_COLOR_WHITE


def _ass_time(seconds: float) -> str:
    """ASS timestamp H:MM:SS.cs (centiseconds)."""
    s = max(0.0, float(seconds))
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = s % 60
    whole = int(sec)
    cs = int(round((sec - whole) * 100))
    if cs >= 100:
        whole += 1
        cs = 0
    if whole >= 60:
        m += whole // 60
        whole = whole % 60
    if m >= 60:
        h += m // 60
        m = m % 60
    return f"{h}:{m:02d}:{whole:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    """Escape ASS special chars; keep one short line for Shorts readability."""
    t = (text or "").strip()
    t = t.replace("\\", r"\\")
    t = t.replace("{", r"\{").replace("}", r"\}")
    t = t.replace("\n", " ").replace("\r", " ")
    t = re.sub(r"\s+", " ", t).strip()
    # Soft wrap long lines at ~36 chars for vertical frames.
    if len(t) > 42:
        words = t.split(" ")
        lines: List[str] = []
        buf = ""
        for w in words:
            trial = f"{buf} {w}".strip()
            if len(trial) > 36 and buf:
                lines.append(buf)
                buf = w
            else:
                buf = trial
        if buf:
            lines.append(buf)
        t = r"\N".join(lines[:3])
    return t


def _kinetic_override(character: str) -> str:
    """Pop-in bounce + fade for TikTok-style kinetic captions (white fill)."""
    _ = character  # Speaker accent colours retired — always white.
    return (
        r"{\an2\bord5\shad0\fsp0"
        f"\\c{_CAPTION_COLOR_WHITE}"
        r"\fad(90,110)"
        r"\t(0,140,\fscx112\fscy112)"
        r"\t(140,280,\fscx100\fscy100)}"
    )


def probe_media_duration_sec(path: str) -> float:
    """Best-effort media duration via ffprobe, then ffmpeg -i (0.0 on failure)."""
    if not path or not os.path.isfile(path):
        return 0.0
    ffmpeg = resolve_ffmpeg()
    ffprobe = ffmpeg.replace("ffmpeg", "ffprobe")
    candidates = [ffprobe, "ffprobe"]
    for exe in candidates:
        if not exe or (os.path.sep in exe and not os.path.isfile(exe)):
            continue
        try:
            proc = subprocess.run(
                [
                    exe,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    path,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return max(0.0, float(proc.stdout.strip()))
        except Exception:
            continue
    # imageio-ffmpeg ships ffmpeg.exe without ffprobe on Windows — parse -i banner.
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr or "")
        if match:
            hh, mm, ss = match.groups()
            return int(hh) * 3600 + int(mm) * 60 + float(ss)
    except Exception:
        pass
    return 0.0


def scene_start_sec(
    scene_id: int,
    dialogue_lines: Sequence[Dict[str, Any]] | None = None,
    script_scenes: Sequence[Dict[str, Any]] | None = None,
) -> float:
    """Episode-relative start time for a scene (for remapping clip-local captions)."""
    sid = int(scene_id)
    for sc in script_scenes or []:
        try:
            if int(sc.get("scene_id", 0)) == sid and sc.get("time_start_sec") is not None:
                return float(sc.get("time_start_sec") or 0.0)
        except (TypeError, ValueError):
            continue
    scene_lines = [
        ln
        for ln in (dialogue_lines or [])
        if int((ln or {}).get("scene_id") or 0) == sid
    ]
    if scene_lines:
        try:
            return min(float(ln.get("time_start") or 0.0) for ln in scene_lines)
        except (TypeError, ValueError):
            pass
    return float(max(0, sid - 1) * SCENE_DURATION_SEC)


def dialogue_lines_for_scene(
    dialogue_lines: Sequence[Dict[str, Any]],
    scene_id: int,
    *,
    script_scenes: Sequence[Dict[str, Any]] | None = None,
) -> List[Dict[str, Any]]:
    """
    Filter dialogue_lines to one scene and remap times to clip-local
    (0 = start of that scene MP4).
    """
    sid = int(scene_id)
    offset = scene_start_sec(sid, dialogue_lines, script_scenes)
    out: List[Dict[str, Any]] = []
    for ln in dialogue_lines or []:
        try:
            if int((ln or {}).get("scene_id") or 0) != sid:
                continue
        except (TypeError, ValueError):
            continue
        text = str((ln or {}).get("text") or "").strip()
        if not text:
            continue
        try:
            t0 = float(ln.get("time_start") or 0.0) - offset
            t1 = float(ln.get("time_end") or (t0 + 2.0)) - offset
        except (TypeError, ValueError):
            continue
        row = dict(ln)
        row["time_start"] = max(0.0, round(t0, 2))
        row["time_end"] = max(row["time_start"] + 0.4, round(t1, 2))
        out.append(row)
    return out


def collect_dialogue_lines(script: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Prefer flat dialogue_lines; fall back to per-scene dialogue with timings."""
    script = script or {}
    flat = list(script.get("dialogue_lines") or [])
    if flat:
        return flat
    scenes = list(script.get("scenes") or [])
    out: List[Dict[str, Any]] = []
    t_cursor = 0.0
    for i, sc in enumerate(scenes):
        try:
            sid = int(sc.get("scene_id") or (i + 1))
        except (TypeError, ValueError):
            sid = i + 1
        try:
            dur = float(sc.get("duration_sec") or SCENE_DURATION_SEC)
        except (TypeError, ValueError):
            dur = float(SCENE_DURATION_SEC)
        try:
            t0 = float(sc.get("time_start_sec")) if sc.get("time_start_sec") is not None else t_cursor
        except (TypeError, ValueError):
            t0 = t_cursor
        lines = list(sc.get("dialogue") or [])
        step = dur / max(len(lines), 1)
        for di, d in enumerate(lines):
            text = str((d or {}).get("text") or "").strip()
            if not text:
                continue
            out.append(
                {
                    "scene_id": sid,
                    "character": str((d or {}).get("character") or "").strip(),
                    "text": text,
                    "time_start": round(t0 + di * step, 2),
                    "time_end": round(t0 + (di + 1) * step, 2),
                }
            )
        t_cursor = t0 + dur
    return out


def caption_scene_video(
    video_path: str,
    dialogue_lines: Sequence[Dict[str, Any]],
    scene_id: int,
    *,
    script_scenes: Sequence[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    """Burn kinetic captions onto a single scene MP4 (clip-local timing)."""
    sid = int(scene_id)
    local_lines = dialogue_lines_for_scene(
        dialogue_lines, sid, script_scenes=script_scenes
    )
    work_dir = os.path.dirname(os.path.abspath(video_path))
    ass_path = os.path.join(work_dir, f"scene_{sid}_captions.ass")
    result = burn_kinetic_captions(
        video_path,
        local_lines,
        ass_path=ass_path,
        time_offset_sec=0.0,
        replace_input=True,
    )
    result["scene_id"] = sid
    return result


def ensure_scene_captions(
    ep: Any,
    scene_id: int,
    video_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Burn captions onto a scene clip if missing.
    Safe to call from worker or UI — skips when already flagged or no dialogue.
    """
    sid = int(scene_id)
    script = getattr(ep, "script", None) or {}
    dialogue_lines = collect_dialogue_lines(script if isinstance(script, dict) else {})
    script_scenes = list((script or {}).get("scenes") or []) if isinstance(script, dict) else []

    from app.infra.storage import materialize_video, video_exists

    path = (video_path or "").strip()
    if path and not os.path.isfile(path) and video_exists(path):
        path = materialize_video(path) or path
    if not path or not os.path.isfile(path):
        for sv in getattr(ep, "scene_videos", None) or []:
            try:
                if int(sv.get("scene_id") or 0) != sid:
                    continue
            except (TypeError, ValueError):
                continue
            candidate = str(sv.get("local_path") or "").strip()
            if candidate and video_exists(candidate):
                path = materialize_video(candidate) or candidate
                break
    if not path or not os.path.isfile(path):
        return {"success": False, "skipped": True, "reason": "No scene video on disk"}

    for sv in getattr(ep, "scene_videos", None) or []:
        try:
            if int(sv.get("scene_id") or 0) == sid and sv.get("kinetic_captions"):
                return {
                    "success": True,
                    "skipped": True,
                    "reason": "Already captioned",
                    "output_path": path,
                    "scene_id": sid,
                }
        except (TypeError, ValueError):
            continue

    if not dialogue_lines:
        return {"success": True, "skipped": True, "reason": "No dialogue lines", "scene_id": sid}

    result = caption_scene_video(
        path,
        dialogue_lines,
        sid,
        script_scenes=script_scenes,
    )
    if result.get("success") and not result.get("skipped"):
        found = False
        for sv in getattr(ep, "scene_videos", None) or []:
            try:
                if int(sv.get("scene_id") or 0) == sid:
                    sv["kinetic_captions"] = True
                    sv["local_path"] = path
                    found = True
                    break
            except (TypeError, ValueError):
                continue
        if not found:
            videos = list(getattr(ep, "scene_videos", None) or [])
            videos.append(
                {
                    "scene_id": sid,
                    "local_path": path,
                    "status": "completed",
                    "kinetic_captions": True,
                }
            )
            try:
                ep.scene_videos = videos
            except Exception:
                pass
    return result


def build_ass_from_dialogue(
    dialogue_lines: Sequence[Dict[str, Any]],
    *,
    time_offset_sec: float = 0.0,
) -> str:
    """
    Build an ASS script from flat dialogue_lines
    (time_start / time_end / text / character).
    """
    styles = (
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Arial Black,72,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,"
        "-1,0,0,0,100,100,0,0,1,5,0,2,48,48,160,1\n"
    )
    events = [
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
    ]
    offset = max(0.0, float(time_offset_sec or 0.0))
    for line in dialogue_lines or []:
        text = _escape_ass_text(str(line.get("text") or ""))
        if not text:
            continue
        try:
            t0 = float(line.get("time_start", 0.0)) + offset
            t1 = float(line.get("time_end", t0 + 2.0)) + offset
        except (TypeError, ValueError):
            continue
        if t1 <= t0:
            t1 = t0 + 1.5
        # Keep a tiny gap so consecutive lines don't smear.
        if t1 - t0 > 0.35:
            t1 = t1 - 0.05
        char = str(line.get("character") or "").strip()
        override = _kinetic_override(char)
        events.append(
            f"Dialogue: 0,{_ass_time(t0)},{_ass_time(t1)},Default,{char},0,0,0,,"
            f"{override}{text}"
        )

    header = (
        "[Script Info]\n"
        "Title: Crash Out Kinetic Captions\n"
        "ScriptType: v4.00+\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n"
        f"PlayResX: {_PLAY_RES_X}\n"
        f"PlayResY: {_PLAY_RES_Y}\n"
        "YCbCr Matrix: TV.709\n"
        "\n"
        "[V4+ Styles]\n"
        f"{styles}"
        "\n"
        "[Events]\n"
    )
    return header + "\n".join(events) + "\n"


def _ffmpeg_ass_path(ass_path: str) -> str:
    """Escape an absolute path for FFmpeg's ass= filter (Windows-safe)."""
    p = os.path.abspath(ass_path).replace("\\", "/")
    # Escape drive-letter colon and filter specials.
    if re.match(r"^[A-Za-z]:/", p):
        p = p[0] + r"\:" + p[2:]
    p = p.replace("'", r"\'").replace("[", r"\[").replace("]", r"\]")
    return p


def burn_kinetic_captions(
    video_path: str,
    dialogue_lines: Sequence[Dict[str, Any]],
    *,
    output_path: Optional[str] = None,
    ass_path: Optional[str] = None,
    time_offset_sec: float = 0.0,
    replace_input: bool = True,
) -> Dict[str, Any]:
    """
    Burn kinetic ASS captions onto video_path.

    When replace_input is True (default), the captioned file replaces video_path
    atomically after a successful encode so Gate 3 / publish keep using the
    same merged_60s.mp4 URL.
    """
    start = time.time()
    if not video_path or not os.path.isfile(video_path):
        return {"success": False, "error": f"Video missing for captions: {video_path}"}
    lines = [ln for ln in (dialogue_lines or []) if str((ln or {}).get("text") or "").strip()]
    if not lines:
        return {
            "success": True,
            "skipped": True,
            "reason": "No dialogue lines to caption",
            "output_path": video_path,
        }

    dest = output_path or video_path
    work_dir = os.path.dirname(os.path.abspath(dest)) or os.path.dirname(os.path.abspath(video_path))
    os.makedirs(work_dir, exist_ok=True)

    ass_file = ass_path or os.path.join(work_dir, "kinetic_captions.ass")
    ass_body = build_ass_from_dialogue(lines, time_offset_sec=time_offset_sec)
    with open(ass_file, "w", encoding="utf-8-sig") as fh:
        fh.write(ass_body)

    tmp_out = os.path.join(
        work_dir, f"captioned_tmp_{os.getpid()}_{int(time.time() * 1000)}.mp4"
    )
    ffmpeg = resolve_ffmpeg()
    src_dur = probe_media_duration_sec(video_path)
    ass_filter = f"ass='{_ffmpeg_ass_path(ass_file)}'"
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        video_path,
        "-vf",
        ass_filter,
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
            return {"success": False, "error": f"Caption burn-in failed: {err or 'unknown'}"}

        out_dur = probe_media_duration_sec(tmp_out)
        if src_dur and out_dur and out_dur < src_dur * 0.95:
            try:
                os.remove(tmp_out)
            except OSError:
                pass
            return {
                "success": False,
                "error": (
                    f"Caption burn shortened clip ({src_dur:.2f}s → {out_dur:.2f}s); "
                    "kept original"
                ),
                "output_path": video_path,
                "skipped": True,
            }

        final_path = dest
        if replace_input and os.path.abspath(dest) == os.path.abspath(video_path):
            # Never leave the clip missing: only swap after captioned output validates,
            # and always restore the pre-caption backup if the final put fails.
            backup = video_path + ".pre_captions.bak"
            moved_aside = False
            try:
                if os.path.isfile(backup):
                    os.remove(backup)
                os.replace(video_path, backup)
                moved_aside = True
                os.replace(tmp_out, video_path)
                if not os.path.isfile(video_path) or os.path.getsize(video_path) < 5000:
                    raise OSError("Captioned replace produced missing/tiny output")
                try:
                    os.remove(backup)
                except OSError:
                    pass
                final_path = video_path
            except OSError as replace_exc:
                # Restore original clip first so Studio never loses the render.
                if moved_aside and os.path.isfile(backup) and not (
                    os.path.isfile(video_path) and os.path.getsize(video_path) > 5000
                ):
                    try:
                        os.replace(backup, video_path)
                        moved_aside = False
                    except OSError:
                        try:
                            shutil.copy2(backup, video_path)
                            moved_aside = False
                        except OSError:
                            pass
                # Prefer keeping the original over a broken captioned file.
                if os.path.isfile(tmp_out):
                    try:
                        os.remove(tmp_out)
                    except OSError:
                        pass
                return {
                    "success": False,
                    "error": (
                        f"Caption replace failed (original clip restored): {replace_exc}"
                    ),
                    "output_path": video_path if os.path.isfile(video_path) else backup,
                    "skipped": True,
                }
        else:
            if os.path.abspath(tmp_out) != os.path.abspath(dest):
                if os.path.isfile(dest):
                    os.remove(dest)
                os.replace(tmp_out, dest)
            final_path = dest

        size = os.path.getsize(final_path)
        return {
            "success": True,
            "output_path": final_path,
            "ass_path": ass_file,
            "lines_captioned": len(lines),
            "time_offset_sec": offset if (offset := max(0.0, float(time_offset_sec or 0.0))) else 0.0,
            "file_size_bytes": size,
            "file_size_kb": size // 1024,
            "duration_sec": out_dur or src_dur,
            "latency_sec": round(time.time() - start, 2),
        }
    except subprocess.TimeoutExpired:
        if os.path.isfile(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass
        return {"success": False, "error": "Caption burn-in timed out after 240 seconds."}
    except Exception as e:
        if os.path.isfile(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass
        return {"success": False, "error": f"Caption burn-in exception: {e}"}
