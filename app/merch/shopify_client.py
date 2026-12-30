"""Shopify Admin API client using the 2026 client-credentials grant."""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional

import requests

from app.merch import store

logger = logging.getLogger("app.merch.shopify")

API_VERSION = (os.getenv("SHOPIFY_API_VERSION") or "2026-10").strip()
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


def collection_tag(handle: str) -> str:
    return f"crashout-{handle}"


def _collection_title(handle: str) -> str:
    return {
        "episode-drops": "Episode Drops",
        "under-15": "Under $15",
        "group": "Group",
        "text": "Text",
    }.get(handle, handle.replace("-", " ").title())


def _collection_by_title(title: str) -> Dict[str, Any]:
    data = graphql(
        """
        query($query: String!) {
          collections(first: 10, query: $query) { nodes { id handle title sources { title } } }
        }
        """,
        {"query": f"title:{title}"},
    )
    wanted = title.strip().lower()
    for node in ((data.get("collections") or {}).get("nodes") or []):
        if str(node.get("title") or "").strip().lower() == wanted:
            return node
    return {}


def _tag_source(handle: str) -> Dict[str, Any]:
    tag = collection_tag(handle)
    return {
        "source": {
            "title": f"Tagged {tag}",
            "inclusion": {
                "matchType": "ALL",
                "conditions": [{"productTag": {"relation": "TAGGED_WITH", "values": [tag], "matchType": "ANY"}}],
            },
        }
    }


def _errors(data: Dict[str, Any], key: str) -> None:
    errors = (data.get(key) or {}).get("userErrors") or []
    if errors:
        raise ShopifyError(f"{key} failed: {errors}")


def _publish_like_product(collection_gid: str, product_gid: str) -> None:
    """Show a new collection wherever its product is shown. Needs the publications scopes."""
    try:
        data = graphql(
            """
            query($id: ID!) {
              product(id: $id) { resourcePublicationsV2(first: 20) { nodes { publication { id } } } }
            }
            """,
            {"id": product_gid},
        )
        nodes = (((data.get("product") or {}).get("resourcePublicationsV2") or {}).get("nodes")) or []
        targets = [{"publicationId": n["publication"]["id"]} for n in nodes if (n.get("publication") or {}).get("id")]
        if not targets:
            return
        result = graphql(
            """
            mutation($id: ID!, $input: [PublicationInput!]!) {
              publishablePublish(id: $id, input: $input) { userErrors { field message } }
            }
            """,
            {"id": collection_gid, "input": targets},
        )
        _errors(result, "publishablePublish")
    except Exception as exc:
        logger.info("Could not publish collection %s: %s", collection_gid, exc)


def _add_product_to_collection(collection_gid: str, product_gid: str) -> None:
    """Put the product in a manual collection. Smart collections ignore this."""
    if not collection_gid or not product_gid:
        return
    try:
        result = graphql(
            """
            mutation($id: ID!, $productIds: [ID!]!) {
              collectionAddProducts(id: $id, productIds: $productIds) { userErrors { field message } }
            }
            """,
            {"id": collection_gid, "productIds": [product_gid]},
        )
        errors = ((result.get("collectionAddProducts") or {}).get("userErrors") or [])
        if errors:
            logger.info("Shopify collection add %s: %s", collection_gid, errors)
    except ShopifyError as exc:
        logger.info("Shopify collection add %s: %s", collection_gid, exc)


def ensure_collection(handle: str, product_gid: str = "") -> str:
    """Find or create a collection that holds every product tagged for it."""
    data = graphql(
        """
        query($identifier: CollectionIdentifierInput!) {
          collectionByIdentifier(identifier: $identifier) { id sources { title } }
        }
        """,
        {"identifier": {"handle": handle}},
    )
    node = data.get("collectionByIdentifier") or {}
    source = _tag_source(handle)
    if not node.get("id"):
        node = _collection_by_title(_collection_title(handle))
    if node.get("id"):
        titles = {s.get("title") for s in node.get("sources") or []}
        if source["source"]["title"] not in titles:
            try:
                result = graphql(
                    """
                    mutation($collection: CollectionUpdateInput!) {
                      collectionUpdate(collection: $collection) { userErrors { field message } }
                    }
                    """,
                    {"collection": {"id": node["id"], "sourcesToCreate": [source]}},
                )
                _errors(result, "collectionUpdate")
            except ShopifyError as exc:
                logger.info("Shopify collection %s stayed as it is: %s", handle, exc)
        _add_product_to_collection(node["id"], product_gid)
        return node["id"]
    result = graphql(
        """
        mutation($collection: CollectionCreateInput!) {
          collectionCreate(collection: $collection) { collection { id } userErrors { field message } }
        }
        """,
        {"collection": {"title": _collection_title(handle), "handle": handle, "sources": [source]}},
    )
    _errors(result, "collectionCreate")
    cid = ((result.get("collectionCreate") or {}).get("collection") or {}).get("id")
    if not cid:
        raise ShopifyError(f"Shopify did not create collection {handle}.")
    if product_gid:
        _publish_like_product(cid, product_gid)
    return cid


def add_product_to_collections(product_gid: str, handles: List[str], extra_tags: Optional[List[str]] = None) -> List[str]:
    handles = [h for h in handles if h]
    tags = [collection_tag(h) for h in handles]
    tags.extend(tag for tag in (extra_tags or []) if tag and tag not in tags)
    if not tags:
        return []
    result = graphql(
        "mutation($id: ID!, $tags: [String!]!) { tagsAdd(id: $id, tags: $tags) { userErrors { field message } } }",
        {"id": product_gid, "tags": tags},
    )
    _errors(result, "tagsAdd")
    added = []
    for handle in handles:
        try:
            ensure_collection(handle, product_gid)
            added.append(handle)
        except ShopifyError as exc:
            logger.warning("Shopify collection %s: %s", handle, exc)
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
