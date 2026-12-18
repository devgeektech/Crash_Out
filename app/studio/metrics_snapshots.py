"""
Local snapshot history for dashboard growth deltas (views / followers).

Stores JSON under data/ so 24h growth works without YouTube Analytics.
Works offline / when Postgres is unavailable (fallback-first).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional

from app.paths import DATA_DIR

logger = logging.getLogger("app.studio.metrics_snapshots")

_LOCK = threading.RLock()
_STORE_PATH = os.path.join(DATA_DIR, "channel_metrics_snapshots.json")
_MIN_WRITE_SEC = 15 * 60  # don't spam disk on every page refresh
_RETENTION_SEC = 40 * 24 * 3600
_MAX_POINTS = 400
_WINDOW_SEC = 24 * 3600


def _empty() -> Dict[str, List[Dict[str, Any]]]:
    return {}


def _load() -> Dict[str, List[Dict[str, Any]]]:
    try:
        if not os.path.isfile(_STORE_PATH):
            return _empty()
        with open(_STORE_PATH, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            return _empty()
        out: Dict[str, List[Dict[str, Any]]] = {}
        for key, pts in raw.items():
            if isinstance(pts, list):
                out[str(key)] = [p for p in pts if isinstance(p, dict)]
        return out
    except Exception as exc:
        logger.warning("metrics snapshot load failed: %s", exc)
        return _empty()


def _save(data: Dict[str, List[Dict[str, Any]]]) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = _STORE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, separators=(",", ":"))
    os.replace(tmp, _STORE_PATH)


def _fmt_delta(n: int) -> str:
    sign = "+" if n >= 0 else ""
    return f"{sign}{int(n):,}"


def _fmt_pct(delta: int, baseline: int) -> str:
    if baseline <= 0:
        return "—" if delta == 0 else "new"
    pct = (delta / baseline) * 100.0
    if abs(pct) < 0.05:
        return "0%"
    return f"{pct:.1f}%"


def _pick_baseline(points: List[Dict[str, Any]], now: float) -> Optional[Dict[str, Any]]:
    """Prefer a point near now-24h; else oldest point at least 30m old."""
    if not points:
        return None
    target = now - _WINDOW_SEC
    dated = sorted(points, key=lambda p: float(p.get("ts") or 0))
    # Closest to 24h ago among points older than ~30 minutes.
    candidates = [p for p in dated if float(p.get("ts") or 0) <= now - 1800]
    if not candidates:
        return None
    return min(candidates, key=lambda p: abs(float(p.get("ts") or 0) - target))


def record_and_growth(
    platform: str,
    *,
    views: int,
    followers: int,
) -> Dict[str, Any]:
    """
    Persist a snapshot (throttled) and return growth fields for the card metrics block.
    """
    platform = (platform or "").strip() or "unknown"
    views = int(views or 0)
    followers = int(followers or 0)
    now = time.time()

    with _LOCK:
        data = _load()
        pts = list(data.get(platform) or [])
        last = pts[-1] if pts else None
        should_write = True
        if last:
            age = now - float(last.get("ts") or 0)
            same = int(last.get("views") or 0) == views and int(last.get("followers") or 0) == followers
            if age < _MIN_WRITE_SEC and same:
                should_write = False
            elif age < 60:
                should_write = False
        if should_write:
            pts.append({"ts": now, "views": views, "followers": followers})
            cutoff = now - _RETENTION_SEC
            pts = [p for p in pts if float(p.get("ts") or 0) >= cutoff][-_MAX_POINTS:]
            data[platform] = pts
            try:
                _save(data)
            except Exception as exc:
                logger.warning("metrics snapshot save failed: %s", exc)

        baseline = _pick_baseline(pts, now)

    if not baseline:
        return {
            "views_delta": 0,
            "followers_delta": 0,
            "views_delta_count": "+0",
            "followers_delta_count": "+0",
            "views_delta_pct": "—",
            "followers_delta_pct": "—",
            "views_up": True,
            "followers_up": True,
            "baseline_age_h": None,
        }

    b_views = int(baseline.get("views") or 0)
    b_followers = int(baseline.get("followers") or 0)
    v_delta = views - b_views
    f_delta = followers - b_followers
    age_h = (now - float(baseline.get("ts") or now)) / 3600.0
    return {
        "views_delta": v_delta,
        "followers_delta": f_delta,
        "views_delta_count": _fmt_delta(v_delta),
        "followers_delta_count": _fmt_delta(f_delta),
        "views_delta_pct": _fmt_pct(v_delta, b_views),
        "followers_delta_pct": _fmt_pct(f_delta, b_followers),
        "views_up": v_delta >= 0,
        "followers_up": f_delta >= 0,
        "baseline_age_h": round(age_h, 1),
    }


def apply_growth_to_block(
    block: Dict[str, Any],
    growth: Dict[str, Any],
) -> Dict[str, Any]:
    out = dict(block)
    out["views_delta_count"] = growth.get("views_delta_count") or "+0"
    out["views_delta_pct"] = growth.get("views_delta_pct") or "—"
    out["views_up"] = bool(growth.get("views_up", True))
    out["followers_delta_count"] = growth.get("followers_delta_count") or "+0"
    out["followers_delta_pct"] = growth.get("followers_delta_pct") or "—"
    out["followers_up"] = bool(growth.get("followers_up", True))
    return out
