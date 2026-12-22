"""Resolve local master MP4 path for Gate 4 uploads."""
from __future__ import annotations

import os
from typing import Any, Optional, Tuple

from app.paths import (
    abspath_from_public,
    build_episode_folder_name,
    media_belongs_to_episode,
    merged_file_candidates,
)
from app.state import Episode


def resolve_master_video_path(ep: Episode) -> Tuple[Optional[str], Optional[str]]:
    """
    Return (absolute_mp4_path, error_message).
    Prefers this episode's merged master on disk.
    """
    from app.media.merger import media_file_looks_valid

    folder = getattr(ep, "output_folder", None) or build_episode_folder_name(
        ep.id, ep.title or ep.id
    )
    eid = str(getattr(ep, "id", "") or "")

    candidates = []
    for url in (ep.merged_video_url, ep.video_url):
        if url and str(url).startswith("/outputs/"):
            try:
                path = abspath_from_public(str(url))
            except Exception:
                path = ""
            if path and os.path.isfile(path):
                candidates.append(path)
    try:
        candidates.extend(
            merged_file_candidates(ep.id, folder_name=folder, title=ep.title)
        )
    except Exception:
        pass

    from app.infra.storage import acquire_video, video_exists

    seen = set()
    for path in candidates:
        if not path or path in seen:
            continue
        seen.add(path)
        if not video_exists(path):
            continue
        if not media_belongs_to_episode(path, episode_id=eid, folder_name=folder):
            continue
        if not media_file_looks_valid(path):
            continue
        local = acquire_video(path)
        if not local:
            continue
        return local, None

    return None, "Master 9:16 MP4 not found on disk for this episode."


def social_payload(ep: Episode, channel: str) -> dict[str, Any]:
    posts = ep.social_posts if isinstance(ep.social_posts, dict) else {}
    raw = posts.get(channel) if isinstance(posts, dict) else None
    return raw if isinstance(raw, dict) else {}
