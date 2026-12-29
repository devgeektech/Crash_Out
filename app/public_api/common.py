"""Shared helpers for the public website APIs."""
from __future__ import annotations

import os
import re
import threading
import time
from collections import deque
from typing import Deque, Dict, Iterable, Optional, Tuple

from fastapi import Request
from fastapi.responses import JSONResponse

API_PREFIX = "/api/v1/public"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Shown when an episode or the homepage has no generated artwork yet.
FALLBACK_IMAGE = "/static/assets/brand/crash_out_family.png"


def website_base_url() -> str:
    return (os.getenv("WEBSITE_BASE_URL") or "https://crashout.tv").strip().rstrip("/")


def shop_base_url() -> str:
    """Empty until a real store exists; shop links are left out until then."""
    return (os.getenv("WEBSITE_SHOP_URL") or "").strip().rstrip("/")


def live_merch(ep) -> list:
    """The episode's live Shopify products, main product first."""
    if not shop_base_url():
        return []
    from app.merch.store import live_products_by_episode

    return live_products_by_episode().get(str(getattr(ep, "id", "") or ""), [])


def base_url(request: Request) -> str:
    """This server's address as the website sees it."""
    configured = (os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if configured:
        return configured
    scheme = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    return f"{scheme}://{request.headers.get('host') or request.url.netloc}"


def absolute(request: Request, path: str) -> str:
    if not path or path.startswith(("http://", "https://")):
        return path or ""
    return f"{base_url(request)}{path}"


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """In-memory flood limit over a sliding window."""

    def __init__(self, window_sec: int = 600) -> None:
        self.window_sec = window_sec
        self._hits: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def limited(self, keys: Iterable[Tuple[str, int]]) -> bool:
        """True when any (key, limit) pair is used up; otherwise counts this hit."""
        keys = tuple(keys)
        now = time.time()
        with self._lock:
            if len(self._hits) > 5000:
                for key in [k for k, q in self._hits.items() if not q or now - q[-1] > self.window_sec]:
                    self._hits.pop(key, None)
            for key, limit in keys:
                queue = self._hits.setdefault(key, deque())
                while queue and now - queue[0] > self.window_sec:
                    queue.popleft()
                if len(queue) >= limit:
                    return True
            for key, _limit in keys:
                self._hits[key].append(now)
        return False


def error(status: int, message: str, errors: Optional[Dict[str, str]] = None) -> JSONResponse:
    body = {"success": False, "status": "error", "message": message}
    if errors:
        body["errors"] = errors
    return JSONResponse(body, status_code=status)
