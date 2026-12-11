"""
Background Agent 1 script generation.

Approve Pitch returns immediately; a daemon thread runs generate_script + QA.
UI polls status and opens Scriptwriter when done (survives page switches).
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
# user_key -> FIFO of pending {episode_id, concept, episode_name, user_id}
_QUEUE: Dict[str, list] = {}


def _user_key(user_id: Optional[int]) -> str:
    return f"u:{int(user_id)}" if user_id is not None else "u:anon"


def get_script_job(user_id: Optional[int] = None) -> Dict[str, Any]:
    key = _user_key(user_id)
    with _lock:
        job = dict(_JOBS.get(key) or {})
        queued = len(_QUEUE.get(key) or [])
    if not job:
        return {
            "id": "",
            "status": "idle",
            "running": False,
            "message": "",
            "error": "",
            "episode_id": "",
            "episode_title": "",
            "started_at": 0.0,
            "finished_at": 0.0,
            "queued": queued,
        }
    status = str(job.get("status") or "idle")
    job["running"] = status == "running"
    job["queued"] = queued
    return job


def start_script_job(
    *,
    episode_id: str,
    concept: Dict[str, Any],
    user_id: Optional[int] = None,
    episode_name: str = "",
) -> Dict[str, Any]:
    """
    Start background script generation if none is running for this user.
    If one is already running, queue this episode and return the active job
    (with queued=True) so Approve Pitch can still succeed in parallel.
    """
    key = _user_key(user_id)
    with _lock:
        existing = _JOBS.get(key)
        if existing and existing.get("status") == "running":
            q = _QUEUE.setdefault(key, [])
            # Replace any pending entry for the same episode; otherwise append.
            eid = str(episode_id or "")
            q[:] = [item for item in q if str(item.get("episode_id") or "") != eid]
            q.append(
                {
                    "episode_id": eid,
                    "concept": dict(concept or {}),
                    "episode_name": str(episode_name or "")[:120],
                    "user_id": user_id,
                }
            )
            out = dict(existing)
            out["running"] = True
            out["already_running"] = True
            out["queued"] = True
            out["queued_count"] = len(q)
            out["queued_episode_id"] = eid
            out["message"] = (
                str(existing.get("message") or "Generating Script…")
                + f" · +{len(q)} queued"
            )
            return out

        job_id = f"script_{uuid.uuid4().hex[:10]}"
        job: Dict[str, Any] = {
            "id": job_id,
            "status": "running",
            "running": True,
            "already_running": False,
            "queued": False,
            "message": "Generating Script…",
            "error": "",
            "episode_id": str(episode_id or ""),
            "episode_title": str(episode_name or "")[:120],
            "started_at": time.time(),
            "finished_at": 0.0,
            "user_id": user_id,
        }
        _JOBS[key] = job

    thread = threading.Thread(
        target=_run_script_job,
        args=(key, job_id, str(episode_id or ""), dict(concept or {}), user_id, str(episode_name or "")),
        name=f"agent1-script-{job_id}",
        daemon=True,
    )
    thread.start()
    return dict(job)


def _start_next_queued(key: str) -> None:
    """After a job finishes, kick the next queued Approve Pitch script (if any)."""
    with _lock:
        q = _QUEUE.get(key) or []
        if not q:
            return
        nxt = q.pop(0)
        if not q:
            _QUEUE.pop(key, None)
    try:
        start_script_job(
            episode_id=str(nxt.get("episode_id") or ""),
            concept=dict(nxt.get("concept") or {}),
            user_id=nxt.get("user_id"),
            episode_name=str(nxt.get("episode_name") or ""),
        )
    except Exception:
        logger.exception("Failed to start queued script job for %s", key)


def ack_script_job(user_id: Optional[int] = None) -> None:
    """Clear a finished job after the UI has navigated to Scriptwriter."""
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


def _run_script_job(
    key: str,
    job_id: str,
    episode_id: str,
    concept: Dict[str, Any],
    user_id: Optional[int],
    episode_name: str,
) -> None:
    try:
        from app.agents.agent_1_scriptwriter import scriptwriter_agent
        from app.agents.agent_m_orchestrator import orchestrator
        from app.studio.generation import set_production_status
        from app.studio.naming import apply_confirmed_pitch_title
        from app.state import state_manager
        from app.trends.store import remember_episode_topic

        ep = state_manager.episodes.get(episode_id)
        if not ep:
            raise RuntimeError(f"Episode not found: {episode_id}")

        concept_payload = concept or ep.selected_concept or {}
        display_name = (
            str(episode_name or "").strip()
            or str(
                (concept_payload or {}).get("episode_name")
                or (concept_payload or {}).get("headline")
                or (concept_payload or {}).get("title")
                or getattr(ep, "title", "")
                or "episode"
            ).strip()
        )
        _update(key, job_id, message=f"Agent 1 writing script for {display_name}")

        script_key = (
            (concept_payload or {}).get("script_key")
            or getattr(ep, "script_key", None)
            or "hoa_violation"
        )
        ep.script_key = script_key
        orchestrator.log(ep.id, f"Agent 1 writing script for '{display_name}' (background)...")

        script_data = scriptwriter_agent.generate_script(
            concept_payload,
            episode_id=ep.id,
            user_id=user_id,
        )
        # Force merch == episode name (pitch card rule).
        ep.merch_punchline = orchestrator.prefer_pitch_merch_hook(script_data, concept_payload)
        # generate_script already ran validate_script_qa — trust it; skip duplicate gate.

        ep.script = script_data
        ep.status = "WAITING_GATEWAY_2"
        ep.current_gateway = 2
        set_production_status(ep, "scripting")
        ep.studio_ui_stage = 2
        ep.studio_ui_scene = 1
        label = (
            episode_name
            or str((concept or {}).get("episode_name") or (concept or {}).get("headline") or "").strip()
            or ep.title
        )
        apply_confirmed_pitch_title(ep, label)
        remember_episode_topic(ep.id, title=ep.title, label=label or ep.title)
        try:
            state_manager.set_active(ep.id)
        except Exception:
            pass

        # Score ratings before marking done so Scriptwriter opens with capsules populated
        # (avoids empty QA UI race). Does not re-run structural validate_script_qa.
        _update(key, job_id, message=f"Scoring script QA for {display_name}")
        try:
            live_ratings = scriptwriter_agent.score_script_quality(
                script_data,
                merch_hook=str(script_data.get("merch_punchline_trigger") or ep.merch_punchline or ""),
                episode_id=ep.id,
                user_id=user_id,
                pitch=concept_payload or ep.selected_concept or {},
            )
            if live_ratings:
                script_data["qa_ratings"] = live_ratings
                ep.script = script_data
                checklists = dict(ep.qa_checklists or {})
                checklists["script_ratings"] = live_ratings
                ep.qa_checklists = checklists
        except Exception as score_exc:
            logger.warning("Script job %s QA ratings skipped: %s", job_id, score_exc)

        state_manager.save_episode(ep.id)
        state_manager.save()

        toast = f"Script ready · {ep.title}"
        _update(
            key,
            job_id,
            status="done",
            running=False,
            message=toast,
            error="",
            episode_id=ep.id,
            episode_title=ep.title,
            finished_at=time.time(),
            ratings_ready=bool((ep.script or {}).get("qa_ratings")),
        )
        logger.info("Script job %s done · ep=%s", job_id, ep.id)
        _start_next_queued(key)
    except Exception as exc:
        logger.exception("Script job %s failed: %s", job_id, exc)
        try:
            from app.agents.agent_m_orchestrator import orchestrator
            from app.state import state_manager

            ep = state_manager.episodes.get(episode_id)
            if ep:
                orchestrator.log(ep.id, f"Script generation failed: {exc}")
                state_manager.save_episode(ep.id)
        except Exception:
            pass
        _update(
            key,
            job_id,
            status="error",
            running=False,
            message="",
            error=str(exc),
            finished_at=time.time(),
        )
        _start_next_queued(key)
