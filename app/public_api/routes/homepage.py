"""GET /api/v1/public/homepage/"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Request

from app.public_api import schemas
from app.public_api.common import website_base_url
from app.public_api.services import episodes as catalog

router = APIRouter(tags=["Public website"])

_SEASON = 1
_LATEST_COUNT = 6
_ARCHIVE = {"archive_href": "/episodes", "archive_label": "View all episodes"}


def _split_title(title: str) -> tuple:
    words = title.split()
    if len(words) < 2:
        return title, ""
    middle = (len(words) + 1) // 2
    return " ".join(words[:middle]), " ".join(words[middle:])


@router.get("/homepage/", response_model=schemas.Homepage, response_model_exclude_unset=True)
@router.get("/homepage", include_in_schema=False, response_model=schemas.Homepage, response_model_exclude_unset=True)
def homepage(request: Request) -> Dict[str, Any]:
    published = catalog.sync_records()
    if not published:
        return {
            "hero": {
                "background_image_url": catalog.artwork_url(request, ""),
                "badge": "Coming soon",
                "season_line": f"Season {_SEASON:02d}",
                "title_line1": "Crash",
                "title_accent": "Out",
                "description": "One suburban family, one very public meltdown at a time.",
                **_ARCHIVE,
            },
            "latest_episodes": [],
        }

    record, _ep = published[0]
    badge = catalog.list_badge(record)
    line1, accent = _split_title(record["title"])
    hero = {
        "background_image_url": catalog.artwork_url(request, record["hero_file"]),
        "badge": "New episode" if badge == "NEW" else "Latest episode",
        "season_line": f"Season {_SEASON:02d} — Episode {record['number']:02d}: {record['title']}",
        "title_line1": line1,
        "title_accent": accent,
        "description": record["description"] or record["synopsis"],
        "watch_episode_slug": record["slug"],
        "watch_href": f"{website_base_url()}/episodes/{record['slug']}",
        "watch_label": "Watch the crashout",
        **_ARCHIVE,
    }

    latest = []
    names = catalog.character_names()
    for record, ep in published[:_LATEST_COUNT]:
        item = {
            "id": f"ep-{record['number']:02d}",
            "slug": record["slug"],
            "title": record["title"],
            "synopsis": record["synopsis"],
            "poster_url": catalog.poster_url(request, record),
            "thumbnail_url": catalog.poster_url(request, record),
            "published_at": catalog.iso(record["published_at"]),
            "view_count": int(record["view_count"] or 0),
            "duration_label": catalog.duration_label(record["duration_sec"]),
            "youtube_video_id": catalog.youtube_video_id_of(ep),
            "home_filter_id": f"{catalog.lead_of(record, ep, names)}-fails",
        }
        badge = catalog.list_badge(record)
        if badge:
            item["list_badge"] = badge
        latest.append(item)
    return {"hero": hero, "latest_episodes": latest}
