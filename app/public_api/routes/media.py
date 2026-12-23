"""GET /api/v1/public/media/{file}: generated posters and banners."""
from __future__ import annotations

import re

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse

from app.studio.artwork import artwork_path

router = APIRouter(tags=["Public website"])

_FILE_RE = re.compile(r"^[a-z0-9-]+\.(webp|jpg)$")


@router.api_route("/media/{filename}", methods=["GET", "HEAD"], include_in_schema=False)
def artwork(filename: str):
    path = artwork_path(filename) if _FILE_RE.match(filename) else None
    if not path:
        return JSONResponse({"detail": "Image not found."}, status_code=404)
    # A new image always gets a new file name, so browsers may keep these.
    return FileResponse(
        path, media_type="image/webp" if filename.endswith(".webp") else "image/jpeg",
        headers={"Cache-Control": "public, max-age=31536000, immutable"}
    )
