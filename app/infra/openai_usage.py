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
from typing import Any, Dict, List, Optional, Tuple

import requests

from app.paths import OUTPUT_DIR

logger = logging.getLogger("app.openai_usage")

_LOCK = threading.Lock()
_USAGE_FILE = os.path.join(OUTPUT_DIR, "openai_usage.json")
_MAX_ENTRIES = 2000
_LIVE_CACHE: Dict[int, Dict[str, Any]] = {}  # window days → {at, payload, ttl}
# Admin org Costs/Usage is capped at 30 req/min — keep TTL high and coalesce in-flight fetches.
_LIVE_CACHE_TTL_SEC = 600.0  # 10 minutes for healthy responses
_LIVE_CACHE_ERROR_TTL_SEC = 120.0  # short TTL for generic failures
_LIVE_CACHE_RATE_LIMIT_TTL_SEC = 300.0  # 5 minutes after HTTP 429
_ALLOWED_WINDOWS = (1, 7, 30, 90)
_ADMIN_HTTP_TIMEOUT_SEC = 8.0
_ADMIN_MAX_PAGES = 4  # ceil(90/31) ≈ 3; hard cap keeps us well under 30/min
_ADMIN_MIN_INTERVAL_SEC = 2.2  # self-throttle (~27/min max even under stampede)
_admin_inflight: Dict[int, threading.Event] = {}
_admin_inflight_result: Dict[int, Dict[str, Any]] = {}
_admin_last_call_at = 0.0
_admin_call_lock = threading.Lock()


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


def _episode_created_ts(episode_id: str) -> Optional[float]:
    """Parse ep_<unix> ids into a creation timestamp."""
    import re

    m = re.match(r"^ep_(\d+)$", str(episode_id or "").strip())
    if not m:
        return None
    try:
        return float(m.group(1))
    except (TypeError, ValueError):
        return None


def _is_real_episode_id(episode_id: Optional[str]) -> bool:
    return _episode_created_ts(str(episode_id or "")) is not None


def _usage_row_tokens(row: Dict[str, Any]) -> int:
    try:
        tokens = int(row.get("total_tokens") or 0)
    except (TypeError, ValueError):
        tokens = 0
    if tokens > 0:
        return tokens
    try:
        return max(0, int(row.get("prompt_tokens") or 0) + int(row.get("completion_tokens") or 0))
    except (TypeError, ValueError):
        return 0


def _match_usage_to_episode(
    usage_at: float,
    episode_candidates: List[Tuple[str, float]],
    *,
    max_skew_sec: float = 3600.0,
) -> Optional[str]:
    """
    Pick the episode created nearest to a usage timestamp.
    Prefers episodes created at/before the usage (script runs right after create).
    """
    if not episode_candidates:
        return None
    try:
        if usage_at != usage_at:  # NaN
            return None
    except Exception:
        return None

    best_id: Optional[str] = None
    best_score: Optional[Tuple[float, float]] = None
    for ep_id, created_ts in episode_candidates:
        # Allow a small create-after-usage skew (clock / save ordering).
        if created_ts > usage_at + 120:
            continue
        dist = abs(usage_at - created_ts)
        if dist > max_skew_sec:
            continue
        # Primary: closest in time. Tie-break: prefer later create (more specific clone).
        score = (dist, -created_ts)
        if best_score is None or score < best_score:
            best_score = score
            best_id = ep_id
    return best_id


def tokens_by_episode(
    episodes: List[Any],
    *,
    days: Optional[int] = None,
    remap_legacy: bool = False,
) -> Dict[str, int]:
    """
    Per-episode OpenAI token totals.

    Real ``ep_…`` ledger rows map directly. Legacy pitch/concept-keyed rows are
    assigned by create-time proximity so same-day sibling episodes each keep
    their own script-generation cost (not a shared pitch sum).
    """
    known_ids: List[str] = []
    candidates: List[Tuple[str, float]] = []
    ledger_only: Dict[str, int] = {}

    for ep in episodes or []:
        eid = str(getattr(ep, "id", "") or "").strip()
        if not eid:
            continue
        known_ids.append(eid)
        ledger_only[eid] = 0
        created = _episode_created_ts(eid)
        if created is not None:
            candidates.append((eid, created))
        for row in list(getattr(ep, "cost_ledger", None) or []):
            if str(row.get("engine") or "").lower() != "openai":
                continue
            try:
                ledger_only[eid] += int(row.get("tokens") or 0)
            except (TypeError, ValueError):
                pass

    known_set = set(known_ids)
    candidates.sort(key=lambda item: item[1])
    from_global: Dict[str, int] = {eid: 0 for eid in known_ids}

    with _LOCK:
        entries = _load_entries()

    window_days = normalize_usage_window(days) if days is not None else None
    cutoff = (time.time() - (window_days * 86400)) if window_days else None
    changed = False

    for row in entries:
        if cutoff is not None:
            try:
                if float(row.get("at") or 0) < cutoff:
                    continue
            except (TypeError, ValueError):
                continue

        tokens = _usage_row_tokens(row)
        if tokens <= 0:
            continue

        raw_eid = str(row.get("episode_id") or "").strip()
        try:
            usage_at = float(row.get("at") or 0)
        except (TypeError, ValueError):
            usage_at = 0.0

        if raw_eid in known_set:
            target: Optional[str] = raw_eid
        elif _is_real_episode_id(raw_eid):
            # Belongs to another / deleted episode — leave untouched.
            continue
        else:
            source = str(row.get("source") or "").lower()
            # Only remap script/pitch LLM calls. Never attach bare embeddings (null id) to episodes.
            is_pitch_key = raw_eid.startswith("pitch_")
            is_scriptish = any(
                key in source
                for key in ("scriptwriter", "concept", "friction", "research", "agent1", "agent0")
            )
            if not (is_pitch_key or is_scriptish):
                continue
            target = _match_usage_to_episode(usage_at, candidates)
            if target and remap_legacy and raw_eid != target:
                if raw_eid:
                    row["legacy_episode_id"] = raw_eid
                row["episode_id"] = target
                changed = True

        if target and target in from_global:
            from_global[target] += tokens

    if changed and remap_legacy:
        with _LOCK:
            _save_entries(entries)

    out: Dict[str, int] = {}
    for eid in known_ids:
        # When both sources exist they usually describe the same calls — take max.
        # If only one source has data, use that.
        led = int(ledger_only.get(eid, 0) or 0)
        glob = int(from_global.get(eid, 0) or 0)
        if led > 0 and glob > 0:
            out[eid] = max(led, glob)
        else:
            out[eid] = led + glob
    return out


def episode_openai_tokens(
    episode_id: str,
    *,
    ledger: Optional[List[Dict[str, Any]]] = None,
    alias_ids: Optional[List[str]] = None,
    episodes: Optional[List[Any]] = None,
) -> int:
    """Tokens attributed to one episode (ledger first, then time-matched global file)."""
    del alias_ids  # deprecated — pitch alias sums double-counted sibling episodes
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

    if episodes:
        by_ep = tokens_by_episode(list(episodes), remap_legacy=False)
        return int(by_ep.get(str(episode_id), 0) or 0)

    # Without peer episodes, only trust rows already keyed to this real episode id.
    summary = summarize_openai_usage()
    return int((summary.get("by_episode") or {}).get(str(episode_id), 0) or 0)


def _admin_key() -> str:
    try:
        from app.config import config

        return (getattr(config, "openai_admin_key", None) or os.getenv("OPENAI_ADMIN_KEY") or "").strip()
    except Exception:
        return (os.getenv("OPENAI_ADMIN_KEY") or "").strip()


def _cache_ttl_for_payload(payload: Dict[str, Any]) -> float:
    err = str(payload.get("error") or "")
    if "429" in err or "rate limit" in err.lower():
        return _LIVE_CACHE_RATE_LIMIT_TTL_SEC
    if payload.get("available"):
        return _LIVE_CACHE_TTL_SEC
    if err:
        return _LIVE_CACHE_ERROR_TTL_SEC
    return _LIVE_CACHE_TTL_SEC


def _read_live_cache(window_days: int, *, now: float, force: bool) -> Optional[Dict[str, Any]]:
    if force:
        return None
    cached = _LIVE_CACHE.get(window_days)
    if not isinstance(cached, dict) or cached.get("payload") is None:
        return None
    ttl = float(cached.get("ttl") or _LIVE_CACHE_TTL_SEC)
    if (now - float(cached.get("at") or 0)) >= ttl:
        return None
    return dict(cached["payload"])


def _write_live_cache(window_days: int, payload: Dict[str, Any], *, now: Optional[float] = None) -> None:
    ts = float(now if now is not None else time.time())
    _LIVE_CACHE[window_days] = {
        "at": ts,
        "ttl": _cache_ttl_for_payload(payload),
        "payload": dict(payload),
    }


def _throttle_admin_call() -> None:
    """Space Admin API calls so we stay under OpenAI's 30 req/min org cap."""
    global _admin_last_call_at
    with _admin_call_lock:
        now = time.time()
        wait = _ADMIN_MIN_INTERVAL_SEC - (now - float(_admin_last_call_at or 0))
        if wait > 0:
            time.sleep(wait)
        _admin_last_call_at = time.time()


def fetch_openai_org_live(*, days: int = 30, force: bool = False) -> Dict[str, Any]:
    """
    Live organization spend + completion tokens via Admin API.
    Requires OPENAI_ADMIN_KEY. Falls back gracefully when missing/unreachable.

    OpenAI Admin rate limit is 30 requests / minute. Each Credits panel load can
    need 2–6 HTTP calls (costs + usage, paginated). We cache aggressively and
    coalesce concurrent fetches for the same window.
    """
    now = time.time()
    window_days = normalize_usage_window(days)
    hit = _read_live_cache(window_days, now=now, force=force)
    if hit is not None:
        return hit

    # Single-flight: if another thread is already fetching this window, wait for it.
    leader = False
    wait_event: Optional[threading.Event] = None
    with _LOCK:
        hit = _read_live_cache(window_days, now=time.time(), force=force)
        if hit is not None:
            return hit
        existing = _admin_inflight.get(window_days)
        if existing is not None and not force:
            wait_event = existing
        else:
            wait_event = threading.Event()
            _admin_inflight[window_days] = wait_event
            leader = True

    if not leader and wait_event is not None:
        wait_event.wait(timeout=30.0)
        result = _admin_inflight_result.get(window_days)
        if isinstance(result, dict):
            return dict(result)
        hit = _read_live_cache(window_days, now=time.time(), force=False)
        if hit is not None:
            return hit

    try:
        payload = _fetch_openai_org_live_uncached(window_days=window_days)
        _write_live_cache(window_days, payload)
        _admin_inflight_result[window_days] = dict(payload)
        return dict(payload)
    finally:
        if leader and wait_event is not None:
            wait_event.set()
            with _LOCK:
                if _admin_inflight.get(window_days) is wait_event:
                    _admin_inflight.pop(window_days, None)


def _fetch_openai_org_live_uncached(*, window_days: int) -> Dict[str, Any]:
    now = time.time()
    key = _admin_key()
    if not key:
        return {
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

    start_time = int(now) - (window_days * 86400)
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    # Admin API caps 1d buckets at 31 per request — page only as needed.
    page_limit = min(31, max(1, window_days))
    max_pages = min(_ADMIN_MAX_PAGES, max(1, (window_days + page_limit - 1) // page_limit))

    def _paged_get(url: str) -> List[Dict[str, Any]]:
        buckets: List[Dict[str, Any]] = []
        page: Optional[str] = None
        for page_idx in range(max_pages):
            params: Dict[str, Any] = {
                "start_time": start_time,
                "bucket_width": "1d",
                "limit": page_limit,
            }
            if page:
                params["page"] = page
            _throttle_admin_call()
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
            logger.info(
                "OpenAI Admin paging · url=%s · page=%d/%d · buckets=%d",
                url.rsplit("/", 1)[-1],
                page_idx + 1,
                max_pages,
                len(buckets),
            )
        return buckets

    def _fetch_costs() -> Tuple[float, str, List[Dict[str, Any]], Optional[str]]:
        spend = 0.0
        curr = "usd"
        day_rows: List[Dict[str, Any]] = []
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
                day_rows.append(
                    {
                        "start_time": bucket.get("start_time"),
                        "end_time": bucket.get("end_time"),
                        "spend_usd": round(day_spend, 4),
                    }
                )
            return spend, curr, day_rows, None
        except Exception as exc:
            return spend, curr, day_rows, f"costs request failed: {exc}"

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

    # Sequential on purpose: parallel costs+usage doubles burst rate against the
    # shared 30/min Admin cap (and both share the throttle lock anyway).
    spend_usd, currency, daily_spend, costs_err = _fetch_costs()
    input_tokens, output_tokens, requests_count, usage_err = _fetch_usage()

    err = None
    if costs_err and usage_err:
        err = f"{costs_err}; {usage_err}"
    elif costs_err:
        err = costs_err
    elif usage_err:
        err = usage_err

    total_tokens = input_tokens + output_tokens
    avg_daily = round(spend_usd / window_days, 4) if window_days and spend_usd else 0.0
    return {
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
