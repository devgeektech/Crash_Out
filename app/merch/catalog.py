"""Raw products from the Printify catalog that the app turns into merch."""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Iterable, List, Optional

from app.merch import printify_client as printify
from app.merch import store

logger = logging.getLogger("app.merch.catalog")

GENERATED_TAG = "crash-out-studio"
MAX_VARIANTS = 100
_CATEGORIES = (
    ("Hoodies", r"\bhood(ie|ed)", 54.0),
    ("Sweatshirts", r"\b(sweatshirt|crew ?neck sweat)", 48.0),
    ("T-shirts", r"\b(t-?shirts?|tees?|shirts?|tank)", 34.0),
    ("Mugs", r"\b(mugs?|tumblers?|cups?|bottles?)\b", 22.0),
    ("Caps", r"\b(caps?|hats?|beanies?)\b", 28.0),
    ("Bags", r"\b(bags?|totes?|backpacks?)\b", 28.0),
    ("Posters", r"\b(posters?|canvas|prints?)\b", 25.0),
    ("Stickers", r"\bstickers?\b", 8.0),
)
CATEGORY_ORDER = ["T-shirts", *(c for c, _, _ in _CATEGORIES if c != "T-shirts"), "Other"]
_APPAREL = ("S", "M", "L", "XL", "2XL")
_SIZE_ORDER = ["XS", "S", "M", "L", "XL", "2XL", "XXL", "3XL", "4XL", "5XL"]
_SWATCHES = {
    "black": "#111111", "white": "#ffffff", "navy": "#1f2a44", "red": "#c8102e", "royal": "#2a4fbf",
    "blue": "#2f6fd6", "green": "#2e7d32", "forest": "#1f4d2b", "pink": "#f4a6c1", "purple": "#6a3fa0",
    "yellow": "#f5d33b", "gold": "#e0a526", "orange": "#f07c1e", "maroon": "#6b1f2a", "sand": "#d8c7a8",
    "grey": "#9a9a9a", "gray": "#9a9a9a", "charcoal": "#4a4a4a", "pepper": "#4f4f4f", "ash": "#d9d9d9",
    "brown": "#6b4a2f", "natural": "#efe6d2", "ivory": "#f4efdc", "cream": "#f3ead3", "khaki": "#b8a77a",
    "olive": "#6b6b3a", "teal": "#1f7a7a", "burgundy": "#7a1f35", "silver": "#c0c0c0", "heather": "#a7a9ac",
}


def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def split(text: Any) -> List[str]:
    if isinstance(text, (list, tuple)):
        return [str(t).strip() for t in text if str(t).strip()]
    return [part.strip() for part in str(text or "").split(",") if part.strip()]


def category_of(title: str) -> str:
    text = str(title or "").lower()
    return next((label for label, pattern, _ in _CATEGORIES if re.search(pattern, text)), "Other")


def default_price(category: str) -> float:
    return next((price for label, _, price in _CATEGORIES if label == category), 30.0)


def swatch(name: str) -> str:
    text = str(name or "").lower()
    if text in _SWATCHES:
        return _SWATCHES[text]
    return next((hex_ for key, hex_ in _SWATCHES.items() if key in text), "")


def _option(variant: Dict[str, Any], key: str) -> str:
    opts = {str(n).lower(): str(v) for n, v in (variant.get("options") or {}).items()}
    for name, value in opts.items():
        if key in name:
            return value
    if key == "size":
        # Posters, stickers and the like name their second option differently.
        return next((v for n, v in opts.items() if "color" not in n), "")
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


def _printable(blueprint_id: int, provider_id: int) -> List[Dict[str, Any]]:
    return [v for v in printify.list_variants(blueprint_id, provider_id) if front_placeholder(v)]


def _size_key(size: str) -> tuple:
    upper = size.upper()
    return (_SIZE_ORDER.index(upper), "") if upper in _SIZE_ORDER else (len(_SIZE_ORDER), upper)


def options(blueprint_id: int, provider_id: int) -> Dict[str, List[str]]:
    variants = _printable(blueprint_id, provider_id)
    colors = list(dict.fromkeys(c for c in (_option(v, "color") for v in variants) if c))
    sizes = list(dict.fromkeys(s for s in (_option(v, "size") for v in variants) if s))
    colors.sort(key=lambda c: (0 if c.lower() == "black" else 1 if c.lower() == "white" else 2, c.lower()))
    sizes.sort(key=_size_key)
    return {"colors": colors, "sizes": sizes}


def match_variants(variants: List[Dict[str, Any]], colors: Iterable[str], sizes: Iterable[str]) -> List[int]:
    want_colors = {_norm(c) for c in colors}
    want_sizes = {_norm(s) for s in sizes}
    usable = [v for v in variants if front_placeholder(v)]
    has_color = any(_option(v, "color") for v in usable)
    has_size = any(_option(v, "size") for v in usable)
    picked = []
    for v in usable:
        if has_color and _norm(_option(v, "color")) not in want_colors:
            continue
        if has_size and _norm(_option(v, "size")) not in want_sizes:
            continue
        picked.append(int(v["id"]))
    return picked


def _defaults(available: Dict[str, List[str]]) -> Dict[str, List[str]]:
    colors = [c for c in available["colors"] if c.lower() in ("black", "white")] or available["colors"][:1]
    sizes = [s for s in available["sizes"] if s.upper() in _APPAREL] or available["sizes"][:2]
    return {"colors": colors, "sizes": sizes}


def search(query: str, limit: int = 24) -> List[Dict[str, Any]]:
    """Raw Printify catalog items matching the search words."""
    words = [w for w in str(query or "").lower().split() if w]
    if not words:
        return []
    found = []
    for bp in printify.list_blueprints():
        text = f"{bp['title']} {bp['brand']} {bp['model']}".lower()
        if all(w in text for w in words):
            found.append(bp)
    found.sort(key=lambda b: (len(b["title"]), b["title"]))
    return found[:limit]


def providers(blueprint_id: int) -> List[Dict[str, Any]]:
    rows = []
    for p in printify.list_providers(blueprint_id):
        methods = [str(m).lower() for m in p.get("decoration_methods") or []]
        if methods and all("embroider" in m for m in methods):
            continue
        rows.append({"id": int(p["id"]), "title": str(p.get("title") or p["id"])})
    rows.sort(key=lambda p: 0 if p["id"] == 99 else 1)
    return rows


def _catalog_title(bp: Dict[str, Any]) -> str:
    model = " ".join(x for x in (bp.get("brand"), bp.get("model")) if x)
    return " · ".join(x for x in (bp.get("title"), model) if x)


def _placement(variants: List[Dict[str, Any]], chosen: List[int]) -> Dict[str, Any]:
    ids = set(chosen)
    picked = [v for v in variants if int(v["id"]) in ids and front_placeholder(v)]
    if not picked:
        raise ValueError("Choose at least one color and size that are available together.")
    position = front_placeholder(picked[0])["position"]
    spots = []
    for v in picked:
        spot = next((p for p in v.get("placeholders") or [] if p.get("position") == position), None)
        if spot:
            spots.append((int(v["id"]), spot))
    if len(spots) > MAX_VARIANTS:
        raise ValueError(f"Printify allows up to {MAX_VARIANTS} color and size combinations per product.")
    # Size the placement against the smallest area so nothing is cropped.
    smallest = min((s for _, s in spots), key=lambda s: int(s.get("width") or 0) * int(s.get("height") or 0))
    return {
        "variant_ids": [vid for vid, _ in spots],
        "print_position": position,
        "print_width": int(smallest.get("width") or 4500),
        "print_height": int(smallest.get("height") or 5400),
    }


def products() -> List[Dict[str, Any]]:
    return [b for b in store.list_blanks(enabled_only=True)
            if b.get("printify_blueprint_id") and b.get("printify_provider_id") and not b["id"].startswith(("pf-", "bp-"))]


def get(blank_id: str) -> Dict[str, Any]:
    blank = next((b for b in products() if b["id"] == blank_id), None)
    if blank is None:
        raise ValueError("That product is not set up in Settings.")
    return blank


def resolve(blank: Dict[str, Any]) -> Dict[str, Any]:
    """Fill in the default variants and image the first time a product is used."""
    if blank.get("variant_ids"):
        return blank
    bp_id, provider_id = int(blank["printify_blueprint_id"]), int(blank["printify_provider_id"])
    available = options(bp_id, provider_id)
    fallback = _defaults(available)
    colors = [c for c in available["colors"] if _norm(c) in {_norm(x) for x in split(blank.get("colors"))}]
    sizes = [s for s in available["sizes"] if _norm(s) in {_norm(x) for x in split(blank.get("sizes"))}]
    colors, sizes = colors or fallback["colors"], sizes or fallback["sizes"]
    variants = _printable(bp_id, provider_id)
    chosen = match_variants(variants, colors, sizes)
    if not chosen:
        colors, sizes = fallback["colors"], fallback["sizes"]
        chosen = match_variants(variants, colors, sizes)
    bp = printify.get_blueprint(bp_id)
    return store.save_blank({
        **blank,
        **_placement(variants, chosen),
        "colors": ", ".join(colors),
        "sizes": ", ".join(sizes),
        "catalog_title": _catalog_title(bp) or blank.get("catalog_title") or "",
        "image_url": bp.get("image") or "",
    })


def _view(blank: Dict[str, Any]) -> Dict[str, Any]:
    try:
        blank = resolve(blank)
        available = options(int(blank["printify_blueprint_id"]), int(blank["printify_provider_id"]))
    except Exception as exc:
        logger.warning("Could not load merch product %s: %s", blank.get("id"), exc)
        return {**blank, "available": {"colors": [], "sizes": []}, "error": "This product could not be loaded from Printify."}
    chosen = chosen_from(blank, blank["variant_ids"])
    return {
        **blank,
        "available": available,
        "chosen_colors": chosen["colors"],
        "chosen_sizes": chosen["sizes"],
        "swatches": {c: swatch(c) for c in available["colors"]},
        "error": "",
    }


def _prefetch(blank: Dict[str, Any]) -> None:
    bp_id = int(blank["printify_blueprint_id"])
    try:
        printify.list_variants(bp_id, int(blank["printify_provider_id"]))
        if not blank.get("variant_ids"):
            printify.get_blueprint(bp_id)
    except Exception:
        pass  # _view reports the failure.


def views() -> List[Dict[str, Any]]:
    blanks = products()
    # Fetch in parallel, then save one at a time.
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(_prefetch, blanks))
    return [_view(b) for b in blanks]


def grouped(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        key = row.get("product_type") if row.get("product_type") in CATEGORY_ORDER else "Other"
        groups.setdefault(key, []).append(row)
    return [{"label": label, "products": groups[label]} for label in CATEGORY_ORDER if label in groups]


def editor(blueprint_id: int, provider_id: int = 0, blank_id: str = "") -> Dict[str, Any]:
    """Form data for adding or editing a raw product."""
    blank = get(blank_id) if blank_id else {}
    blueprint_id = int(blank.get("printify_blueprint_id") or blueprint_id)
    bp = printify.get_blueprint(blueprint_id)
    choices = providers(blueprint_id)
    if not choices:
        raise ValueError("This product has no print provider that can print an image.")
    wanted = int(provider_id or blank.get("printify_provider_id") or 0)
    provider = next((p["id"] for p in choices if p["id"] == wanted), choices[0]["id"])
    available = options(blueprint_id, provider)
    fallback = _defaults(available)
    saved = chosen_from(blank, blank["variant_ids"]) if blank.get("variant_ids") else {
        "colors": split(blank.get("colors")), "sizes": split(blank.get("sizes"))}
    colors = [c for c in available["colors"] if c in saved["colors"]] or fallback["colors"]
    sizes = [s for s in available["sizes"] if s in saved["sizes"]] or fallback["sizes"]
    category = blank.get("product_type") if blank.get("product_type") in CATEGORY_ORDER else category_of(bp["title"])
    return {
        "id": blank.get("id") or "",
        "blueprint": bp,
        "providers": choices,
        "provider_id": provider,
        "label": blank.get("label") or bp["title"],
        "category": category,
        "categories": CATEGORY_ORDER,
        "price": blank.get("retail_price_usd") or default_price(category),
        "available": available,
        "chosen_colors": colors,
        "chosen_sizes": sizes,
        "swatches": {c: swatch(c) for c in available["colors"]},
    }


def save(*, blank_id: str, blueprint_id: int, provider_id: int, label: str, category: str,
         price: float, colors: List[str], sizes: List[str]) -> Dict[str, Any]:
    existing = get(blank_id) if blank_id else {}
    blueprint_id = int(existing.get("printify_blueprint_id") or blueprint_id)
    if provider_id not in {p["id"] for p in providers(blueprint_id)}:
        raise ValueError("Choose a print provider.")
    if not 0 < price <= 10000:
        raise ValueError("Set a price above $0.")
    available = options(blueprint_id, provider_id)
    colors = [c for c in available["colors"] if c in set(colors)]
    sizes = [s for s in available["sizes"] if s in set(sizes)]
    variants = _printable(blueprint_id, provider_id)
    placement = _placement(variants, match_variants(variants, colors, sizes))
    bp = printify.get_blueprint(blueprint_id)
    if not existing:
        if any(int(b["printify_blueprint_id"]) == blueprint_id for b in products()):
            raise ValueError("This product is already in your list.")
        same = next((b for b in store.list_blanks() if b["id"] == f"raw-{blueprint_id}"), None)
        existing = same or {"id": f"raw-{blueprint_id}"}
    return store.save_blank({
        **existing,
        **placement,
        "label": (label or bp["title"]).strip()[:255],
        "product_type": category if category in CATEGORY_ORDER else category_of(bp["title"]),
        "printify_blueprint_id": blueprint_id,
        "printify_provider_id": provider_id,
        "colors": ", ".join(colors),
        "sizes": ", ".join(sizes),
        "retail_price_usd": round(price, 2),
        "catalog_title": _catalog_title(bp),
        "image_url": bp.get("image") or "",
        "enabled": True,
        "sort_order": existing.get("sort_order") or 10,
    })


def remove(blank_id: str) -> None:
    # Kept disabled so products already made from it still resolve.
    store.save_blank({**get(blank_id), "enabled": False})


def selection(blank: Dict[str, Any], colors: List[str], sizes: List[str]) -> List[int]:
    """Variant IDs for the colors and sizes picked for one episode."""
    variants = _printable(int(blank["printify_blueprint_id"]), int(blank["printify_provider_id"]))
    position = blank.get("print_position") or "front"
    variants = [v for v in variants if any(p.get("position") == position for p in v.get("placeholders") or [])]
    chosen = match_variants(variants, colors, sizes)
    if not chosen:
        raise ValueError(f"Choose at least one available color and size for {blank.get('label')}.")
    if len(chosen) > MAX_VARIANTS:
        raise ValueError(f"{blank.get('label')} has more than {MAX_VARIANTS} color and size combinations.")
    return chosen


def placement_for(blank: Dict[str, Any], variant_ids: List[int]) -> Dict[str, Any]:
    variants = _printable(int(blank["printify_blueprint_id"]), int(blank["printify_provider_id"]))
    return _placement(variants, variant_ids)


def chosen_from(blank: Dict[str, Any], variant_ids: List[int]) -> Dict[str, List[str]]:
    ids = set(variant_ids)
    variants = [v for v in _printable(int(blank["printify_blueprint_id"]), int(blank["printify_provider_id"]))
                if int(v["id"]) in ids]
    return {
        "colors": list(dict.fromkeys(c for c in (_option(v, "color") for v in variants) if c)),
        "sizes": list(dict.fromkeys(s for s in (_option(v, "size") for v in variants) if s)),
    }
