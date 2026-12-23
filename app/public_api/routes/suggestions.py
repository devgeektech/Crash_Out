"""POST /api/public/suggestions: the website's "What made you crash out today?" form."""
from __future__ import annotations

import logging
from typing import Dict

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.infra.suggestions import (
    MAX_CATEGORY_CHARS,
    MAX_EMAIL_CHARS,
    MAX_MESSAGE_CHARS,
    MAX_NAME_CHARS,
    create_suggestion,
)
from app.public_api.common import EMAIL_RE, RateLimiter, client_ip, error

logger = logging.getLogger("app.public_api.suggestions")

# Keeps its original path: the website already calls it.
router = APIRouter(prefix="/api/public", tags=["Public website"])

_THANKS = "Thanks! Your crash out has been submitted."

# The per-IP limit is higher because the website's own server may forward every
# visitor's submission from a single address.
_limiter = RateLimiter()
_MAX_PER_EMAIL = 5
_MAX_PER_IP = 30


class SuggestionIn(BaseModel):
    name: str = ""
    email: str = ""
    category: str = ""
    message: str = ""
    # Spam trap: the website keeps this hidden and empty.
    hp_field: str = ""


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
    if "email" not in errors and not EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address."
    if errors:
        return error(422, "Please correct the highlighted fields.", errors)

    if _limiter.limited(
        ((f"email:{email.lower()}", _MAX_PER_EMAIL), (f"ip:{client_ip(request)}", _MAX_PER_IP))
    ):
        return error(429, "Too many submissions. Please try again in a few minutes.")

    try:
        suggestion_id = create_suggestion(name=name, email=email, category=category, message=message)
    except Exception:
        logger.exception("Saving a website suggestion failed")
        return error(503, "We could not save your submission. Please try again.")
    return {"success": True, "message": _THANKS, "id": suggestion_id}
