"""OAuth start/callback routes for YouTube + TikTok publishing."""
from __future__ import annotations

import logging
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.publish.tiktok import PKCE_COOKIE, build_tiktok_auth_url, exchange_tiktok_code, tiktok_redirect_uri
from app.publish.tokens import save_tiktok_tokens, save_youtube_refresh_token
from app.publish.youtube import build_youtube_auth_url, exchange_youtube_code, youtube_redirect_uri

logger = logging.getLogger("app.publish.oauth")
router = APIRouter(tags=["publish-oauth"])

REDIRECT_COOKIE_YT = "yt_oauth_redirect"
REDIRECT_COOKIE_TT = "tt_oauth_redirect"


def _ok_page(title: str, body: str) -> HTMLResponse:
    html = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{title}</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:560px;margin:3rem auto;padding:0 1rem;line-height:1.45}}
.ok{{color:#166534}} .err{{color:#be123c}}
a{{color:#ff2d8a}}
</style></head>
<body><h1>{title}</h1><p>{body}</p>
<p><a href="/studio?stage=4">Back to Publishing</a></p>
</body></html>"""
    return HTMLResponse(html)


def _local_callback_uri(request: Request, path: str, configured: str) -> str:
    """
    Prefer configured redirect when host matches; otherwise mirror the browser
    host for localhost / 127.0.0.1 local testing.
    """
    configured = (configured or "").strip()
    host = (request.url.hostname or "").lower()
    if host not in {"localhost", "127.0.0.1"}:
        return configured
    scheme = request.url.scheme or "http"
    port = request.url.port
    if port and port not in (80, 443):
        base = f"{scheme}://{host}:{port}"
    else:
        base = f"{scheme}://{host}"
    local_uri = f"{base.rstrip('/')}{path}"
    if not configured:
        return local_uri
    # If .env points at the other loopback host, follow the browser instead.
    try:
        cfg_host = (urlparse(configured).hostname or "").lower()
    except Exception:
        cfg_host = ""
    if cfg_host in {"localhost", "127.0.0.1"} and cfg_host != host:
        return local_uri
    return configured


@router.get("/oauth/youtube/start")
def youtube_oauth_start(request: Request):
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
        return response
    except Exception as exc:
        return _ok_page("YouTube connect failed", f'<span class="err">{exc}</span>')


@router.get("/oauth/youtube/callback")
def youtube_oauth_callback(
    request: Request,
    code: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
):
    if error:
        return _ok_page("YouTube connect failed", f'<span class="err">{error}</span>')
    if not code:
        return _ok_page("YouTube connect failed", '<span class="err">Missing authorization code.</span>')
    redirect = (request.cookies.get(REDIRECT_COOKIE_YT) or "").strip() or None
    try:
        tokens = exchange_youtube_code(code, redirect_uri=redirect)
        refresh = str(tokens.get("refresh_token") or "").strip()
        access = str(tokens.get("access_token") or "").strip()
        if not refresh:
            return _ok_page(
                "YouTube connect incomplete",
                '<span class="err">No refresh_token returned. Revoke app access and retry with prompt=consent.</span>',
            )
        save_youtube_refresh_token(refresh, access_token=access or None)
        logger.info("YouTube refresh token saved")
        page = _ok_page(
            "YouTube connected",
            '<span class="ok">Refresh token saved. You can publish YouTube Shorts from Gate 4.</span>',
        )
        page.delete_cookie(REDIRECT_COOKIE_YT, path="/")
        return page
    except Exception as exc:
        logger.exception("YouTube OAuth callback failed")
        page = _ok_page("YouTube connect failed", f'<span class="err">{exc}</span>')
        page.delete_cookie(REDIRECT_COOKIE_YT, path="/")
        return page


@router.get("/oauth/tiktok/start")
def tiktok_oauth_start(request: Request):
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
        return response
    except Exception as exc:
        return _ok_page("TikTok connect failed", f'<span class="err">{exc}</span>')


@router.get("/oauth/tiktok/callback")
def tiktok_oauth_callback(
    request: Request,
    code: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
    error_description: Optional[str] = Query(None),
):
    if error:
        detail = error_description or error
        return _ok_page("TikTok connect failed", f'<span class="err">{detail}</span>')
    if not code:
        # Some TikTok apps return ?auth_code=
        code = request.query_params.get("auth_code")
    if not code:
        return _ok_page("TikTok connect failed", '<span class="err">Missing authorization code.</span>')
    verifier = (request.cookies.get(PKCE_COOKIE) or "").strip() or None
    redirect = (request.cookies.get(REDIRECT_COOKIE_TT) or "").strip() or None
    try:
        tokens = exchange_tiktok_code(code, code_verifier=verifier, redirect_uri=redirect)
        save_tiktok_tokens(
            access_token=str(tokens.get("access_token") or ""),
            refresh_token=str(tokens.get("refresh_token") or ""),
            open_id=str(tokens.get("open_id") or ""),
        )
        logger.info("TikTok tokens saved open_id=%s", tokens.get("open_id"))
        page = _ok_page(
            "TikTok connected",
            '<span class="ok">Access token saved. You can publish TikTok from Gate 4.</span>',
        )
        page.delete_cookie(PKCE_COOKIE, path="/")
        page.delete_cookie(REDIRECT_COOKIE_TT, path="/")
        return page
    except Exception as exc:
        logger.exception("TikTok OAuth callback failed")
        page = _ok_page("TikTok connect failed", f'<span class="err">{exc}</span>')
        page.delete_cookie(PKCE_COOKIE, path="/")
        page.delete_cookie(REDIRECT_COOKIE_TT, path="/")
        return page
