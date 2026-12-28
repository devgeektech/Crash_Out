"""Printify API client for uploads, product create, and Shopify publish."""
from __future__ import annotations

import base64
import logging
import time
from typing import Any, Dict, List, Optional

import requests

from app.merch import store

logger = logging.getLogger("app.merch.printify")

BASE = "https://api.printify.com/v1"
USER_AGENT = "CrashOutStudio/1.0"


class PrintifyError(RuntimeError):
    pass


def _creds() -> Dict[str, Any]:
    return store.get_connections(include_secrets=True)


def configured() -> bool:
    creds = _creds()
    return bool(creds.get("printify_token") and creds.get("printify_shop_id"))


def _headers() -> Dict[str, str]:
    token = str(_creds().get("printify_token") or "")
    if not token:
        raise PrintifyError("Printify API token is required.")
    return {
        "Authorization": f"Bearer {token}",
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
    }


def _shop_id() -> str:
    shop_id = str(_creds().get("printify_shop_id") or "").strip()
    if not shop_id:
        raise PrintifyError("Printify shop ID is required.")
    return shop_id


def _request(method: str, path: str, **kwargs: Any) -> Any:
    url = f"{BASE}{path}"
    headers = _headers()
    for attempt in range(3):
        try:
            resp = requests.request(method, url, headers=headers, timeout=120, **kwargs)
        except requests.RequestException as exc:
            raise PrintifyError(f"Printify {method} {path} could not be reached: {exc}") from exc
        if resp.status_code != 429 or attempt == 2:
            break
        wait = str(resp.headers.get("Retry-After") or "")
        time.sleep(min(30.0, float(wait)) if wait.isdigit() else 5.0 * (attempt + 1))
    if resp.status_code >= 400:
        raise PrintifyError(f"Printify {method} {path} failed ({resp.status_code}): {resp.text[:400]}")
    if not resp.content:
        return {}
    try:
        return resp.json()
    except Exception:
        return {"raw": resp.text}


def list_shops() -> List[Dict[str, Any]]:
    data = _request("GET", "/shops.json")
    return data if isinstance(data, list) else []


def test_connection() -> Dict[str, Any]:
    shops = list_shops()
    wanted = _shop_id()
    match = next((s for s in shops if str(s.get("id")) == wanted), None)
    if not match:
        raise PrintifyError(f"Printify shop {wanted} was not found on this account.")
    channel = str(match.get("sales_channel") or "").lower()
    if channel != "shopify":
        raise PrintifyError(
            f"Printify shop {wanted} is not connected to Shopify (sales channel: {channel or 'none'})."
        )
    return {
        "shop_id": str(match.get("id")),
        "title": match.get("title") or "",
        "sales_channel": match.get("sales_channel") or "",
    }


def upload_image(file_name: str, *, url: str = "", data: Optional[bytes] = None) -> Dict[str, Any]:
    """Upload by URL (preferred for large files) or by contents."""
    body: Dict[str, Any] = {"file_name": file_name}
    if url:
        body["url"] = url
    elif data:
        body["contents"] = base64.b64encode(data).decode("ascii")
    else:
        raise PrintifyError("No image to upload.")
    result = _request("POST", "/uploads/images.json", json=body)
    if not result.get("id"):
        raise PrintifyError("Printify upload did not return an image id.")
    return result


def get_upload(image_id: str) -> Dict[str, Any]:
    return _request("GET", f"/uploads/{image_id}.json")


def placements(image_id: str, image_w: int, image_h: int, area_w: int, area_h: int,
               *, wrap: bool = False) -> List[Dict[str, Any]]:
    """Fit the design inside the print area. Scale is relative to the area width."""
    image_w, image_h = max(1, int(image_w or 1)), max(1, int(image_h or 1))
    area_w, area_h = max(1, int(area_w or 1)), max(1, int(area_h or 1))
    fit_height = (area_h / area_w) * (image_w / image_h)
    if wrap:
        scale = min(0.42, fit_height * 0.9)
        return [{"id": image_id, "x": x, "y": 0.5, "scale": round(scale, 4), "angle": 0} for x in (0.25, 0.75)]
    scale = min(1.0, fit_height)
    return [{"id": image_id, "x": 0.5, "y": 0.5, "scale": round(scale, 4), "angle": 0}]


def create_product(
    *,
    title: str,
    description: str,
    blueprint_id: int,
    provider_id: int,
    variant_ids: List[int],
    images: List[Dict[str, Any]],
    price_cents: int,
    position: str = "front",
    tags: Optional[List[str]] = None,
) -> Dict[str, Any]:
    if not variant_ids:
        raise PrintifyError("At least one Printify variant ID is required.")
    variants = [
        {"id": int(vid), "price": int(price_cents), "is_enabled": True}
        for vid in variant_ids
    ]
    body = {
        "title": title,
        "description": description,
        "blueprint_id": int(blueprint_id),
        "print_provider_id": int(provider_id),
        "variants": variants,
        "print_areas": [
            {
                "variant_ids": [int(vid) for vid in variant_ids],
                "placeholders": [
                    {
                        "position": position or "front",
                        "images": images,
                    }
                ],
            }
        ],
        "tags": tags or [],
    }
    return _request("POST", f"/shops/{_shop_id()}/products.json", json=body)


def publish_product(product_id: str) -> Dict[str, Any]:
    return _request(
        "POST",
        f"/shops/{_shop_id()}/products/{product_id}/publish.json",
        json={
            "title": True,
            "description": True,
            "images": True,
            "variants": True,
            "tags": True,
            "keyFeatures": True,
            "shipping_template": True,
        },
    )


def get_blueprint(blueprint_id: int) -> Dict[str, Any]:
    def load() -> List[Dict[str, Any]]:
        b = _request("GET", f"/catalog/blueprints/{int(blueprint_id)}.json") or {}
        return [{
            "id": int(blueprint_id),
            "title": str(b.get("title") or ""),
            "brand": str(b.get("brand") or ""),
            "model": str(b.get("model") or ""),
            "image": (b.get("images") or [""])[0],
        }]
    return _cached(f"b{int(blueprint_id)}", load)[0]


def get_product(product_id: str) -> Dict[str, Any]:
    return _request("GET", f"/shops/{_shop_id()}/products/{product_id}.json")


def delete_product(product_id: str) -> None:
    _request("DELETE", f"/shops/{_shop_id()}/products/{product_id}.json")


def list_orders(*, max_pages: int = 50) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    shop = _shop_id()
    for page in range(1, max_pages + 1):
        data = _request("GET", f"/shops/{shop}/orders.json", params={"limit": 10, "page": page})
        rows.extend(o for o in (data or {}).get("data") or [] if isinstance(o, dict))
        if page >= int((data or {}).get("last_page") or 1):
            break
    return rows


def list_blueprints() -> List[Dict[str, Any]]:
    def load() -> List[Dict[str, Any]]:
        data = _request("GET", "/catalog/blueprints.json")
        return [
            {
                "id": int(b.get("id")),
                "title": str(b.get("title") or ""),
                "brand": str(b.get("brand") or ""),
                "model": str(b.get("model") or ""),
                "image": (b.get("images") or [""])[0],
            }
            for b in (data if isinstance(data, list) else [])
            if b.get("id")
        ]
    return _cached("blueprints", load)


def list_providers(blueprint_id: int) -> List[Dict[str, Any]]:
    def load() -> List[Dict[str, Any]]:
        data = _request("GET", f"/catalog/blueprints/{int(blueprint_id)}/print_providers.json")
        return data if isinstance(data, list) else []
    return _cached(f"p{int(blueprint_id)}", load)


def wait_for_shopify_product(product_id: str, *, timeout_sec: int = 90) -> Dict[str, Any]:
    deadline = time.time() + timeout_sec
    last: Dict[str, Any] = {}
    while time.time() < deadline:
        last = get_product(product_id)
        external = last.get("external") or {}
        if external.get("id"):
            return last
        time.sleep(4)
    return last


_CATALOG_CACHE: Dict[str, Any] = {}


def _cached(key: str, load: Any) -> List[Dict[str, Any]]:
    hit = _CATALOG_CACHE.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    rows = load()
    _CATALOG_CACHE[key] = (time.time(), rows)
    return rows


def list_variants(blueprint_id: int, provider_id: int) -> List[Dict[str, Any]]:
    def load() -> List[Dict[str, Any]]:
        data = _request(
            "GET",
            f"/catalog/blueprints/{int(blueprint_id)}/print_providers/{int(provider_id)}/variants.json",
            params={"show-out-of-stock": 1},
        )
        return list((data or {}).get("variants") or []) if isinstance(data, dict) else []
    return _cached(f"v{int(blueprint_id)}-{int(provider_id)}", load)
