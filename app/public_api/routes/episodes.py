"""GET /api/v1/public/episodes/ and /api/v1/public/episodes/{slug}/"""
from __future__ import annotations

from typing import Any, Dict, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.public_api import schemas
from app.public_api.common import base_url
from app.public_api.services import episodes as catalog

router = APIRouter(tags=["Public website"])

_DEFAULT_PAGE_SIZE = 12
_MAX_PAGE_SIZE = 50
_ORDERING = {"published_at", "view_count", "title"}


def _positive(value: Optional[str], default: int) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return default


def _page_url(request: Request, page: int) -> str:
    query = {**request.query_params, "page": page}
    return f"{base_url(request)}{request.url.path}?{urlencode(query)}"


@router.get("/episodes/", response_model=schemas.EpisodeList, response_model_exclude_unset=True)
@router.get("/episodes", include_in_schema=False, response_model=schemas.EpisodeList, response_model_exclude_unset=True)
def list_episodes(
    request: Request,
    page: Optional[str] = None,
    page_size: Optional[str] = None,
    category: Optional[str] = None,
    character: Optional[str] = None,
    search: Optional[str] = None,
    ordering: Optional[str] = None,
) -> Dict[str, Any]:
    items = catalog.sync_records()

    category = (category or "").strip().lower()
    if category:
        items = [(r, e) for r, e in items if r["category"] == category]
    character = (character or "").strip().lower()
    if character:
        items = [(r, e) for r, e in items if character in catalog.character_ids_of(e)]
    needle = " ".join((search or "").split()).lower()
    if needle:
        items = [
            (r, e)
            for r, e in items
            if needle in f"{r['title']} {r['synopsis']} {r['description']}".lower()
        ]

    # Default is newest first; a leading "-" means descending.
    field = (ordering or "").strip()
    name = field.lstrip("-")
    if name in _ORDERING:
        items = sorted(
            items,
            key=lambda pair: pair[0][name].lower() if name == "title" else pair[0][name],
            reverse=field.startswith("-"),
        )

    size = min(_positive(page_size, _DEFAULT_PAGE_SIZE), _MAX_PAGE_SIZE)
    number = _positive(page, 1)
    start = (number - 1) * size
    names = catalog.character_names()
    return {
        "count": len(items),
        "next": _page_url(request, number + 1) if start + size < len(items) else None,
        "previous": _page_url(request, number - 1) if number > 1 and items else None,
        "results": [catalog.episode_item(request, r, e, names) for r, e in items[start : start + size]],
    }


@router.get("/episodes/{slug}/", response_model=schemas.EpisodeDetail, response_model_exclude_unset=True)
@router.get("/episodes/{slug}", include_in_schema=False, response_model=schemas.EpisodeDetail, response_model_exclude_unset=True)
def episode_detail(slug: str, request: Request):
    published = catalog.sync_records()
    for index, (record, _ep) in enumerate(published):
        if record["slug"] == slug:
            return catalog.episode_detail(request, published, index)
    return JSONResponse({"detail": "Episode not found."}, status_code=404)
