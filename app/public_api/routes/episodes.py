"""GET /api/v1/public/episodes/ and /api/v1/public/episodes/{slug}/"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, Optional
from urllib.parse import unquote, urlencode, urlparse

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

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

    category = (category or "").strip()
    if category:
        wanted = catalog.canonical_category(category)
        items = [
            (r, e)
            for r, e in items
            if wanted and catalog.normalize_category(r["category"]) == wanted
        ]
    character = (character or "").strip().lower()
    if character:
        items = [(r, e) for r, e in items if character in catalog.featured_ids(r, e)]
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


def _outputs_relpath(video_url: str) -> str:
    path = unquote(urlparse(video_url).path if "://" in video_url else video_url)
    if path.startswith("/outputs/"):
        return path[len("/outputs/") :]
    return ""


def _serve_public_video(file_path: str, request: Request):
    """Play a published master the same way /outputs/ does, without exposing the folder name."""
    from app.infra import storage as media_storage

    local_path = media_storage.local_path_for_output(file_path)
    if local_path is None:
        return JSONResponse({"detail": "Episode video not found."}, status_code=404)

    if media_storage.s3_enabled() and media_storage.is_video_name(file_path):
        local_exists = os.path.isfile(local_path)
        if local_exists and not media_storage.is_temporary_video_name(local_path):
            try:
                age = time.time() - os.path.getmtime(local_path)
            except OSError:
                age = 0
            if age >= 5 and not media_storage.is_leased(local_path):
                media_storage.offload_video(local_path)
                local_exists = os.path.isfile(local_path)
        if not local_exists:
            signed = media_storage.presigned_video_url(file_path)
            if signed:
                return RedirectResponse(
                    signed,
                    status_code=307,
                    headers={"Cache-Control": "private, no-store"},
                )

    if not os.path.isfile(local_path):
        return JSONResponse({"detail": "Episode video not found."}, status_code=404)
    return FileResponse(local_path, media_type="video/mp4")


@router.api_route("/episodes/{slug}/video.mp4", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/episodes/{slug}/video.mp4/", methods=["GET", "HEAD"], include_in_schema=False)
def episode_video(slug: str, request: Request):
    published = catalog.sync_records()
    for record, ep in published:
        if record["slug"] == slug:
            file_path = _outputs_relpath(catalog.video_url_of(ep))
            if not file_path:
                return JSONResponse({"detail": "Episode video not found."}, status_code=404)
            return _serve_public_video(file_path, request)
    return JSONResponse({"detail": "Episode not found."}, status_code=404)


@router.get("/episodes/{slug}/", response_model=schemas.EpisodeDetail, response_model_exclude_unset=True)
@router.get("/episodes/{slug}", include_in_schema=False, response_model=schemas.EpisodeDetail, response_model_exclude_unset=True)
def episode_detail(slug: str, request: Request):
    published = catalog.sync_records()
    for index, (record, _ep) in enumerate(published):
        if record["slug"] == slug:
            return catalog.episode_detail(request, published, index)
    return JSONResponse({"detail": "Episode not found."}, status_code=404)
