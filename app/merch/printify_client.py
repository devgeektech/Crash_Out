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
    resp = requests.request(method, url, headers=_headers(), timeout=60, **kwargs)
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
    return {
        "shop_id": str(match.get("id")),
        "title": match.get("title") or "",
        "sales_channel": match.get("sales_channel") or "",
    }


def upload_image(file_path: str, file_name: str) -> Dict[str, Any]:
    with open(file_path, "rb") as fh:
        encoded = base64.b64encode(fh.read()).decode("ascii")
    data = _request(
        "POST",
        f"/shops/{_shop_id()}/uploads/images.json",
        json={"file_name": file_name, "contents": encoded},
    )
    if not data.get("id"):
        raise PrintifyError("Printify upload did not return an image id.")
    return data


def create_product(
    *,
    title: str,
    description: str,
    blueprint_id: int,
    provider_id: int,
    variant_ids: List[int],
    image_id: str,
    price_cents: int,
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
                        "position": "front",
                        "images": [
                            {
                                "id": image_id,
                                "x": 0.5,
                                "y": 0.5,
                                "scale": 1,
                                "angle": 0,
                            }
                        ],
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


def get_product(product_id: str) -> Dict[str, Any]:
    return _request("GET", f"/shops/{_shop_id()}/products/{product_id}.json")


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
