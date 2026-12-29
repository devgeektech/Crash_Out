"""Example images for the merch pose and template choices.

Run `python -m app.merch.option_images` to create any that are missing.
"""
from __future__ import annotations

import base64
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import List, Tuple

import requests
from PIL import Image

from app.config import config
from app.merch import composer, design_options, designer, network
from app.paths import MERCH_OPTIONS_DIR
from app.studio import artwork

logger = logging.getLogger("app.merch.option_images")

_SIZE = "1024x1024"
_THUMB = 256
_SAMPLE_LINE = "Crash Out"
# Clearer wording for the small examples, so each layout is easy to tell apart.
_EXAMPLES = {
    "sticker": "a die-cut sticker: a thick white border that hugs the outline of the character and the "
               "lettering, with no burst or badge behind them",
    "text-top": "the lettering stacked above the character on a plain rounded rectangle backing shape, no burst",
    "text-bottom": "the character on top and the lettering stacked below on a plain rounded rectangle backing "
                   "shape, no burst",
    "speech-bubble": "the lettering inside a large comic speech bubble next to the character, on a plain backing "
                     "shape, no burst",
    "smug": "smirking smugly with one eyebrow raised and one hand on the hip",
}


def _prompt(kind: str, character_id: str, name: str, instruction: str) -> str:
    if kind == "template":
        prompt = designer.build_prompt(_SAMPLE_LINE, character_id, pose="standing confidently",
                                       template=instruction)
        return prompt.replace("(for example a comic burst, badge or sticker shape)", "matching the layout template")
    return "\n".join([
        f"The attached image is the official model sheet of {name}.",
        f"Draw {name} exactly as on the model sheet: same face shape, eyes, hairstyle, proportions and outfit.",
        f"Pose: {instruction}. Make the pose clear and exaggerated.",
        f"Show {name} alone from the waist up, centred and filling most of the frame, with both hands fully "
        "inside the frame.",
        "Style: clean 2D cartoon, bold black outlines, flat cel-shading, vivid colours, never photoreal.",
        "EYES: every eye is a plain white eyeball with exactly ONE small solid black pupil.",
        "Fully transparent background. No text, letters, logos or scenery.",
    ])


def _create(api_key: str, kind: str, oid: str, instruction: str, cast: Tuple[str, str, bytes]) -> str:
    cid, name, ref = cast
    model = artwork.image_model()
    data = {
        "model": model,
        "prompt": _prompt(kind, cid, name, _EXAMPLES.get(oid, instruction)),
        "size": _SIZE,
        "quality": (os.getenv("MERCH_OPTION_IMAGE_QUALITY") or "medium").strip(),
        "n": "1",
        "output_format": "png",
        "background": "transparent",
    }
    resp = network.send(lambda: requests.post(
        "https://api.openai.com/v1/images/edits",
        headers={"Authorization": f"Bearer {api_key}"},
        files=[("image[]", (f"{cid}.png", ref, "image/png"))],
        data=data,
        timeout=(20, 400),
    ), "OpenAI")
    if resp.status_code != 200:
        raise RuntimeError(f"OpenAI returned {resp.status_code}: {resp.text[:300]}")
    body = resp.json()
    try:
        from app.infra.openai_usage import record_openai_usage

        record_openai_usage(body.get("usage") or {}, source="merch_option_image", model=model)
    except Exception:
        logger.debug("OpenAI usage was not recorded", exc_info=True)
    art = composer.clear_background(composer.decode(base64.b64decode(body["data"][0]["b64_json"])))
    box = art.getchannel("A").point(lambda v: 255 if v > 24 else 0).getbbox()
    if box:
        art = art.crop(box)
    art = art.convert("RGBa")
    art.thumbnail((_THUMB - 16, _THUMB - 16), Image.Resampling.LANCZOS)
    art = art.convert("RGBA")
    canvas = Image.new("RGBA", (_THUMB, _THUMB), (0, 0, 0, 0))
    canvas.alpha_composite(art, ((_THUMB - art.width) // 2, (_THUMB - art.height) // 2))
    path = design_options.image_path(kind, oid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    canvas.save(path, "WEBP", quality=88, method=6)
    return path


def create_missing(api_key: str, *, force: bool = False, only: Tuple[str, ...] = ()) -> List[str]:
    """Create the example images. Returns the ones that failed."""
    rows = composer.cast()
    if not rows:
        raise RuntimeError("No character reference images are available.")
    cid, name, ref_path = rows[0]
    cast = (cid, name, artwork._png(ref_path, 1024))
    jobs = [(kind, oid, text)
            for kind, options in design_options.IMAGE_KINDS.items()
            for oid, _label, text in options
            if text and (not only or oid in only)
            and (force or only or not os.path.isfile(design_options.image_path(kind, oid)))]

    def run(job: Tuple[str, str, str]) -> str:
        try:
            print(f"created {os.path.relpath(_create(api_key, *job, cast), MERCH_OPTIONS_DIR)}", flush=True)
            return ""
        except Exception as exc:
            print(f"failed {job[0]}/{job[1]}: {exc}", flush=True)
            return f"{job[0]}/{job[1]}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        return [failed for failed in pool.map(run, jobs) if failed]


if __name__ == "__main__":
    key = (config.openai_api_key or os.getenv("OPENAI_API_KEY") or "").strip()
    if not key:
        sys.exit("OPENAI_API_KEY is not set.")
    args = tuple(a for a in sys.argv[1:] if a != "--force")
    sys.exit(1 if create_missing(key, force="--force" in sys.argv, only=args) else 0)
