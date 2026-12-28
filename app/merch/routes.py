"""Merch image card on the Publishing step and the store connection in Settings."""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.auth.middleware import get_current_user
from app.merch import pipeline
from app.state import state_manager
from app.ui import _merch_publishes_with_episode, templates

logger = logging.getLogger("app.merch.routes")
router = APIRouter()


def _episode(request: Request, episode_id: str) -> Optional[Any]:
    user = get_current_user(request)
    ep = state_manager.episodes.get(episode_id)
    if not user or ep is None:
        return None
    owner = getattr(ep, "user_id", None)
    if owner is not None and int(owner) != int(user.id):
        return None
    return ep


def _card(request: Request, ep: Any, error: str = "") -> HTMLResponse:
    view: Dict[str, Any] = pipeline.episode_design_view(ep)
    if error:
        view = {**view, "error": error}
    return templates.TemplateResponse(request, "partials/merch_image_card.html", {"ep": ep, "merch_drop": view})


@router.get("/ui/merch/{episode_id}/card", response_class=HTMLResponse)
def merch_card(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=286)
    return _card(request, ep)


@router.post("/ui/merch/{episode_id}/design", response_class=HTMLResponse)
def merch_design(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    try:
        pipeline.ensure_episode_design(ep)
    except Exception as exc:
        logger.warning("Merch image for %s could not start: %s", episode_id, exc)
        return _card(request, ep, str(exc))
    return _card(request, ep)


@router.post("/ui/merch/{episode_id}/approve", response_class=HTMLResponse)
def merch_approve(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    try:
        pipeline.approve_episode_design(ep)
    except Exception as exc:
        logger.warning("Merch image for %s could not be approved: %s", episode_id, exc)
        return _card(request, ep, str(exc))
    # The episode was already published, so send the merch now.
    if int(getattr(ep, "current_gateway", 1) or 1) >= 5 and _merch_publishes_with_episode():
        pipeline.publish_episode_design(ep)
    return _card(request, ep)


@router.post("/ui/merch/{episode_id}/publish", response_class=HTMLResponse)
def merch_publish(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    if not pipeline.publish_episode_design(ep):
        return _card(request, ep, "Connect Shopify and Printify in Settings first.")
    return _card(request, ep)


@router.post("/settings/merch/connect")
def merch_settings_connect(
    request: Request,
    shopify_shop: str = Form(""),
    shopify_store_domain: str = Form(""),
    shopify_client_id: str = Form(""),
    shopify_client_secret: str = Form(""),
    printify_token: str = Form(""),
    printify_shop_id: str = Form(""),
):
    if not get_current_user(request):
        return RedirectResponse("/login?next=/settings?focus=publishing#publishing", status_code=303)
    try:
        pipeline.connect_stores(
            {
                "shopify_shop": shopify_shop,
                "shopify_store_domain": shopify_store_domain,
                "shopify_client_id": shopify_client_id,
                "shopify_client_secret": shopify_client_secret,
                "printify_token": printify_token,
                "printify_shop_id": printify_shop_id,
            }
        )
        return RedirectResponse(
            "/settings?focus=publishing&toast=Shopify%20and%20Printify%20connected&toast_kind=ok#publishing",
            status_code=303,
        )
    except Exception as exc:
        return RedirectResponse(
            "/settings?focus=publishing&toast=" + quote(str(exc)) + "&toast_kind=error#publishing",
            status_code=303,
        )
