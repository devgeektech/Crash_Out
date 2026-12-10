"""
Vidu account credit balance helpers.

Uses GET /ent/v2/credits when VIDEO_ENGINE=vidu and a key is configured.
Falls back gracefully (no raise) when mock mode / offline / key missing.
Also raises a one-shot low-balance notification when remaining < threshold.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Dict, Optional

logger = logging.getLogger("app.vidu_credits")

_LOCK = threading.Lock()
_CACHE: Dict[str, Any] = {
    "built_at": 0.0,
    "payload": None,
}
_ALERT_STATE: Dict[str, Any] = {
    "last_alert_at": 0.0,
    "last_alert_remaining": None,
    "above_threshold": True,
}

_CACHE_TTL_SEC = float(os.getenv("VIDU_CREDITS_CACHE_TTL_SEC", "60") or 60)
_ALERT_COOLDOWN_SEC = float(os.getenv("VIDU_LOW_CREDIT_ALERT_COOLDOWN_SEC", "21600") or 21600)  # 6h


def low_credit_threshold() -> int:
    try:
        return max(0, int(os.getenv("VIDU_LOW_CREDIT_THRESHOLD", "5000") or 5000))
    except (TypeError, ValueError):
        return 5000


def _empty_payload(*, error: Optional[str] = None, mode: str = "mock") -> Dict[str, Any]:
    return {
        "ok": False,
        "available": False,
        "mode": mode,
        "remaining": None,
        "threshold": low_credit_threshold(),
        "is_low": False,
        "remains": [],
        "packages": [],
        "error": error,
        "checked_at": time.time(),
    }


def _demo_remaining_override() -> Optional[int]:
    """Optional local demo override: VIDU_CREDITS_DEMO_REMAINING=3500.

    Reads process env only — do not call load_dotenv here (hot path on every page).
    """
    raw = (os.getenv("VIDU_CREDITS_DEMO_REMAINING") or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def peek_vidu_credit_balance() -> Optional[Dict[str, Any]]:
    """Return in-memory cached balance only — never hits the network."""
    with _LOCK:
        cached = _CACHE.get("payload")
        if cached is None:
            return None
        return dict(cached)


def fetch_vidu_credit_balance(*, force: bool = False, maybe_alert: bool = True) -> Dict[str, Any]:
    """
    Return cached or live Vidu remaining credits.

    Shape:
      ok, available, mode, remaining, threshold, is_low, remains, packages, error
    """
    from app.engines.factory import video_engine_mode

    mode = video_engine_mode()
    now = time.time()
    demo_remaining = _demo_remaining_override()

    # Local demo: force a low remaining balance for UI review.
    if demo_remaining is not None:
        threshold = low_credit_threshold()
        payload = {
            "ok": True,
            "available": True,
            "mode": mode,
            "remaining": int(demo_remaining),
            "threshold": threshold,
            "is_low": int(demo_remaining) < threshold,
            "remains": [{"type": "metered", "credit_remain": int(demo_remaining)}],
            "packages": [],
            "error": None,
            "checked_at": now,
            "demo": True,
        }
        with _LOCK:
            _CACHE["payload"] = payload
            _CACHE["built_at"] = now
        if maybe_alert:
            try:
                maybe_notify_low_credits(payload)
            except Exception as exc:
                logger.debug("Low-credit demo alert skipped: %s", exc)
        return dict(payload)

    with _LOCK:
        cached = _CACHE.get("payload")
        if (
            not force
            and cached is not None
            and (now - float(_CACHE.get("built_at") or 0)) < _CACHE_TTL_SEC
        ):
            return dict(cached)

    if mode != "vidu":
        payload = _empty_payload(
            error="VIDEO_ENGINE is mock — live Vidu balance unavailable.",
            mode=mode,
        )
        with _LOCK:
            _CACHE["payload"] = payload
            _CACHE["built_at"] = now
        return dict(payload)

    try:
        from app.config import config
        from app.engines.vidu_engine import ViduEngine

        if not (config.vidu_api_key or "").strip():
            payload = _empty_payload(
                error="No Vidu API key configured (.env or Settings).",
                mode=mode,
            )
        else:
            result = ViduEngine().get_account_credits(show_detail=True)
            remaining = result.get("remaining")
            ok = bool(result.get("ok")) and remaining is not None
            threshold = low_credit_threshold()
            is_low = bool(ok and int(remaining) < threshold)
            payload = {
                "ok": ok,
                "available": ok,
                "mode": mode,
                "remaining": int(remaining) if remaining is not None else None,
                "threshold": threshold,
                "is_low": is_low,
                "remains": result.get("remains") or [],
                "packages": result.get("packages") or [],
                "error": None if ok else (result.get("error") or "Could not read Vidu credits."),
                "checked_at": now,
                "status_code": result.get("status_code"),
            }
    except Exception as exc:
        try:
            from app.engines.vidu_engine import format_vidu_network_error

            err = format_vidu_network_error(exc, where="Vidu credits")
        except Exception:
            err = str(exc)
        logger.warning("Vidu credit balance fetch failed: %s", err)
        payload = _empty_payload(error=err, mode=mode)

    with _LOCK:
        _CACHE["payload"] = payload
        _CACHE["built_at"] = now

    if maybe_alert:
        try:
            maybe_notify_low_credits(payload)
        except Exception as exc:
            logger.debug("Low-credit alert skipped: %s", exc)

    return dict(payload)


def maybe_notify_low_credits(payload: Optional[Dict[str, Any]] = None) -> bool:
    """
    Fire an in-app (+ Telegram error-category) alert when remaining < threshold.
    Re-arms after balance recovers above threshold; cooldown prevents spam.
    """
    data = payload or fetch_vidu_credit_balance(force=False, maybe_alert=False)
    if not data.get("available") or data.get("remaining") is None:
        return False

    remaining = int(data["remaining"])
    threshold = int(data.get("threshold") or low_credit_threshold())
    now = time.time()

    with _LOCK:
        if remaining >= threshold:
            _ALERT_STATE["above_threshold"] = True
            return False

        # Below threshold.
        last_at = float(_ALERT_STATE.get("last_alert_at") or 0)
        was_above = bool(_ALERT_STATE.get("above_threshold", True))
        cooled = (now - last_at) >= _ALERT_COOLDOWN_SEC
        if not was_above and not cooled:
            return False

        _ALERT_STATE["above_threshold"] = False
        _ALERT_STATE["last_alert_at"] = now
        _ALERT_STATE["last_alert_remaining"] = remaining

    try:
        from app.infra.notifications import notify_low_vidu_credits

        notify_low_vidu_credits(remaining=remaining, threshold=threshold)
        return True
    except Exception as exc:
        logger.warning("Failed to dispatch low Vidu credit notification: %s", exc)
        return False
