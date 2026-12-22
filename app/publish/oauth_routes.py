"""OAuth start/callback routes for YouTube + TikTok publishing."""
from __future__ import annotations

import logging
import os
from html import escape
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.publish.tiktok import PKCE_COOKIE, build_tiktok_auth_url, exchange_tiktok_code, tiktok_redirect_uri
from app.publish.tokens import save_tiktok_tokens, save_youtube_refresh_token
from app.publish.youtube import build_youtube_auth_url, exchange_youtube_code, youtube_redirect_uri

logger = logging.getLogger("app.publish.oauth")
router = APIRouter(tags=["publish-oauth"])

TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates")
templates = Jinja2Templates(directory=TEMPLATES_DIR)

PLATFORM_LABELS = {
    "youtube": "YouTube",
    "tiktok": "TikTok",
    "instagram": "Instagram",
}

REDIRECT_COOKIE_YT = "yt_oauth_redirect"
REDIRECT_COOKIE_TT = "tt_oauth_redirect"
NEXT_COOKIE = "oauth_return_next"


def _safe_return_next(raw: Optional[str]) -> str:
    value = (raw or "").strip()
    if value.startswith("/settings"):
        return "/settings#publishing"
    if value.startswith("/studio"):
        return value
    return "/studio?stage=4"


def _platform_from_title(title: str) -> str:
    lowered = (title or "").lower()
    for key in PLATFORM_LABELS:
        if key in lowered:
            return key
    return "generic"


def connection_result_page(
    request: Request,
    title: str,
    body: str,
    *,
    return_to: str = "/studio?stage=4",
    platform: Optional[str] = None,
    status_code: int = 200,
) -> HTMLResponse:
    """Styled result page shared by the YouTube, TikTok, and Instagram connections."""
    back = _safe_return_next(return_to)
    label = "Back to Settings" if back.startswith("/settings") else "Back to Publishing"
    platform_key = (platform or _platform_from_title(title)).lower()
    if platform_key not in PLATFORM_LABELS:
        platform_key = "generic"
    lowered_title = (title or "").lower()
    is_error = any(word in lowered_title for word in ("failed", "incomplete", "error"))
    return templates.TemplateResponse(
        request,
        "oauth_result.html",
        {
            "title": title,
            "body": body,
            "back": back,
            "label": label,
            "platform": platform_key,
            "platform_label": PLATFORM_LABELS.get(platform_key, "Social"),
            "is_error": is_error,
        },
        status_code=status_code,
    )


def _ok_page(
    request: Request,
    title: str,
    body: str,
    *,
    return_to: str = "/studio?stage=4",
) -> HTMLResponse:
    return connection_result_page(request, title, body, return_to=return_to)


def _request_callback_uri(request: Request, path: str) -> str:
    host = (request.url.hostname or "").lower()
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    scheme = forwarded_proto or (request.url.scheme or "http")
    if host not in {"localhost", "127.0.0.1"} and scheme == "http":
        # TLS usually terminates at nginx; prefer https for public Connect callbacks.
        scheme = "https"
    port = request.url.port
    if port and port not in (80, 443):
        base = f"{scheme}://{host}:{port}"
    else:
        base = f"{scheme}://{host}"
    return f"{base.rstrip('/')}{path}"


def _local_callback_uri(request: Request, path: str, configured: str) -> str:
    """
    Resolve the OAuth redirect_uri for this browser request.

    - Localhost / 127.0.0.1: mirror the browser host (Google treats them as different).
    - Public host: use configured production URI when set; if .env still has
      localhost (common copy-paste mistake), derive from the request host instead.
    """
    configured = (configured or "").strip()
    host = (request.url.hostname or "").lower()
    derived = _request_callback_uri(request, path)
    try:
        cfg_host = (urlparse(configured).hostname or "").lower() if configured else ""
    except Exception:
        cfg_host = ""

    if host not in {"localhost", "127.0.0.1"}:
        if not configured or cfg_host in {"localhost", "127.0.0.1"}:
            return derived
        return configured

    if not configured:
        return derived
    # If .env points at the other loopback host, follow the browser instead.
    if cfg_host in {"localhost", "127.0.0.1"} and cfg_host != host:
        return derived
    return configured


@router.get("/oauth/youtube/start")
def youtube_oauth_start(request: Request, next: Optional[str] = Query(None)):
    try:
        redirect = _local_callback_uri(
            request,
            "/oauth/youtube/callback",
            youtube_redirect_uri(),
        )
        url = build_youtube_auth_url(redirect_uri=redirect)
        response = RedirectResponse(url, status_code=302)
        response.set_cookie(
            key=REDIRECT_COOKIE_YT,
            value=redirect,
            max_age=600,
            httponly=True,
            samesite="lax",
            path="/",
        )
        response.set_cookie(
            key=NEXT_COOKIE,
            value=_safe_return_next(next),
            max_age=600,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return response
    except Exception as exc:
        return _ok_page(
            request,
            "YouTube connect failed",
            f'<span class="err">{escape(str(exc))}</span>',
            return_to=_safe_return_next(next),
        )


@router.get("/oauth/youtube/callback")
def youtube_oauth_callback(
    request: Request,
    code: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
):
    return_to = _safe_return_next(request.cookies.get(NEXT_COOKIE))
    if error:
        return _ok_page(
            request,
            "YouTube connect failed",
            f'<span class="err">{escape(str(error))}</span>',
            return_to=return_to,
        )
    if not code:
        return _ok_page(
            request,
            "YouTube connect failed",
            '<span class="err">Missing authorization code.</span>',
            return_to=return_to,
        )
    redirect = (request.cookies.get(REDIRECT_COOKIE_YT) or "").strip() or None
    try:
        tokens = exchange_youtube_code(code, redirect_uri=redirect)
        refresh = str(tokens.get("refresh_token") or "").strip()
        access = str(tokens.get("access_token") or "").strip()
        if not refresh:
            page = _ok_page(
                request,
                "YouTube connect incomplete",
                '<span class="err">No refresh_token returned. Revoke app access and retry with prompt=consent.</span>',
                return_to=return_to,
            )
            page.delete_cookie(REDIRECT_COOKIE_YT, path="/")
            page.delete_cookie(NEXT_COOKIE, path="/")
            return page
        uid = None
        try:
            from app.auth.middleware import get_current_user

            u = get_current_user(request)
            uid = u.id if u else None
        except Exception:
            uid = None
        save_youtube_refresh_token(refresh, access_token=access or None, user_id=uid)
        logger.info("YouTube refresh token saved")
        page = _ok_page(
            request,
            "YouTube connected",
            '<span class="ok">Refresh token saved. You can publish YouTube Shorts from Gate 4.</span>',
            return_to=return_to,
        )
        page.delete_cookie(REDIRECT_COOKIE_YT, path="/")
        page.delete_cookie(NEXT_COOKIE, path="/")
        return page
    except Exception as exc:
        logger.exception("YouTube OAuth callback failed")
        page = _ok_page(
            request,
            "YouTube connect failed",
            f'<span class="err">{escape(str(exc))}</span>',
            return_to=return_to,
        )
        page.delete_cookie(REDIRECT_COOKIE_YT, path="/")
        page.delete_cookie(NEXT_COOKIE, path="/")
        return page


@router.get("/oauth/tiktok/start")
def tiktok_oauth_start(request: Request, next: Optional[str] = Query(None)):
    try:
        redirect = _local_callback_uri(
            request,
            "/oauth/tiktok/callback",
            tiktok_redirect_uri(),
        )
        url, verifier = build_tiktok_auth_url(redirect_uri=redirect)
        response = RedirectResponse(url, status_code=302)
        # Persist PKCE verifier for the callback exchange (local + desktop Login Kit).
        response.set_cookie(
            key=PKCE_COOKIE,
            value=verifier,
            max_age=600,
            httponly=True,
            samesite="lax",
            path="/",
        )
        response.set_cookie(
            key=REDIRECT_COOKIE_TT,
            value=redirect,
            max_age=600,
            httponly=True,
            samesite="lax",
            path="/",
        )
        response.set_cookie(
            key=NEXT_COOKIE,
            value=_safe_return_next(next),
            max_age=600,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return response
    except Exception as exc:
        return _ok_page(
            request,
            "TikTok connect failed",
            f'<span class="err">{escape(str(exc))}</span>',
            return_to=_safe_return_next(next),
        )


@router.get("/oauth/tiktok/callback")
def tiktok_oauth_callback(
    request: Request,
    code: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
    error_description: Optional[str] = Query(None),
):
    return_to = _safe_return_next(request.cookies.get(NEXT_COOKIE))
    if error:
        detail = error_description or error
        page = _ok_page(
            request,
            "TikTok connect failed",
            f'<span class="err">{escape(str(detail))}</span>',
            return_to=return_to,
        )
        page.delete_cookie(NEXT_COOKIE, path="/")
        return page
    if not code:
        # Some TikTok apps return ?auth_code=
        code = request.query_params.get("auth_code")
    if not code:
        page = _ok_page(
            request,
            "TikTok connect failed",
            '<span class="err">Missing authorization code.</span>',
            return_to=return_to,
        )
        page.delete_cookie(NEXT_COOKIE, path="/")
        return page
    verifier = (request.cookies.get(PKCE_COOKIE) or "").strip() or None
    redirect = (request.cookies.get(REDIRECT_COOKIE_TT) or "").strip() or None
    try:
        tokens = exchange_tiktok_code(code, code_verifier=verifier, redirect_uri=redirect)
        uid = None
        try:
            from app.auth.middleware import get_current_user

            u = get_current_user(request)
            uid = u.id if u else None
        except Exception:
            uid = None
        save_tiktok_tokens(
            access_token=str(tokens.get("access_token") or ""),
            refresh_token=str(tokens.get("refresh_token") or ""),
            open_id=str(tokens.get("open_id") or ""),
            user_id=uid,
        )
        granted = str(tokens.get("scope") or "").strip()
        logger.info(
            "TikTok tokens saved open_id=%s scopes=%s",
            tokens.get("open_id"),
            granted or "(none)",
        )
        scope_note = (
            f" Granted scopes: <code>{escape(granted)}</code>."
            if granted
            else " No scope list returned — reconnect if Direct Post fails."
        )
        if granted and "video.publish" not in granted.replace(" ", "").split(","):
            scope_note += (
                ' <span class="err">Missing <code>video.publish</code> — '
                "Direct Post will fall back to inbox. On the TikTok consent screen, "
                "keep “Post content to TikTok” enabled, then Connect again.</span>"
            )
        if "tiktok_publish=resume" in return_to:
            page = RedirectResponse(return_to, status_code=303)
        else:
            page = _ok_page(
                request,
                "TikTok connected",
                f'<span class="ok">Access token saved.</span>{scope_note}',
                return_to=return_to,
            )
        page.delete_cookie(PKCE_COOKIE, path="/")
        page.delete_cookie(REDIRECT_COOKIE_TT, path="/")
        page.delete_cookie(NEXT_COOKIE, path="/")
        return page
    except Exception as exc:
        logger.exception("TikTok OAuth callback failed")
        page = _ok_page(
            request,
            "TikTok connect failed",
            f'<span class="err">{escape(str(exc))}</span>',
            return_to=return_to,
        )
        page.delete_cookie(PKCE_COOKIE, path="/")
        page.delete_cookie(REDIRECT_COOKIE_TT, path="/")
        page.delete_cookie(NEXT_COOKIE, path="/")
        return page
