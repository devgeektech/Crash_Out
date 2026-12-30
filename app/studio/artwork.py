"""
Episode hero banner and poster, made with OpenAI.

They are started when the episode's video is generated, reviewed on the Animation &
Rendering page, and shown by the public website. The set comes from the script
(``location`` + ``set_lock``, the same text the video is rendered from), the cast
from the Character Library, and the banner layout from the reference banner in
app/static/assets/brand/. Files are kept in outputs/website/artwork/ and S3.

Without an OpenAI key nothing is generated and the video pipeline is unaffected.
"""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import os
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

from app.config import config
from app.core.prompts import height_scale_phrase, should_attach_height_ref
from app.paths import (
    CHARACTERS_DIR,
    HEIGHT_REF_PATH,
    HEIGHT_REF_SOURCE_PATH,
    OUTPUT_DIR,
    PROJECT_ROOT,
)
from app.studio import artwork_store as store
from app.studio.episode_info import (
    CHARACTER_IDS,
    character_ids_of,
    concept_text,
    public_title,
    scenes_of,
    script_of,
)

logger = logging.getLogger("app.studio.artwork")

ARTWORK_DIR = os.path.join(OUTPUT_DIR, "website", "artwork")
S3_PREFIX = "outputs/website/artwork/"
BANNER_REFERENCE = os.path.join(PROJECT_ROOT, "app", "static", "assets", "brand", "hero_banner_reference.webp")
KINDS = store.KINDS
# The banner matches the reference banner's 2.4:1 shape; the poster is 9:16 like the video.
_SIZES = {"hero": "2048x848", "poster": "1152x2048"}
_MAX_AUTO_ATTEMPTS = 3


def image_model() -> str:
    return (os.getenv("OPENAI_IMAGE_MODEL") or "gpt-image-2.6-sunburst").strip()


def image_quality() -> str:
    return (os.getenv("OPENAI_IMAGE_QUALITY") or "high").strip()


def enabled() -> bool:
    return (os.getenv("WEBSITE_ARTWORK_ENABLED") or "true").strip().lower() not in {"0", "false", "no", "off"}


def api_key_for(ep: Any) -> str:
    """The episode owner's OpenAI key from Settings, else OPENAI_API_KEY."""
    key = ""
    if ep.user_id is not None:
        from app.auth.users import get_settings

        key = get_settings(ep.user_id).decrypted_openai_key() or ""
    return (key or config.openai_api_key or os.getenv("OPENAI_API_KEY") or "").strip()


def source_hash(ep: Any) -> str:
    script = script_of(ep)
    text = "|".join([public_title(ep), str(script.get("location") or ""), str(script.get("set_lock") or "")])
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def missing_kinds(row: Optional[Dict[str, Any]], ep: Any) -> List[str]:
    """What still has to be made. A changed title or set redoes both."""
    if not row or (row["source_hash"] and row["source_hash"] != source_hash(ep)):
        return list(KINDS)
    return [kind for kind in KINDS if not row[f"{kind}_file"]]


# ------------------------------------------------------------------- prompts

def _png(path: str, max_side: int) -> bytes:
    from PIL import Image

    with Image.open(path) as im:
        rgba = im.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        background.alpha_composite(rgba)
        picture = background.convert("RGB")
        picture.thumbnail((max_side, max_side))
        buffer = io.BytesIO()
        picture.save(buffer, format="PNG")
        return buffer.getvalue()


def _references(kind: str, ep: Any) -> Tuple[List[Tuple[str, bytes]], List[str], str]:
    """
    One full-size model sheet per character, the height chart when two or more share the
    picture, and the layout banner for the hero. Also returns the height order, or "".
    """
    from app.studio.characters import find_character

    images, names, ids = [], [], []
    for character_id in character_ids_of(ep) or list(CHARACTER_IDS):
        entry = find_character(character_id)
        if not entry:
            continue
        path = os.path.join(CHARACTERS_DIR, entry.get("image_file") or f"{character_id}_9x16.png")
        if os.path.isfile(path):
            images.append((f"{character_id}.png", _png(path, 1344)))
            names.append(entry.get("name") or character_id.title())
            ids.append(character_id)
    if not images:
        raise RuntimeError("No character portraits to use as reference")
    heights = ""
    if should_attach_height_ref(ids):
        chart = HEIGHT_REF_SOURCE_PATH if os.path.isfile(HEIGHT_REF_SOURCE_PATH) else HEIGHT_REF_PATH
        images.append(("height-chart.png", _png(chart, 1344)))
        heights = height_scale_phrase(ids)
    if kind == "hero" and os.path.isfile(BANNER_REFERENCE):
        images.append(("banner-layout.png", _png(BANNER_REFERENCE, 1024)))
    return images, names, heights


def _prompt(kind: str, ep: Any, names: Sequence[str], heights: str, has_banner: bool) -> str:
    script = script_of(ep)
    scenes = scenes_of(ep)
    first = scenes[0] if scenes else {}
    location = str(script.get("location") or first.get("location") or "the family home")
    set_lock = str(script.get("set_lock") or location)
    acting = str(first.get("scene_action") or "")

    attached = [f"official model sheet of {name}" for name in names]
    if heights:
        attached.append("the cast height chart")
    if has_banner:
        attached.append("a layout reference banner")
    lines = [
        "Attached images in order: "
        + ", ".join(f"{i}. {what}" for i, what in enumerate(attached, 1))
        + ".",
        "Draw each character exactly as on their model sheet: same face shape, eyes, hairstyle, "
        "body proportions and outfit. Show only these characters, each exactly once: "
        f"{', '.join(names)}.",
    ]
    if heights:
        lines.append(
            f"HEIGHTS, very important: tallest to shortest is {heights}. On the height chart, measure "
            "how tall each character is compared with the tallest and keep exactly that ratio; do not "
            "even the heights out. The model sheets are each drawn to fill their own frame, "
            "so they say nothing about height. Everyone stands on the same floor line, so a shorter "
            "character's head is clearly lower. Use the chart only for height: ignore its backdrop "
            "and lines, and do not add anyone from it who is not listed above."
        )
    if kind == "hero":
        lines.append(
            "Create an ultra-wide website hero banner for one episode of an adult animated sitcom."
        )
        if has_banner:
            lines.append(
                "Follow the layout reference for composition and finish: the cast stands side by side, "
                "large, in the right 55% of the frame, cut off around the knees, with expressive poses; "
                "rough bright-yellow brush-paint splashes sit in the four corners. Do NOT copy its "
                "black cracked wall: the background must be this episode's set."
            )
        lines.append(
            "The left 40% holds no characters and no important objects: it is the same set, darkened "
            "smoothly to near black towards the left edge so a white headline can sit on it. "
            "Keep every head fully inside the frame with headroom."
        )
    else:
        lines.append(
            "Create a vertical 9:16 episode cover with a wide shot. The top 30% of the image shows "
            "only ceiling and wall: no heads, hair or hands there. Below it the characters stand "
            "close together in ONE front row at the same depth, nobody behind anybody else, so all "
            "heads sit in the middle of the image, between 30% and 60% of its height. Keep everyone "
            "within the middle 90% of the width. The bottom third shows only legs, floor and set, "
            "with no faces, because a title is added there later."
        )
    lines += [
        f"Set (the episode's real location, draw it clearly and faithfully): {location}. {set_lock}.",
        f"Episode: \"{public_title(ep)}\". {concept_text(ep)[:400]}",
    ]
    if acting:
        lines.append(f"Poses and expressions from the script: {acting[:400]}")
    lines += [
        "Style: clean 2D cartoon, bold black outlines, flat cel-shading, rich colours, never photoreal.",
        "EYES, very important: every eye is a plain white eyeball containing exactly ONE small solid "
        "black pupil. Never two dots in one eye, no highlights, catchlights, reflections, iris rings "
        "or specks. Both eyes of a character look in the same direction.",
        "Each character has two hands with five fingers or fewer. No text, letters, numbers, logos, "
        "watermarks, signs with writing or speech bubbles.",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------- generation

def _render(kind: str, ep: Any, api_key: str) -> str:
    """Create one image, store it, and return its file name."""
    from PIL import Image

    images, names, heights = _references(kind, ep)
    has_banner = images[-1][0] == "banner-layout.png"
    model = image_model()
    resp = requests.post(
        "https://api.openai.com/v1/images/edits",
        headers={"Authorization": f"Bearer {api_key}"},
        files=[("image[]", (name, data, "image/png")) for name, data in images],
        data={
            "model": model,
            "prompt": _prompt(kind, ep, names, heights, has_banner),
            "size": _SIZES[kind],
            "quality": image_quality(),
            "n": "1",
        },
        timeout=600,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"OpenAI returned {resp.status_code}: {resp.text[:300]}")
    body = resp.json()
    _record_usage(body, f"episode_{kind}", model, ep)

    os.makedirs(ARTWORK_DIR, exist_ok=True)
    slug = "-".join("".join(c if c.isalnum() else " " for c in public_title(ep).lower()).split())[:60]
    # The random part keeps episodes with the same title from overwriting each other.
    filename = f"{slug or 'episode'}-{kind}-{int(time.time())}-{secrets.token_hex(3)}.webp"
    path = os.path.join(ARTWORK_DIR, filename)
    with Image.open(io.BytesIO(base64.b64decode(body["data"][0]["b64_json"]))) as im:
        im.convert("RGB").save(path, format="WEBP", quality=92, method=6)

    from app.infra.storage import s3_service

    s3_service.upload_file(path, f"{S3_PREFIX}{filename}", "image/webp")
    logger.info("Episode %s made for %s (%s, %s)", kind, ep.id, model, image_quality())
    return filename


def _record_usage(body: Dict[str, Any], source: str, model: str, ep: Any) -> None:
    try:
        from app.infra.openai_usage import record_openai_usage

        record_openai_usage(
            body.get("usage") or {}, source=source, model=model, episode_id=ep.id, user_id=ep.user_id
        )
    except Exception:
        logger.debug("OpenAI usage was not recorded", exc_info=True)


def _run(ep: Any, kinds: Sequence[str], api_key: str) -> None:
    """Generate for an episode that has already been claimed."""
    try:
        for kind in kinds:
            store.save_file(ep.id, kind, _render(kind, ep, api_key))
        store.finish(ep.id, source_hash(ep))
    except Exception as exc:
        logger.warning("Artwork for %s failed: %s", ep.id, exc)
        store.fail(ep.id, str(exc))
        return
    if "poster" in kinds:
        try:
            from app.studio.artwork_cover import cover_path

            cover_path(ep)
        except Exception:
            logger.warning("Social cover for %s failed", ep.id, exc_info=True)


def generate(ep: Any, kinds: Optional[Sequence[str]] = None, *, force: bool = False,
             background: bool = True) -> bool:
    """
    Make the images of ``kinds`` (default: whatever is missing). ``force`` is a
    person asking again; without it, a failure waits an hour and three stop it.
    Returns False when there was nothing to do or it could not start.
    """
    if not enabled() or not scenes_of(ep):
        return False
    row = store.get(ep.id)
    if row and row["busy"]:
        return False
    if not force and row and row["status"] == "failed":
        if row["just_failed"] or row["attempts"] >= _MAX_AUTO_ATTEMPTS:
            return False
    if kinds is None:
        kinds = missing_kinds(row, ep)
    if not kinds:
        return False
    api_key = api_key_for(ep)
    if not api_key:
        logger.info("No OpenAI key: no artwork for %s", ep.id)
        return False

    from app.studio.episode_db import sync_episode_record

    sync_episode_record(ep)  # the episodes row the artwork row points to
    if not store.claim(ep.id):
        return False
    if background:
        threading.Thread(target=_run, args=(ep, list(kinds), api_key), daemon=True,
                         name=f"artwork-{ep.id}").start()
    else:
        _run(ep, list(kinds), api_key)
    return True


def ensure_for_video(ep: Any, *, force: bool = False) -> None:
    """
    Called when clips are queued. Never lets artwork break video generation.
    ``force`` (a person clicked) retries at once after an earlier failure.
    """
    try:
        generate(ep, force=force)
    except Exception:
        logger.warning("Could not start artwork for %s", getattr(ep, "id", "?"), exc_info=True)


def artwork_path(filename: str) -> Optional[str]:
    """Local copy of a generated image, restored from S3 if the disk copy is gone."""
    path = os.path.join(ARTWORK_DIR, filename)
    if not os.path.isfile(path):
        from app.infra.storage import s3_service

        if not s3_service.download_file(f"{S3_PREFIX}{filename}", path):
            return None
    return path
