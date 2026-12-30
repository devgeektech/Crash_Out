"""
Vidu-ready character media helpers.

Voice: MP3, 3–12s (we store ~8s mono 128k).
Portrait: PNG/JPEG/JPG/WebP → PNG, ≥128×128, aspect ratio between 1:5 and 5:1.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("app.studio.character_media")

VIDU_SOUND_MIN_SEC = 3.0
VIDU_SOUND_MAX_SEC = 12.0
VIDU_SOUND_TARGET_SEC = 8.0
VIDU_IMAGE_MIN_PX = 128
VIDU_IMAGE_MAX_BYTES = 50 * 1024 * 1024
VIDU_IMAGE_MIN_ASPECT = 1.0 / 5.0  # width/height
VIDU_IMAGE_MAX_ASPECT = 5.0 / 1.0


def _ffmpeg_exe() -> str:
    from app.media.ffmpeg_bin import resolve_ffmpeg

    return resolve_ffmpeg()


def probe_audio_duration_sec(audio_path: str) -> Optional[float]:
    """Best-effort duration via ffmpeg -i parse (imageio usually ships ffmpeg only)."""
    try:
        ffmpeg = _ffmpeg_exe()
        proc = subprocess.run(
            [ffmpeg, "-i", audio_path],
            capture_output=True,
            text=True,
            timeout=20,
        )
        err = proc.stderr or ""
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
        if not m:
            return None
        hh, mm, ss = int(m.group(1)), int(m.group(2)), float(m.group(3))
        return hh * 3600 + mm * 60 + ss
    except Exception as exc:
        logger.debug("Audio duration probe failed for %s: %s", audio_path, exc)
        return None


def voice_duration_is_vidu_ready(duration_sec: Optional[float]) -> bool:
    """True when duration is safely inside Vidu's 3–12s reference-audio window."""
    if duration_sec is None:
        return False
    return (
        VIDU_SOUND_MIN_SEC - 0.25
        <= float(duration_sec)
        <= VIDU_SOUND_MAX_SEC + 0.25
    )


def normalize_voice_to_vidu_mp3(
    src_path: str,
    dest_path: str,
    *,
    target_sec: float = VIDU_SOUND_TARGET_SEC,
) -> Dict[str, Any]:
    """
    Convert any supported voice upload to Vidu-ready MP3:
    mono 44.1kHz 128k, trimmed/padded to ~target_sec (must land in 3–12s).
    """
    if target_sec < VIDU_SOUND_MIN_SEC or target_sec > VIDU_SOUND_MAX_SEC:
        target_sec = VIDU_SOUND_TARGET_SEC

    src = os.path.abspath(src_path)
    dest = os.path.abspath(dest_path)
    if not os.path.isfile(src) or os.path.getsize(src) < 500:
        raise ValueError("Voice sample file is empty or too small.")

    raw_dur = probe_audio_duration_sec(src)
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)

    # When rewriting in place, encode to a temp sibling then replace atomically.
    write_dest = dest
    if os.path.normcase(src) == os.path.normcase(dest):
        write_dest = f"{dest}.tmp.mp3"

    ffmpeg = _ffmpeg_exe()
    # Pad short clips so we never fall under Vidu's 3s minimum after -t.
    # Strip video/ID3 baggage; write a clean MPEG audio stream Vidu accepts.
    af = f"apad=pad_dur={target_sec}"
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        src,
        "-t",
        str(target_sec),
        "-vn",
        "-map_metadata",
        "-1",
        "-ac",
        "1",
        "-ar",
        "44100",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "128k",
        "-write_xing",
        "1",
        "-af",
        af,
        write_dest,
    ]
    logger.info(
        "Normalizing voice for Vidu · src=%s → %s (%.0fs mp3 mono)",
        os.path.basename(src),
        os.path.basename(dest),
        target_sec,
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if proc.returncode != 0 or not os.path.isfile(write_dest) or os.path.getsize(write_dest) < 1000:
        err = (proc.stderr or proc.stdout or "ffmpeg failed")[-400:]
        if write_dest != dest:
            try:
                os.remove(write_dest)
            except OSError:
                pass
        raise ValueError(f"Could not convert voice sample to Vidu MP3: {err}")

    if write_dest != dest:
        os.replace(write_dest, dest)

    out_dur = probe_audio_duration_sec(dest)
    if out_dur is not None and not voice_duration_is_vidu_ready(out_dur):
        raise ValueError(
            f"Normalized voice is {out_dur:.1f}s — Vidu requires 3–12 seconds."
        )

    note_bits = [
        f"Stored as Vidu-ready MP3 (~{target_sec:.0f}s mono).",
    ]
    if raw_dur is not None and raw_dur > VIDU_SOUND_MAX_SEC:
        note_bits.append(f"Original was {raw_dur:.1f}s and was trimmed.")
    elif raw_dur is not None and raw_dur < VIDU_SOUND_MIN_SEC:
        note_bits.append(f"Original was {raw_dur:.1f}s and was padded.")

    return {
        "path": dest,
        "duration_sec": out_dur if out_dur is not None else target_sec,
        "source_duration_sec": raw_dur,
        "message": " ".join(note_bits),
    }


def ensure_vidu_ready_voice_file(
    audio_path: str,
    *,
    target_sec: float = VIDU_SOUND_TARGET_SEC,
) -> Dict[str, Any]:
    """
    Guarantee a character voice file itself is Vidu-legal (MP3, 3–12s).

    Rewrites the library file in place when duration is out of range so the
    Characters Library never keeps a 17–24s sample that can leak into creates.
    """
    src = os.path.abspath(audio_path)
    if not os.path.isfile(src) or os.path.getsize(src) < 500:
        raise ValueError(f"Voice sample missing or empty: {audio_path}")

    dur = probe_audio_duration_sec(src)
    if src.lower().endswith(".mp3") and voice_duration_is_vidu_ready(dur):
        return {
            "path": src,
            "duration_sec": dur,
            "source_duration_sec": dur,
            "rewritten": False,
            "message": f"Already Vidu-ready ({dur:.1f}s).",
        }

    meta = normalize_voice_to_vidu_mp3(src, src, target_sec=target_sec)
    # Drop stale sidecar caches next to the rewritten library file.
    root, _ = os.path.splitext(src)
    for cached in (f"{root}.vidu8s.mp3", f"{root}.vidu3s.mp3", f"{src}.tmp.mp3"):
        if os.path.isfile(cached):
            try:
                os.remove(cached)
            except OSError:
                pass
    meta["rewritten"] = True
    return meta


def _portrait_has_transparency(image) -> bool:
    histogram = image.getchannel("A").histogram()
    return sum(histogram[:16]) > image.width * image.height * 0.02


def flatten_portrait_on_white(path: str) -> bytes:
    """PNG bytes of the portrait composited onto white, for Vidu and artwork refs."""
    import io

    from PIL import Image

    with Image.open(path) as im:
        rgba = im.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        background.alpha_composite(rgba)
        buffer = io.BytesIO()
        background.convert("RGB").save(buffer, format="PNG")
        return buffer.getvalue()


def prepare_vidu_portrait_png(src_path: str, dest_path: str) -> Dict[str, Any]:
    """
    Validate + store the public portrait PNG.
    Rules: png/jpeg/webp, ≥128×128, aspect ratio between 1:5 and 5:1, ≤50MB.
    Prefers keeping 9:16-ish portraits; does not force-crop (warns only).
    Transparent uploads stay transparent. A plain light background is removed.
    """
    from PIL import Image

    src = os.path.abspath(src_path)
    dest = os.path.abspath(dest_path)
    if not os.path.isfile(src):
        raise ValueError("Portrait image file is missing.")
    size_bytes = os.path.getsize(src)
    if size_bytes < 32:
        raise ValueError("Portrait image file is empty.")
    if size_bytes > VIDU_IMAGE_MAX_BYTES:
        raise ValueError("Portrait exceeds Vidu 50MB limit.")

    try:
        with Image.open(src) as im:
            im.load()
            width, height = im.size
            fmt = (im.format or "").upper()
            mode = im.mode
            rgba = im.convert("RGBA")
            has_alpha = mode in ("RGBA", "LA") or (mode == "P" and "transparency" in im.info)
    except Exception as exc:
        raise ValueError(f"Could not read portrait image: {exc}") from exc

    if width < VIDU_IMAGE_MIN_PX or height < VIDU_IMAGE_MIN_PX:
        raise ValueError(
            f"Portrait is {width}×{height} — Vidu requires at least {VIDU_IMAGE_MIN_PX}×{VIDU_IMAGE_MIN_PX}."
        )
    aspect = width / float(height)
    if aspect < VIDU_IMAGE_MIN_ASPECT or aspect > VIDU_IMAGE_MAX_ASPECT:
        raise ValueError(
            f"Portrait aspect {width}:{height} is outside Vidu's allowed 1:5–5:1 range."
        )

    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    # Keep a transparent portrait for the website. Vidu still receives a white flatten.
    if has_alpha and _portrait_has_transparency(rgba):
        portrait = rgba
    else:
        from app.studio.character_display import clear_plain_background

        portrait = clear_plain_background(rgba)
    portrait.save(dest, format="PNG", optimize=True)
    if not os.path.isfile(dest) or os.path.getsize(dest) < 500:
        raise ValueError("Failed to write PNG portrait.")

    notes = [f"Stored as transparent PNG {width}×{height}."]
    # Soft guidance for Crash Out vertical pipeline (9:16 ≈ 0.5625).
    if abs(aspect - (9 / 16)) > 0.12:
        notes.append("Tip: 9:16 portraits match the vertical episode pipeline best.")
    notes.append(
        "Use stylized 2D/3D cartoon portraits only — never photoreal or live-action photos as Vidu refs."
    )
    if fmt and fmt not in {"PNG", "JPEG", "JPG", "WEBP"}:
        notes.append(f"Converted from {fmt}.")

    return {
        "path": dest,
        "width": width,
        "height": height,
        "aspect": round(aspect, 4),
        "message": " ".join(notes),
    }


def strip_height_chart_ruler_lines(rgb_im: Any) -> Any:
    """
    Rebuild the height chart on a perfectly solid backdrop (no ruler/grid lines).

    Vidu copies even faint height-mark lines onto set walls. Flood-fill from the
    border with a high threshold so near-bg ruler streaks become solid fill while
    thick cast outlines stop the fill.
    """
    from PIL import Image, ImageDraw

    rgb = rgb_im.convert("RGB")
    w, h = rgb.size
    px = rgb.load()

    def _lum(c: Tuple[int, int, int]) -> float:
        return (c[0] + c[1] + c[2]) / 3.0

    # Sample the light field from the top band + side gutters.
    samples: list[Tuple[int, int, int]] = []
    top_band = max(4, h // 18)
    gutter = max(4, w // 40)
    for y in range(top_band):
        for x in range(0, w, max(1, w // 64)):
            samples.append(px[x, y])
    for y in range(0, h, max(1, h // 48)):
        for x in list(range(gutter)) + list(range(w - gutter, w)):
            samples.append(px[x, y])
    bright = [c for c in samples if _lum(c) >= 200 and max(c) - min(c) <= 40]
    use = bright or samples
    bg = tuple(sum(c[i] for c in use) // len(use) for i in range(3))

    out = rgb.copy()
    # Pillow floodfill no-ops when fill≈seed color — use a vivid sentinel first,
    # then remap sentinel → solid bg so faint ruler streaks become uniform.
    sentinel = (255, 0, 255)
    seeds = [
        (2, 2),
        (w // 2, 2),
        (w - 3, 2),
        (2, h // 2),
        (w - 3, h // 2),
        (2, h - 3),
        (w // 2, h - 3),
        (w - 3, h - 3),
    ]
    # Mid gaps between the four standing figures (approx quarters).
    for frac in (0.12, 0.35, 0.55, 0.78, 0.92):
        seeds.append((max(2, min(w - 3, int(w * frac))), 8))
        seeds.append((max(2, min(w - 3, int(w * frac))), max(2, h // 10)))

    for seed in seeds:
        try:
            # thresh high enough to swallow faint gray ruler marks on the field.
            ImageDraw.floodfill(out, seed, sentinel, thresh=36)
        except Exception:
            continue

    out_px = out.load()
    for y in range(h):
        for x in range(w):
            if out_px[x, y] == sentinel:
                out_px[x, y] = bg

    # Flatten residual soft floor shadow under feet (often read as a baseline).
    floor_y0 = int(h * 0.90)
    for y in range(floor_y0, h):
        for x in range(w):
            c = out_px[x, y]
            if max(c) - min(c) <= 40 and _lum(c) >= _lum(bg) - 80:
                out_px[x, y] = bg
    return out


def rebuild_height_ref_assets() -> Dict[str, Any]:
    """Re-process the on-disk height chart (strip ruler lines → rewrite PNG + Vidu JPG)."""
    from app.paths import HEIGHT_REF_SOURCE_PATH

    src = HEIGHT_REF_SOURCE_PATH
    if not os.path.isfile(src):
        raise ValueError("No height-ref.png to rebuild.")
    return save_height_ref_image(src)


def save_height_ref_image(src_path: str) -> Dict[str, Any]:
    """
    Store cast height comparison chart under assets/.

    Writes master PNG to HEIGHT_REF_SOURCE_PATH and a lean JPEG sibling
    (HEIGHT_REF_PATH) for Vidu POST body size. Horizontal ruler lines are
    stripped so Vidu cannot bake them into set walls.
    """
    from PIL import Image

    from app.paths import ASSETS_DIR, HEIGHT_REF_PATH, HEIGHT_REF_SOURCE_PATH

    src = os.path.abspath(src_path)
    if not os.path.isfile(src):
        raise ValueError("Height reference image file is missing.")
    size_bytes = os.path.getsize(src)
    if size_bytes < 32:
        raise ValueError("Height reference image file is empty.")
    if size_bytes > VIDU_IMAGE_MAX_BYTES:
        raise ValueError("Height reference exceeds Vidu 50MB limit.")

    try:
        with Image.open(src) as im:
            im.load()
            width, height = im.size
            mode = im.mode
            if mode in ("RGBA", "LA") or (mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                # Chart is usually light/white — flatten onto white.
                background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                background.paste(rgba, mask=rgba.split()[-1])
                rgb = background.convert("RGB")
            else:
                rgb = im.convert("RGB")
    except Exception as exc:
        raise ValueError(f"Could not read height reference image: {exc}") from exc

    if width < VIDU_IMAGE_MIN_PX or height < VIDU_IMAGE_MIN_PX:
        raise ValueError(
            f"Height reference is {width}×{height} — need at least "
            f"{VIDU_IMAGE_MIN_PX}×{VIDU_IMAGE_MIN_PX}."
        )
    aspect = width / float(height)
    if aspect < VIDU_IMAGE_MIN_ASPECT or aspect > VIDU_IMAGE_MAX_ASPECT:
        raise ValueError(
            f"Height reference aspect {width}:{height} is outside Vidu's 1:5–5:1 range."
        )

    # Drop ruler/grid lines before any write — source may still contain them.
    rgb = strip_height_chart_ruler_lines(rgb)
    width, height = rgb.size

    os.makedirs(ASSETS_DIR, exist_ok=True)
    rgb.save(HEIGHT_REF_SOURCE_PATH, format="PNG", optimize=True)
    if not os.path.isfile(HEIGHT_REF_SOURCE_PATH) or os.path.getsize(HEIGHT_REF_SOURCE_PATH) < 500:
        raise ValueError("Failed to write height reference PNG.")

    # Lean JPEG for Vidu attachment (keep under POST body budget).
    vidu_im = rgb
    max_w = 1280
    if vidu_im.width > max_w:
        new_h = int(vidu_im.height * max_w / float(vidu_im.width))
        vidu_im = vidu_im.resize((max_w, max(1, new_h)), Image.Resampling.LANCZOS)
    vidu_im.save(HEIGHT_REF_PATH, format="JPEG", quality=85, optimize=True)

    return {
        "path": HEIGHT_REF_SOURCE_PATH,
        "vidu_path": HEIGHT_REF_PATH,
        "width": width,
        "height": height,
        "aspect": round(aspect, 4),
        "message": (
            f"Height chart saved ({width}×{height}, ruler lines stripped). "
            "Attached as scale-only Vidu ref when ≥2 speakers share a clip."
        ),
        "url": f"/assets/height-ref.png?v={int(os.path.getmtime(HEIGHT_REF_SOURCE_PATH))}",
    }


def height_ref_status() -> Dict[str, Any]:
    """UI helper: whether the height chart exists + preview URL."""
    from app.paths import HEIGHT_REF_PATH, HEIGHT_REF_SOURCE_PATH

    src = HEIGHT_REF_SOURCE_PATH if os.path.isfile(HEIGHT_REF_SOURCE_PATH) else None
    lean = HEIGHT_REF_PATH if os.path.isfile(HEIGHT_REF_PATH) else None
    path = src or lean
    if not path:
        return {
            "available": False,
            "url": None,
            "width": None,
            "height": None,
            "path": None,
        }
    width = height = None
    try:
        from PIL import Image

        with Image.open(path) as im:
            width, height = im.size
    except Exception:
        pass
    ver = int(os.path.getmtime(path))
    # Prefer master PNG for UI preview.
    url_name = "height-ref.png" if src else "height-ref.vidu.jpg"
    return {
        "available": True,
        "url": f"/assets/{url_name}?v={ver}",
        "width": width,
        "height": height,
        "path": path,
        "vidu_ready": bool(lean),
    }
