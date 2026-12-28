"""Drop design, Printify publish, and Shopify writeback."""
from __future__ import annotations

import html
import logging
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image

from app.merch import catalog, composer, designer, media, store
from app.merch.punchline import character_for_line, episode_punchline
from app.merch import printify_client as printify
from app.merch.printify_client import PrintifyError, configured as printify_configured
from app.merch.shopify_client import ShopifyError, configured as shopify_configured
from app.merch.shopify_client import (
    add_product_to_collections,
    collection_tag,
    gid_from_numeric,
    product_details,
    set_product_metafields,
    test_connection as shopify_test,
)
from app.state import state_manager
from app.studio.episode_info import public_title

logger = logging.getLogger("app.merch.pipeline")

# "designed" waits for approval; "ready" is approved.
PUBLISHABLE = {"ready", "failed", "pending_sync"}

_jobs_lock = threading.Lock()
_episode_lock = threading.Lock()
_JOBS: Dict[str, Dict[str, Any]] = {}

# The cap fields only hold images made before one design served every product.
_DESIGN_FIELDS = ("design_url", "design_preview_url", "cap_design_url", "cap_preview_url")


def connect_stores(payload: Dict[str, Any]) -> Dict[str, Any]:
    store.save_connections(payload)
    errors = []
    shop_name = ""
    shopify_ok = False
    printify_ok = False
    try:
        if shopify_configured():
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
        if printify_configured():
            printify.test_connection()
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


def stores_ready() -> bool:
    conn = store.get_connections()
    return bool(conn.get("shopify_connected") and conn.get("printify_connected")
                and printify_configured() and shopify_configured())


def _product_title(drop: Dict[str, Any], blank: Dict[str, Any]) -> str:
    name = str(drop.get("character_id") or "").title()
    return f"{name}'s '{drop.get('punchline')}' {blank.get('label') or 'Merch'}"[:255]


def _in_printify(drop: Dict[str, Any]) -> bool:
    return any(p.get("printify_product_id") for p in drop.get("products") or [])


def episode_drop(episode_id: str) -> Optional[Dict[str, Any]]:
    """The episode's merch drop, ignoring ones rejected under the old review flow."""
    for row in store.list_drops(episode_id):
        if row.get("status") != "rejected":
            return store.get_drop(str(row["id"]))
    return None


def _character_for(ep: Any, punch: str) -> str:
    character = character_for_line(ep, punch) or "gary"
    return character if composer.pose_path(character) else "gary"


def create_drop(ep: Any) -> Dict[str, Any]:
    punch = episode_punchline(ep)
    drop = store.save_drop(
        {
            "episode_id": ep.id,
            "punchline": punch,
            "character_id": _character_for(ep, punch),
            "pose_id": "ai",
            "status": "approved",
        }
    )
    for blank in store.list_blanks(enabled_only=True):
        store.save_drop_product(
            {
                "drop_id": drop["id"],
                "blank_id": blank["id"],
                "title": _product_title(drop, blank),
                "retail_price_usd": blank.get("retail_price_usd") or 0,
                "status": "pending",
            }
        )
    return store.get_drop(drop["id"]) or drop


# ------------------------------------------------------------------ jobs

def job_status(drop_id: str) -> Dict[str, Any]:
    with _jobs_lock:
        return dict(_JOBS.get(drop_id) or {"status": "idle", "message": "", "error": ""})


def _progress(drop_id: str, message: str) -> None:
    with _jobs_lock:
        if (_JOBS.get(drop_id) or {}).get("status") == "running":
            _JOBS[drop_id]["message"] = message


def _start_job(drop_id: str, message: str, work: Callable[[], Dict[str, Any]],
               before: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    with _jobs_lock:
        current = _JOBS.get(drop_id) or {}
        if current.get("status") == "running":
            return dict(current)
        _JOBS[drop_id] = {"status": "running", "message": message, "error": ""}
    try:
        if before:
            before()
    except Exception:
        with _jobs_lock:
            _JOBS.pop(drop_id, None)
        raise

    def _run() -> None:
        try:
            result = work()
            done = {
                "status": result.get("status") or "done",
                "message": result.get("error_message") or "Finished.",
                "error": result.get("error_message") or "",
            }
        except Exception as exc:
            logger.exception("Merch job for %s failed", drop_id)
            done = {"status": "failed", "message": str(exc), "error": str(exc)}
        with _jobs_lock:
            _JOBS[drop_id] = done

    threading.Thread(target=_run, daemon=True, name=f"merch-{drop_id}").start()
    return job_status(drop_id)


def recover_interrupted(drop: Dict[str, Any]) -> Dict[str, Any]:
    """A busy status with no running job means the server restarted midway."""
    status = drop.get("status")
    if status not in ("designing", "syncing") or job_status(drop["id"])["status"] == "running":
        return drop
    if status == "designing":
        return store.save_drop({**drop, "status": "design_failed",
                                "error_message": "Design generation was interrupted. Generate it again."})
    return store.save_drop({**drop, "status": "failed",
                            "error_message": "Publishing was interrupted. Retry to continue."})


def _editable_drop(drop_id: str) -> Dict[str, Any]:
    drop = store.get_drop(drop_id)
    if not drop:
        raise ValueError("Drop not found.")
    if job_status(drop_id)["status"] == "running":
        raise ValueError("This Drop is busy. Wait for it to finish.")
    if _in_printify(drop):
        raise ValueError("This Drop is already in Printify and can no longer be redesigned.")
    return drop


def _episode(drop: Dict[str, Any]) -> Any:
    ep = state_manager.episodes.get(drop["episode_id"])
    if ep is None:
        raise ValueError("Episode not found for this Drop.")
    return ep


# ---------------------------------------------------------------- design

def _select_products(drop: Dict[str, Any], blank_ids: List[str]) -> None:
    blanks = {b["id"]: b for b in store.list_blanks(enabled_only=True)}
    wanted = [b for b in blanks if b in set(blank_ids)]
    if not wanted:
        raise ValueError("Choose at least one enabled product.")
    existing = {p.get("blank_id"): p for p in store.list_drop_products(drop["id"])}
    for blank_id, product in existing.items():
        if blank_id not in wanted and product.get("status") != "skipped":
            store.save_drop_product({**product, "status": "skipped"})
    for blank_id in wanted:
        blank = blanks[blank_id]
        product = existing.get(blank_id) or {"drop_id": drop["id"], "blank_id": blank_id, "status": "pending"}
        store.save_drop_product({
            **product,
            "title": _product_title(drop, blank),
            "retail_price_usd": blank.get("retail_price_usd") or 0,
            "status": "pending" if product.get("status") == "skipped" else product.get("status"),
        })


def _active_blank_ids(drop: Dict[str, Any]) -> List[str]:
    enabled = [b["id"] for b in store.list_blanks(enabled_only=True)]
    active = [p.get("blank_id") for p in drop.get("products") or [] if p.get("status") != "skipped"]
    return [b for b in active if b in enabled] or enabled


def _store_design(drop_id: str, art: Image.Image) -> Dict[str, str]:
    url = media.save(drop_id, "main-design", composer.encode(art), "png")
    try:
        small = media.save(drop_id, "main-preview", composer.encode(composer.preview(art), "webp"), "webp")
    except Exception:
        media.delete(url)
        raise
    return {"design_url": url, "design_preview_url": small, "cap_design_url": "", "cap_preview_url": ""}


def _build_products(drop: Dict[str, Any]) -> None:
    """Point every active product at the one print file."""
    blanks = {b["id"] for b in store.list_blanks()}
    url = drop.get("design_url") or ""
    preview = drop.get("design_preview_url") or url
    for product in store.list_drop_products(drop["id"]):
        if product.get("status") == "skipped" or product.get("blank_id") not in blanks:
            continue
        old = product.get("mockup_url") or ""
        store.save_drop_product({
            **product,
            "print_file_url": url,
            "mockup_url": preview,
            "printify_image_id": "",
            "status": "designed",
            "error_message": "",
        })
        # Only older per-product previews are separate files.
        if "-mockup-" in old:
            media.delete(old)


def design_drop(drop_id: str) -> Dict[str, Any]:
    drop = store.get_drop(drop_id)
    if not drop:
        raise ValueError("Drop not found.")
    ep = _episode(drop)
    previous = dict(drop)
    drop = store.save_drop({**drop, "status": "designing", "error_message": ""})
    updates: Dict[str, str] = {}
    try:
        punch, character = str(drop.get("punchline") or ""), str(drop.get("character_id") or "gary")
        _progress(drop_id, "Creating the merch image…")
        art, source, note = designer.generate(ep, punch, character)
        updates = _store_design(drop_id, art)
        updated = {**drop, **updates}
        _build_products(updated)
    except Exception as exc:
        logger.exception("Merch design for %s failed", drop_id)
        for url in updates.values():
            media.delete(url)
        if updates and previous.get("design_url"):
            # Products may already point at the new design; put the old one back.
            try:
                _build_products(previous)
            except Exception:
                logger.warning("Could not restore products for %s", drop_id, exc_info=True)
        elif updates:
            for product in store.list_drop_products(drop_id):
                if product.get("print_file_url") == updates["design_url"]:
                    store.save_drop_product({**product, "print_file_url": "", "mockup_url": "", "status": "pending"})
        return store.save_drop({**previous, "status": "design_failed", "error_message": str(exc)[:500]})
    saved = store.save_drop({
        **updated,
        "design_source": source,
        "design_note": note,
        "status": "designed",
        "error_message": "",
    })
    ep.merch_mockup_url = saved.get("design_preview_url") or saved.get("design_url")
    if isinstance(getattr(ep, "merch_listing", None), dict):
        ep.merch_listing = {**ep.merch_listing, "mockup_preview_url": ep.merch_mockup_url}
    try:
        state_manager.save()
    except Exception:
        logger.warning("Could not save the merch image on %s", drop["episode_id"], exc_info=True)
    for key in _DESIGN_FIELDS:
        media.delete(previous.get(key) or "")
    return saved


def _queue_design(drop: Dict[str, Any]) -> Dict[str, Any]:
    drop_id = drop["id"]
    return _start_job(
        drop_id,
        "Starting the merch image…",
        lambda: design_drop(drop_id),
        before=lambda: store.save_drop({**drop, "status": "designing", "error_message": ""}),
    )


def start_design_job(drop_id: str, *, punchline: str = "", character_id: str = "") -> Dict[str, Any]:
    drop = _editable_drop(drop_id)
    _episode(drop)
    punch = (punchline or "").strip()[:120]
    stale: List[str] = []
    if punch and punch != drop.get("punchline"):
        # The old artwork shows the old line, so it cannot be kept.
        stale = [drop.get(key) or "" for key in _DESIGN_FIELDS]
        drop = {**drop, "punchline": punch, "character_id": character_id or drop.get("character_id"),
                **{key: "" for key in _DESIGN_FIELDS}}
    _select_products(drop, _active_blank_ids(drop))
    if stale:
        for product in store.list_drop_products(drop_id):
            if "-mockup-" in (product.get("mockup_url") or ""):
                stale.append(product["mockup_url"])
            store.save_drop_product({
                **product, "print_file_url": "", "mockup_url": "", "printify_image_id": "",
                "status": "skipped" if product.get("status") == "skipped" else "pending",
            })
    job = _queue_design(drop)
    for url in stale:
        media.delete(url)
    return job


def ensure_episode_design(ep: Any) -> Optional[Dict[str, Any]]:
    """Create the episode's merch image in the background unless a current one exists."""
    with _episode_lock:
        punch = episode_punchline(ep)
        drop = episode_drop(ep.id)
        if drop is None:
            drop = create_drop(ep)
        else:
            drop = recover_interrupted(drop)
            current = drop.get("punchline") == punch and drop.get("design_url")
            if (job_status(drop["id"])["status"] == "running" or _in_printify(drop)
                    or (current and drop.get("status") != "design_failed")):
                preview = drop.get("design_preview_url") or drop.get("design_url")
                if preview and not getattr(ep, "merch_mockup_url", ""):
                    ep.merch_mockup_url = preview
                    state_manager.save()
                return drop
        start_design_job(drop["id"], punchline=punch, character_id=_character_for(ep, punch))
        return store.get_drop(drop["id"])


def approve_episode_design(ep: Any) -> Dict[str, Any]:
    drop = episode_drop(ep.id)
    if drop is None or not drop.get("design_url"):
        raise ValueError("The merch image is not ready yet.")
    if job_status(drop["id"])["status"] == "running":
        raise ValueError("The merch image is still being created.")
    if drop.get("status") == "ready":
        return drop
    if drop.get("status") != "designed":
        raise ValueError("This merch image cannot be approved.")
    return store.save_drop({**drop, "status": "ready", "error_message": ""})


def episode_design_view(ep: Any) -> Dict[str, Any]:
    """What the Publishing step shows about the episode's merch image."""
    punch = episode_punchline(ep)
    drop = episode_drop(ep.id)
    if drop is None:
        return {"status": "none", "status_label": store.status_label("none"), "punchline": punch,
                "designs": [], "urls": [], "busy": False, "action": "Create merch image"}
    drop = recover_interrupted(drop)
    job = job_status(drop["id"])
    busy = job["status"] == "running"
    status = drop.get("status") or "none"
    designs = []
    if drop.get("design_url"):
        designs.append({"url": drop["design_url"], "preview": drop.get("design_preview_url") or drop["design_url"]})
    action = ""
    if not busy and not _in_printify(drop):
        if status == "design_failed":
            action = "Try again"
        elif not designs:
            action = "Create merch image"
    products = [p for p in drop.get("products") or [] if p.get("status") != "skipped"]
    can_retry_store = (not busy and status in ("failed", "pending_sync") and stores_ready())
    return {
        "id": drop["id"],
        "status": status,
        "status_label": store.status_label(status),
        "punchline": drop.get("punchline") or punch,
        "can_approve": not busy and status == "designed" and bool(designs),
        "approved": status in ("ready", "syncing", "pending_sync", "live", "failed"),
        "designs": designs,
        "urls": [p["shopify_url"] for p in products if p.get("shopify_url")],
        "busy": busy,
        "progress": (job.get("message") or "") if busy else "",
        "error": "" if busy else drop.get("error_message") or "",
        "note": "" if busy else drop.get("design_note") or "",
        "action": action,
        "can_retry_store": can_retry_store,
    }


# --------------------------------------------------------------- publish

def _collection_handles(drop: Dict[str, Any], product: Dict[str, Any], blank: Dict[str, Any]) -> List[str]:
    handles = []
    character = str(drop.get("character_id") or "").strip().lower()
    if character:
        handles.append(character)
    handles.append("episode-drops")
    price = float(product.get("retail_price_usd") or blank.get("retail_price_usd") or 0)
    if blank.get("collection_under_15") or 0 < price <= 15:
        handles.append("under-15")
    return handles


def _upload_for(product: Dict[str, Any], uploads: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    url = str(product.get("print_file_url") or "")
    if not url:
        raise PrintifyError("Print file is missing. Design the Drop first.")
    if url in uploads:
        return uploads[url]
    signed = media.signed_url(url, expires_in=3600)
    name = media.file_name(url)
    info = printify.upload_image(name, url=signed) if signed else printify.upload_image(name, data=media.read(url))
    uploads[url] = info
    return info


def _shopify_link(external: Dict[str, Any]) -> Tuple[str, str]:
    """(handle, public URL) from Printify's external reference."""
    raw = str(external.get("handle") or "").strip()
    if raw.startswith(("http://", "https://")):
        return raw.rstrip("/").rsplit("/", 1)[-1], raw
    handle = raw.rstrip("/").rsplit("/", 1)[-1]
    conn = store.get_connections()
    domain = (conn.get("shopify_store_domain") or "").strip().strip("/")
    if not domain and conn.get("shopify_shop"):
        domain = f"{conn['shopify_shop']}.myshopify.com"
    domain = domain.replace("https://", "").replace("http://", "")
    return handle, (f"https://{domain}/products/{handle}" if domain and handle else "")


def _mockup_from(product_info: Dict[str, Any]) -> str:
    images = [i for i in product_info.get("images") or [] if isinstance(i, dict) and i.get("src")]
    chosen = next((i for i in images if i.get("is_default")), images[0] if images else {})
    return str(chosen.get("src") or "")


def _publish_one(drop: Dict[str, Any], product: Dict[str, Any], blank: Dict[str, Any],
                 uploads: Dict[str, Dict[str, Any]], *, recheck: bool = False) -> Dict[str, Any]:
    handles = _collection_handles(drop, product, blank)
    printify_id = str(product.get("printify_product_id") or "")
    if not printify_id:
        if recheck:
            return product
        if not blank.get("printify_blueprint_id") or not blank.get("printify_provider_id") or not blank.get("variant_ids"):
            raise PrintifyError(f"{blank.get('label') or product.get('blank_id')} is not matched to a Printify product yet.")
        price = float(product.get("retail_price_usd") or blank.get("retail_price_usd") or 0)
        if price <= 0:
            raise PrintifyError("Set a retail price above $0.")
        info = _upload_for(product, uploads)
        product = store.save_drop_product({**product, "printify_image_id": str(info["id"])})
        area_w, area_h = int(blank.get("print_width") or 4500), int(blank.get("print_height") or 5400)
        wrap = str(blank.get("product_type") or "").lower() == "drinkware" and area_w > area_h * 1.5
        ep = state_manager.episodes.get(drop["episode_id"])
        episode = f" From the episode “{html.escape(public_title(ep))}”." if ep is not None else ""
        created = printify.create_product(
            title=str(product.get("title") or drop.get("punchline") or "Crash Out Drop"),
            description=f"<p>Official Crash Out merch: “{html.escape(str(drop.get('punchline') or ''))}”.{episode}</p>",
            blueprint_id=int(blank["printify_blueprint_id"]),
            provider_id=int(blank["printify_provider_id"]),
            variant_ids=list(blank.get("variant_ids") or []),
            images=printify.placements(str(info["id"]), info.get("width"), info.get("height"),
                                       area_w, area_h, wrap=wrap),
            position=blank.get("print_position") or "front",
            price_cents=int(round(price * 100)),
            tags=["crash-out", str(drop.get("character_id") or ""), *(collection_tag(h) for h in handles)],
        )
        printify_id = str(created.get("id") or "")
        if not printify_id:
            raise PrintifyError("Printify did not return a product id.")
        product = store.save_drop_product({**product, "printify_product_id": printify_id})
        current = created
    else:
        current = printify.get_product(printify_id)

    if not (current.get("external") or {}).get("id"):
        if recheck:
            published = current
        else:
            if not current.get("is_locked"):
                printify.publish_product(printify_id)
            product = store.save_drop_product({**product, "status": "pending_sync", "error_message": ""})
            published = printify.wait_for_shopify_product(printify_id)
    else:
        published = current

    external = published.get("external") or {}
    shopify_numeric = str(external.get("id") or "")
    mockup = _mockup_from(published) or _mockup_from(current)
    old_mockup = product.get("mockup_url") or ""
    if mockup and mockup != old_mockup:
        product = {**product, "mockup_url": mockup}
        if "-mockup-" in old_mockup:
            media.delete(old_mockup)
    if not shopify_numeric:
        return store.save_drop_product({
            **product,
            "status": "pending_sync",
            "error_message": "Sent to Printify. Shopify has not confirmed the product yet.",
        })

    handle, shopify_url = _shopify_link(external)
    warning = ""
    if shopify_configured():
        gid = gid_from_numeric(shopify_numeric)
        try:
            add_product_to_collections(gid, handles)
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
            shopify_url = str(details.get("onlineStoreUrl") or "") or _shopify_link({"handle": handle})[1] or shopify_url
        except ShopifyError as exc:
            logger.warning("Shopify writeback failed for %s: %s", shopify_numeric, exc)
            warning = f"Live, but Shopify details were not updated: {exc}"[:300]
    return store.save_drop_product(
        {
            **product,
            "shopify_product_id": shopify_numeric,
            "shopify_handle": handle,
            "shopify_url": shopify_url,
            "status": "live",
            "error_message": warning,
        }
    )


def publish_drop(drop_id: str, *, recheck: bool = False) -> Dict[str, Any]:
    drop = store.get_drop(drop_id)
    if not drop:
        raise ValueError("Drop not found.")
    if drop.get("status") not in PUBLISHABLE or not drop.get("design_url"):
        raise ValueError("Approve the merch image first.")
    if not printify_configured():
        store.save_drop({**drop, "error_message": "Printify is not connected."})
        raise PrintifyError("Printify is not connected. Add credentials in Settings.")
    store.save_drop({**drop, "status": "syncing", "error_message": ""})
    blanks = {b["id"]: b for b in store.list_blanks()}
    products = [p for p in store.list_drop_products(drop_id) if p.get("status") != "skipped"]
    if not recheck:
        for index, product in enumerate(products):
            if not product.get("printify_product_id") and product.get("print_file_url") != drop["design_url"]:
                product = products[index] = store.save_drop_product({
                    **product,
                    "print_file_url": drop["design_url"],
                    "mockup_url": drop.get("design_preview_url") or drop["design_url"],
                    "printify_image_id": "",
                })
            blank = blanks.get(product.get("blank_id") or "")
            if blank and not blank.get("variant_ids") and not product.get("printify_product_id"):
                _progress(drop_id, f"Finding {blank.get('label') or 'the product'} in Printify…")
                try:
                    matched, detail = catalog.auto_match(blank)
                    if not matched:
                        logger.warning("Printify match failed for %s: %s", blank["id"], detail)
                except Exception:
                    logger.warning("Printify match failed for %s", blank["id"], exc_info=True)
        blanks = {b["id"]: b for b in store.list_blanks()}
    uploads: Dict[str, Dict[str, Any]] = {}
    for product in products:
        if product.get("printify_image_id") and product.get("print_file_url") not in uploads:
            try:
                uploads[product["print_file_url"]] = printify.get_upload(str(product["printify_image_id"]))
            except PrintifyError:
                logger.warning("Could not reuse Printify image %s", product["printify_image_id"])
    errors = []
    for index, product in enumerate(products, 1):
        if product.get("status") == "live":
            continue
        _progress(drop_id, f"{'Checking' if recheck else 'Publishing'} product {index} of {len(products)}…")
        blank = blanks.get(product.get("blank_id") or "") or {}
        try:
            _publish_one(drop, product, blank, uploads, recheck=recheck)
        except Exception as exc:
            logger.exception("Drop product publish failed")
            errors.append(f"{product.get('title')}: {exc}")
            # Reload so IDs saved before the failure are kept for the retry.
            latest = next((p for p in store.list_drop_products(drop_id) if p.get("id") == product.get("id")), product)
            store.save_drop_product({**latest, "status": "failed", "error_message": str(exc)[:500]})

    active = [p for p in store.list_drop_products(drop_id) if p.get("status") != "skipped"]
    live = [p for p in active if p.get("status") == "live"]
    if active and len(live) == len(active):
        status, message = "live", ""
    elif errors or any(p.get("status") == "failed" for p in active):
        status, message = "failed", "; ".join(errors) or "Some products did not publish."
    elif any(p.get("status") == "pending_sync" for p in active):
        status, message = "pending_sync", ""
    else:
        status, message = "failed", "Publish did not finish."
    saved = store.save_drop({**drop, "status": status, "error_message": message[:1000]})
    store.invalidate_live_products()

    ep = state_manager.episodes.get(drop["episode_id"])
    live.sort(key=lambda p: (blanks.get(p.get("blank_id")) or {}).get("sort_order", 99))
    first = next((p for p in live if p.get("shopify_url")), None)
    if ep is not None and first:
        ep.merch_punchline = drop.get("punchline") or ep.merch_punchline
        ep.merch_listing = {
            "product_title": first.get("title") or drop.get("punchline"),
            "retail_price_usd": float(first.get("retail_price_usd") or 0),
            "product_type": (blanks.get(first.get("blank_id")) or {}).get("label") or "Merch",
            "mockup_preview_url": first.get("mockup_url") or "",
            "store_permalink": first.get("shopify_url") or "",
            "drop_id": drop_id,
            "print_provider": "Printify",
        }
        if first.get("mockup_url"):
            ep.merch_mockup_url = first.get("mockup_url")
        state_manager.save()
    return saved


def start_publish_job(drop_id: str, *, recheck: bool = False) -> Dict[str, Any]:
    return _start_job(drop_id, "Checking Shopify…" if recheck else "Sending to Printify and Shopify…",
                      lambda: publish_drop(drop_id, recheck=recheck))


def publish_episode_design(ep: Any) -> bool:
    """Send the episode's merch image to the stores once they are connected."""
    if not stores_ready():
        return False
    drop = episode_drop(ep.id)
    if drop is None:
        return False
    drop = recover_interrupted(drop)
    drop_id = drop["id"]
    if job_status(drop_id)["status"] == "running":
        return False
    if drop.get("status") not in PUBLISHABLE or not drop.get("design_url"):
        return False
    start_publish_job(drop_id, recheck=drop.get("status") == "pending_sync")
    return True
