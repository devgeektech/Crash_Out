"""GET /api/v1/public/characters/ and /api/v1/public/characters/{id}/"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.public_api import schemas
from app.public_api.services import characters

router = APIRouter(tags=["Public website"])


@router.get("/characters/", response_model=schemas.CharacterList, response_model_exclude_unset=True)
@router.get("/characters", include_in_schema=False, response_model=schemas.CharacterList, response_model_exclude_unset=True)
def list_characters(request: Request) -> Dict[str, Any]:
    return {"results": characters.list_items(request)}


@router.get("/characters/{character_id}/", response_model=schemas.CharacterDetail, response_model_exclude_unset=True)
@router.get("/characters/{character_id}", include_in_schema=False, response_model=schemas.CharacterDetail, response_model_exclude_unset=True)
def character_detail(character_id: str, request: Request):
    found = characters.detail(request, character_id.lower())
    if not found:
        return JSONResponse({"detail": "Character not found."}, status_code=404)
    return found
