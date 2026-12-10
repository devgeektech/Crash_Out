"""Media assembly helpers (FFmpeg merge, kinetic captions, letterbox, etc.)."""

from app.media.browser_mp4 import ensure_browser_playable
from app.media.captions import (
    burn_kinetic_captions,
    build_ass_from_dialogue,
    caption_scene_video,
    collect_dialogue_lines,
    dialogue_lines_for_scene,
    ensure_scene_captions,
)
from app.media.merger import media_file_looks_valid, merge_scene_videos

__all__ = [
    "ensure_browser_playable",
    "burn_kinetic_captions",
    "build_ass_from_dialogue",
    "caption_scene_video",
    "collect_dialogue_lines",
    "dialogue_lines_for_scene",
    "ensure_scene_captions",
    "media_file_looks_valid",
    "merge_scene_videos",
]
