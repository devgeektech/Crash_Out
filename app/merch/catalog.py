"""Match merch products to the Printify catalog."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from app.merch import printify_client as printify
from app.merch import store

# Preferred blueprint titles, then a search word.
_PREFERENCES = {
    "oversized-tee": (["Unisex Jersey Short Sleeve Tee", "Unisex Heavy Cotton Tee"], "tee"),
    "hoodie": (["Unisex Heavy Blend Hooded Sweatshirt", "Unisex Heavy Blend™ Hooded Sweatshirt"], "hoodie"),
    "sweatshirt": (["Unisex Heavy Blend Crewneck Sweatshirt", "Unisex Heavy Blend™ Crewneck Sweatshirt"], "sweatshirt"),
    "mug": (["Mug 11oz", "Ceramic Mug, (11oz, 15oz)"], "mug"),
    "cap": (["Trucker Caps", "Trucker Cap", "Dad Hat"], "cap"),
}
_EXCLUDE = ("kid", "youth", "toddler", "baby", "infant", "dog", "pet", "women", "embroider", "leather patch")
_MAX_VARIANTS = 100


def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _split(text: str) -> List[str]:
    return [part.strip() for part in str(text or "").split(",") if part.strip()]


def search_blueprints(query: str, limit: int = 30) -> List[Dict[str, Any]]:
    words = [w for w in re.split(r"\s+", (query or "").lower()) if w]
    if not words:
        return []
    rows = []
    for bp in printify.list_blueprints():
        hay = f"{bp['title']} {bp['brand']} {bp['model']}".lower()
        if all(w in hay for w in words):
            rows.append(bp)
    rows.sort(key=lambda b: (any(x in b["title"].lower() for x in _EXCLUDE), len(b["title"])))
    return rows[:limit]


def providers(blueprint_id: int) -> List[Dict[str, Any]]:
    rows = []
    for p in printify.list_providers(blueprint_id):
        methods = [str(m).lower() for m in p.get("decoration_methods") or []]
        embroidery_only = bool(methods) and all("embroider" in m for m in methods)
        rows.append({**p, "methods": methods, "embroidery_only": embroidery_only})
    rows.sort(key=lambda p: (p["embroidery_only"], 0 if p.get("id") == 99 else 1))
    return rows


def _option(variant: Dict[str, Any], key: str) -> str:
    options = variant.get("options") or {}
    for name, value in options.items():
        if key in str(name).lower():
            return str(value)
    return ""


def front_placeholder(variant: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The front print area, preferring printed methods over embroidery."""
    spots = [
        p for p in variant.get("placeholders") or []
        if "embroider" not in f"{p.get('position')} {p.get('decoration_method')}".lower()
    ]
    if not spots:
        return None
    for spot in spots:
        if spot.get("position") == "front":
            return spot
    for spot in spots:
        if str(spot.get("position") or "").startswith("front"):
            return spot
    return spots[0]


def _color_match(wanted: str, actual: str) -> bool:
    w, a = _norm(wanted), _norm(actual)
    return a in (w, f"solid{w}", f"{w}solid")


def _size_match(wanted: str, actual: str) -> bool:
    aliases = {"xxl": "2xl", "xxxl": "3xl", "onesize": "onesize", "os": "onesize", "osfa": "onesize"}
    w, a = _norm(wanted), _norm(actual)
    return aliases.get(w, w) == aliases.get(a, a)


def match_variants(variants: List[Dict[str, Any]], colors: str, sizes: str) -> List[int]:
    want_colors, want_sizes = _split(colors), _split(sizes)
    usable = [v for v in variants if front_placeholder(v)]
    has_color = any(_option(v, "color") for v in usable)
    has_size = any(_option(v, "size") for v in usable)
    picked = []
    for v in usable:
        if has_color and want_colors and not any(_color_match(c, _option(v, "color")) for c in want_colors):
            continue
        if has_size and want_sizes and not any(_size_match(s, _option(v, "size")) for s in want_sizes):
            continue
        picked.append(int(v["id"]))
    return picked[:_MAX_VARIANTS]


def missing_colors(variants: List[Dict[str, Any]], chosen: List[int], colors: str) -> List[str]:
    ids = set(chosen)
    present = [_option(v, "color") for v in variants if int(v["id"]) in ids]
    return [c for c in _split(colors) if not any(_color_match(c, p) for p in present)]


def apply_selection(blank: Dict[str, Any], blueprint_id: int, provider_id: int,
                    variant_ids: List[int]) -> Dict[str, Any]:
    variants = printify.list_variants(blueprint_id, provider_id)
    wanted = {int(v) for v in variant_ids}
    chosen = [v for v in variants if int(v["id"]) in wanted and front_placeholder(v)]
    if not chosen:
        raise ValueError("Choose at least one printable variant.")
    if len(chosen) > _MAX_VARIANTS:
        raise ValueError(f"Printify allows up to {_MAX_VARIANTS} variants per product.")
    position = front_placeholder(chosen[0])["position"]
    spots = []
    for v in chosen:
        spot = next((p for p in v.get("placeholders") or [] if p.get("position") == position), None)
        if spot:
            spots.append((v, spot))
    # Size the placement against the smallest area so nothing is cropped.
    smallest = min((s for _, s in spots), key=lambda s: int(s.get("width") or 0) * int(s.get("height") or 0))
    bp = next((b for b in printify.list_blueprints() if b["id"] == int(blueprint_id)), {})
    provider = next((p for p in printify.list_providers(blueprint_id) if int(p.get("id") or 0) == int(provider_id)), {})
    title = " · ".join(x for x in (bp.get("title"), provider.get("title")) if x)
    return store.save_blank({
        **blank,
        "printify_blueprint_id": int(blueprint_id),
        "printify_provider_id": int(provider_id),
        "variant_ids": [int(v["id"]) for v, _ in spots],
        "print_position": position,
        "print_width": int(smallest.get("width") or blank.get("print_width") or 4500),
        "print_height": int(smallest.get("height") or blank.get("print_height") or 5400),
        "catalog_title": title,
    })


def _candidates(blank: Dict[str, Any]) -> List[Dict[str, Any]]:
    titles, word = _PREFERENCES.get(str(blank.get("id")), ([], str(blank.get("label") or "")))
    everything = printify.list_blueprints()
    preferred = [b for t in titles for b in everything if _norm(b["title"]) == _norm(t)]
    rest = [b for b in search_blueprints(word, 12) if not any(x in b["title"].lower() for x in _EXCLUDE)]
    seen, out = set(), []
    for b in preferred + rest:
        if b["id"] not in seen:
            seen.add(b["id"])
            out.append(b)
    return out[:5]


def auto_match(blank: Dict[str, Any]) -> Tuple[bool, str]:
    """Pick a catalog product that offers every wanted color."""
    for bp in _candidates(blank):
        for provider in providers(bp["id"])[:3]:
            if provider["embroidery_only"]:
                continue
            variants = printify.list_variants(bp["id"], provider["id"])
            chosen = match_variants(variants, blank.get("colors") or "", blank.get("sizes") or "")
            if chosen and not missing_colors(variants, chosen, blank.get("colors") or ""):
                saved = apply_selection(blank, bp["id"], provider["id"], chosen)
                return True, saved.get("catalog_title") or bp["title"]
    return False, f"No automatic match for {blank.get('label')}."
