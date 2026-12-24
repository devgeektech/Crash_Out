"""Shopify Admin API client using the 2026 client-credentials grant."""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

import requests

from app.merch import store

logger = logging.getLogger("app.merch.shopify")

API_VERSION = "2025-10"
_TOKEN: Dict[str, Any] = {"value": "", "expires_at": 0.0, "shop": ""}


class ShopifyError(RuntimeError):
    pass


def _creds() -> Dict[str, Any]:
    return store.get_connections(include_secrets=True)


def configured() -> bool:
    creds = _creds()
    return bool(
        creds.get("shopify_shop")
        and creds.get("shopify_client_id")
        and creds.get("shopify_client_secret")
    )


def access_token() -> str:
    creds = _creds()
    shop = str(creds.get("shopify_shop") or "").strip()
    if not configured():
        raise ShopifyError("Shopify Client ID, Client secret, and shop domain are required.")
    now = time.time()
    if _TOKEN["value"] and _TOKEN["shop"] == shop and now < float(_TOKEN["expires_at"]) - 60:
        return str(_TOKEN["value"])
    url = f"https://{shop}.myshopify.com/admin/oauth/access_token"
    resp = requests.post(
        url,
        data={
            "grant_type": "client_credentials",
            "client_id": creds["shopify_client_id"],
            "client_secret": creds["shopify_client_secret"],
        },
        timeout=30,
    )
    if resp.status_code >= 400:
        raise ShopifyError(f"Shopify token request failed ({resp.status_code}): {resp.text[:300]}")
    payload = resp.json() if resp.content else {}
    token = str(payload.get("access_token") or "")
    if not token:
        raise ShopifyError("Shopify token response did not include an access token.")
    _TOKEN["value"] = token
    _TOKEN["shop"] = shop
    _TOKEN["expires_at"] = now + int(payload.get("expires_in") or 86399)
    return token


def graphql(query: str, variables: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    creds = _creds()
    shop = str(creds.get("shopify_shop") or "").strip()
    token = access_token()
    url = f"https://{shop}.myshopify.com/admin/api/{API_VERSION}/graphql.json"
    resp = requests.post(
        url,
        headers={
            "X-Shopify-Access-Token": token,
            "Content-Type": "application/json",
        },
        json={"query": query, "variables": variables or {}},
        timeout=45,
    )
    if resp.status_code >= 400:
        raise ShopifyError(f"Shopify GraphQL failed ({resp.status_code}): {resp.text[:400]}")
    payload = resp.json() if resp.content else {}
    if payload.get("errors"):
        raise ShopifyError(str(payload["errors"])[:400])
    return payload.get("data") or {}


def test_connection() -> Dict[str, Any]:
    data = graphql("{ shop { name myshopifyDomain primaryDomain { url host } } }")
    shop = data.get("shop") or {}
    return {
        "name": shop.get("name") or "",
        "myshopify_domain": shop.get("myshopifyDomain") or "",
        "store_domain": ((shop.get("primaryDomain") or {}).get("host") or ""),
        "store_url": ((shop.get("primaryDomain") or {}).get("url") or ""),
    }


def collection_id(handle: str) -> Optional[str]:
    handle = (handle or "").strip()
    if not handle:
        return None
    data = graphql(
        "query($handle: String!) { collectionByHandle(handle: $handle) { id } }",
        {"handle": handle},
    )
    node = data.get("collectionByHandle") or {}
    return node.get("id")


def add_product_to_collections(product_gid: str, handles: List[str]) -> List[str]:
    added = []
    for handle in handles:
        cid = collection_id(handle)
        if not cid:
            logger.info("Shopify collection handle not found: %s", handle)
            continue
        data = graphql(
            """
            mutation($id: ID!, $productIds: [ID!]!) {
              collectionAddProducts(id: $id, productIds: $productIds) {
                userErrors { field message }
              }
            }
            """,
            {"id": cid, "productIds": [product_gid]},
        )
        errors = ((data.get("collectionAddProducts") or {}).get("userErrors") or [])
        if errors:
            logger.warning("collectionAddProducts %s: %s", handle, errors)
            continue
        added.append(handle)
    return added


def set_product_metafields(product_gid: str, fields: Dict[str, str]) -> None:
    metafields = []
    for key, value in fields.items():
        if not value:
            continue
        metafields.append(
            {
                "ownerId": product_gid,
                "namespace": "crashout",
                "key": key,
                "type": "single_line_text_field",
                "value": str(value)[:255],
            }
        )
    if not metafields:
        return
    data = graphql(
        """
        mutation($metafields: [MetafieldsSetInput!]!) {
          metafieldsSet(metafields: $metafields) {
            userErrors { field message }
          }
        }
        """,
        {"metafields": metafields},
    )
    errors = ((data.get("metafieldsSet") or {}).get("userErrors") or [])
    if errors:
        raise ShopifyError(f"metafieldsSet failed: {errors}")


def product_details(product_gid: str) -> Dict[str, Any]:
    data = graphql(
        """
        query($id: ID!) {
          product(id: $id) {
            id
            handle
            onlineStoreUrl
            title
          }
        }
        """,
        {"id": product_gid},
    )
    return data.get("product") or {}


def gid_from_numeric(product_id: str) -> str:
    raw = str(product_id or "").strip()
    if raw.startswith("gid://"):
        return raw
    return f"gid://shopify/Product/{raw}"
