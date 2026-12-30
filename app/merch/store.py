"""Merch Drop persistence. Postgres when available, otherwise data/merch_store.json."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from app.auth.security import decrypt_secret, encrypt_secret
from app.db import get_conn, is_postgres
from app.paths import DATA_DIR

logger = logging.getLogger("app.merch.store")

_lock = threading.RLock()
_JSON_PATH = os.path.join(DATA_DIR, "merch_store.json")

_COLORS = "Black, White"
_APPAREL_SIZES = "S, M, L, XL, 2XL"
_BLANKS_VERSION = 3
_ready = False

# Starting raw products from the Printify catalog. Users change these in Settings.
DEFAULT_BLANKS = [
    {"id": "oversized-tee", "label": "T-shirt", "product_type": "T-shirts", "printify_blueprint_id": 1382,
     "catalog_title": "Unisex Oversized Boxy Tee · Bella+Canvas 3010", "colors": _COLORS,
     "sizes": _APPAREL_SIZES, "retail_price_usd": 34.00, "sort_order": 1},
    {"id": "hoodie", "label": "Hoodie", "product_type": "Hoodies", "printify_blueprint_id": 77,
     "catalog_title": "Unisex Heavy Blend™ Hooded Sweatshirt · Gildan 18500", "colors": _COLORS,
     "sizes": _APPAREL_SIZES, "retail_price_usd": 54.00, "sort_order": 2},
    {"id": "sweatshirt", "label": "Sweatshirt", "product_type": "Sweatshirts", "printify_blueprint_id": 49,
     "catalog_title": "Unisex Heavy Blend™ Crewneck Sweatshirt · Gildan 18000", "colors": _COLORS,
     "sizes": _APPAREL_SIZES, "retail_price_usd": 48.00, "sort_order": 3},
    {"id": "mug", "label": "Mug", "product_type": "Mugs", "printify_blueprint_id": 478,
     "catalog_title": "Ceramic Mug, (11oz, 15oz) · Generic brand", "colors": "",
     "sizes": "11oz, 15oz", "retail_price_usd": 22.00, "sort_order": 4},
    {"id": "cap", "label": "Cap", "product_type": "Caps", "printify_blueprint_id": 1447,
     "catalog_title": "Classic Dad Cap · Yupoong 6245CM", "colors": _COLORS,
     "sizes": "One size", "retail_price_usd": 28.00, "sort_order": 5},
]
for _blank in DEFAULT_BLANKS:
    _blank.update(printify_provider_id=99, enabled=True)

DESIGN_FIELDS = (
    "design_url",
    "design_preview_url",
    "cap_design_url",
    "cap_preview_url",
    "design_source",
    "design_note",
    "design_pose",
    "design_template",
    "design_description",
    "design_gallery",
)

STATUS_LABELS = {
    "approved": "Not created yet",
    "designing": "Creating image",
    "design_failed": "Image failed",
    "designed": "Choose products",
    "creating": "Creating previews",
    "create_failed": "Printify failed",
    "created": "Draft in Printify",
    "preview": "Review previews",
    "ready": "Approved",
    "rejected": "Design rejected",
    "syncing": "Publishing",
    "pending_sync": "Waiting for Shopify",
    "live": "Live",
    "failed": "Publish failed",
    "pending": "Pending",
    "skipped": "Skipped",
    "none": "Not created yet",
}


def status_label(status: Optional[str]) -> str:
    key = str(status or "none")
    return STATUS_LABELS.get(key, key.replace("_", " ").capitalize())


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _now() -> float:
    return time.time()


def _pg_ok() -> bool:
    if not is_postgres():
        return False
    try:
        with get_conn() as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _empty_json() -> Dict[str, Any]:
    return {
        "connections": {},
        "blanks": [],
        "candidates": [],
        "drops": [],
        "products": [],
    }


def _read_json() -> Dict[str, Any]:
    if not os.path.isfile(_JSON_PATH):
        return _empty_json()
    try:
        with open(_JSON_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return _empty_json()
        for key in ("connections", "blanks", "candidates", "drops", "products"):
            data.setdefault(key, [] if key != "connections" else {})
        return data
    except Exception:
        logger.exception("Could not read merch JSON store")
        return _empty_json()


def _write_json(data: Dict[str, Any]) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = _JSON_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, _JSON_PATH)


def _enc(value: str) -> str:
    raw = (value or "").strip()
    return encrypt_secret(raw) if raw else ""


def _dec(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    try:
        return decrypt_secret(raw) or ""
    except Exception:
        return ""


def _gallery(raw: Any) -> List[Dict[str, Any]]:
    rows = raw or []
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except Exception:
            rows = []
    return [dict(row) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _mockups(raw: Any) -> List[Dict[str, str]]:
    rows = raw or []
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except Exception:
            rows = []
    if not isinstance(rows, list):
        return []
    shots = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if url:
            shots.append({"color": str(item.get("color") or ""), "url": url})
    return shots


def _ids(raw: Any) -> List[int]:
    variants = raw or []
    if isinstance(variants, str):
        try:
            variants = json.loads(variants)
        except Exception:
            variants = [v.strip() for v in variants.split(",") if v.strip()]
    if isinstance(variants, int):
        variants = [variants]
    return [int(v) for v in variants if str(v).strip().isdigit()]


def _blank_row(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(raw.get("id") or ""),
        "label": str(raw.get("label") or ""),
        "product_type": str(raw.get("product_type") or ""),
        "printify_blueprint_id": raw.get("printify_blueprint_id") or None,
        "printify_provider_id": raw.get("printify_provider_id") or None,
        "variant_ids": _ids(raw.get("variant_ids")),
        "colors": str(raw.get("colors") or ""),
        "sizes": str(raw.get("sizes") or ""),
        "print_width": int(raw.get("print_width") or 4500),
        "print_height": int(raw.get("print_height") or 5400),
        "retail_price_usd": float(raw.get("retail_price_usd") or 0),
        "collection_under_15": bool(raw.get("collection_under_15")),
        "enabled": bool(raw.get("enabled")),
        "sort_order": int(raw.get("sort_order") or 0),
        "print_position": str(raw.get("print_position") or "front"),
        "design_kind": "cap" if str(raw.get("design_kind") or "") == "cap" else "main",
        "catalog_title": str(raw.get("catalog_title") or ""),
        "image_url": str(raw.get("image_url") or ""),
    }


def ensure_ready() -> None:
    """Seed default blanks and a connections row."""
    global _ready
    if _ready:
        return
    with _lock:
        if _pg_ok():
            try:
                from app.db import init_db

                init_db()
            except Exception:
                logger.exception("Merch migrations could not be applied")
            try:
                with get_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO merch_connections (id) VALUES (1)
                        ON CONFLICT (id) DO NOTHING
                        """
                    )
                _ready = True
                return
            except Exception:
                logger.exception("Postgres merch seed failed; using JSON store")
        data = _read_json()
        if int(data.get("blanks_version") or 0) < _BLANKS_VERSION:
            current = {str(b.get("id")): b for b in data.get("blanks") or []}
            current.pop("sticker", None)
            for blank in DEFAULT_BLANKS:
                old = current.get(blank["id"]) or {}
                if not old.get("printify_blueprint_id"):
                    current[blank["id"]] = _blank_row({**old, **blank, "variant_ids": []})
            data["blanks"] = list(current.values())
            data["blanks_version"] = _BLANKS_VERSION
            _write_json(data)
        _ready = True


def get_connections(*, include_secrets: bool = False) -> Dict[str, Any]:
    ensure_ready()
    env_shop = (os.getenv("SHOPIFY_SHOP") or "").strip()
    env_domain = (os.getenv("SHOPIFY_STORE_DOMAIN") or "").strip()
    env_client_id = (os.getenv("SHOPIFY_CLIENT_ID") or "").strip()
    env_client_secret = (os.getenv("SHOPIFY_CLIENT_SECRET") or "").strip()
    env_printify = (os.getenv("PRINTIFY_API_TOKEN") or "").strip()
    env_printify_shop = (os.getenv("PRINTIFY_SHOP_ID") or "").strip()

    row: Dict[str, Any] = {}
    if _pg_ok():
        try:
            with get_conn() as conn:
                res = conn.execute("SELECT * FROM merch_connections WHERE id = 1")
                row = dict(res.fetchone() or {})
        except Exception:
            logger.exception("Could not read merch connections from Postgres")
    if not row:
        row = dict((_read_json().get("connections") or {}))

    shop = str(row.get("shopify_shop") or env_shop).strip()
    domain = str(row.get("shopify_store_domain") or env_domain).strip()
    client_id = _dec(str(row.get("shopify_client_id_enc") or "")) or env_client_id
    client_secret = _dec(str(row.get("shopify_client_secret_enc") or "")) or env_client_secret
    token = _dec(str(row.get("printify_token_enc") or "")) or env_printify
    printify_shop = str(row.get("printify_shop_id") or env_printify_shop).strip()
    out = {
        "shopify_shop": shop.replace(".myshopify.com", ""),
        "shopify_store_domain": domain,
        "printify_shop_id": printify_shop,
        "shopify_connected": bool(row.get("shopify_connected")),
        "printify_connected": bool(row.get("printify_connected")),
        "last_error": str(row.get("last_error") or ""),
        "shop_name": str(row.get("shop_name") or ""),
        "has_shopify_client_id": bool(client_id),
        "has_shopify_client_secret": bool(client_secret),
        "has_printify_token": bool(token),
        # Printify tokens are very long, so the mask stays short.
        "printify_token_masked": f"••••...{token[-4:]}" if len(token) > 8 else ("••••" if token else ""),
    }
    if include_secrets:
        out.update(
            {
                "shopify_client_id": client_id,
                "shopify_client_secret": client_secret,
                "printify_token": token,
            }
        )
    return out


def save_connections(payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_ready()
    current = get_connections(include_secrets=True)
    shop = str(payload.get("shopify_shop") or current.get("shopify_shop") or "").strip()
    shop = shop.replace("https://", "").replace(".myshopify.com", "").strip("/")
    domain = str(payload.get("shopify_store_domain") or current.get("shopify_store_domain") or "").strip()
    client_id = str(payload.get("shopify_client_id") or "").strip() or current.get("shopify_client_id") or ""
    client_secret = str(payload.get("shopify_client_secret") or "").strip() or current.get("shopify_client_secret") or ""
    token = str(payload.get("printify_token") or "").strip() or current.get("printify_token") or ""
    printify_shop = str(payload.get("printify_shop_id") or current.get("printify_shop_id") or "").strip()
    record = {
        "shopify_shop": shop,
        "shopify_store_domain": domain,
        "shopify_client_id_enc": _enc(client_id),
        "shopify_client_secret_enc": _enc(client_secret),
        "printify_token_enc": _enc(token),
        "printify_shop_id": printify_shop,
        "shopify_connected": bool(payload.get("shopify_connected", current.get("shopify_connected"))),
        "printify_connected": bool(payload.get("printify_connected", current.get("printify_connected"))),
        "last_error": str(payload.get("last_error") if "last_error" in payload else current.get("last_error") or ""),
        "shop_name": str(payload.get("shop_name") if "shop_name" in payload else current.get("shop_name") or ""),
    }
    if _pg_ok():
        try:
            with get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO merch_connections (
                        id, shopify_shop, shopify_store_domain, shopify_client_id_enc,
                        shopify_client_secret_enc, printify_token_enc, printify_shop_id,
                        shopify_connected, printify_connected, last_error, shop_name, updated_at
                    ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NOW())
                    ON CONFLICT (id) DO UPDATE SET
                        shopify_shop = EXCLUDED.shopify_shop,
                        shopify_store_domain = EXCLUDED.shopify_store_domain,
                        shopify_client_id_enc = EXCLUDED.shopify_client_id_enc,
                        shopify_client_secret_enc = EXCLUDED.shopify_client_secret_enc,
                        printify_token_enc = EXCLUDED.printify_token_enc,
                        printify_shop_id = EXCLUDED.printify_shop_id,
                        shopify_connected = EXCLUDED.shopify_connected,
                        printify_connected = EXCLUDED.printify_connected,
                        last_error = EXCLUDED.last_error,
                        shop_name = EXCLUDED.shop_name,
                        updated_at = NOW()
                    """,
                    (
                        record["shopify_shop"],
                        record["shopify_store_domain"],
                        record["shopify_client_id_enc"],
                        record["shopify_client_secret_enc"],
                        record["printify_token_enc"],
                        record["printify_shop_id"],
                        record["shopify_connected"],
                        record["printify_connected"],
                        record["last_error"],
                        record["shop_name"],
                    ),
                )
            return get_connections()
        except Exception:
            logger.exception("Could not save merch connections to Postgres")
    data = _read_json()
    data["connections"] = record
    _write_json(data)
    return get_connections()


def list_blanks(*, enabled_only: bool = False) -> List[Dict[str, Any]]:
    ensure_ready()
    pg_rows = _pg_rows("SELECT * FROM merch_blanks ORDER BY sort_order, label")
    if pg_rows is None:
        rows = sorted(
            (_blank_row(r) for r in (_read_json().get("blanks") or [])),
            key=lambda r: (r["sort_order"], r["label"]),
        )
    else:
        rows = [_blank_row(r) for r in pg_rows]
    if enabled_only:
        rows = [r for r in rows if r.get("enabled")]
    return rows


def save_blank(payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_ready()
    blank = _blank_row(payload)
    if not blank["id"]:
        raise ValueError("Blank id is required.")
    if _pg_ok():
        try:
            with get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO merch_blanks (
                        id, label, product_type, printify_blueprint_id, printify_provider_id,
                        variant_ids, colors, sizes, print_width, print_height, retail_price_usd,
                        collection_under_15, enabled, sort_order, print_position, design_kind,
                        catalog_title, image_url, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?::jsonb, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NOW())
                    ON CONFLICT (id) DO UPDATE SET
                        label = EXCLUDED.label,
                        product_type = EXCLUDED.product_type,
                        printify_blueprint_id = EXCLUDED.printify_blueprint_id,
                        printify_provider_id = EXCLUDED.printify_provider_id,
                        variant_ids = EXCLUDED.variant_ids,
                        colors = EXCLUDED.colors,
                        sizes = EXCLUDED.sizes,
                        print_width = EXCLUDED.print_width,
                        print_height = EXCLUDED.print_height,
                        retail_price_usd = EXCLUDED.retail_price_usd,
                        collection_under_15 = EXCLUDED.collection_under_15,
                        enabled = EXCLUDED.enabled,
                        sort_order = EXCLUDED.sort_order,
                        print_position = EXCLUDED.print_position,
                        design_kind = EXCLUDED.design_kind,
                        catalog_title = EXCLUDED.catalog_title,
                        image_url = EXCLUDED.image_url,
                        updated_at = NOW()
                    """,
                    (
                        blank["id"],
                        blank["label"],
                        blank["product_type"],
                        blank["printify_blueprint_id"],
                        blank["printify_provider_id"],
                        json.dumps(blank["variant_ids"]),
                        blank["colors"],
                        blank["sizes"],
                        blank["print_width"],
                        blank["print_height"],
                        blank["retail_price_usd"],
                        blank["collection_under_15"],
                        blank["enabled"],
                        blank["sort_order"],
                        blank["print_position"],
                        blank["design_kind"],
                        blank["catalog_title"],
                        blank["image_url"],
                    ),
                )
            return blank
        except Exception:
            logger.exception("Could not save merch blank to Postgres")
    data = _read_json()
    blanks = [_blank_row(r) for r in data.get("blanks") or []]
    found = False
    for idx, row in enumerate(blanks):
        if row["id"] == blank["id"]:
            blanks[idx] = blank
            found = True
            break
    if not found:
        blanks.append(blank)
    data["blanks"] = blanks
    _write_json(data)
    return blank


def _pg_rows(query: str, params: tuple = ()) -> Optional[List[Dict[str, Any]]]:
    if not _pg_ok():
        return None
    try:
        with get_conn() as conn:
            res = conn.execute(query, params)
            return [dict(r) for r in res.fetchall()]
    except Exception:
        logger.exception("Merch Postgres query failed")
        return None


def list_drops(episode_id: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_ready()
    if episode_id:
        rows = _pg_rows(
            "SELECT * FROM merch_drops WHERE episode_id = ? ORDER BY created_at DESC",
            (episode_id,),
        )
    else:
        rows = _pg_rows("SELECT * FROM merch_drops ORDER BY created_at DESC")
    if rows is None:
        rows = list(_read_json().get("drops") or [])
        if episode_id:
            rows = [r for r in rows if r.get("episode_id") == episode_id]
        rows.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return [{**row, "design_gallery": _gallery(row.get("design_gallery"))} for row in rows]


def get_drop(drop_id: str) -> Optional[Dict[str, Any]]:
    for row in list_drops():
        if row.get("id") == drop_id:
            drop = dict(row)
            drop["products"] = list_drop_products(drop_id)
            return drop
    return None


def save_drop(payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_ready()
    row = {
        "id": str(payload.get("id") or new_id("drop")),
        "episode_id": str(payload.get("episode_id") or ""),
        "candidate_id": str(payload.get("candidate_id") or ""),
        "punchline": str(payload.get("punchline") or "").strip(),
        "character_id": str(payload.get("character_id") or "").strip().lower(),
        "pose_id": str(payload.get("pose_id") or "portrait"),
        "status": str(payload.get("status") or "approved"),
        "shopify_collection_handle": str(payload.get("shopify_collection_handle") or ""),
        "error_message": str(payload.get("error_message") or ""),
        "created_at": payload.get("created_at") or _now(),
        "updated_at": _now(),
        **{field: str(payload.get(field) or "") for field in DESIGN_FIELDS if field != "design_gallery"},
        "design_gallery": _gallery(payload.get("design_gallery")),
    }
    design_cols = ", ".join(DESIGN_FIELDS)
    design_marks = ", ".join("?::jsonb" if field == "design_gallery" else "?" for field in DESIGN_FIELDS)
    design_updates = ", ".join(f"{field} = EXCLUDED.{field}" for field in DESIGN_FIELDS)
    design_values = tuple(
        json.dumps(row[field]) if field == "design_gallery" else row[field] for field in DESIGN_FIELDS
    )
    if _pg_ok():
        try:
            with get_conn() as conn:
                conn.execute(
                    f"""
                    INSERT INTO merch_drops (
                        id, episode_id, candidate_id, punchline, character_id, pose_id,
                        status, shopify_collection_handle, error_message, {design_cols},
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, {design_marks}, NOW(), NOW())
                    ON CONFLICT (id) DO UPDATE SET
                        {design_updates},
                        punchline = EXCLUDED.punchline,
                        character_id = EXCLUDED.character_id,
                        pose_id = EXCLUDED.pose_id,
                        status = EXCLUDED.status,
                        shopify_collection_handle = EXCLUDED.shopify_collection_handle,
                        error_message = EXCLUDED.error_message,
                        updated_at = NOW()
                    """,
                    (
                        row["id"],
                        row["episode_id"],
                        row["candidate_id"],
                        row["punchline"],
                        row["character_id"],
                        row["pose_id"],
                        row["status"],
                        row["shopify_collection_handle"],
                        row["error_message"],
                        *design_values,
                    ),
                )
            return get_drop(row["id"]) or row
        except Exception:
            logger.exception("Could not save merch drop to Postgres")
    data = _read_json()
    items = list(data.get("drops") or [])
    replaced = False
    for idx, item in enumerate(items):
        if item.get("id") == row["id"]:
            items[idx] = {**item, **row}
            replaced = True
            break
    if not replaced:
        items.append(row)
    data["drops"] = items
    _write_json(data)
    return get_drop(row["id"]) or row


def list_drop_products(drop_id: str) -> List[Dict[str, Any]]:
    ensure_ready()
    rows = _pg_rows(
        "SELECT * FROM merch_drop_products WHERE drop_id = ? ORDER BY title",
        (drop_id,),
    )
    if rows is None:
        rows = [r for r in (_read_json().get("products") or []) if r.get("drop_id") == drop_id]
    return [{**r, "variant_ids": _ids(r.get("variant_ids")), "mockup_urls": _mockups(r.get("mockup_urls"))} for r in rows]


def save_drop_product(payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_ready()
    row = {
        "id": str(payload.get("id") or new_id("prod")),
        "drop_id": str(payload.get("drop_id") or ""),
        "blank_id": str(payload.get("blank_id") or ""),
        "title": str(payload.get("title") or ""),
        "retail_price_usd": float(payload.get("retail_price_usd") or 0),
        "print_file_url": str(payload.get("print_file_url") or ""),
        "mockup_url": str(payload.get("mockup_url") or ""),
        "mockup_urls": _mockups(payload.get("mockup_urls")),
        "printify_image_id": str(payload.get("printify_image_id") or ""),
        "printify_product_id": str(payload.get("printify_product_id") or ""),
        "shopify_product_id": str(payload.get("shopify_product_id") or ""),
        "shopify_handle": str(payload.get("shopify_handle") or ""),
        "shopify_url": str(payload.get("shopify_url") or ""),
        "status": str(payload.get("status") or "pending"),
        "error_message": str(payload.get("error_message") or ""),
        "variant_ids": _ids(payload.get("variant_ids")),
        "design_id": str(payload.get("design_id") or ""),
        "review_color": str(payload.get("review_color") or ""),
        "updated_at": _now(),
    }
    if _pg_ok():
        try:
            with get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO merch_drop_products (
                        id, drop_id, blank_id, title, retail_price_usd, print_file_url, mockup_url,
                        mockup_urls, printify_image_id, printify_product_id, shopify_product_id, shopify_handle,
                        shopify_url, status, error_message, variant_ids, design_id, review_color, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?, NOW())
                    ON CONFLICT (id) DO UPDATE SET
                        title = EXCLUDED.title,
                        design_id = EXCLUDED.design_id,
                        review_color = EXCLUDED.review_color,
                        retail_price_usd = EXCLUDED.retail_price_usd,
                        print_file_url = EXCLUDED.print_file_url,
                        mockup_url = EXCLUDED.mockup_url,
                        mockup_urls = EXCLUDED.mockup_urls,
                        printify_image_id = EXCLUDED.printify_image_id,
                        printify_product_id = EXCLUDED.printify_product_id,
                        shopify_product_id = EXCLUDED.shopify_product_id,
                        shopify_handle = EXCLUDED.shopify_handle,
                        shopify_url = EXCLUDED.shopify_url,
                        status = EXCLUDED.status,
                        error_message = EXCLUDED.error_message,
                        variant_ids = EXCLUDED.variant_ids,
                        updated_at = NOW()
                    """,
                    (
                        row["id"],
                        row["drop_id"],
                        row["blank_id"],
                        row["title"],
                        row["retail_price_usd"],
                        row["print_file_url"],
                        row["mockup_url"],
                        json.dumps(row["mockup_urls"]),
                        row["printify_image_id"],
                        row["printify_product_id"],
                        row["shopify_product_id"],
                        row["shopify_handle"],
                        row["shopify_url"],
                        row["status"],
                        row["error_message"],
                        json.dumps(row["variant_ids"]),
                        row["design_id"],
                        row["review_color"],
                    ),
                )
            return row
        except Exception:
            logger.exception("Could not save drop product to Postgres")
    data = _read_json()
    items = list(data.get("products") or [])
    replaced = False
    for idx, item in enumerate(items):
        if item.get("id") == row["id"]:
            items[idx] = {**item, **row}
            replaced = True
            break
    if not replaced:
        items.append(row)
    data["products"] = items
    _write_json(data)
    return row


def save_drop_mockups(product_id: str, printify_id: str, shots: List[Dict[str, str]]) -> None:
    """Update only the previews, so a status written meanwhile is kept."""
    ensure_ready()
    shots = _mockups(shots)
    if not shots:
        return
    if _pg_ok():
        try:
            with get_conn() as conn:
                conn.execute(
                    "UPDATE merch_drop_products SET mockup_url = ?, mockup_urls = ?::jsonb "
                    "WHERE id = ? AND printify_product_id = ?",
                    (shots[0]["url"], json.dumps(shots), product_id, printify_id),
                )
            return
        except Exception:
            logger.exception("Could not save drop previews to Postgres")
    data = _read_json()
    for item in data.get("products") or []:
        if item.get("id") == product_id and item.get("printify_product_id") == printify_id:
            item.update(mockup_url=shots[0]["url"], mockup_urls=shots)
            _write_json(data)
            return


def episode_drop_summary(episode_id: str) -> Dict[str, Any]:
    drops = list_drops(episode_id)
    live = [d for d in drops if d.get("status") == "live"]
    latest = drops[0] if drops else None
    products = []
    if latest:
        products = [p for p in list_drop_products(str(latest.get("id"))) if p.get("status") != "skipped"]
        products.sort(key=lambda p: 0 if p.get("mockup_url") else 1)
    urls = [p.get("shopify_url") for p in products if p.get("shopify_url")]
    status = (latest or {}).get("status") or "none"
    return {
        "drop_count": len(drops),
        "live_count": len(live),
        "latest": latest,
        "products": products,
        "urls": urls,
        "status": status,
        "status_label": status_label(status),
    }


_live_cache: Dict[str, Any] = {"at": 0.0, "rows": {}}
_LIVE_TTL_SEC = 30.0


def invalidate_live_products() -> None:
    _live_cache["at"] = 0.0


def live_products_by_episode() -> Dict[str, List[Dict[str, Any]]]:
    """Live Shopify products per episode, cached briefly for the public website."""
    now = time.time()
    if now - float(_live_cache["at"]) < _LIVE_TTL_SEC:
        return _live_cache["rows"]
    found: Dict[str, List[Dict[str, Any]]] = {}
    try:
        rows = _pg_rows(
            """
            SELECT p.*, d.episode_id, d.character_id, b.label AS blank_label, b.sort_order AS blank_order
            FROM merch_drop_products p
            JOIN merch_drops d ON d.id = p.drop_id
            LEFT JOIN merch_blanks b ON b.id = p.blank_id
            WHERE p.status = 'live' AND p.shopify_url <> ''
            ORDER BY d.created_at DESC, b.sort_order
            """
        )
        if rows is None:
            data = _read_json()
            drops = {d.get("id"): d for d in data.get("drops") or []}
            blanks = {b.get("id"): b for b in data.get("blanks") or []}
            rows = []
            for p in data.get("products") or []:
                drop = drops.get(p.get("drop_id"))
                if not drop or p.get("status") != "live" or not p.get("shopify_url"):
                    continue
                blank = blanks.get(p.get("blank_id")) or {}
                rows.append({
                    **p,
                    "episode_id": drop.get("episode_id"),
                    "character_id": drop.get("character_id"),
                    "blank_label": blank.get("label") or "",
                    "blank_order": blank.get("sort_order") or 0,
                })
            rows.sort(key=lambda r: int(r.get("blank_order") or 0))
        for row in rows:
            found.setdefault(str(row.get("episode_id") or ""), []).append(row)
    except Exception:
        logger.exception("Could not load live merch products")
    _live_cache["rows"] = found
    _live_cache["at"] = now
    return found


def storefront_url(conn: Optional[Dict[str, Any]] = None) -> str:
    """Public Shopify storefront URL from the connected shop domain."""
    info = conn if conn is not None else get_connections()
    domain = str(info.get("shopify_store_domain") or "").strip()
    if not domain and info.get("shopify_shop"):
        domain = f"{info['shopify_shop']}.myshopify.com"
    domain = domain.replace("https://", "").replace("http://", "").strip().strip("/")
    return f"https://{domain}" if domain else ""


def dashboard_snapshot() -> Dict[str, Any]:
    conn = get_connections()
    drops = list_drops()
    live_products = 0
    for drop in drops:
        if drop.get("status") != "live":
            continue
        live_products += len(
            [p for p in list_drop_products(str(drop.get("id"))) if p.get("status") == "live"]
        )
    connected = bool(conn.get("printify_connected"))
    return {
        "connected": connected,
        "shopify_connected": bool(conn.get("shopify_connected")),
        "printify_connected": bool(conn.get("printify_connected")),
        "shop_name": conn.get("shop_name") or conn.get("shopify_store_domain") or conn.get("shopify_shop"),
        "catalog_url": "/merch-products",
        "store_url": storefront_url(conn),
        "drop_count": len(drops),
        "live_drop_count": len([d for d in drops if d.get("status") == "live"]),
        "live_product_count": live_products,
        "last_error": conn.get("last_error") or "",
    }
