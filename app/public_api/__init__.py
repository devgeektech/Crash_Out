"""
Unauthenticated APIs for the public website (crashout.tv, Next.js).

Layout:
  routes/       HTTP endpoints only
  services/     what counts as public, response mapping, AI artwork
  repository.py database access
  schemas.py    response models (shown in /docs)
  common.py     URLs, rate limits, error bodies
"""
from __future__ import annotations

from fastapi import APIRouter

from app.public_api.common import API_PREFIX
from app.public_api.routes import characters, episodes, homepage, media, newsletter, suggestions

router = APIRouter()
router.include_router(suggestions.router)
for _module in (homepage, episodes, characters, newsletter, media):
    router.include_router(_module.router, prefix=API_PREFIX)
