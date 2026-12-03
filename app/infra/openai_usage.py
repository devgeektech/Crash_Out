"""
OpenAI usage ledger + optional live org Costs/Usage via Admin API key.

- Normal OPENAI_API_KEY: record tokens from chat/embeddings responses locally.
- OPENAI_ADMIN_KEY (sk-admin-…): fetch live org spend + completion tokens.
Persists local ledger to outputs/openai_usage.json with in-memory fallback.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

import requests

from app.paths import OUTPUT_DIR

logger = logging.getLogger("app.openai_usage")

_LOCK = threading.Lock()
_USAGE_FILE = os.path.join(OUTPUT_DIR, "openai_usage.json")
_MAX_ENTRIES = 2000
_LIVE_CACHE: Dict[str, Any] = {}  # keyed by window days → {at, payload}
_LIVE_CACHE_TTL_SEC = 90.0
_ALLOWED_WINDOWS = (1, 7, 30, 90)
_ADMIN_HTTP_TIMEOUT_SEC = 8.0


def extract_usage(payload: Optional[Dict[str, Any]]) -> Dict[str, int]:
    """Normalize usage objects from chat completions / embeddings / Responses API."""
    usage = (payload or {}).get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        usage = payload if isinstance(payload, dict) else {}
    prompt = usage.get("prompt_tokens")
    if prompt is None:
        prompt = usage.get("input_tokens")
    completion = usage.get("completion_tokens")
    if completion is None:
        completion = usage.get("output_tokens")
    total = usage.get("total_tokens")
    try:
        prompt_i = int(prompt or 0)
    except (TypeError, ValueError):
        prompt_i = 0
    try:
        completion_i = int(completion or 0)
    except (TypeError, ValueError):
        completion_i = 0
    try:
        total_i = int(total or 0)
    except (TypeError, ValueError):
        total_i = 0
    if total_i <= 0:
        total_i = prompt_i + completion_i
    return {
        "prompt_tokens": max(0, prompt_i),
        "completion_tokens": max(0, completion_i),
        "total_tokens": max(0, total_i),
    }


def _load_entries() -> List[Dict[str, Any]]:
    try:
        if not os.path.isfile(_USAGE_FILE):
            return []
        with open(_USAGE_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        entries = data.get("entries") if isinstance(data, dict) else data
        return list(entries or []) if isinstance(entries, list) else []
    except Exception as exc:
        logger.debug("OpenAI usage load skipped: %s", exc)
        return []


def _save_entries(entries: List[Dict[str, Any]]) -> None:
    try:
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        tmp = f"{_USAGE_FILE}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"entries": entries[-_MAX_ENTRIES:], "updated_at": time.time()}, fh, indent=2)
        os.replace(tmp, _USAGE_FILE)
    except Exception as exc:
        logger.warning("Could not persist OpenAI usage ledger: %s", exc)


def record_openai_usage(
    usage: Optional[Dict[str, Any]],
    *,
    source: str,
    model: str = "",
    episode_id: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict[str, int]:
    """
    Persist one OpenAI usage event (global file + optional episode cost_ledger).
    ``usage`` may be the raw API ``usage`` object or a full response body.
    """
    if isinstance(usage, dict) and "usage" in usage:
        parsed = extract_usage(usage)
    else:
        parsed = extract_usage({"usage": usage or {}})
    if parsed["total_tokens"] <= 0:
        return parsed

    entry = {
        "at": time.time(),
        "source": (source or "openai").strip() or "openai",
        "model": (model or "").strip(),
        "episode_id": episode_id,
        "user_id": int(user_id) if user_id is not None else None,
        **parsed,
    }

    with _LOCK:
        entries = _load_entries()
        entries.append(entry)
        _save_entries(entries)

    if episode_id:
        try:
            from app.state import state_manager

            ep = state_manager.episodes.get(episode_id)
            if ep is not None:
                ledger = list(ep.cost_ledger or [])
                ledger.append(
                    {
                        "scene_id": 0,
                        "engine": "openai",
                        "source": entry["source"],
                        "model": entry["model"],
                        "tokens": parsed["total_tokens"],
                        "prompt_tokens": parsed["prompt_tokens"],
                        "completion_tokens": parsed["completion_tokens"],
                        "credits": 0,
                        "estimated_usd": 0.0,
                        "at": entry["at"],
                    }
                )
                ep.cost_ledger = ledger[-200:]
                try:
                    state_manager.save_episode(episode_id)
                except Exception:
                    state_manager.save()
        except Exception as exc:
            logger.debug("Episode OpenAI usage attach skipped: %s", exc)

    return parsed


def normalize_usage_window(days: Optional[int]) -> int:
    """Clamp Credits day toggle to supported Admin/local windows."""
    try:
        value = int(days if days is not None else 30)
    except (TypeError, ValueError):
        value = 30
    if value in _ALLOWED_WINDOWS:
        return value
    # Nearest allowed window for odd query values.
    return min(_ALLOWED_WINDOWS, key=lambda d: abs(d - value))


def summarize_openai_usage(
    *,
    user_id: Optional[int] = None,
    days: Optional[int] = None,
) -> Dict[str, Any]:
    """Aggregate token usage for the credits card / page."""
    with _LOCK:
        entries = _load_entries()

    window_days = normalize_usage_window(days) if days is not None else None
    cutoff = (time.time() - (window_days * 86400)) if window_days else None

    scoped: List[Dict[str, Any]] = []
    for row in entries:
        if cutoff is not None:
            try:
                if float(row.get("at") or 0) < cutoff:
                    continue
            except (TypeError, ValueError):
                continue
        if user_id is None:
            scoped.append(row)
            continue
        rid = row.get("user_id")
        if rid is None or int(rid) == int(user_id):
            scoped.append(row)

    by_episode: Dict[str, int] = {}
    by_source: Dict[str, Dict[str, int]] = {}
    prompt = completion = total = 0
    for row in scoped:
        p = int(row.get("prompt_tokens") or 0)
        c = int(row.get("completion_tokens") or 0)
        t = int(row.get("total_tokens") or (p + c))
        prompt += p
        completion += c
        total += t
        eid = row.get("episode_id")
        if eid:
            by_episode[str(eid)] = by_episode.get(str(eid), 0) + t
        source = str(row.get("source") or "openai").strip() or "openai"
        bucket = by_source.setdefault(source, {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0})
        bucket["prompt_tokens"] += p
        bucket["completion_tokens"] += c
        bucket["total_tokens"] += t
        bucket["calls"] += 1

    by_source_rows = [
        {"source": name, **vals}
        for name, vals in sorted(by_source.items(), key=lambda item: item[1].get("total_tokens", 0), reverse=True)
    ]

    return {
        "available": True,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "entries": len(scoped),
        "by_episode": by_episode,
        "by_source": by_source_rows,
        "window_days": window_days,
    }


def episode_openai_tokens(episode_id: str, *, ledger: Optional[List[Dict[str, Any]]] = None) -> int:
    """Tokens attributed to one episode (ledger first, then global file)."""
    total = 0
    for row in list(ledger or []):
        eng = str(row.get("engine") or "").lower()
        if eng != "openai":
            continue
        try:
            total += int(row.get("tokens") or 0)
        except (TypeError, ValueError):
            pass
    if total > 0:
        return total
    summary = summarize_openai_usage()
    return int((summary.get("by_episode") or {}).get(str(episode_id), 0) or 0)


def _admin_key() -> str:
    try:
        from app.config import config

        return (getattr(config, "openai_admin_key", None) or os.getenv("OPENAI_ADMIN_KEY") or "").strip()
    except Exception:
        return (os.getenv("OPENAI_ADMIN_KEY") or "").strip()


def fetch_openai_org_live(*, days: int = 30, force: bool = False) -> Dict[str, Any]:
    """
    Live organization spend + completion tokens via Admin API.
    Requires OPENAI_ADMIN_KEY. Falls back gracefully when missing/unreachable.
    """
    now = time.time()
    window_days = normalize_usage_window(days)
    cached = _LIVE_CACHE.get(window_days) if isinstance(_LIVE_CACHE.get(window_days), dict) else None
    if (
        not force
        and cached
        and cached.get("payload") is not None
        and (now - float(cached.get("at") or 0)) < _LIVE_CACHE_TTL_SEC
    ):
        return dict(cached["payload"])

    key = _admin_key()
    if not key:
        payload = {
            "available": False,
            "live": False,
            "error": "OPENAI_ADMIN_KEY not configured",
            "spend_usd": None,
            "currency": "usd",
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "num_model_requests": 0,
            "days": window_days,
        }
        _LIVE_CACHE[window_days] = {"at": now, "payload": payload}
        return dict(payload)

    start_time = int(now) - (window_days * 86400)
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    # Admin API caps 1d buckets at 31 per request — page for longer windows.
    page_limit = min(31, window_days)

    def _paged_get(url: str) -> List[Dict[str, Any]]:
        buckets: List[Dict[str, Any]] = []
        page: Optional[str] = None
        for _ in range(8):
            params: Dict[str, Any] = {
                "start_time": start_time,
                "bucket_width": "1d",
                "limit": page_limit,
            }
            if page:
                params["page"] = page
            resp = requests.get(
                url,
                headers=headers,
                params=params,
                timeout=_ADMIN_HTTP_TIMEOUT_SEC,
            )
            if resp.status_code not in (200, 201):
                raise RuntimeError(f"HTTP {resp.status_code}: {(resp.text or '')[:180]}")
            body = resp.json() or {}
            buckets.extend(list(body.get("data") or []))
            page = body.get("next_page")
            if not page:
                break
        return buckets

    def _fetch_costs() -> Tuple[float, str, List[Dict[str, Any]], Optional[str]]:
        spend = 0.0
        curr = "usd"
        days: List[Dict[str, Any]] = []
        try:
            for bucket in _paged_get("https://api.openai.com/v1/organization/costs"):
                day_spend = 0.0
                for row in bucket.get("results") or []:
                    amount = row.get("amount") or {}
                    try:
                        value = float(amount.get("value") or 0)
                    except (TypeError, ValueError):
                        value = 0.0
                    spend += value
                    day_spend += value
                    if amount.get("currency"):
                        curr = str(amount.get("currency")).lower()
                days.append(
                    {
                        "start_time": bucket.get("start_time"),
                        "end_time": bucket.get("end_time"),
                        "spend_usd": round(day_spend, 4),
                    }
                )
            return spend, curr, days, None
        except Exception as exc:
            return spend, curr, days, f"costs request failed: {exc}"

    def _fetch_usage() -> Tuple[int, int, int, Optional[str]]:
        inp = out = reqs = 0
        try:
            for bucket in _paged_get("https://api.openai.com/v1/organization/usage/completions"):
                for row in bucket.get("results") or []:
                    try:
                        inp += int(row.get("input_tokens") or 0)
                    except (TypeError, ValueError):
                        pass
                    try:
                        out += int(row.get("output_tokens") or 0)
                    except (TypeError, ValueError):
                        pass
                    try:
                        reqs += int(row.get("num_model_requests") or 0)
                    except (TypeError, ValueError):
                        pass
            return inp, out, reqs, None
        except Exception as exc:
            return inp, out, reqs, f"usage request failed: {exc}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        costs_fut = pool.submit(_fetch_costs)
        usage_fut = pool.submit(_fetch_usage)
        spend_usd, currency, daily_spend, costs_err = costs_fut.result()
        input_tokens, output_tokens, requests_count, usage_err = usage_fut.result()

    err = None
    if costs_err and usage_err:
        err = f"{costs_err}; {usage_err}"
    elif costs_err:
        err = costs_err
    elif usage_err:
        err = usage_err

    total_tokens = input_tokens + output_tokens
    avg_daily = round(spend_usd / window_days, 4) if window_days and spend_usd else 0.0
    payload = {
        "available": err is None,
        "live": True,
        "error": err,
        "spend_usd": round(spend_usd, 4) if err is None or spend_usd > 0 else None,
        "avg_daily_spend_usd": avg_daily if (err is None or spend_usd > 0) else None,
        "currency": currency,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "num_model_requests": requests_count,
        "days": window_days,
        "daily_spend": daily_spend[-14:],
        "fetched_at": now,
    }
    _LIVE_CACHE[window_days] = {"at": now, "payload": payload}
    return dict(payload)


def summarize_openai_usage_with_live(
    *,
    user_id: Optional[int] = None,
    days: int = 30,
    force: bool = False,
) -> Dict[str, Any]:
    """Local ledger + live org Admin metrics when OPENAI_ADMIN_KEY is set."""
    window_days = normalize_usage_window(days)
    local = summarize_openai_usage(user_id=user_id, days=window_days)
    live = fetch_openai_org_live(days=window_days, force=force)
    merged = {
        **local,
        "live": live,
        "local_prompt_tokens": int(local.get("prompt_tokens") or 0),
        "local_completion_tokens": int(local.get("completion_tokens") or 0),
        "local_total_tokens": int(local.get("total_tokens") or 0),
        "local_entries": int(local.get("entries") or 0),
        "source": "live+local" if live.get("available") else "local",
        "window_days": window_days,
        "window_options": list(_ALLOWED_WINDOWS),
    }
    if live.get("available") and (
        live.get("spend_usd") is not None or int(live.get("total_tokens") or 0) > 0
    ):
        # Prefer live org totals for the KPI headline when Admin API is healthy.
        merged["prompt_tokens"] = int(live.get("input_tokens") or 0)
        merged["completion_tokens"] = int(live.get("output_tokens") or 0)
        merged["total_tokens"] = int(live.get("total_tokens") or 0)
        merged["spend_usd"] = live.get("spend_usd")
        merged["avg_daily_spend_usd"] = live.get("avg_daily_spend_usd")
        merged["currency"] = live.get("currency") or "usd"
        merged["num_model_requests"] = live.get("num_model_requests") or 0
        merged["daily_spend"] = live.get("daily_spend") or []
    else:
        merged["spend_usd"] = live.get("spend_usd")
        merged["avg_daily_spend_usd"] = live.get("avg_daily_spend_usd")
        merged["currency"] = live.get("currency") or "usd"
        merged["num_model_requests"] = live.get("num_model_requests") or 0
        merged["daily_spend"] = live.get("daily_spend") or []
        if live.get("error"):
            merged["live_error"] = live.get("error")
    return merged
