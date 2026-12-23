"""Unauthenticated endpoints called by the public website."""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from typing import Deque, Dict

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.infra.suggestions import (
    MAX_CATEGORY_CHARS,
    MAX_EMAIL_CHARS,
    MAX_MESSAGE_CHARS,
    MAX_NAME_CHARS,
    create_suggestion,
)

logger = logging.getLogger("app.public_api")

router = APIRouter(prefix="/api/public", tags=["Public website"])

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_THANKS = "Thanks! Your crash out has been submitted."

# In-memory flood limits. The per-IP limit is higher because the website's own
# server may forward every visitor's submission from a single address.
_WINDOW_SEC = 600
_MAX_PER_EMAIL = 5
_MAX_PER_IP = 30
_hits: Dict[str, Deque[float]] = {}
_hits_lock = threading.Lock()


class SuggestionIn(BaseModel):
    name: str = ""
    email: str = ""
    category: str = ""
    message: str = ""
    # Spam trap: the website keeps this hidden and empty.
    hp_field: str = ""


def _rate_limited(email: str, ip: str) -> bool:
    now = time.time()
    keys = ((f"email:{email.lower()}", _MAX_PER_EMAIL), (f"ip:{ip}", _MAX_PER_IP))
    with _hits_lock:
        if len(_hits) > 5000:
            for key in [k for k, q in _hits.items() if not q or now - q[-1] > _WINDOW_SEC]:
                _hits.pop(key, None)
        for key, limit in keys:
            queue = _hits.setdefault(key, deque())
            while queue and now - queue[0] > _WINDOW_SEC:
                queue.popleft()
            if len(queue) >= limit:
                return True
        for key, _limit in keys:
            _hits[key].append(now)
    return False


def _error(status: int, message: str, errors: Dict[str, str] | None = None) -> JSONResponse:
    body = {"success": False, "message": message}
    if errors:
        body["errors"] = errors
    return JSONResponse(body, status_code=status)


@router.post("/suggestions", status_code=201)
def submit_suggestion(payload: SuggestionIn, request: Request):
    """Save one "What made you crash out today?" submission."""
    # PostgreSQL text cannot hold NUL characters.
    clean = {k: str(v).replace("\x00", "").strip() for k, v in payload.model_dump().items()}
    if clean["hp_field"]:
        return {"success": True, "message": _THANKS}

    name = " ".join(clean["name"].split())
    category = " ".join(clean["category"].split())
    email = clean["email"]
    message = clean["message"]

    errors: Dict[str, str] = {}
    for field, value, limit, label in (
        ("name", name, MAX_NAME_CHARS, "Your name"),
        ("email", email, MAX_EMAIL_CHARS, "Email address"),
        ("category", category, MAX_CATEGORY_CHARS, "Category"),
        ("message", message, MAX_MESSAGE_CHARS, "Your story"),
    ):
        if not value:
            errors[field] = f"{label} is required."
        elif len(value) > limit:
            errors[field] = f"{label} must be {limit} characters or fewer."
    if "email" not in errors and not _EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address."
    if errors:
        return _error(422, "Please correct the highlighted fields.", errors)

    if _rate_limited(email, request.client.host if request.client else "unknown"):
        return _error(429, "Too many submissions. Please try again in a few minutes.")

    try:
        suggestion_id = create_suggestion(name=name, email=email, category=category, message=message)
    except Exception:
        logger.exception("Saving a website suggestion failed")
        return _error(503, "We could not save your submission. Please try again.")
    return {"success": True, "message": _THANKS, "id": suggestion_id}
