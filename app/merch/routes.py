"""Merch image card on the Publishing step, the Merch Products page, and dashboard sales."""
from __future__ import annotations

import logging
from html import escape
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.access import can_access_episode
from app.auth.middleware import get_current_user
from app.merch import catalog, network, pipeline, sales, suggestions
from app.state import state_manager
from app.ui import templates

logger = logging.getLogger("app.merch.routes")
router = APIRouter()


def _episode(request: Request, episode_id: str) -> Optional[Any]:
    user = get_current_user(request)
    ep = state_manager.episodes.get(episode_id)
    if not user or ep is None:
        return None
    owner = getattr(ep, "user_id", None)
    if owner is not None and not can_access_episode(owner, user.id):
        return None
    return ep


def _card(request: Request, ep: Any, error: str = "", **design: Any) -> HTMLResponse:
    view: Dict[str, Any] = pipeline.episode_design_view(ep, **design)
    if error:
        view = {**view, "error": network.readable(error), "can_dismiss": False}
    return templates.TemplateResponse(request, "partials/merch_image_card.html", {"ep": ep, "merch_drop": view})


def _price(raw: Any) -> float:
    try:
        return float(str(raw or "").replace("$", "").strip() or 0)
    except ValueError:
        return 0.0


def _int(raw: Any) -> int:
    return int(raw) if str(raw or "").isdigit() else 0


@router.get("/ui/merch/{episode_id}/card", response_class=HTMLResponse)
def merch_card(request: Request, episode_id: str, edit: str = "", add: str = "", options: str = ""):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=286)
    return _card(request, ep, editing=edit == "1", adding=add == "1", options=options == "1")


@router.get("/ui/merch/{episode_id}/punchlines", response_class=HTMLResponse)
def merch_punchlines(request: Request, episode_id: str, current: str = ""):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    options = suggestions.ensure(ep)
    current = " ".join(current.split())
    picker = {"options": options, "current": current, "custom": current not in options, "pending": False}
    return templates.TemplateResponse(request, "partials/punchline_select.html", {"ep": ep, "picker": picker})


@router.post("/ui/merch/{episode_id}/designs", response_class=HTMLResponse)
async def merch_designs(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    form = await request.form()
    try:
        await run_in_threadpool(pipeline.choose_designs, ep, form.getlist("design_id"))
    except Exception as exc:
        logger.warning("Merch images for %s could not be selected: %s", episode_id, exc)
        return _card(request, ep, str(exc))
    return await run_in_threadpool(_card, request, ep)


@router.post("/ui/merch/{episode_id}/design", response_class=HTMLResponse)
def merch_design(
    request: Request,
    episode_id: str,
    punchline: str = Form(""),
    character_id: str = Form(""),
    pose: str = Form("auto"),
    pose_custom: str = Form(""),
    template: str = Form("auto"),
    template_custom: str = Form(""),
    description: str = Form(""),
):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    form = {"punchline": punchline, "character_id": character_id, "pose": pose, "pose_custom": pose_custom,
            "template": template, "template_custom": template_custom, "description": description}
    try:
        pipeline.generate_episode_design(ep, form)
    except Exception as exc:
        logger.warning("Merch image for %s could not start: %s", episode_id, exc)
        return _card(request, ep, str(exc), editing=True, entered=form)
    return _card(request, ep)


@router.get("/ui/merch/{episode_id}/catalog", response_class=HTMLResponse)
def merch_catalog(request: Request, episode_id: str, add: str = "", options: str = ""):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    if options == "1":
        drop = pipeline.episode_drop(ep.id) or {}
        return templates.TemplateResponse(request, "partials/merch_options_editor.html", {
            "ep": ep, "rows": pipeline.product_options(drop)})
    return _picker(request, ep, adding=add == "1")


def _picker(request: Request, ep: Any, *, adding: bool = False,
            picked: Optional[Dict[str, Dict[str, Any]]] = None) -> HTMLResponse:
    drop = pipeline.episode_drop(ep.id) or {}
    selected = pipeline._selected_products(drop)
    previous = {}
    for product in selected:
        previous.setdefault(product.get("blank_id"), product)
    picked = picked or {}
    rows: List[Dict[str, Any]] = []
    error = ""
    try:
        rows = catalog.views()
        if adding:
            rows = [row for row in rows if row["id"] not in previous]
        for row in rows:
            row["price"] = row.get("retail_price_usd") or 0
            colors = list(row.get("chosen_colors") or [])
            row["review_color"] = colors[0] if colors else ""
            if adding:
                choice = picked.get(row["id"])
                row["selected"] = choice is not None
                if choice and choice.get("price"):
                    row["price"] = choice["price"]
                if choice and choice.get("colors"):
                    row["review_color"] = pipeline._review_color(row, choice)
                continue
            row["selected"] = row["id"] in previous
            prior = previous.get(row["id"])
            if prior and not row.get("error"):
                row["price"] = float(prior.get("retail_price_usd") or row["price"])
                row["review_color"] = pipeline._effective_review(prior, colors)
    except Exception as exc:
        logger.warning("Merch products could not load: %s", exc)
        error = "The merch products could not be loaded."
    designs = pipeline.selected_designs(drop)
    return templates.TemplateResponse(request, "partials/merch_catalog_picker.html", {
        "ep": ep, "groups": catalog.grouped(rows), "error": error, "adding": adding,
        "max_products": max(0, (pipeline.MAX_PRODUCTS - (len(selected) if adding else 0))
                            // max(1, len(designs))),
    })


@router.post("/ui/merch/{episode_id}/catalog/new", response_class=HTMLResponse)
async def merch_catalog_new(request: Request, episode_id: str):
    """Add a Printify catalog product to Merch Products and select it for this merch."""
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    form = await request.form()
    try:
        saved = await run_in_threadpool(
            catalog.save, blank_id="", blueprint_id=_int(form.get("blueprint_id")),
            provider_id=_int(form.get("provider_id")), label=str(form.get("label") or ""),
            category=str(form.get("category") or ""), price=_price(form.get("price")),
            colors=form.getlist("colors"), sizes=form.getlist("sizes"))
    except Exception as exc:
        logger.warning("Merch product could not be added: %s", exc)
        return HTMLResponse(
            f'<p id="merch-editor-error" class="merch-error" role="alert">{escape(str(exc))}</p>',
            headers={"HX-Retarget": "#merch-editor-error", "HX-Reswap": "outerHTML"},
        )
    picked = {**_choices(form), saved["id"]: {}}
    return await run_in_threadpool(_picker, request, ep, adding=True, picked=picked)


def _choices(form: Any) -> Dict[str, Dict[str, Any]]:
    return {
        blank_id: {
            "colors": form.getlist(f"colors-{blank_id}"),
            "sizes": form.getlist(f"sizes-{blank_id}"),
            "price": _price(form.get(f"price-{blank_id}")),
        }
        for blank_id in dict.fromkeys(form.getlist("blank_id"))
    }


@router.post("/ui/merch/{episode_id}/previews", response_class=HTMLResponse)
async def merch_previews(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    form = await request.form()
    choices = _choices(form)
    try:
        if form.get("options") == "1":
            await run_in_threadpool(pipeline.edit_options, ep, choices, set(form.getlist("remove")))
        else:
            await run_in_threadpool(pipeline.create_previews, ep, choices, adding=form.get("adding") == "1")
    except Exception as exc:
        logger.warning("Merch previews for %s could not start: %s", episode_id, exc)
        # Keep the picker as it is so the choices are not lost.
        return HTMLResponse(
            f'<p id="merch-picker-error" class="merch-error" role="alert">{escape(str(exc))}</p>',
            headers={"HX-Retarget": "#merch-picker-error", "HX-Reswap": "outerHTML"},
        )
    return await run_in_threadpool(_card, request, ep)


@router.post("/ui/merch/{episode_id}/edit", response_class=HTMLResponse)
def merch_edit(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    try:
        pipeline.edit_selection(ep)
    except Exception as exc:
        return _card(request, ep, str(exc))
    return _card(request, ep)


@router.post("/ui/merch/{episode_id}/dismiss-error", response_class=HTMLResponse)
def merch_dismiss_error(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    try:
        pipeline.dismiss_error(ep)
    except Exception as exc:
        return _card(request, ep, str(exc))
    return _card(request, ep)


@router.post("/ui/merch/{episode_id}/retry-previews", response_class=HTMLResponse)
def merch_retry_previews(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    try:
        pipeline.retry_previews(ep)
    except Exception as exc:
        return _card(request, ep, str(exc))
    return _card(request, ep)


@router.post("/ui/merch/{episode_id}/preview-color", response_class=HTMLResponse)
async def merch_preview_color(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    form = await request.form()
    try:
        await run_in_threadpool(
            pipeline.set_review_color, ep, str(form.get("product_id") or ""), str(form.get("color") or ""))
    except Exception as exc:
        logger.warning("Merch preview color for %s could not be changed: %s", episode_id, exc)
        return _card(request, ep, str(exc))
    return await run_in_threadpool(_card, request, ep)


@router.post("/ui/merch/{episode_id}/remove-product", response_class=HTMLResponse)
async def merch_remove_product(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    form = await request.form()
    try:
        await run_in_threadpool(pipeline.remove_product, ep, str(form.get("product_id") or ""))
    except Exception as exc:
        logger.warning("Merch product for %s could not be removed: %s", episode_id, exc)
        return _card(request, ep, str(exc))
    return await run_in_threadpool(_card, request, ep)


@router.post("/ui/merch/{episode_id}/discard", response_class=HTMLResponse)
def merch_discard(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    try:
        pipeline.discard_added(ep)
    except Exception as exc:
        logger.warning("New merch products for %s could not be removed: %s", episode_id, exc)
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
        logger.warning("Merch for %s could not be approved: %s", episode_id, exc)
        return _card(request, ep, str(exc))
    return _card(request, ep)


@router.post("/ui/merch/{episode_id}/publish", response_class=HTMLResponse)
def merch_publish(request: Request, episode_id: str):
    ep = _episode(request, episode_id)
    if ep is None:
        return Response(status_code=204)
    drop = pipeline.episode_drop(ep.id) or {}
    try:
        if drop.get("status") == "preview":
            pipeline.approve_episode_design(ep)
    except Exception as exc:
        return _card(request, ep, str(exc))
    if not pipeline.publish_episode_design(ep):
        return _card(request, ep, "These products could not be sent to Shopify right now.")
    return _card(request, ep)


# ------------------------------------------------------ merch products

@router.get("/merch-products", response_class=HTMLResponse)
def merch_products_page(request: Request):
    """Raw Printify products that episode merch is created from."""
    from app.ui import _shell_context

    if not get_current_user(request):
        return RedirectResponse(url="/login?next=/merch-products", status_code=303)
    return templates.TemplateResponse(request, "merch_products.html", _shell_context(request, "merch-products"))


def _setup(request: Request, *, error: str = "", notice: str = "", editor: Optional[Dict[str, Any]] = None) -> HTMLResponse:
    connected = pipeline.stores_ready()
    rows = catalog.add_pricing(catalog.views()) if connected else catalog.products()
    return templates.TemplateResponse(request, "partials/merch_setup.html", {
        "connected": connected, "groups": catalog.grouped(rows), "error": error, "notice": notice, "editor": editor,
    })


@router.get("/ui/merch-setup", response_class=HTMLResponse)
def merch_setup(request: Request):
    if not get_current_user(request):
        return Response(status_code=204)
    return _setup(request)


@router.get("/ui/merch-setup/search", response_class=HTMLResponse)
def merch_setup_search(request: Request, q: str = "", episode_id: str = ""):
    if not get_current_user(request):
        return Response(status_code=204)
    results: List[Dict[str, Any]] = []
    error = ""
    if len(q.strip()) >= 2:
        try:
            results = catalog.search(q)
            if episode_id:
                # Products already set up are offered in the picker or are on the merch.
                drop = pipeline.episode_drop(episode_id) if _episode(request, episode_id) else None
                on_drop = {p.get("blank_id") for p in pipeline._selected_products(drop or {})}
                taken = {int(b.get("printify_blueprint_id") or 0)
                         for b in pipeline.store.list_blanks() if b["id"] in on_drop}
                taken |= {int(b["printify_blueprint_id"]) for b in catalog.products()}
                results = [r for r in results if int(r["id"]) not in taken]
        except Exception as exc:
            logger.warning("Printify catalog search failed: %s", exc)
            error = "The Printify catalog could not be searched."
    return templates.TemplateResponse(request, "partials/merch_setup_search.html",
                                      {"q": q.strip(), "results": results, "error": error,
                                       "episode_id": episode_id})


@router.get("/ui/merch-setup/details", response_class=HTMLResponse)
def merch_setup_details(request: Request, blank_id: str = ""):
    if not get_current_user(request):
        return Response(status_code=204)
    try:
        info = catalog.product_details(blank_id)
    except Exception as exc:
        logger.warning("Merch product details failed: %s", exc)
        return HTMLResponse('<p class="merch-error" role="alert">These product details could not be loaded from Printify.</p>')
    return templates.TemplateResponse(request, "partials/merch_setup_details.html", {"d": info})


@router.get("/ui/merch-setup/editor", response_class=HTMLResponse)
def merch_setup_editor(request: Request, blueprint_id: str = "", provider_id: str = "", blank_id: str = "",
                       label: str = "", category: str = "", price: str = "", episode_id: str = ""):
    if not get_current_user(request):
        return Response(status_code=204)
    try:
        editor = catalog.editor(_int(blueprint_id), _int(provider_id), blank_id)
        # Keep what was typed when the provider changes.
        if label.strip():
            editor["label"] = label.strip()
        if category in editor["categories"]:
            editor["category"] = category
        if _price(price) > 0:
            editor["price"] = _price(price)
    except Exception as exc:
        logger.warning("Merch product editor failed: %s", exc)
        return templates.TemplateResponse(request, "partials/merch_setup_editor.html",
                                          {"editor": None, "error": str(exc)})
    return templates.TemplateResponse(request, "partials/merch_setup_editor.html",
                                      {"editor": editor, "error": "", "episode_id": episode_id})


@router.post("/ui/merch-setup/save", response_class=HTMLResponse)
def merch_setup_save(
    request: Request,
    blank_id: str = Form(""),
    blueprint_id: str = Form(""),
    provider_id: str = Form(""),
    label: str = Form(""),
    category: str = Form(""),
    price: str = Form(""),
    colors: List[str] = Form([]),
    sizes: List[str] = Form([]),
):
    if not get_current_user(request):
        return Response(status_code=204)
    try:
        saved = catalog.save(blank_id=blank_id, blueprint_id=_int(blueprint_id), provider_id=_int(provider_id),
                             label=label, category=category, price=_price(price), colors=colors, sizes=sizes)
    except Exception as exc:
        logger.warning("Merch product could not be saved: %s", exc)
        try:
            editor = catalog.editor(_int(blueprint_id), _int(provider_id), blank_id)
            editor.update(label=label, category=category, price=_price(price),
                          chosen_colors=colors, chosen_sizes=sizes)
        except Exception:
            editor = None
        return _setup(request, error=str(exc), editor=editor)
    return _setup(request, notice=f"Saved {saved['label']}.")


@router.post("/ui/merch-setup/remove", response_class=HTMLResponse)
def merch_setup_remove(request: Request, blank_id: str = Form("")):
    if not get_current_user(request):
        return Response(status_code=204)
    try:
        catalog.remove(blank_id)
    except Exception as exc:
        return _setup(request, error=str(exc))
    return _setup(request, notice="Product removed.")


@router.post("/settings/merch/connect")
def merch_settings_connect(
    request: Request,
    printify_token: str = Form(""),
):
    if not get_current_user(request):
        return RedirectResponse("/login?next=/settings?focus=publishing#publishing", status_code=303)
    try:
        pipeline.connect_stores({"printify_token": printify_token})
        return RedirectResponse(
            "/settings?focus=publishing&toast=Printify%20connected&toast_kind=ok#publishing",
            status_code=303,
        )
    except Exception as exc:
        return RedirectResponse(
            "/settings?focus=publishing&toast=" + quote(str(exc)) + "&toast_kind=error#publishing",
            status_code=303,
        )


# ------------------------------------------------------------ dashboard

@router.get("/ui/dashboard/merch-sales", response_class=HTMLResponse)
def merch_sales(request: Request):
    if not get_current_user(request):
        return Response(status_code=204)
    totals, error = None, False
    if pipeline.stores_ready():
        try:
            totals = sales.totals()
        except Exception as exc:
            logger.warning("Merch sales could not load: %s", exc)
            error = True
    from app.merch.store import storefront_url

    return templates.TemplateResponse(request, "partials/dashboard_merch_sales.html",
                                      {"sales": totals, "sales_error": error, "sales_loading": False,
                                       "sales_connected": pipeline.stores_ready(),
                                       "store_url": storefront_url()})
