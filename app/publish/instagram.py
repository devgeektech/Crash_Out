"""Instagram Reels publishing stub — credentials not wired yet."""
from __future__ import annotations

from typing import Any, Dict


def upload_instagram_reel(*, video_path: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    raise RuntimeError(
        "Instagram Reels API credentials are not configured yet. "
        "Add Meta App ID / Page token to enable live Reels publish."
    )
