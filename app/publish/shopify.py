"""Shopify / Printify listing publish — local stub until store APIs are connected."""
from __future__ import annotations

import time
from typing import Any, Dict


def publish_shopify_listing(*, listing: Dict[str, Any], punchline: str) -> Dict[str, Any]:
    title = str((listing or {}).get("product_title") or punchline or "Crash Out Merch").strip()
    permalink = str((listing or {}).get("store_permalink") or "").strip() or None
    # Placeholder success so Gate 4 UI can be validated end-to-end.
    return {
        "status": "published",
        "mode": "dummy",
        "platform": "shopify",
        "message": f"Shopify listing marked published (stub): {title}",
        "url": permalink,
        "published_at": time.time(),
        "raw": {"product_title": title, "stub": True},
    }
