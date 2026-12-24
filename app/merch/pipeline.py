"""Drop design, Printify publish, and Shopify writeback."""
from __future__ import annotations

import logging
import os
import threading
from typing import Any, Dict, List, Optional

from app.merch import store
from app.merch.composer import compose_mockup, compose_print_file, drop_dir, public_merch_url
from app.merch.printify_client import PrintifyError, configured as printify_configured
from app.merch.printify_client import create_product, publish_product, upload_image, wait_for_shopify_product
from app.merch.shopify_client import ShopifyError, configured as shopify_configured
from app.merch.shopify_client import (
    add_product_to_collections,
    gid_from_numeric,
    product_details,
    set_product_metafields,
    test_connection as shopify_test,
)
from app.paths import abspath_from_public
from app.state import state_manager

logger = logging.getLogger("app.merch.pipeline")

_jobs_lock = threading.Lock()
_JOBS: Dict[str, Dict[str, Any]] = {}


def connect_stores(payload: Dict[str, Any]) -> Dict[str, Any]:
    store.save_connections(payload)
    errors = []
    shop_name = ""
    shopify_ok = False
    printify_ok = False
    try:
        from app.merch.shopify_client import configured as shop_ready

        if shop_ready():
            info = shopify_test()
            shopify_ok = True
            shop_name = info.get("name") or ""
            if info.get("store_domain") and not payload.get("shopify_store_domain"):
                payload["shopify_store_domain"] = info["store_domain"]
        else:
            errors.append("Shopify credentials are incomplete.")
    except Exception as exc:
        errors.append(f"Shopify: {exc}")
    try:
        from app.merch.printify_client import configured as printify_ready
        from app.merch.printify_client import test_connection as printify_test

        if printify_ready():
            printify_test()
            printify_ok = True
        else:
            errors.append("Printify token and shop ID are required.")
    except Exception as exc:
        errors.append(f"Printify: {exc}")
    saved = store.save_connections(
        {
            **payload,
            "shopify_connected": shopify_ok,
            "printify_connected": printify_ok,
            "shop_name": shop_name,
            "last_error": "; ".join(errors),
        }
    )
    try:
        from app.publish.tokens import set_shopify_connected

        set_shopify_connected(shopify_ok and printify_ok)
    except Exception:
        pass
    if errors and not (shopify_ok and printify_ok):
        raise RuntimeError("; ".join(errors))
    return saved


def disconnect_stores() -> None:
    store.save_connections(
        {
            "shopify_connected": False,
            "printify_connected": False,
            "last_error": "",
            "shop_name": "",
        }
    )
    try:
        from app.publish.tokens import clear_shopify_connection

        clear_shopify_connection()
    except Exception:
        pass


def approve_candidate(candidate_id: str, *, character_id: str = "", punchline: str = "") -> Dict[str, Any]:
    candidate = store.get_candidate(candidate_id)
    if not candidate:
        raise ValueError("Candidate not found.")
    punch = (punchline or candidate.get("punchline") or "").strip()
    character = (character_id or candidate.get("character_id") or "gary").strip().lower()
    store.save_candidate({**candidate, "punchline": punch, "character_id": character, "status": "approved"})
    drop = store.save_drop(
        {
            "episode_id": candidate["episode_id"],
            "candidate_id": candidate_id,
            "punchline": punch,
            "character_id": character,
            "pose_id": "portrait",
            "status": "approved",
        }
    )
    blanks = store.list_blanks(enabled_only=True)
    name = character.title()
    for blank in blanks:
        store.save_drop_product(
            {
                "drop_id": drop["id"],
                "blank_id": blank["id"],
                "title": f"{name}'s '{punch}' {blank['label']}",
                "retail_price_usd": blank.get("retail_price_usd") or 0,
                "status": "pending",
            }
        )
    return store.get_drop(drop["id"]) or drop


def reject_candidate(candidate_id: str) -> None:
    candidate = store.get_candidate(candidate_id)
    if not candidate:
        raise ValueError("Candidate not found.")
    store.save_candidate({**candidate, "status": "rejected"})


def design_drop(drop_id: str, *, blank_ids: Optional[List[str]] = None, pose_id: str = "") -> Dict[str, Any]:
    drop = store.get_drop(drop_id)
    if not drop:
        raise ValueError("Drop not found.")
    ep = state_manager.episodes.get(drop["episode_id"])
    if ep is None:
        raise ValueError("Episode not found for this Drop.")
    if pose_id:
        drop = store.save_drop({**drop, "pose_id": pose_id})
    selected = set(blank_ids or [])
    blanks = {b["id"]: b for b in store.list_blanks()}
    products = store.list_drop_products(drop_id)
    if selected:
        keep = []
        for product in products:
            if product.get("blank_id") in selected:
                keep.append(product)
            else:
                store.save_drop_product({**product, "status": "skipped"})
        existing_blanks = {p.get("blank_id") for p in keep}
        for blank_id in selected:
            if blank_id in existing_blanks or blank_id not in blanks:
                continue
            blank = blanks[blank_id]
            keep.append(
                store.save_drop_product(
                    {
                        "drop_id": drop_id,
                        "blank_id": blank_id,
                        "title": f"{str(drop.get('character_id') or '').title()}'s '{drop.get('punchline')}' {blank['label']}",
                        "retail_price_usd": blank.get("retail_price_usd") or 0,
                        "status": "pending",
                    }
                )
            )
        products = keep
    folder, rel = drop_dir(ep, drop_id)
    for product in products:
        if product.get("status") == "skipped":
            continue
        blank = blanks.get(product.get("blank_id") or "") or {}
        print_name = f"{product['blank_id']}_print.png"
        mock_name = f"{product['blank_id']}_mockup.png"
        print_path = os.path.join(folder, print_name)
        mock_path = os.path.join(folder, mock_name)
        compose_print_file(
            punchline=str(drop.get("punchline") or ""),
            character_id=str(drop.get("character_id") or "gary"),
            pose_id=str(drop.get("pose_id") or "portrait"),
            width=int(blank.get("print_width") or 4500),
            height=int(blank.get("print_height") or 5400),
            out_path=print_path,
        )
        compose_mockup(print_path, mock_path, blank.get("label") or product.get("title") or "Drop")
        store.save_drop_product(
            {
                **product,
                "print_file_url": public_merch_url(f"{rel}/{print_name}"),
                "mockup_url": public_merch_url(f"{rel}/{mock_name}"),
                "status": "designed",
                "error_message": "",
            }
        )
    return store.save_drop({**drop, "status": "designed", "error_message": ""})


def _collection_handles(drop: Dict[str, Any], product: Dict[str, Any], blank: Dict[str, Any]) -> List[str]:
    handles = []
    character = str(drop.get("character_id") or "").strip().lower()
    if character:
        handles.append(character)
    handles.append("episode-drops")
    price = float(product.get("retail_price_usd") or blank.get("retail_price_usd") or 0)
    if blank.get("collection_under_15") or price <= 15:
        handles.append("under-15")
    return handles


def _publish_one(drop: Dict[str, Any], product: Dict[str, Any], blank: Dict[str, Any]) -> Dict[str, Any]:
    if not blank.get("printify_blueprint_id") or not blank.get("printify_provider_id") or not blank.get("variant_ids"):
        raise PrintifyError(
            f"{blank.get('label') or product.get('blank_id')} is missing Printify blueprint, provider, or variant IDs."
        )
    print_path = abspath_from_public(str(product.get("print_file_url") or ""))
    if not os.path.isfile(print_path):
        raise PrintifyError("Print file is missing. Design the Drop first.")
    uploaded = upload_image(print_path, os.path.basename(print_path))
    created = create_product(
        title=str(product.get("title") or drop.get("punchline") or "Crash Out Drop"),
        description=(
            f"Official Crash Out drop. {drop.get('punchline')}. "
            f"Character: {str(drop.get('character_id') or '').title()}."
        ),
        blueprint_id=int(blank["printify_blueprint_id"]),
        provider_id=int(blank["printify_provider_id"]),
        variant_ids=list(blank.get("variant_ids") or []),
        image_id=str(uploaded.get("id")),
        price_cents=int(round(float(product.get("retail_price_usd") or 0) * 100)),
        tags=["crash-out", str(drop.get("character_id") or ""), "episode-drop"],
    )
    printify_id = str(created.get("id") or "")
    if not printify_id:
        raise PrintifyError("Printify did not return a product id.")
    publish_product(printify_id)
    published = wait_for_shopify_product(printify_id)
    external = published.get("external") or {}
    shopify_numeric = str(external.get("id") or "")
    shopify_url = ""
    handle = str(external.get("handle") or "")
    images = published.get("images") or []
    mockup = ""
    if images and isinstance(images[0], dict):
        mockup = str(images[0].get("src") or "")
    if shopify_numeric and shopify_configured():
        gid = gid_from_numeric(shopify_numeric)
        try:
            add_product_to_collections(gid, _collection_handles(drop, product, blank))
            set_product_metafields(
                gid,
                {
                    "character_id": str(drop.get("character_id") or ""),
                    "episode_id": str(drop.get("episode_id") or ""),
                    "drop_id": str(drop.get("id") or ""),
                    "punchline": str(drop.get("punchline") or ""),
                },
            )
            details = product_details(gid)
            handle = str(details.get("handle") or handle)
            shopify_url = str(details.get("onlineStoreUrl") or "")
        except ShopifyError as exc:
            logger.warning("Shopify writeback failed for %s: %s", shopify_numeric, exc)
    if not shopify_url:
        domain = store.get_connections().get("shopify_store_domain") or ""
        if domain and handle:
            shopify_url = f"https://{domain.strip('/')}/products/{handle}"
        elif shopify_numeric:
            shop = store.get_connections().get("shopify_shop") or ""
            shopify_url = f"https://{shop}.myshopify.com/admin/products/{shopify_numeric}"
    status = "live" if shopify_numeric or printify_id else "failed"
    return store.save_drop_product(
        {
            **product,
            "printify_image_id": str(uploaded.get("id") or ""),
            "printify_product_id": printify_id,
            "shopify_product_id": shopify_numeric,
            "shopify_handle": handle,
            "shopify_url": shopify_url,
            "mockup_url": mockup or product.get("mockup_url") or "",
            "status": status,
            "error_message": "" if shopify_numeric else "Published to Printify; Shopify product ID is still pending.",
        }
    )


def publish_drop(drop_id: str) -> Dict[str, Any]:
    drop = store.get_drop(drop_id)
    if not drop:
        raise ValueError("Drop not found.")
    if drop.get("status") not in {"designed", "failed", "live"}:
        raise ValueError("Design and sign off the Drop before publishing.")
    if not printify_configured():
        store.save_drop({**drop, "status": "designed", "error_message": "Printify is not connected."})
        raise PrintifyError("Printify is not connected. Add credentials in Settings.")
    store.save_drop({**drop, "status": "syncing", "error_message": ""})
    blanks = {b["id"]: b for b in store.list_blanks()}
    products = [p for p in store.list_drop_products(drop_id) if p.get("status") != "skipped"]
    errors = []
    for product in products:
        if product.get("status") == "live" and product.get("printify_product_id"):
            continue
        blank = blanks.get(product.get("blank_id") or "") or {}
        try:
            _publish_one(drop, product, blank)
        except Exception as exc:
            logger.exception("Drop product publish failed")
            errors.append(f"{product.get('title')}: {exc}")
            store.save_drop_product({**product, "status": "failed", "error_message": str(exc)})
    refreshed = store.list_drop_products(drop_id)
    live = [p for p in refreshed if p.get("status") == "live"]
    active = [p for p in refreshed if p.get("status") != "skipped"]
    if active and len(live) == len(active):
        status = "live"
        message = ""
    elif live:
        status = "failed"
        message = "; ".join(errors) or "Some products did not publish."
    else:
        status = "failed"
        message = "; ".join(errors) or "Publish failed."
    saved = store.save_drop({**drop, "status": status, "error_message": message})
    ep = state_manager.episodes.get(drop["episode_id"])
    if ep is not None:
        first = next((p for p in live if p.get("shopify_url")), None)
        ep.merch_punchline = drop.get("punchline") or ep.merch_punchline
        ep.merch_listing = {
            "product_title": (first or {}).get("title") or drop.get("punchline"),
            "retail_price_usd": (first or {}).get("retail_price_usd") or 0,
            "product_type": "Drop",
            "mockup_preview_url": (first or {}).get("mockup_url") or "",
            "store_permalink": (first or {}).get("shopify_url") or "",
            "drop_id": drop_id,
            "print_provider": "Printify",
        }
        if first and first.get("mockup_url"):
            ep.merch_mockup_url = first.get("mockup_url")
        state_manager.save()
    return saved


def start_publish_job(drop_id: str) -> Dict[str, Any]:
    with _jobs_lock:
        current = _JOBS.get(drop_id) or {}
        if current.get("status") == "running":
            return dict(current)
        _JOBS[drop_id] = {"status": "running", "message": "Publishing Drop…", "error": ""}

    def _run() -> None:
        try:
            result = publish_drop(drop_id)
            with _jobs_lock:
                _JOBS[drop_id] = {
                    "status": result.get("status") or "live",
                    "message": result.get("error_message") or "Drop publish finished.",
                    "error": result.get("error_message") or "",
                }
        except Exception as exc:
            with _jobs_lock:
                _JOBS[drop_id] = {"status": "failed", "message": str(exc), "error": str(exc)}

    threading.Thread(target=_run, daemon=True).start()
    return job_status(drop_id)


def job_status(drop_id: str) -> Dict[str, Any]:
    with _jobs_lock:
        return dict(_JOBS.get(drop_id) or {"status": "idle", "message": "", "error": ""})
