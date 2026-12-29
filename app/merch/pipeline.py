"""Drop design, Printify publish, and Shopify writeback."""
from __future__ import annotations

import html
import io
import logging
import os
import re
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from PIL import Image

from app.merch import catalog, composer, design_options, designer, media, network, store, suggestions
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

# designed -> creating -> preview -> ready (approved) -> syncing -> live.
PUBLISHABLE = {"ready", "failed", "pending_sync"}
MAX_PRODUCTS = 10

_jobs_lock = threading.Lock()
_episode_lock = threading.Lock()
_JOBS: Dict[str, Dict[str, Any]] = {}
# Printify products whose previews were already refreshed this run.
_REFRESHED: set = set()
_PENDING_MESSAGE = "Sent to Printify. Shopify has not confirmed the product yet."
_VARIANT_RETRY = "Product changes were not sent to Shopify"
_PRINT_RETRY = "The new print was not sent to Shopify"
_RENAME_RETRY = "The new print and title were not sent to Shopify"
_RETRIES = (_VARIANT_RETRY, _PRINT_RETRY, _RENAME_RETRY)

# The cap fields only hold images made before one design served every product.
_DESIGN_FIELDS = ("design_url", "design_preview_url", "cap_design_url", "cap_preview_url")


def connect_stores(payload: Dict[str, Any]) -> Dict[str, Any]:
    payload = dict(payload)
    store.save_connections(payload)
    errors = []
    shop_name = ""
    shopify_ok = False
    printify_ok = False
    try:
        # Optional: Printify publishes to its connected Shopify store on its own.
        if shopify_configured():
            info = shopify_test()
            shopify_ok = True
            shop_name = info.get("name") or ""
            if info.get("store_domain") and not payload.get("shopify_store_domain"):
                payload["shopify_store_domain"] = info["store_domain"]
        elif payload.get("shopify_client_id") or payload.get("shopify_client_secret"):
            errors.append("Shopify credentials are incomplete.")
    except Exception as exc:
        errors.append(f"Shopify: {exc}")
    try:
        creds = store.get_connections(include_secrets=True)
        if not creds.get("printify_token"):
            raise PrintifyError("Enter a Printify token.")
        shops = [s for s in printify.list_shops() if str(s.get("sales_channel") or "").lower() == "shopify"]
        if not shops:
            raise PrintifyError("No Shopify-linked shop was found on this Printify account.")
        saved_shop = str(creds.get("printify_shop_id") or "")
        shop = next((s for s in shops if str(s.get("id")) == saved_shop), shops[0])
        payload["printify_shop_id"] = str(shop["id"])
        store.save_connections({"printify_shop_id": payload["printify_shop_id"]})
        info = printify.test_connection()
        printify_ok = True
        shop_name = shop_name or info.get("title") or ""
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

        set_shopify_connected(printify_ok)
    except Exception:
        pass
    if errors:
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
    conn = store.get_connections(include_secrets=True)
    return bool(conn.get("printify_connected") and conn.get("printify_token") and conn.get("printify_shop_id"))


def _product_title(drop: Dict[str, Any], blank: Dict[str, Any]) -> str:
    character = str(drop.get("character_id") or "")
    label = blank.get("label") or "Merch"
    if not drop.get("punchline"):
        who = "Crash Out Cast" if character == design_options.ALL_CHARACTERS else f"{character.title()} Crash Out"
        return f"{who} {label}"[:255]
    owner = "Crash Out" if character in (design_options.NO_CHARACTER, design_options.ALL_CHARACTERS) \
        else f"{character.title()}'s"
    return f"{owner} '{drop.get('punchline')}' {label}"[:255]


def _art_title(drop: Dict[str, Any]) -> str:
    character = str(drop.get("character_id") or "")
    return "Cast design" if character == design_options.ALL_CHARACTERS else f"{character.title()} design"


def _featured(drop: Dict[str, Any]) -> List[str]:
    """Characters shown in the design."""
    character = str(drop.get("character_id") or "").strip().lower()
    if character == design_options.NO_CHARACTER:
        return []
    if character == design_options.ALL_CHARACTERS:
        return [cid for cid, _, _ in composer.cast()[:composer.MAX_CAST]]
    return [character] if character else []


def _published(drop: Dict[str, Any]) -> bool:
    """True once a product is going to Shopify. Drafts in Printify can still be edited."""
    if (drop.get("status") or "") in ("syncing", "pending_sync", "live"):
        return True
    return any(
        p.get("shopify_product_id") or p.get("status") in ("live", "pending_sync")
        for p in drop.get("products") or []
    )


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
    return store.save_drop(
        {
            "episode_id": ep.id,
            "punchline": punch,
            "character_id": _character_for(ep, punch),
            "pose_id": "ai",
            "status": "approved",
        }
    )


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
            try:
                latest = store.get_drop(drop_id)
                if latest and not latest.get("error_message"):
                    status = "failed" if latest.get("status") == "syncing" else latest.get("status")
                    store.save_drop({**latest, "status": status, "error_message": (str(exc) or "Something went wrong.")[:500]})
            except Exception:
                logger.warning("Could not record the merch error for %s", drop_id, exc_info=True)
        with _jobs_lock:
            _JOBS[drop_id] = done

    threading.Thread(target=_run, daemon=True, name=f"merch-{drop_id}").start()
    return job_status(drop_id)


def recover_interrupted(drop: Dict[str, Any]) -> Dict[str, Any]:
    """A busy status with no running job means the server restarted midway."""
    status = drop.get("status")
    if status not in ("designing", "creating", "syncing") or job_status(drop["id"])["status"] == "running":
        return drop
    if status == "creating":
        return store.save_drop({**drop, "status": "preview" if _published(drop) else "create_failed",
                                "error_message": "Creating the previews was interrupted. Try again."})
    if status == "designing":
        return store.save_drop({**drop, "status": _settled(drop) if _published(drop) else "design_failed",
                                "error_message": "Design generation was interrupted. Generate it again."})
    for product in _selected_products(drop):
        if (product.get("status") in ("live", "created") and product.get("print_file_url") and drop.get("design_url")
                and product["print_file_url"] not in (drop["design_url"], drop.get("cap_design_url"))):
            store.save_drop_product({**product, "status": "failed", "error_message": f"{_PRINT_RETRY}."})
    return store.save_drop({**drop, "status": "failed",
                            "error_message": "Publishing was interrupted. Retry to continue."})


def _editable_drop(drop_id: str) -> Dict[str, Any]:
    drop = store.get_drop(drop_id)
    if not drop:
        raise ValueError("Drop not found.")
    if job_status(drop_id)["status"] == "running":
        raise ValueError("This Drop is busy. Wait for it to finish.")
    if _published(drop) and not _live_redesignable(drop):
        raise ValueError("Finish publishing these products before editing the print.")
    return drop


def _settled(drop: Dict[str, Any]) -> str:
    """Where published merch rests: live, or in review while new drafts wait beside live products."""
    return "live" if all(p.get("status") == "live" for p in _selected_products(drop)) else "preview"


def _live_redesignable(drop: Dict[str, Any]) -> bool:
    return _options_editable(drop) and stores_ready()


def _episode(drop: Dict[str, Any]) -> Any:
    ep = state_manager.episodes.get(drop["episode_id"])
    if ep is None:
        raise ValueError("Episode not found for this Drop.")
    return ep


# ---------------------------------------------------------------- design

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
            "mockup_urls": [],
            "printify_image_id": "",
            "status": "designed",
            "error_message": "",
        })
        # Only older per-product previews are separate files.
        if "-mockup-" in old:
            media.delete(old)


def _generate_art(ep: Any, wanted: Dict[str, Any]) -> Any:
    _progress(wanted["id"], "Creating the merch image…")
    character = str(wanted.get("character_id") or "gary")
    punch = str(wanted.get("punchline") or "")
    return designer.generate(
        ep, punch, character,
        pose="" if character == design_options.NO_CHARACTER
        else design_options.instruction(design_options.POSES, wanted.get("design_pose") or ""),
        template=design_options.template_for(character, wanted.get("design_template") or "", wordless=not punch),
        description=wanted.get("design_description") or "",
    )


def _remember_punchline(ep: Any, punch: str) -> None:
    # A character-only design leaves the episode's own punchline alone.
    if punch and punch != episode_punchline(ep):
        ep.merch_punchline = punch
        if isinstance(getattr(ep, "script", None), dict) and ep.script:
            ep.script["merch_punchline_trigger"] = punch
            ep.script["merch_punchline_edited"] = True


def _redesign_live(drop: Dict[str, Any], ep: Any, choices: Dict[str, str], before: str = "") -> Dict[str, Any]:
    """Replace the print on live products and any drafts beside them, keeping variants and prices."""
    drop_id = drop["id"]
    previous = {**drop, "status": before if before in ("preview", "ready", "live") else _settled(drop)}
    drop = store.save_drop({**previous, "status": "designing", "error_message": ""})
    wanted = {**drop, **choices}
    try:
        art, source, note = _generate_art(ep, wanted)
        updates = _store_design(drop_id, art)
    except Exception as exc:
        logger.exception("Merch design for %s failed", drop_id)
        return store.save_drop({**previous, "error_message": (str(exc) or "The image could not be created.")[:500]})
    renamed = any(wanted.get(k) != previous.get(k) for k in ("punchline", "character_id"))
    marker = _RENAME_RETRY if renamed else _PRINT_RETRY
    saved = store.save_drop({**wanted, **updates, "design_source": source, "design_note": note,
                             "status": "syncing", "error_message": ""})
    # Marked until each product has the new print, so a retry finishes whatever is left.
    for product in _selected_products(saved):
        status = "failed" if _on_store(product) else product.get("status")
        store.save_drop_product({**product, "status": status, "error_message": f"{marker}."})
    _remember_punchline(ep, str(saved.get("punchline") or ""))
    try:
        state_manager.save()
    except Exception:
        logger.warning("Could not save the merch line on %s", drop["episode_id"], exc_info=True)
    for key in _DESIGN_FIELDS:
        media.delete(previous.get(key) or "")
    return publish_drop(drop_id, resume=True)


def design_drop(drop_id: str, choices: Optional[Dict[str, str]] = None, before: str = "") -> Dict[str, Any]:
    """Generate the image. New choices are kept only when generation succeeds."""
    drop = store.get_drop(drop_id)
    if not drop:
        raise ValueError("Drop not found.")
    ep = _episode(drop)
    if _published(drop):
        return _redesign_live(drop, ep, choices or {}, before)
    previous = dict(drop)
    if not previous.get("design_url"):
        previous.update(choices or {})
    drop = store.save_drop({**previous, "status": "designing", "error_message": ""})
    wanted = {**drop, **(choices or {})}
    updates: Dict[str, str] = {}
    try:
        punch = str(wanted.get("punchline") or "")
        art, source, note = _generate_art(ep, wanted)
        updates = _store_design(drop_id, art)
        updated = {**wanted, **updates}
        _discard_printify_drafts(updated)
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
                    store.save_drop_product({**product, "print_file_url": "", "mockup_url": "", "mockup_urls": [], "status": "pending"})
        # A failed regeneration leaves the earlier image usable.
        failed = "designed" if choices and previous.get("design_url") else "design_failed"
        return store.save_drop({**previous, "status": failed, "error_message": str(exc)[:500]})
    saved = store.save_drop({
        **updated,
        "design_source": source,
        "design_note": note,
        "status": "designed",
        "error_message": "",
    })
    ep.merch_mockup_url = saved.get("design_preview_url") or saved.get("design_url")
    if choices:
        _remember_punchline(ep, punch)
    if isinstance(getattr(ep, "merch_listing", None), dict):
        ep.merch_listing = {**ep.merch_listing, "mockup_preview_url": ep.merch_mockup_url}
    try:
        state_manager.save()
    except Exception:
        logger.warning("Could not save the merch image on %s", drop["episode_id"], exc_info=True)
    for key in _DESIGN_FIELDS:
        media.delete(previous.get(key) or "")
    return saved


def generate_episode_design(ep: Any, form: Dict[str, str]) -> Dict[str, Any]:
    """Start generating the merch image from the choices made on the Publishing step."""
    with _episode_lock:
        drop = episode_drop(ep.id)
        if drop is not None:
            drop = _editable_drop(recover_interrupted(drop)["id"])
        current = (drop or {}).get("punchline") or episode_punchline(ep)
        punch = " ".join(str(form.get("punchline") or "").split())
        # Same limits as the Scriptwriter step. An empty line makes a character-only design.
        if punch and punch != current and (
                len(punch) < 5 or len(punch) > 60 or len(re.findall(r"[A-Za-z0-9']+", punch)) > 8):
            raise ValueError("Merch line must be 5 to 60 characters and at most 8 words.")
        character = str(form.get("character_id") or "").strip().lower()
        if character not in {c["id"] for c in design_options.character_choices()}:
            raise ValueError("Choose a character.")
        if not punch and character == design_options.NO_CHARACTER:
            raise ValueError("Enter a merch line or choose a character.")
        choices = {
            "punchline": punch,
            "character_id": character,
            "design_pose": "" if character == design_options.NO_CHARACTER else design_options.encode(
                design_options.POSES, form.get("pose", ""), form.get("pose_custom", ""), "pose"),
            "design_template": design_options.encode(
                design_options.TEMPLATES, form.get("template", ""), form.get("template_custom", ""), "template"),
            "design_description": design_options.clean(form.get("description"), design_options.MAX_DESCRIPTION),
        }
        if drop is None:
            drop = store.save_drop({**create_drop(ep), **choices})
        drop_id = drop["id"]
        _start_job(
            drop_id,
            "Starting the merch image…",
            lambda: design_drop(drop_id, choices, before=str(drop.get("status") or "")),
            before=lambda: store.save_drop({**drop, "status": "designing", "error_message": ""}),
        )
        return store.get_drop(drop_id) or drop


def _design_form(ep: Any, drop: Dict[str, Any], punch: str, entered: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    characters = design_options.character_choices()
    ids = [c["id"] for c in characters]
    special = (design_options.NO_CHARACTER, design_options.ALL_CHARACTERS)
    fallback = next((cid for cid in ids if cid not in special), design_options.NO_CHARACTER)
    character = drop.get("character_id") or _character_for(ep, punch)
    pose, pose_custom = design_options.decode(design_options.POSES, drop.get("design_pose") or "")
    template, template_custom = design_options.decode(design_options.TEMPLATES, drop.get("design_template") or "")
    values = {
        "punchline": str(drop.get("punchline") or "") if drop else punch,
        "character_id": character if character in ids else fallback,
        "pose": pose,
        "pose_custom": pose_custom,
        "template": template,
        "template_custom": template_custom,
        "description": drop.get("design_description") or "",
    }
    values.update({k: v for k, v in (entered or {}).items() if k in values})
    return {
        "values": values,
        "punchlines": suggestions.view(ep, values["punchline"], allow_empty=True),
        "characters": characters,
        "poses": design_options.choices(design_options.POSES),
        "templates": design_options.choices(design_options.TEMPLATES),
        "max_custom": design_options.MAX_CUSTOM,
        "max_description": design_options.MAX_DESCRIPTION,
    }


def _selected_products(drop: Dict[str, Any]) -> List[Dict[str, Any]]:
    # Rows without variants are leftovers from before product selection.
    return [p for p in drop.get("products") or []
            if p.get("status") != "skipped" and (p.get("variant_ids") or p.get("printify_product_id"))]


def _selectable(drop: Dict[str, Any]) -> bool:
    status = drop.get("status")
    if _published(drop):
        return False
    return status in ("designed", "create_failed") or (status == "ready" and not _selected_products(drop))


def _addable(drop: Dict[str, Any]) -> bool:
    """More products can join a reviewed or live set without changing the ones already there."""
    products = _selected_products(drop)
    return drop.get("status") in ("preview", "ready", "live") and 0 < len(products) < MAX_PRODUCTS


def _on_store(product: Dict[str, Any]) -> bool:
    return bool(product.get("shopify_product_id")) or product.get("status") in ("live", "pending_sync")


def _idle_drop(ep: Any) -> Dict[str, Any]:
    drop = episode_drop(ep.id)
    if drop is None or not drop.get("design_url"):
        raise ValueError("The merch image is not ready yet.")
    drop = recover_interrupted(drop)
    if job_status(drop["id"])["status"] == "running":
        raise ValueError("The merch is busy. Wait for it to finish.")
    return drop


def _discard_printify_drafts(drop: Dict[str, Any]) -> None:
    """Remove unpublished drafts so a new merch image can replace them."""
    for product in store.list_drop_products(drop["id"]):
        if product.get("printify_product_id"):
            store.save_drop_product(_discard_draft(product))


def _discard_draft(product: Dict[str, Any]) -> Dict[str, Any]:
    """Delete an unpublished Printify draft so it can be replaced."""
    draft = str(product.get("printify_product_id") or "")
    if draft:
        if product.get("shopify_product_id") or product.get("status") in ("live", "pending_sync"):
            raise ValueError("This product is already on Shopify.")
        try:
            printify.delete_product(draft)
        except PrintifyError as exc:
            if "(404)" not in str(exc):
                raise
    return {**product, "printify_product_id": ""}


def _plan(choices: Dict[str, Dict[str, Any]]) -> List[Tuple[Dict[str, Any], float, List[int]]]:
    planned = []
    for blank_id, choice in choices.items():
        blank = catalog.resolve(catalog.get(blank_id))
        price = float(choice.get("price") or blank.get("retail_price_usd") or 0)
        if not 0 < price <= 10000:
            raise ValueError(f"Set a price above $0 for {blank.get('label')}.")
        variants = catalog.selection(blank, choice.get("colors") or [], choice.get("sizes") or [])
        planned.append((blank, round(price, 2), variants))
    return planned


def create_previews(ep: Any, choices: Dict[str, Dict[str, Any]], *, adding: bool = False) -> Dict[str, Any]:
    """Create draft Printify products for the chosen raw products.

    With `adding`, the products already on the drop are kept as they are.
    """
    drop = _idle_drop(ep)
    if not (_addable(drop) if adding else _selectable(drop)):
        raise ValueError("More products cannot be added right now." if adding
                         else "These products can no longer be changed.")
    if not stores_ready():
        raise ValueError("Connect Printify in Settings first.")
    if not choices:
        raise ValueError("Select at least one product.")
    kept = {p.get("blank_id") for p in _selected_products(drop)} if adding else set()
    if kept & set(choices):
        raise ValueError("One of these products is already on this merch.")
    if len(choices) + len(kept) > MAX_PRODUCTS:
        raise ValueError(f"Select up to {MAX_PRODUCTS - len(kept)} products.")
    planned = _plan(choices)

    existing = {p.get("blank_id"): p for p in drop.get("products") or []}
    for blank_id, product in existing.items():
        if not adding and blank_id not in choices and product.get("status") != "skipped":
            store.save_drop_product({**_discard_draft(product), "status": "skipped", "variant_ids": []})
    for blank, price, variants in planned:
        product = existing.get(blank["id"]) or {"drop_id": drop["id"], "blank_id": blank["id"]}
        unchanged = (product.get("printify_product_id")
                     and sorted(product.get("variant_ids") or []) == sorted(variants)
                     and abs(float(product.get("retail_price_usd") or 0) - price) < 0.005)
        if unchanged:
            continue
        product = _discard_draft(product)
        store.save_drop_product({
            **product,
            "title": _product_title(drop, blank),
            "retail_price_usd": price,
            "variant_ids": variants,
            "print_file_url": drop["design_url"],
            "mockup_url": drop.get("design_preview_url") or drop["design_url"],
            "mockup_urls": [],
            "printify_image_id": product.get("printify_image_id") if product.get("print_file_url") == drop["design_url"] else "",
            "status": "designed",
            "error_message": "",
        })
    drop_id = drop["id"]
    _start_job(
        drop_id,
        "Creating previews in Printify…",
        lambda: create_products(drop_id),
        before=lambda: store.save_drop({**drop, "status": "creating", "error_message": ""}),
    )
    return store.get_drop(drop_id) or drop


def _options_editable(drop: Dict[str, Any]) -> bool:
    products = _selected_products(drop)
    return (drop.get("status") in ("preview", "ready", "live") and bool(products)
            and all(p.get("printify_product_id") and p.get("status") in ("created", "live") for p in products))


def _product_blank(product: Dict[str, Any]) -> Dict[str, Any]:
    blank = next((b for b in store.list_blanks() if b["id"] == product.get("blank_id")), None)
    if not blank or not blank.get("printify_blueprint_id") or not blank.get("printify_provider_id"):
        raise ValueError(f"{product.get('title') or 'This product'} is no longer linked to a Printify product.")
    return catalog.resolve(blank)


def product_options(drop: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The colors, sizes and price of each product on the merch, ready to edit."""
    rows = []
    for product in _selected_products(drop):
        try:
            blank = _product_blank(product)
            available = catalog.options(int(blank["printify_blueprint_id"]), int(blank["printify_provider_id"]))
            chosen = catalog.chosen_from(blank, product.get("variant_ids") or [])
        except Exception as exc:
            logger.warning("Options for %s could not load: %s", product.get("id"), exc)
            rows.append({"id": product.get("blank_id"), "label": product.get("title") or "Product",
                         "live": _on_store(product), "error": "This product could not be loaded from Printify."})
            continue
        rows.append({
            "id": blank["id"], "label": blank.get("label") or "Product", "image_url": blank.get("image_url") or "",
            "price": float(product.get("retail_price_usd") or 0), "available": available,
            "colors": chosen["colors"], "sizes": chosen["sizes"], "live": _on_store(product),
            "swatches": {c: catalog.swatch(c) for c in available["colors"]}, "error": "",
            "order": blank.get("sort_order", 99),
        })
    rows.sort(key=lambda r: r.get("order", 99))
    return rows


def _refresh_mockups(product: Dict[str, Any], blank: Dict[str, Any], info: Dict[str, Any]) -> Dict[str, Any]:
    try:
        info = printify.get_product(str(product["printify_product_id"])) or info
    except PrintifyError:
        pass
    shots = _mockups_from(info, blank) if info else []
    return {**product, "mockup_urls": shots, "mockup_url": shots[0]["url"]} if shots else product


def _send_options(product: Dict[str, Any], blank: Dict[str, Any], variants: List[int], price: float) -> Dict[str, Any]:
    printify_id = str(product["printify_product_id"])
    current = printify.wait_until_unlocked(printify_id)
    if current.get("is_locked"):
        raise PrintifyError("Printify is still publishing this product. Try again in a few minutes.")
    reprice = abs(float(product.get("retail_price_usd") or 0) - price) >= 0.005
    updated = printify.set_variants(current, variants, int(round(price * 100)), reprice=reprice) or {}
    product = store.save_drop_product({**product, "variant_ids": variants, "retail_price_usd": price})
    if _on_store(product):
        try:
            printify.republish_variants(printify_id)
        except Exception as exc:
            store.save_drop_product({**product, "status": "failed", "error_message": f"{_VARIANT_RETRY}: {exc}"[:500]})
            raise
    return store.save_drop_product(_refresh_mockups(product, blank, updated))


def edit_options(ep: Any, choices: Dict[str, Dict[str, Any]], remove: Optional[set] = None) -> Dict[str, Any]:
    """Change the colors, sizes or price of the products already on the merch. Drafts can be removed."""
    drop = _idle_drop(ep)
    if not _options_editable(drop):
        raise ValueError("These products cannot be edited right now.")
    if not stores_ready():
        raise ValueError("Connect Printify in Settings first.")
    products = {p.get("blank_id"): p for p in _selected_products(drop)}
    removed = [products[b] for b in (remove or set()) if b in products]
    if any(_on_store(p) for p in removed):
        raise ValueError("Products on Shopify cannot be removed here.")
    if len(removed) >= len(products):
        raise ValueError("Keep at least one product.")
    changes = []
    for blank_id, choice in choices.items():
        product = products.get(blank_id)
        if product is None or blank_id in (remove or set()):
            continue
        blank = _product_blank(product)
        price = round(float(choice.get("price") or 0), 2)
        if not 0 < price <= 10000:
            raise ValueError(f"Set a price above $0 for {blank.get('label')}.")
        existing = list(product.get("variant_ids") or [])
        chosen = catalog.chosen_from(blank, existing)
        colors, sizes = choice.get("colors") or [], choice.get("sizes") or []
        same = set(colors) == set(chosen["colors"]) and set(sizes) == set(chosen["sizes"])
        variants = existing if same else catalog.selection(blank, colors, sizes)
        if sorted(variants) == sorted(existing) and abs(float(product.get("retail_price_usd") or 0) - price) < 0.005:
            continue
        changes.append((product, blank, variants, price))
    if not changes and not removed:
        raise ValueError("Change a color, size or price first.")
    for product in removed:
        store.save_drop_product({**_discard_draft(product), "status": "skipped", "variant_ids": []})
    drop_id = drop["id"]
    before = drop.get("status")
    live = any(_on_store(product) for product, *_ in changes)

    def work() -> Dict[str, Any]:
        failures = []
        for index, (product, blank, variants, price) in enumerate(changes, 1):
            _progress(drop_id, f"Updating {blank.get('label') or 'the product'} ({index} of {len(changes)})…")
            try:
                _send_options(product, blank, variants, price)
            except Exception as exc:
                logger.exception("Could not update %s", product.get("id"))
                failures.append(f"{blank.get('label') or 'Product'}: {exc}")
        latest = store.get_drop(drop_id) or drop
        store.invalidate_live_products()
        remaining = _selected_products(latest)
        if any(p.get("status") == "failed" for p in remaining):
            status = "failed"
        elif all(p.get("status") == "live" for p in remaining):
            status = "live"
        elif before == "ready" and (removed or any(not _on_store(p) for p, *_ in changes)):
            status = "preview"  # Changed drafts need another review.
        else:
            status = before
        return store.save_drop({**latest, "status": status, "error_message": "; ".join(failures)[:1000]})

    def start() -> None:
        with _jobs_lock:
            if drop_id in _JOBS:
                _JOBS[drop_id]["editing"] = [p.get("id") for p, *_ in changes]
        store.save_drop({**drop, "status": "syncing" if live else "creating", "error_message": ""})

    _start_job(drop_id, "Updating the products…", work, before=start)
    return store.get_drop(drop_id) or drop


def edit_selection(ep: Any) -> Dict[str, Any]:
    drop = _idle_drop(ep)
    if drop.get("status") not in ("preview", "ready") or _published(drop):
        raise ValueError("These products can no longer be changed.")
    return store.save_drop({**drop, "status": "designed", "error_message": ""})


def retry_previews(ep: Any) -> Dict[str, Any]:
    """Create the previews that failed while adding products to live merch."""
    drop = _idle_drop(ep)
    if drop.get("status") != "preview" or not any(not p.get("printify_product_id") for p in _selected_products(drop)):
        raise ValueError("There are no previews to retry.")
    drop_id = drop["id"]
    _start_job(
        drop_id,
        "Creating previews in Printify…",
        lambda: create_products(drop_id),
        before=lambda: store.save_drop({**drop, "status": "creating", "error_message": ""}),
    )
    return store.get_drop(drop_id) or drop


def discard_added(ep: Any) -> Dict[str, Any]:
    """Drop the unpublished additions and return the merch to its live products."""
    drop = _idle_drop(ep)
    products = _selected_products(drop)
    live = [p for p in products if _on_store(p)]
    if drop.get("status") not in ("preview", "ready") or not live or len(live) == len(products):
        raise ValueError("There are no new products to remove.")
    for product in products:
        if not _on_store(product):
            store.save_drop_product({**_discard_draft(product), "status": "skipped", "variant_ids": []})
    status = "live" if all(p.get("status") == "live" for p in live) else "pending_sync"
    return store.save_drop({**drop, "status": status, "error_message": ""})


def approve_episode_design(ep: Any) -> Dict[str, Any]:
    """Approve the reviewed previews for publishing to Shopify."""
    drop = _idle_drop(ep)
    if drop.get("status") != "preview" or not _selected_products(drop):
        raise ValueError("Create the product previews first.")
    if any(not p.get("printify_product_id") for p in _selected_products(drop)):
        raise ValueError("Retry the failed previews first.")
    return store.save_drop({**drop, "status": "ready", "error_message": ""})


def _view_error(drop: Dict[str, Any], products: List[Dict[str, Any]], labels: Dict[str, str]) -> str:
    if drop.get("error_message"):
        return network.readable(str(drop["error_message"]))
    status = drop.get("status")
    if status not in ("failed", "pending_sync", "create_failed", "preview"):
        return ""
    found = [f"{labels.get(p.get('blank_id')) or p.get('title') or 'Product'}: {network.readable(p['error_message'])}"
             for p in products if p.get("error_message") and p.get("status") in ("failed", "pending_sync")]
    if found:
        return "; ".join(found)
    if status == "pending_sync":
        return _PENDING_MESSAGE
    if status == "failed":
        return "Some products did not publish."
    return ""


def _dismissable(drop: Dict[str, Any]) -> bool:
    """An error left over from a failed change while the merch itself is still usable."""
    return (bool(drop.get("error_message")) and bool(drop.get("design_url"))
            and drop.get("status") in ("designed", "preview", "ready", "live")
            and not any(p.get("status") in ("failed", "pending_sync") for p in _selected_products(drop)))


def dismiss_error(ep: Any) -> Dict[str, Any]:
    drop = _idle_drop(ep)
    return store.save_drop({**drop, "error_message": ""}) if _dismissable(drop) else drop


def episode_design_view(ep: Any, *, editing: bool = False,
                        entered: Optional[Dict[str, str]] = None, adding: bool = False,
                        options: bool = False) -> Dict[str, Any]:
    """What the Publishing step shows about the episode's merch image."""
    punch = episode_punchline(ep)
    drop = episode_drop(ep.id)
    if drop is None:
        return {"status": "none", "status_label": store.status_label("none"), "punchline": punch,
                "designs": [], "busy": False, "design_form": _design_form(ep, {}, punch, entered)}
    drop = recover_interrupted(drop)
    job = job_status(drop["id"])
    busy = job["status"] == "running"
    status = drop.get("status") or "none"
    designs = []
    if drop.get("design_url"):
        designs.append({"url": drop["design_url"], "preview": drop.get("design_preview_url") or drop["design_url"]})
    connected = stores_ready()
    live_design = not busy and connected and _live_redesignable(drop)
    can_design = live_design or (not busy and not _published(drop))
    show_form = can_design and (editing or not designs or status == "design_failed")
    products = _selected_products(drop)
    selecting = not busy and _selectable(drop) and bool(designs)
    blanks = {b["id"]: b for b in store.list_blanks()} if products else {}
    labels = {k: b["label"] for k, b in blanks.items()}
    products.sort(key=lambda p: (blanks.get(p.get("blank_id")) or {}).get("sort_order", 99))
    can_edit = not busy and connected and bool(designs) and _options_editable(drop)
    editing_options = options and can_edit and not show_form
    can_add = not busy and connected and bool(designs) and _addable(drop)
    adding = adding and can_add and not show_form and not editing_options
    publishing = busy and status in ("syncing", *PUBLISHABLE)
    edited = job.get("editing") if busy else None
    error = "" if busy else _view_error(drop, products, labels)
    if error and status == "pending_sync" and "Retry" not in error:
        error = f"{error} Retry to check again."
    mixed = not busy and status in ("preview", "ready") and any(_on_store(p) for p in products)
    missing = not busy and status == "preview" and any(not p.get("printify_product_id") for p in products)
    return {
        "can_add": can_add and not adding and not editing_options,
        "adding": adding,
        "editing_options": editing_options,
        "live_design": live_design,
        "publishing": publishing,
        "updating": publishing and (edited is not None or (
            any(_retry_marker(p) for p in products) and any(not _on_store(p) for p in products))),
        "mixed": mixed,
        "can_discard": mixed and any(not _on_store(p) for p in products),
        "can_retry_previews": missing and connected,
        "id": drop["id"],
        "status": status,
        "status_label": store.status_label("syncing" if publishing else "designed" if selecting and status == "ready" else status),
        "punchline": drop.get("punchline") or _art_title(drop),
        "selecting": selecting and not show_form,
        "reviewing": not busy and status == "preview" and bool(products) and not missing,
        "approved": bool(products) and status in ("ready", "syncing", "pending_sync", "live", "failed"),
        "printify_ready": connected,
        "auto_store": (os.getenv("PUBLISH_MODE") or "auto").strip().lower() != "dummy",
        "episode_published": int(getattr(ep, "current_gateway", 1) or 1) >= 5,
        "products": [
            {**_preview_product(p, blanks.get(p.get("blank_id")) or {}), "on_store": _on_store(p),
             "error_message": network.readable(p.get("error_message") or ""),
             "updating": p.get("id") in edited if edited is not None else bool(_retry_marker(p)),
             "label": labels.get(p.get("blank_id")) or p.get("title") or "Product"}
            for p in products
        ],
        "designs": designs,
        "busy": busy,
        "progress": (job.get("message") or "") if busy else "",
        "error": error,
        "can_dismiss": bool(error) and not show_form and not adding and not editing_options and _dismissable(drop),
        "note": "" if busy else drop.get("design_note") or "",
        "design_form": _design_form(ep, drop, punch, entered) if show_form else None,
        "can_redesign": can_design and not show_form,
        "can_retry_store": not busy and status in ("failed", "pending_sync") and connected,
        "can_send_store": not busy and status in ("preview", "ready") and bool(products) and connected and not missing,
        "can_edit": can_edit and not editing_options and not adding,
    }


# --------------------------------------------------------------- publish

def _collection_handles(drop: Dict[str, Any], product: Dict[str, Any], blank: Dict[str, Any]) -> List[str]:
    handles = _featured(drop)
    handles.append("episode-drops")
    price = float(product.get("retail_price_usd") or blank.get("retail_price_usd") or 0)
    if blank.get("collection_under_15") or 0 < price <= 15:
        handles.append("under-15")
    return handles


_UPLOAD_LIMIT = 5 * 1024 * 1024


def _smaller_png(data: bytes) -> bytes:
    image = Image.open(io.BytesIO(data)).convert("RGBA")
    while True:
        image = image.resize((max(1, int(image.width * 0.8)), max(1, int(image.height * 0.8))), Image.LANCZOS)
        out = io.BytesIO()
        image.save(out, "PNG", optimize=True)
        if out.tell() <= _UPLOAD_LIMIT or image.width < 800:
            return out.getvalue()


def _upload_for(product: Dict[str, Any], uploads: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    url = str(product.get("print_file_url") or "")
    if not url:
        raise PrintifyError("Print file is missing. Design the Drop first.")
    if url in uploads:
        return uploads[url]
    # Printify fails to fetch our signed S3 links, so send the file itself.
    name = media.file_name(url)
    data = media.read(url)
    try:
        info = printify.upload_image(name, data=data)
    except PrintifyError:
        if len(data) <= _UPLOAD_LIMIT:
            raise
        logger.warning("Printify rejected %s; retrying with a smaller copy", name)
        info = printify.upload_image(name, data=_smaller_png(data))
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


def _is_mug(blank: Dict[str, Any]) -> bool:
    return str(blank.get("product_type") or "").lower() in ("mugs", "drinkware")


def _camera(src: str) -> str:
    text = str(src or "")
    if "camera_label=" not in text:
        return ""
    return text.split("camera_label=", 1)[1].split("&", 1)[0]


def _pick_image(images: List[Dict[str, Any]], blank: Optional[Dict[str, Any]] = None) -> str:
    usable = [i for i in images if _camera(str(i.get("src") or "")) != "size-chart"] or images
    chosen = next((i for i in usable if i.get("is_default") and _camera(str(i.get("src") or "")) == "front"), None)
    chosen = chosen or next((i for i in usable if _camera(str(i.get("src") or "")) == "front"), None)
    chosen = chosen or next((i for i in usable if i.get("is_default")), usable[0] if usable else {})
    if blank and _is_mug(blank):
        # The front mug view faces the handle, so show a side view.
        chosen = next((i for i in usable if _camera(str(i.get("src") or "")) == "left"), chosen)
    return str((chosen or {}).get("src") or "")


def _variant_color(variant: Dict[str, Any], blank: Optional[Dict[str, Any]] = None,
                   known: Optional[List[str]] = None) -> str:
    title = str(variant.get("title") or "")
    known = known or catalog.split((blank or {}).get("colors"))
    if known:
        parts = [part.strip() for part in title.split("/") if part.strip()]
        for part in parts:
            match = next((c for c in known if c.lower() == part.lower()), "")
            if match:
                return match
        lowered = title.lower()
        return next((c for c in sorted(known, key=len, reverse=True) if c.lower() in lowered), "")
    return ""


def _mockups_from(product_info: Dict[str, Any], blank: Optional[Dict[str, Any]] = None) -> List[Dict[str, str]]:
    """One front preview for each enabled color, or a single preview when the product has no colors."""
    images = [i for i in product_info.get("images") or [] if isinstance(i, dict) and i.get("src")]
    if not images:
        return []
    colors: Dict[int, str] = {}
    variants = [v for v in product_info.get("variants") or [] if isinstance(v, dict) and v.get("is_enabled") is not False]
    # An episode can use colors beyond the defaults saved on the raw product.
    named = {o.get("id"): str(o.get("title") or "")
             for group in product_info.get("options") or [] if isinstance(group, dict)
             and "color" in f"{group.get('type')} {group.get('name')}".lower()
             for o in group.get("values") or [] if isinstance(o, dict)}
    known = catalog.split((blank or {}).get("colors"))
    if not named and (blank or {}).get("printify_blueprint_id") and variants:
        try:
            ids = [int(v["id"]) for v in variants if str(v.get("id") or "").isdigit()]
            known = catalog.chosen_from(blank, ids)["colors"] or known
        except Exception:
            pass
    for variant in variants:
        opts = variant.get("options") if isinstance(variant.get("options"), list) else []
        color = next((named[o] for o in opts if o in named), "") or _variant_color(variant, blank, known)
        if color and str(variant.get("id") or "").isdigit():
            colors[int(variant["id"])] = color
    shots: List[Dict[str, str]] = []
    for color in dict.fromkeys(colors.values()):
        ids = {vid for vid, name in colors.items() if name == color}
        pool = [img for img in images if ids.intersection(int(v) for v in (img.get("variant_ids") or []) if str(v).isdigit())]
        url = _pick_image(pool or images, blank)
        if url:
            shots.append({"color": color, "url": url})
    if shots:
        return shots
    url = _pick_image(images, blank)
    return [{"color": "", "url": url}] if url else []


def _mockup_from(product_info: Dict[str, Any], blank: Optional[Dict[str, Any]] = None) -> str:
    shots = _mockups_from(product_info, blank)
    return shots[0]["url"] if shots else ""


def _preview_product(product: Dict[str, Any], blank: Dict[str, Any]) -> Dict[str, Any]:
    shots = store._mockups(product.get("mockup_urls"))
    colors = []
    if blank.get("printify_blueprint_id") and product.get("variant_ids"):
        try:
            colors = catalog.chosen_from(blank, product.get("variant_ids") or [])["colors"]
        except Exception:
            colors = []
    missing = bool(colors) and {shot.get("color") for shot in shots} != set(colors)
    printify_id = str(product.get("printify_product_id") or "")
    key = (printify_id, tuple(sorted(colors)))
    busy = job_status(str(product.get("drop_id") or ""))["status"] == "running"
    if printify_id and (not shots or missing) and not busy and key not in _REFRESHED and printify_configured():
        try:
            fresh = _mockups_from(printify.get_product(printify_id), blank)
            _REFRESHED.add(key)
            if fresh:
                shots = fresh
                store.save_drop_mockups(str(product.get("id") or ""), printify_id, shots)
        except PrintifyError:
            logger.warning("Could not refresh color previews for %s", printify_id)
    if not shots and product.get("mockup_url"):
        shots = [{"color": "", "url": product["mockup_url"]}]
    return {**product, "mockups": shots, "mockup_url": (shots[0]["url"] if shots else product.get("mockup_url") or "")}


def _description(drop: Dict[str, Any]) -> str:
    ep = state_manager.episodes.get(drop["episode_id"])
    episode = f" From the episode “{html.escape(public_title(ep))}”." if ep is not None else ""
    if not drop.get("punchline"):
        return f"<p>Official Crash Out merch.{episode}</p>"
    return f"<p>Official Crash Out merch: “{html.escape(str(drop.get('punchline') or ''))}”.{episode}</p>"


def _tags(drop: Dict[str, Any], handles: List[str]) -> List[str]:
    return [catalog.GENERATED_TAG, "crash-out", *_featured(drop),
            *(collection_tag(h) for h in handles)]


def _placements(info: Dict[str, Any], spot: Dict[str, Any], blank: Dict[str, Any]) -> List[Dict[str, Any]]:
    area_w, area_h = spot["print_width"], spot["print_height"]
    wrap = _is_mug(blank) and area_w > area_h * 1.5
    return printify.placements(str(info["id"]), info.get("width"), info.get("height"), area_w, area_h, wrap=wrap)


def _apply_print(drop: Dict[str, Any], product: Dict[str, Any], blank: Dict[str, Any],
                 uploads: Dict[str, Dict[str, Any]], *, renamed: bool) -> Dict[str, Any]:
    """Swap the design on a live product and send the new previews to Shopify."""
    printify_id = str(product["printify_product_id"])
    current = printify.wait_until_unlocked(printify_id)
    if current.get("is_locked"):
        raise PrintifyError("Printify is still publishing this product. Retry in a few minutes.")
    blank = catalog.resolve(blank) if blank.get("printify_blueprint_id") else _product_blank(product)
    design = drop["design_url"]
    if product.get("print_file_url") == design and product.get("printify_image_id") and design not in uploads:
        uploads.update(_reuse_uploads([product]))
    info = _upload_for({**product, "print_file_url": design}, uploads)
    spot = catalog.placement_for(blank, list(product.get("variant_ids") or blank.get("variant_ids") or []))
    fields: Dict[str, Any] = {}
    if renamed:
        fields = {"title": _product_title(drop, blank), "description": _description(drop),
                  "tags": _tags(drop, _collection_handles(drop, product, blank))}
    updated = printify.replace_print(current, _placements(info, spot, blank), spot["print_position"], fields) or {}
    product = store.save_drop_product({**product, "print_file_url": design, "printify_image_id": str(info["id"]),
                                       "title": fields.get("title") or product.get("title")})
    if _on_store(product):
        printify.republish_print(printify_id, renamed=renamed)
    product = _refresh_mockups(product, blank, updated)
    # Printify keeps the same preview address, so browsers would show the old one.
    shots = [{**s, "url": f"{s['url']}{'&' if '?' in s['url'] else '?'}v={info['id']}"}
             for s in product.get("mockup_urls") or []]
    if shots:
        product = {**product, "mockup_urls": shots, "mockup_url": shots[0]["url"]}
    return store.save_drop_product(product)


def _create_one(drop: Dict[str, Any], product: Dict[str, Any], blank: Dict[str, Any],
                uploads: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Create the product in Printify. It reaches the store only when published."""
    variants = list(product.get("variant_ids") or blank.get("variant_ids") or [])
    if not blank.get("printify_blueprint_id") or not blank.get("printify_provider_id") or not variants:
        raise PrintifyError(f"{blank.get('label') or product.get('blank_id')} is not matched to a Printify product yet.")
    price = float(product.get("retail_price_usd") or blank.get("retail_price_usd") or 0)
    if price <= 0:
        raise PrintifyError("Set a retail price above $0.")
    handles = _collection_handles(drop, product, blank)
    info = _upload_for(product, uploads)
    product = store.save_drop_product({**product, "printify_image_id": str(info["id"])})
    spot = catalog.placement_for(blank, variants)
    variants = spot["variant_ids"]
    created = printify.create_product(
        title=str(product.get("title") or drop.get("punchline") or "Crash Out Drop"),
        description=_description(drop),
        blueprint_id=int(blank["printify_blueprint_id"]),
        provider_id=int(blank["printify_provider_id"]),
        variant_ids=variants,
        images=_placements(info, spot, blank),
        position=spot["print_position"],
        price_cents=int(round(price * 100)),
        tags=_tags(drop, handles),
    )
    printify_id = str(created.get("id") or "")
    if not printify_id:
        raise PrintifyError("Printify did not return a product id.")
    shots = _mockups_from(created, blank)
    wanted = []
    try:
        wanted = catalog.chosen_from(blank, variants)["colors"]
    except Exception:
        wanted = []
    if not shots or (wanted and {shot["color"] for shot in shots} != set(wanted)):
        try:
            shots = _mockups_from(printify.get_product(printify_id), blank) or shots
        except PrintifyError:
            logger.warning("No mockup yet for Printify product %s", printify_id)
    mockup = shots[0]["url"] if shots else ""
    return store.save_drop_product({
        **product,
        "printify_product_id": printify_id,
        "mockup_url": mockup or product.get("mockup_url") or "",
        "mockup_urls": shots,
        "status": "created",
        "error_message": "",
    })


def _reuse_uploads(products: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    uploads: Dict[str, Dict[str, Any]] = {}
    for product in products:
        if product.get("printify_image_id") and product.get("print_file_url") not in uploads:
            try:
                uploads[product["print_file_url"]] = printify.get_upload(str(product["printify_image_id"]))
            except PrintifyError:
                logger.warning("Could not reuse Printify image %s", product["printify_image_id"])
    return uploads


def create_products(drop_id: str) -> Dict[str, Any]:
    drop = store.get_drop(drop_id)
    if not drop:
        raise ValueError("Drop not found.")
    failures: List[str] = []
    try:
        blanks = {b["id"]: b for b in store.list_blanks()}
        products = _selected_products(drop)
        if not products:
            failures.append("No products were selected.")
        uploads = _reuse_uploads(products)
        for index, product in enumerate(products, 1):
            if product.get("printify_product_id"):
                continue
            blank = blanks.get(product.get("blank_id")) or {}
            label = blank.get("label") or "product"
            _progress(drop_id, f"Creating the {label} preview ({index} of {len(products)})…")
            try:
                _create_one(drop, product, catalog.resolve(blank), uploads)
            except Exception as exc:
                logger.exception("Printify create failed for %s", product.get("id"))
                failures.append(f"{label}: {exc}")
                latest = next((p for p in store.list_drop_products(drop_id) if p.get("id") == product.get("id")), product)
                store.save_drop_product({**latest, "status": "failed", "error_message": str(exc)[:500]})
    except Exception as exc:
        logger.exception("Printify create for %s failed", drop_id)
        failures.append(str(exc))
    # Live products cannot go back to the selection step, so failures there stay in review.
    status = "create_failed" if failures and not _published(drop) else "preview"
    return store.save_drop({**drop, "status": status, "error_message": "; ".join(failures)[:1000]})


def _retry_marker(product: Dict[str, Any]) -> str:
    message = str(product.get("error_message") or "")
    return next((m for m in _RETRIES if message.startswith(m)), "")


def _publish_one(drop: Dict[str, Any], product: Dict[str, Any], blank: Dict[str, Any],
                 uploads: Dict[str, Dict[str, Any]], *, recheck: bool = False) -> Dict[str, Any]:
    handles = _collection_handles(drop, product, blank)
    if not product.get("printify_product_id"):
        if recheck:
            return product
        product = _create_one(drop, product, blank, uploads)
    printify_id = str(product["printify_product_id"])
    retry = _retry_marker(product)
    if retry in (_PRINT_RETRY, _RENAME_RETRY):
        product = _apply_print(drop, product, blank, uploads, renamed=retry == _RENAME_RETRY)
    current = printify.get_product(printify_id)

    if retry == _VARIANT_RETRY:
        printify.republish_variants(printify_id)
    if not (current.get("external") or {}).get("id"):
        if recheck and current.get("is_locked"):
            published = printify.wait_for_shopify_product(printify_id)
        else:
            if not current.get("is_locked"):
                printify.publish_product(printify_id)
            product = store.save_drop_product({**product, "status": "pending_sync", "error_message": ""})
            published = printify.wait_for_shopify_product(printify_id)
    else:
        published = current

    external = published.get("external") or {}
    shopify_numeric = str(external.get("id") or "")
    shots = _mockups_from(published, blank) or _mockups_from(current, blank)
    if retry in (_PRINT_RETRY, _RENAME_RETRY) and product.get("mockup_urls"):
        shots = product["mockup_urls"]
    mockup = shots[0]["url"] if shots else ""
    old_mockup = product.get("mockup_url") or ""
    if mockup and mockup != old_mockup:
        product = {**product, "mockup_url": mockup, "mockup_urls": shots}
        if "-mockup-" in old_mockup:
            media.delete(old_mockup)
    elif shots:
        product = {**product, "mockup_urls": shots}
    if not shopify_numeric:
        return store.save_drop_product({
            **product,
            "status": "pending_sync",
            "error_message": _PENDING_MESSAGE,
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


def publish_drop(drop_id: str, *, recheck: bool = False, resume: bool = False) -> Dict[str, Any]:
    drop = store.get_drop(drop_id)
    if not drop:
        raise ValueError("Drop not found.")
    allowed = PUBLISHABLE | {"syncing"} if resume else PUBLISHABLE
    if drop.get("status") not in allowed or not drop.get("design_url"):
        raise ValueError("Approve the merch image first.")
    if not printify_configured():
        store.save_drop({**drop, "error_message": "Printify is not connected."})
        raise PrintifyError("Printify is not connected. Add credentials in Settings.")
    store.save_drop({**drop, "status": "syncing", "error_message": ""})
    blanks = {b["id"]: b for b in store.list_blanks()}
    products = _selected_products(drop)
    if not recheck:
        for index, product in enumerate(products):
            if not product.get("printify_product_id") and product.get("print_file_url") != drop["design_url"]:
                product = products[index] = store.save_drop_product({
                    **product,
                    "print_file_url": drop["design_url"],
                    "mockup_url": drop.get("design_preview_url") or drop["design_url"],
                    "mockup_urls": [],
                    "printify_image_id": "",
                })
            blank = blanks.get(product.get("blank_id") or "")
            if blank and not blank.get("variant_ids") and not product.get("printify_product_id"):
                _progress(drop_id, f"Preparing {blank.get('label') or 'the product'} in Printify…")
                try:
                    blanks[blank["id"]] = catalog.resolve(blank)
                except Exception:
                    logger.warning("Printify setup failed for %s", blank["id"], exc_info=True)
    uploads = _reuse_uploads(products) if any(not p.get("printify_product_id") for p in products) else {}
    # Finishing an edit must not publish the drafts still waiting for review.
    editing = any(_retry_marker(p) for p in products) and any(not _on_store(p) for p in products)
    errors = []
    for index, product in enumerate(products, 1):
        if product.get("status") == "live":
            continue
        blank = blanks.get(product.get("blank_id") or "") or {}
        label = blank.get("label") or "product"
        marker = _retry_marker(product)
        if editing and not marker:
            continue
        if marker in (_PRINT_RETRY, _RENAME_RETRY):
            _progress(drop_id, f"Updating the print on {label} ({index} of {len(products)})…")
        else:
            _progress(drop_id, f"{'Checking' if recheck else 'Publishing'} {label} to Shopify ({index} of {len(products)})…")
        try:
            if editing and not _on_store(product):
                updated = _apply_print(drop, product, blank, uploads, renamed=marker == _RENAME_RETRY)
                store.save_drop_product({**updated, "status": "created", "error_message": ""})
            else:
                _publish_one(drop, product, blank, uploads, recheck=recheck)
        except Exception as exc:
            logger.exception("Drop product publish failed")
            errors.append(f"{product.get('title')}: {exc}")
            # Reload so IDs saved before the failure are kept for the retry.
            latest = next((p for p in store.list_drop_products(drop_id) if p.get("id") == product.get("id")), product)
            message = f"{marker}: {exc}" if marker else str(exc)
            store.save_drop_product({**latest, "status": "failed", "error_message": message[:500]})

    active = _selected_products({"products": store.list_drop_products(drop_id)})
    live = [p for p in active if p.get("status") == "live"]
    if active and len(live) == len(active):
        status, message = "live", ""
    elif errors or any(p.get("status") == "failed" for p in active):
        status, message = "failed", "; ".join(errors) or "Some products did not publish."
    elif editing:
        status, message = "preview", ""
    elif any(p.get("status") == "pending_sync" for p in active):
        waiting = ", ".join((blanks.get(p.get("blank_id")) or {}).get("label") or p.get("title") or "a product"
                            for p in active if p.get("status") == "pending_sync")
        status, message = "pending_sync", f"Shopify has not confirmed {waiting} yet. Retry to check again."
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
    if drop.get("status") not in PUBLISHABLE or not drop.get("design_url") or not _selected_products(drop):
        return False
    start_publish_job(drop_id, recheck=drop.get("status") == "pending_sync")
    return True
