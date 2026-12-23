"""POST /api/v1/public/newsletter/subscribe/"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from app.public_api import repository
from app.public_api.common import EMAIL_RE, RateLimiter, client_ip, error

logger = logging.getLogger("app.public_api.newsletter")

router = APIRouter(tags=["Public website"])

# The per-IP limit is generous because the website's server may forward every
# visitor's signup from a single address.
_limiter = RateLimiter()
_MAX_PER_EMAIL = 5
_MAX_PER_IP = 30


@router.post(
    "/newsletter/subscribe/",
    openapi_extra={
        "requestBody": {
            "content": {
                "application/json": {
                    "example": {"email": "john@example.com", "source": "crashout_tv_footer"}
                }
            }
        }
    },
)
@router.post("/newsletter/subscribe", include_in_schema=False)
async def subscribe(request: Request):
    """Returns {"status": "subscribed"} or {"status": "already_subscribed"}."""
    # Read by hand so a bad body is a 400, as the website expects, not FastAPI's 422.
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return error(400, "Send a JSON body with an email address.")

    email = str(body.get("email") or "").replace("\x00", "").strip()
    source = str(body.get("source") or "").replace("\x00", "").strip()[:60]
    if not email or len(email) > 255 or not EMAIL_RE.match(email):
        return error(400, "Enter a valid email address.", {"email": "Enter a valid email address."})

    if _limiter.limited(
        ((f"email:{email.lower()}", _MAX_PER_EMAIL), (f"ip:{client_ip(request)}", _MAX_PER_IP))
    ):
        return error(429, "Too many attempts. Please try again in a few minutes.")

    try:
        added = await run_in_threadpool(repository.add_subscriber, email, source)
    except Exception:
        logger.exception("Saving a newsletter signup failed")
        return error(503, "We could not sign you up. Please try again.")
    return {"status": "subscribed" if added else "already_subscribed"}
