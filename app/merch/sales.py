"""Merch sales totals from Printify orders."""
from __future__ import annotations

import threading
import time
from typing import Any, Dict

from app.merch import printify_client as printify

_TTL = 600
_lock = threading.Lock()
_cache: Dict[str, Any] = {"at": 0.0, "value": None}


def summarize(orders: list) -> Dict[str, Any]:
    cents = count = items = 0
    for order in orders:
        if str(order.get("status") or "").lower() == "canceled":
            continue
        if (order.get("metadata") or {}).get("is_reprint"):
            continue
        lines = [l for l in order.get("line_items") or [] if str(l.get("status") or "").lower() != "canceled"]
        if not lines:
            continue
        count += 1
        for line in lines:
            qty = int(line.get("quantity") or 0)
            items += qty
            cents += int((line.get("metadata") or {}).get("price") or 0) * qty
    return {"revenue": cents / 100, "orders": count, "items": items}


def totals() -> Dict[str, Any]:
    with _lock:
        if _cache["value"] is not None and time.time() - _cache["at"] < _TTL:
            return dict(_cache["value"])
    value = summarize(printify.list_orders())
    with _lock:
        _cache.update(at=time.time(), value=value)
    return dict(value)
