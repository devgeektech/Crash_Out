"""Admin merch pages: review, Drops, blanks, and pose uploads."""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from app.auth.middleware import get_current_user
from app.merch import store
from app.merch.candidates import ensure_candidates
from app.merch.composer import save_pose_upload
from app.merch.pipeline import (
    approve_candidate,
    design_drop,
    job_status,
    reject_candidate,
    start_publish_job,
)
from app.state import state_manager
from app.studio.characters import list_characters
from app.studio.episode_info import public_title
from app.ui import _shell_context, templates

router = APIRouter()


def _redirect(path: str, toast: str = "", kind: str = "ok") -> RedirectResponse:
    if toast:
        sep = "&" if "?" in path else "?"
        path = f"{path}{sep}toast={quote(toast)}&toast_kind={quote(kind)}"
    return RedirectResponse(path, status_code=303)


def _owns_episode(ep: Any, user_id: Optional[int]) -> bool:
    if user_id is None:
        return True
    owner = getattr(ep, "user_id", None)
    return owner is None or int(owner) == int(user_id)


def _episodes_with_scripts(user_id: Optional[int] = None) -> List[Any]:
    rows = []
    for ep in state_manager.episodes.values():
        if not _owns_episode(ep, user_id):
            continue
        script = ep.script if isinstance(ep.script, dict) else {}
        if script.get("scenes"):
            rows.append(ep)
    rows.sort(key=lambda ep: float(getattr(ep, "updated_at", 0) or 0), reverse=True)
    return rows


@router.get("/merch", response_class=HTMLResponse)
def merch_home(request: Request, toast: Optional[str] = None, toast_kind: str = "info"):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/merch", status_code=303)
    store.ensure_ready()
    review = []
    for ep in _episodes_with_scripts(user.id):
        candidates = store.list_candidates(ep.id)
        pending = [c for c in candidates if c.get("status") == "pending"]
        review.append(
            {
                "episode_id": ep.id,
                "title": public_title(ep),
                "candidates": candidates,
                "pending_count": len(pending),
                "drops": store.list_drops(ep.id),
            }
        )
    return templates.TemplateResponse(
        request,
        "merch.html",
        _shell_context(
            request,
            "merch",
            review=review,
            drops=store.list_drops(),
            blanks=store.list_blanks(),
            connections=store.get_connections(),
            characters=list_characters(),
            dashboard=store.dashboard_snapshot(),
            toast=toast,
            toast_kind=toast_kind,
        ),
    )


@router.post("/merch/candidates/{candidate_id}/approve")
def merch_approve_candidate(
    request: Request,
    candidate_id: str,
    punchline: str = Form(""),
    character_id: str = Form(""),
):
    if not get_current_user(request):
        return RedirectResponse("/login?next=/merch", status_code=303)
    try:
        drop = approve_candidate(candidate_id, character_id=character_id, punchline=punchline)
        return _redirect(f"/merch/drops/{drop['id']}", "Drop created. Choose blanks and design it.")
    except Exception as exc:
        return _redirect("/merch", str(exc), "error")


@router.post("/merch/candidates/{candidate_id}/reject")
def merch_reject_candidate(request: Request, candidate_id: str):
    if not get_current_user(request):
        return RedirectResponse("/login?next=/merch", status_code=303)
    try:
        reject_candidate(candidate_id)
        return _redirect("/merch", "Punchline rejected.")
    except Exception as exc:
        return _redirect("/merch", str(exc), "error")


@router.post("/merch/episodes/{episode_id}/generate")
def merch_generate_candidates(request: Request, episode_id: str):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/merch", status_code=303)
    ep = state_manager.episodes.get(episode_id)
    if ep is None or not _owns_episode(ep, user.id):
        return _redirect("/merch", "Episode not found.", "error")
    try:
        ensure_candidates(ep)
        return _redirect("/merch", "Punchline candidates ready.")
    except Exception as exc:
        return _redirect("/merch", str(exc), "error")


@router.post("/merch/candidates/add")
def merch_add_candidate(
    request: Request,
    episode_id: str = Form(...),
    punchline: str = Form(...),
    character_id: str = Form("gary"),
):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/merch", status_code=303)
    ep = state_manager.episodes.get(episode_id)
    if ep is None or not _owns_episode(ep, user.id):
        return _redirect("/merch", "Episode not found.", "error")
    try:
        store.save_candidate(
            {
                "episode_id": episode_id,
                "punchline": punchline,
                "character_id": character_id,
                "status": "pending",
                "source": "manual",
            }
        )
        return _redirect("/merch", "Punchline added.")
    except Exception as exc:
        return _redirect("/merch", str(exc), "error")


@router.get("/merch/drops/{drop_id}", response_class=HTMLResponse)
def merch_drop_page(
    request: Request,
    drop_id: str,
    toast: Optional[str] = None,
    toast_kind: str = "info",
):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login?next=/merch", status_code=303)
    drop = store.get_drop(drop_id)
    if not drop:
        return _redirect("/merch", "Drop not found.", "error")
    ep = state_manager.episodes.get(drop.get("episode_id"))
    if ep is not None and not _owns_episode(ep, user.id):
        return _redirect("/merch", "Drop not found.", "error")
    enabled = store.list_blanks(enabled_only=True)
    products = [p for p in drop.get("products") or [] if p.get("status") != "skipped"]
    selected = {p.get("blank_id") for p in products}
    return templates.TemplateResponse(
        request,
        "merch_drop.html",
        _shell_context(
            request,
            "merch",
            drop=drop,
            episode_title=public_title(ep) if ep else drop.get("episode_id"),
            blanks=store.list_blanks(),
            enabled_blanks=enabled,
            products=products,
            selected_blank_ids=selected,
            connections=store.get_connections(),
            characters=list_characters(),
            job=job_status(drop_id),
            toast=toast,
            toast_kind=toast_kind,
        ),
    )


@router.post("/merch/drops/{drop_id}/design")
async def merch_design_drop(request: Request, drop_id: str):
    if not get_current_user(request):
        return RedirectResponse("/login?next=/merch", status_code=303)
    form = await request.form()
    blank_ids = [str(v) for v in form.getlist("blank_id") if str(v).strip()]
    pose_id = str(form.get("pose_id") or "portrait")
    punchline = str(form.get("punchline") or "").strip()
    character_id = str(form.get("character_id") or "").strip().lower()
    try:
        drop = store.get_drop(drop_id)
        if not drop:
            raise ValueError("Drop not found.")
        if punchline or character_id:
            store.save_drop(
                {
                    **drop,
                    "punchline": punchline or drop.get("punchline"),
                    "character_id": character_id or drop.get("character_id"),
                    "pose_id": pose_id,
                }
            )
        if not blank_ids:
            blank_ids = [b["id"] for b in store.list_blanks(enabled_only=True)]
        if not blank_ids:
            raise ValueError("Enable at least one theme blank before designing.")
        design_drop(drop_id, blank_ids=blank_ids, pose_id=pose_id)
        return _redirect(f"/merch/drops/{drop_id}", "Drop designed. Review mockups, then publish.")
    except Exception as exc:
        return _redirect(f"/merch/drops/{drop_id}", str(exc), "error")


@router.post("/merch/drops/{drop_id}/publish")
def merch_publish_drop(request: Request, drop_id: str):
    if not get_current_user(request):
        return RedirectResponse("/login?next=/merch", status_code=303)
    try:
        drop = store.get_drop(drop_id)
        if not drop:
            raise ValueError("Drop not found.")
        if drop.get("status") not in {"designed", "failed", "live"}:
            raise ValueError("Design the Drop before publishing.")
        from app.merch.printify_client import configured as printify_configured
        from app.merch.shopify_client import configured as shopify_configured

        if not (printify_configured() and shopify_configured()):
            raise ValueError("Connect Shopify and Printify in Settings before publishing.")
        start_publish_job(drop_id)
        return _redirect(f"/merch/drops/{drop_id}", "Publishing started.")
    except Exception as exc:
        return _redirect(f"/merch/drops/{drop_id}", str(exc), "error")


@router.post("/merch/blanks/{blank_id}")
def merch_save_blank(
    request: Request,
    blank_id: str,
    label: str = Form(""),
    product_type: str = Form(""),
    printify_blueprint_id: str = Form(""),
    printify_provider_id: str = Form(""),
    variant_ids: str = Form(""),
    colors: str = Form(""),
    sizes: str = Form(""),
    print_width: str = Form("4500"),
    print_height: str = Form("5400"),
    retail_price_usd: str = Form("0"),
    collection_under_15: Optional[str] = Form(None),
    enabled: Optional[str] = Form(None),
    sort_order: str = Form("0"),
):
    if not get_current_user(request):
        return RedirectResponse("/login?next=/merch", status_code=303)
    current = next((b for b in store.list_blanks() if b["id"] == blank_id), {"id": blank_id})
    try:
        store.save_blank(
            {
                **current,
                "id": blank_id,
                "label": label or current.get("label") or blank_id,
                "product_type": product_type,
                "printify_blueprint_id": int(printify_blueprint_id) if printify_blueprint_id.strip().isdigit() else None,
                "printify_provider_id": int(printify_provider_id) if printify_provider_id.strip().isdigit() else None,
                "variant_ids": variant_ids,
                "colors": colors,
                "sizes": sizes,
                "print_width": int(print_width or 4500),
                "print_height": int(print_height or 5400),
                "retail_price_usd": float(retail_price_usd or 0),
                "collection_under_15": bool(collection_under_15),
                "enabled": bool(enabled),
                "sort_order": int(sort_order or current.get("sort_order") or 0),
            }
        )
        return _redirect("/merch#blanks", "Blank saved.")
    except Exception as exc:
        return _redirect("/merch#blanks", str(exc), "error")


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
    from app.merch.pipeline import connect_stores

    try:
        connect_stores(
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


@router.post("/merch/poses/{character_id}")
async def merch_upload_pose(request: Request, character_id: str, pose: UploadFile = File(...)):
    if not get_current_user(request):
        return RedirectResponse("/login?next=/merch", status_code=303)
    try:
        data = await pose.read()
        if not data:
            raise ValueError("Choose a PNG pose file.")
        save_pose_upload(character_id, data)
        return _redirect("/merch#poses", f"{character_id.title()} merch pose saved.")
    except Exception as exc:
        return _redirect("/merch#poses", str(exc), "error")
