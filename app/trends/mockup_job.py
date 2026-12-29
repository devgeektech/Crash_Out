"""
Background Mockup ingest job.

Survives page switches: the trend scrape runs in a daemon thread.
It does not create a Work history episode. That entry is created only
after a pitch is approved.
UI polls status and keeps the Mockup button in Searching until finished.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_lock = threading.Lock()
# user_key -> job dict
_JOBS: Dict[str, Dict[str, Any]] = {}


def _user_key(user_id: Optional[int]) -> str:
    return f"u:{int(user_id)}" if user_id is not None else "u:anon"


def get_mockup_job(user_id: Optional[int] = None) -> Dict[str, Any]:
    key = _user_key(user_id)
    with _lock:
        job = dict(_JOBS.get(key) or {})
    if not job:
        return {
            "id": "",
            "status": "idle",
            "running": False,
            "message": "",
            "error": "",
            "raw_count": 0,
            "episode_id": "",
            "episode_title": "",
            "started_at": 0.0,
            "finished_at": 0.0,
        }
    status = str(job.get("status") or "idle")
    job["running"] = status == "running"
    return job


def start_mockup_job(*, user_id: Optional[int] = None) -> Dict[str, Any]:
    """
    Start a background ingest if none is running for this user.
    Returns the current job snapshot (running or newly started).
    """
    key = _user_key(user_id)
    with _lock:
        existing = _JOBS.get(key)
        if existing and existing.get("status") == "running":
            out = dict(existing)
            out["running"] = True
            out["already_running"] = True
            return out

        job_id = f"mockup_{uuid.uuid4().hex[:10]}"
        job: Dict[str, Any] = {
            "id": job_id,
            "status": "running",
            "running": True,
            "already_running": False,
            "message": "Searching for trending topics…",
            "error": "",
            "raw_count": 0,
            "episode_id": "",
            "episode_title": "",
            "layer_bits": "",
            "started_at": time.time(),
            "finished_at": 0.0,
            "user_id": user_id,
        }
        _JOBS[key] = job

    thread = threading.Thread(
        target=_run_mockup_job,
        args=(key, job_id, user_id),
        name=f"agent0-mockup-{job_id}",
        daemon=True,
    )
    thread.start()
    return dict(job)


def ack_mockup_job(user_id: Optional[int] = None) -> None:
    """Clear a finished job after the UI has refreshed."""
    key = _user_key(user_id)
    with _lock:
        job = _JOBS.get(key)
        if not job:
            return
        if job.get("status") in {"done", "error"}:
            _JOBS.pop(key, None)


def _update(key: str, job_id: str, **fields: Any) -> None:
    with _lock:
        job = _JOBS.get(key)
        if not job or job.get("id") != job_id:
            return
        job.update(fields)


def _run_mockup_job(key: str, job_id: str, user_id: Optional[int]) -> None:
    try:
        from app.trends.scheduler import run_daily_agent0_job

        del user_id
        _update(key, job_id, message="Scraping Mainstream + Social feeds…")
        # Scrape only. Do not create a Work history episode before pitch approval.
        # Keep Manual / Suggestions; the 06:00 EST schedule clears that tab.
        result = run_daily_agent0_job(create_shell=False, clear_manual=False)

        raw_count = int(
            (result.get("meta") or {}).get("raw_count")
            or len(result.get("items") or [])
        )
        layers = (result.get("meta") or {}).get("layer_counts") or {}
        layer_bits = " · ".join(f"{k}:{int(layers.get(k) or 0)}" for k in ("A", "B"))

        toast = (
            f"Trends refreshed · {raw_count} raw hits"
            + (f" ({layer_bits})" if layer_bits else "")
            + " · select a topic to create a pitch"
        )
        _update(
            key,
            job_id,
            status="done",
            running=False,
            message=toast,
            error="",
            raw_count=raw_count,
            layer_bits=layer_bits,
            episode_id="",
            episode_title="",
            finished_at=time.time(),
        )
        logger.info("Mockup job %s done: raw=%s", job_id, raw_count)
    except Exception as exc:
        logger.exception("Mockup job %s failed: %s", job_id, exc)
        _update(
            key,
            job_id,
            status="error",
            running=False,
            message="",
            error=str(exc),
            finished_at=time.time(),
        )
