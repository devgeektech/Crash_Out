"""
Background generation worker — process waiting jobs without keeping the browser open.

Vidu Q4 supports up to 5 concurrent reference2video tasks; we run up to that many
scene jobs in parallel via a thread pool.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

MAX_CONCURRENT_SCENES = 5
# If a job is "processing" but no live worker owns it (reload / crash), reclaim it.
STALE_PROCESSING_SEC = 45.0
# Auto-resume poll/download interruptions (Scene-3 class failures) without re-creating Vidu tasks.
MAX_AUTO_RESUME_ATTEMPTS = 8
AUTO_RESUME_DELAY_SEC = 15.0

_lock = threading.Lock()
_ep_locks: Dict[str, threading.RLock] = {}
_thread: Optional[threading.Thread] = None
_stop = threading.Event()
_notifications: List[Dict[str, Any]] = []
_executor: Optional[ThreadPoolExecutor] = None
_inflight: Set[str] = set()  # job ids currently running
_merge_inflight: Set[str] = set()  # episode ids with async master merge running


def _episode_lock(ep_id: str) -> threading.RLock:
    with _lock:
        lock = _ep_locks.get(ep_id)
        if lock is None:
            lock = threading.RLock()
            _ep_locks[ep_id] = lock
        return lock


def _push_notify(ep_id: str, message: str, *, kind: str = "ok") -> None:
    with _lock:
        _notifications.append(
            {
                "id": f"n_{int(time.time() * 1000)}",
                "episode_id": ep_id,
                "message": message,
                "kind": kind,
                "at": time.time(),
                "read": False,
            }
        )
        del _notifications[:-50]


def list_notifications(*, unread_only: bool = False) -> List[Dict[str, Any]]:
    with _lock:
        items = list(_notifications)
    if unread_only:
        return [n for n in items if not n.get("read")]
    return items


def mark_notifications_read() -> None:
    with _lock:
        for n in _notifications:
            n["read"] = True


def _episode_owns_merged_url(ep, url: Optional[str]) -> bool:
    """True when merged_video_url points at THIS episode's output folder."""
    if not url:
        return False
    text = str(url).replace("%20", " ")
    folder = (getattr(ep, "output_folder", None) or "").strip()
    ep_id = str(getattr(ep, "id", "") or "")
    if folder and folder in text:
        return True
    if ep_id and ep_id in text:
        return True
    return False


def _local_merged_master(ep):
    """Return on-disk playable master path for this episode, or None."""
    import os

    from app.media.merger import media_file_looks_valid
    from app.paths import find_existing, merged_file_candidates

    path = find_existing(
        merged_file_candidates(
            ep.id,
            folder_name=getattr(ep, "output_folder", None),
            title=getattr(ep, "title", None),
        )
    )
    if not path:
        return None
    if media_file_looks_valid(path):
        return path
    # Truncated "Conversion failed" / interrupted faststart leaves a broken MP4 that
    # still looks present to the UI — delete and force a fresh stitch.
    logger.warning(
        "Corrupt/incomplete master ignored · ep=%s · path=%s",
        getattr(ep, "id", "?"),
        path,
    )
    try:
        os.remove(path)
    except OSError:
        pass
    ep.scenes_merged = False
    if ep.merged_video_url:
        ep.merged_video_url = None
    if ep.video_url and "merged" in str(ep.video_url):
        ep.video_url = None
    return None


def _clear_stale_foreign_merge(ep) -> bool:
    """Drop sibling/foreign merge URLs that blocked auto-stitch for this episode."""
    local = _local_merged_master(ep)
    if local:
        return False
    url = ep.merged_video_url or ep.video_url
    if not url:
        if ep.scenes_merged:
            ep.scenes_merged = False
            return True
        return False
    if _episode_owns_merged_url(ep, url):
        # Claimed as ours but file missing — force a fresh merge.
        ep.scenes_merged = False
        ep.merged_video_url = None
        if ep.video_url == url:
            ep.video_url = None
        return True
    # Foreign URL (often copied from a sibling episode).
    logger.warning(
        "Clearing stale foreign merge URL on ep=%s · was=%s",
        ep.id,
        url,
    )
    ep.scenes_merged = False
    ep.merged_video_url = None
    if ep.video_url == url:
        ep.video_url = None
    return True


def ensure_master_merged_async(ep) -> None:
    """
    Non-blocking: if all scene clips exist and the master is missing/stale,
    run FFmpeg merge on a daemon thread so HTMX polls stay snappy.
    """
    if ep is None:
        return
    ep_id = str(getattr(ep, "id", "") or "")
    if not ep_id:
        return
    with _lock:
        if ep_id in _merge_inflight:
            return
        _merge_inflight.add(ep_id)

    def _run() -> None:
        from app.state import state_manager

        try:
            with _episode_lock(ep_id):
                cur = state_manager.episodes.get(ep_id)
                if not cur:
                    return
                try:
                    _maybe_merge_when_ready(cur)
                    state_manager.save_episode(ep_id)
                except Exception:
                    logger.exception("Async master merge failed · ep=%s", ep_id)
        finally:
            with _lock:
                _merge_inflight.discard(ep_id)

    threading.Thread(target=_run, daemon=True, name=f"master-merge-{ep_id[:12]}").start()


def _maybe_merge_when_ready(ep) -> None:
    """Auto-stitch master once every script scene has a completed clip on disk."""
    import os

    from app.agents.agent_m_orchestrator import orchestrator
    from app.main import merge_episode_scenes
    from app.paths import find_existing, scene_file_candidates
    from app.studio.generation import set_production_status
    from app.state import state_manager

    scenes = (ep.script or {}).get("scenes") or []
    if not scenes:
        return
    needed = {int(sc.get("scene_id") or 0) for sc in scenes if int(sc.get("scene_id") or 0) > 0}
    if not needed:
        return

    from app.paths import media_belongs_to_episode
    from app.studio.generation import sanitize_foreign_scene_media

    scrub = sanitize_foreign_scene_media(ep)
    if scrub.get("changed"):
        state_manager.save_episode(ep.id)

    folder = getattr(ep, "output_folder", None)
    title = getattr(ep, "title", None)
    ready: set[int] = set()
    for sid in needed:
        path = find_existing(
            scene_file_candidates(ep.id, sid, folder_name=folder, title=title)
        )
        if (
            path
            and os.path.isfile(path)
            and media_belongs_to_episode(path, episode_id=ep.id, folder_name=folder)
        ):
            ready.add(sid)
            continue
        # Fall back to recorded local_path only when it lives in THIS episode folder.
        for v in ep.scene_videos or []:
            try:
                if int(v.get("scene_id") or 0) != sid:
                    continue
            except (TypeError, ValueError):
                continue
            lp = v.get("local_path") or ""
            if (
                lp
                and os.path.isfile(lp)
                and os.path.getsize(lp) > 1000
                and media_belongs_to_episode(lp, episode_id=ep.id, folder_name=folder)
            ):
                ready.add(sid)
            break

    if not needed.issubset(ready):
        return

    # Never treat a sibling episode's master as "already merged" for this one.
    _clear_stale_foreign_merge(ep)
    local_master = _local_merged_master(ep)
    if local_master and ep.scenes_merged and _episode_owns_merged_url(ep, ep.merged_video_url):
        # Re-stitch when any scene clip is newer than the master (post-regen safety net).
        try:
            master_mtime = os.path.getmtime(local_master)
            newer_clip = False
            for sid in needed:
                clip = find_existing(
                    scene_file_candidates(
                        ep.id, sid, folder_name=folder, title=title
                    )
                )
                if clip and os.path.isfile(clip) and os.path.getmtime(clip) > master_mtime + 0.5:
                    newer_clip = True
                    break
            if not newer_clip:
                set_production_status(ep, "review")
                state_manager.save_episode(ep.id)
                return
            ep.scenes_merged = False
            orchestrator.log(
                ep.id,
                "Scene clip newer than master · re-stitching FFmpeg merge",
            )
        except OSError:
            set_production_status(ep, "review")
            state_manager.save_episode(ep.id)
            return

    orchestrator.log(ep.id, f"All {len(needed)} clips ready · starting FFmpeg master merge")
    try:
        merge_res = merge_episode_scenes(ep)
        if merge_res.get("success"):
            set_production_status(ep, "review")
            orchestrator.log(ep.id, "Master 9:16 merge complete")
            _push_notify(ep.id, "Full episode merged and ready for review", kind="ok")
        else:
            err = merge_res.get("error") or "merge failed"
            orchestrator.log(ep.id, f"Master merge failed: {err}")
            _push_notify(ep.id, f"Merge failed: {err}", kind="error")
        state_manager.save_episode(ep.id)
    except Exception as exc:
        logger.exception("Auto-merge failed")
        orchestrator.log(ep.id, f"Master merge failed: {exc}")
        _push_notify(ep.id, f"Merge failed: {exc}", kind="error")


def _invalidate_credits_cache() -> None:
    try:
        from app.ui import _shell_stats_cache

        _shell_stats_cache["credits"] = None
        _shell_stats_cache["credits_at"] = 0.0
    except Exception:
        pass


def _reclaim_stale_processing_jobs() -> None:
    """After reload/crash, processing jobs with no live worker would hang forever."""
    from app.studio.generation import update_job
    from app.state import state_manager

    now = time.time()
    with _lock:
        live = set(_inflight)

    for ep in list(state_manager.episodes.values()):
        changed = False
        with _episode_lock(ep.id):
            for job in list(ep.generation_jobs or []):
                if job.get("status") != "processing":
                    continue
                jid = str(job.get("id") or "")
                if jid and jid in live:
                    continue
                updated = float(job.get("updated_at") or job.get("created_at") or 0)
                # Fresh claims (< STALE) might still be spinning up a thread.
                if updated and (now - updated) < STALE_PROCESSING_SEC:
                    continue
                # Prefer resume via stored Vidu task id when present.
                update_job(ep, jid, status="waiting", error=None)
                if job.get("vidu_task_id"):
                    job["resume_task_id"] = job.get("vidu_task_id")
                changed = True
                logger.warning(
                    "Reclaimed stale processing job %s scene=%s ep=%s",
                    jid,
                    job.get("scene_id"),
                    ep.id,
                )
            if changed:
                state_manager.save_episode(ep.id)


def _run_scene_job(ep_id: str, job_id: str, scene_id: int) -> None:
    from app.agents.agent_m_orchestrator import orchestrator
    from app.engines.factory import engine_display_name, get_video_engine, video_engine_mode
    from app.studio.generation import (
        record_cost,
        set_production_status,
        update_job,
    )
    from app.paths import ensure_episode_output_folder, scene_relpath
    from app.state import state_manager

    ep = state_manager.episodes.get(ep_id)
    if not ep:
        return

    resume_task_id = None
    with _episode_lock(ep_id):
        ep = state_manager.episodes.get(ep_id)
        if not ep:
            return
        scenes = (ep.script or {}).get("scenes") or []
        target = next((sc for sc in scenes if int(sc.get("scene_id", 0)) == scene_id), None)
        if not target:
            update_job(ep, job_id, status="failed", error="Scene not in script")
            state_manager.save_episode(ep_id)
            orchestrator.log(ep_id, f"Scene {scene_id} missing from script")
            _push_notify(ep_id, f"Scene {scene_id} missing from script", kind="error")
            return

        job = next((j for j in (ep.generation_jobs or []) if j.get("id") == job_id), None)
        resume_task_id = (job or {}).get("resume_task_id") or (job or {}).get("vidu_task_id")
        update_job(ep, job_id, status="processing")
        set_production_status(ep, "generating")
        state_manager.save_episode(ep_id)
        target = dict(target)
        # Stamp episode Set bible onto this clip so Vidu gets the same technical set.
        script = ep.script if isinstance(ep.script, dict) else {}
        ep_set_lock = str(script.get("set_lock") or "").strip()
        ep_location = str(script.get("location") or target.get("location") or "").strip()
        if ep_set_lock and not str(target.get("set_lock") or "").strip():
            target["set_lock"] = ep_set_lock
        if ep_location and not str(target.get("location") or "").strip():
            target["location"] = ep_location
        if not str(target.get("set_lock") or "").strip() and ep_location:
            from app.core.prompts import normalize_set_lock

            target["set_lock"] = normalize_set_lock("", location=ep_location)

    orchestrator.log(
        ep_id,
        f"Processing Scene {scene_id} '{target.get('title') or scene_id}' via {engine_display_name()}"
        + (f" · resume={resume_task_id}" if resume_task_id else ""),
    )

    mode = video_engine_mode()
    if mode == "vidu":
        try:
            from app.engines.vidu_credits import fetch_vidu_credit_balance

            fetch_vidu_credit_balance(force=True, maybe_alert=True)
        except Exception:
            pass

    folder = ensure_episode_output_folder(ep)
    engine = get_video_engine()
    rel = scene_relpath(folder, scene_id)
    options: Dict[str, Any] = {}
    if resume_task_id:
        options["resume_task_id"] = str(resume_task_id)

    # Callback so create success persists task_id before long poll (survives reload).
    def _on_task_created(task_id: str) -> None:
        with _episode_lock(ep_id):
            cur = state_manager.episodes.get(ep_id)
            if not cur:
                return
            for j in cur.generation_jobs or []:
                if j.get("id") == job_id:
                    j["vidu_task_id"] = str(task_id)
                    j["updated_at"] = time.time()
                    break
            state_manager.save_episode(ep_id)

    options["on_task_created"] = _on_task_created

    try:
        res = engine.generate_scene_video(target, rel, options=options)
        with _episode_lock(ep_id):
            ep = state_manager.episodes.get(ep_id)
            if not ep:
                return
            if res.status != "completed":
                err = res.error or "failed"
                meta = res.metadata or {}
                task_id = meta.get("vidu_task_id") or (
                    res.job_id if res.job_id and not str(res.job_id).startswith("failed_") else None
                )
                transient_net = bool(meta.get("transient_network"))
                # Resume existing Vidu task when we have an id; otherwise re-create on SSL blips.
                resumable = bool(meta.get("resumable")) and (bool(task_id) or transient_net)
                resume_attempts = 0
                for j in ep.generation_jobs or []:
                    if j.get("id") == job_id:
                        resume_attempts = int(j.get("resume_attempts") or 0)
                        if task_id:
                            j["vidu_task_id"] = str(task_id)
                            j["resume_task_id"] = str(task_id)
                        if meta.get("credits_used") is not None:
                            j["vidu_credits"] = meta.get("credits_used")
                        break

                if resumable and resume_attempts < MAX_AUTO_RESUME_ATTEMPTS:
                    # Do not mark failed — re-queue to finish poll/download for the same Vidu task
                    # (or recreate when SSL died before task_id was issued).
                    for j in ep.generation_jobs or []:
                        if j.get("id") == job_id:
                            j["status"] = "waiting"
                            j["error"] = (
                                f"Auto-resume ({resume_attempts + 1}/{MAX_AUTO_RESUME_ATTEMPTS}): {err}"
                            )
                            j["resume_attempts"] = resume_attempts + 1
                            j["resume_after"] = time.time() + AUTO_RESUME_DELAY_SEC
                            j["updated_at"] = time.time()
                            if transient_net and not task_id:
                                j.pop("resume_task_id", None)
                            break
                    state_manager.save_episode(ep_id)
                    logger.error(
                        "Scene %s Vidu interrupt · ep=%s · task=%s · transient=%s · %s",
                        scene_id,
                        ep_id,
                        task_id,
                        transient_net,
                        err,
                    )
                    orchestrator.log(
                        ep_id,
                        f"Scene {scene_id} interrupted · auto-resume task={task_id or 'new'} "
                        f"attempt={resume_attempts + 1}/{MAX_AUTO_RESUME_ATTEMPTS}: {err}",
                    )
                    _push_notify(
                        ep_id,
                        f"Scene {scene_id} reconnecting to Vidu (attempt {resume_attempts + 1})",
                        kind="ok",
                    )
                    return

                update_job(ep, job_id, status="failed", error=err)
                state_manager.save_episode(ep_id)
                logger.error(
                    "Scene %s Vidu failed · ep=%s · task=%s · %s",
                    scene_id,
                    ep_id,
                    task_id,
                    err,
                    exc_info=False,
                )
                orchestrator.log(ep_id, f"Scene {scene_id} failed: {err}")
                _push_notify(ep_id, f"Scene {scene_id} failed: {err}", kind="error")
                return

            updated = False
            for sc_info in ep.scene_videos or []:
                if int(sc_info.get("scene_id", 0)) == scene_id:
                    sc_info.update(
                        {
                            "video_url": res.video_url,
                            "local_path": res.local_path,
                            "duration_sec": res.metadata.get("duration_sec", 11),
                            "latency_sec": res.latency_sec,
                            "job_id": res.job_id,
                            "vidu_mode": res.metadata.get("mode"),
                            "engine": res.engine,
                            "status": "completed",
                            "credits_used": res.metadata.get("credits_used"),
                        }
                    )
                    updated = True
                    break
            if not updated:
                ep.scene_videos = list(ep.scene_videos or []) + [
                    {
                        "scene_id": scene_id,
                        "title": target.get("title", f"Scene {scene_id}"),
                        "video_url": res.video_url,
                        "local_path": res.local_path,
                        "status": "completed",
                        "engine": res.engine,
                        "job_id": res.job_id,
                        "credits_used": res.metadata.get("credits_used"),
                    }
                ]
            # Dynamic credits from Vidu create/poll response only.
            raw_credits = res.metadata.get("credits_used")
            if raw_credits is None:
                raw_credits = res.metadata.get("credits")
            try:
                credits_used = float(raw_credits) if raw_credits is not None else 0.0
            except (TypeError, ValueError):
                credits_used = 0.0
            record_cost(
                ep,
                scene_id=scene_id,
                engine=res.engine,
                estimated_usd=float(res.cost_estimate_usd or 0),
                credits=credits_used,
                credits_source=str(res.metadata.get("credits_source") or "vidu_response"),
            )
            update_job(ep, job_id, status="completed")
            for j in ep.generation_jobs or []:
                if j.get("id") == job_id:
                    j.pop("resume_task_id", None)
                    j.pop("resume_after", None)
                    j["resume_attempts"] = 0
                    if res.job_id:
                        j["vidu_task_id"] = str(res.job_id)
                    j["vidu_credits"] = credits_used
                    break
            # Kinetic captions: local FFmpeg from Agent 1 dialogue — Vidu not involved.
            try:
                from app.media.captions import ensure_scene_captions

                if res.local_path:
                    for sc_info in ep.scene_videos or []:
                        try:
                            if int(sc_info.get("scene_id") or 0) == int(scene_id):
                                sc_info["kinetic_captions"] = False
                                break
                        except (TypeError, ValueError):
                            continue
                    cap = ensure_scene_captions(ep, scene_id, res.local_path)
                    if cap.get("success") and not cap.get("skipped"):
                        for sc_info in ep.scene_videos or []:
                            try:
                                if int(sc_info.get("scene_id") or 0) == int(scene_id):
                                    sc_info["kinetic_captions"] = True
                                    break
                            except (TypeError, ValueError):
                                continue
                        orchestrator.log(
                            ep_id,
                            f"Scene {scene_id} kinetic captions: "
                            f"{cap.get('lines_captioned')} lines ({cap.get('latency_sec')}s)",
                        )
                    elif not cap.get("success"):
                        orchestrator.log(
                            ep_id,
                            f"Scene {scene_id} captions skipped (raw clip kept): "
                            f"{cap.get('error') or cap.get('reason')}",
                        )
            except Exception as cap_exc:
                orchestrator.log(
                    ep_id,
                    f"Scene {scene_id} captions skipped (raw clip kept): {cap_exc}",
                )

            ep.video_engine_used = engine_display_name()
            state_manager.save_episode(ep_id)
            _invalidate_credits_cache()
            orchestrator.log(
                ep_id,
                f"Scene {scene_id} completed · {res.latency_sec}s · engine={res.engine} · credits={credits_used}",
            )
            _push_notify(
                ep_id,
                f"Scene {scene_id} ready ({engine_display_name()}, {credits_used:g} cr)",
                kind="ok",
            )
            _maybe_merge_when_ready(ep)
    except Exception as exc:
        from app.engines.vidu_engine import format_vidu_network_error, is_transient_vidu_network_error

        err = (
            format_vidu_network_error(exc, where=f"Scene {scene_id}")
            if is_transient_vidu_network_error(exc)
            else str(exc)
        )
        logger.exception(
            "Background scene job failed · ep=%s · scene=%s · error=%s",
            ep_id,
            scene_id,
            err,
        )
        with _episode_lock(ep_id):
            ep = state_manager.episodes.get(ep_id)
            if ep:
                update_job(ep, job_id, status="failed", error=err)
                state_manager.save_episode(ep_id)
        orchestrator.log(ep_id, f"Scene {scene_id} failed: {err}")
        _push_notify(ep_id, f"Scene {scene_id} failed: {err}", kind="error")


def _job_finished(job_id: str, fut) -> None:
    with _lock:
        _inflight.discard(job_id)
    try:
        exc = fut.exception()
        if exc:
            logger.exception("Scene job future failed · job=%s", job_id, exc_info=exc)
    except Exception:
        pass


def _claim_waiting_jobs(limit: int) -> List[Tuple[str, str, int]]:
    """Atomically claim up to `limit` waiting jobs (mark processing)."""
    from app.studio.generation import update_job
    from app.state import state_manager

    claimed: List[Tuple[str, str, int]] = []
    if limit <= 0:
        return claimed

    for ep in list(state_manager.episodes.values()):
        with _episode_lock(ep.id):
            dirty = False
            for job in list(ep.generation_jobs or []):
                if len(claimed) >= limit:
                    break
                if job.get("status") != "waiting":
                    continue
                # Honor auto-resume backoff after transient Vidu poll/download blips.
                resume_after = float(job.get("resume_after") or 0)
                if resume_after and time.time() < resume_after:
                    continue
                jid = str(job.get("id") or "")
                if not jid:
                    continue
                with _lock:
                    if jid in _inflight:
                        continue
                    _inflight.add(jid)
                update_job(ep, jid, status="processing")
                claimed.append((ep.id, jid, int(job.get("scene_id") or 1)))
                dirty = True
            if dirty:
                state_manager.save_episode(ep.id)
        if len(claimed) >= limit:
            break
    return claimed


def _process_once() -> None:
    global _executor
    _reclaim_stale_processing_jobs()

    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=MAX_CONCURRENT_SCENES,
                thread_name_prefix="vidu-scene",
            )
        in_flight_n = len(_inflight)
        executor = _executor

    slots = MAX_CONCURRENT_SCENES - in_flight_n
    if slots <= 0:
        return

    claimed = _claim_waiting_jobs(slots)
    for ep_id, job_id, scene_id in claimed:
        fut = executor.submit(_run_scene_job, ep_id, job_id, scene_id)
        fut.add_done_callback(lambda f, jid=job_id: _job_finished(jid, f))


def _loop() -> None:
    while not _stop.is_set():
        try:
            _process_once()
        except Exception:
            logger.exception("Worker loop error")
        _stop.wait(1.0)


def start_worker() -> None:
    global _thread, _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=MAX_CONCURRENT_SCENES,
                thread_name_prefix="vidu-scene",
            )
        if _thread and _thread.is_alive():
            return
        _stop.clear()
        _thread = threading.Thread(target=_loop, name="crashout-gen-worker", daemon=True)
        _thread.start()
        logger.info(
            "Background generation worker started · concurrency=%d",
            MAX_CONCURRENT_SCENES,
        )


# Permanent Vidu rejects / local bugs — never resume these task ids.
_NON_RESUMABLE_MARKERS = (
    "AuditSubmitIllegal",
    "AudioFormatInvalid",
    "ImageFormatInvalid",
    "TaskPromptPolicyViolation",
    "PolicyViolation",
    "content audit",
    "is not defined",
    "AudioFormatInvalid risk",
)
# Only mid-flight failures are safe to resume (same task_id, no extra credits).
_RESUMABLE_MARKERS = (
    "still in progress",
    "will resume",
    "download interrupted",
    "download failed",
    "no video url yet",
    "max retries",
    "connection",
    "timed out",
    "timeout",
    "temporarily",
    "network",
    "reconnecting",
    "resumablevidu",
    "ssleoferror",
    "unexpected_eof",
    "ssl/tls",
    "tls connection",
    "api.vidu.com",
)


def _job_failure_is_resumable(job: Dict[str, Any]) -> bool:
    """True only when a prior failure looks like a mid-poll/download interruption."""
    err = str(job.get("error") or "")
    if not err:
        return False
    lower = err.lower()
    for marker in _NON_RESUMABLE_MARKERS:
        if marker.lower() in lower:
            return False
    if job.get("resumable") is True:
        return True
    return any(marker in lower for marker in _RESUMABLE_MARKERS)


def _prior_vidu_task_id(ep, scene_id: int, *, exclude_job_id: Optional[str] = None) -> Optional[str]:
    """Reuse a Vidu task id from a recent failed attempt so we can finish download.

    Never resume permanent rejects (AudioFormatInvalid, AuditSubmitIllegal, etc.)
    or jobs that only inherited a dead resume_task_id from those rejects.
    """
    import re

    sid = int(scene_id)
    for job in reversed(list(ep.generation_jobs or [])):
        try:
            if int(job.get("scene_id") or 0) != sid:
                continue
        except (TypeError, ValueError):
            continue
        if exclude_job_id and job.get("id") == exclude_job_id:
            continue
        if str(job.get("status") or "").lower() != "failed":
            continue
        if not _job_failure_is_resumable(job):
            continue
        tid = job.get("vidu_task_id") or job.get("resume_task_id")
        if tid:
            return str(tid)
        err = str(job.get("error") or "")
        match = re.search(r"/tasks/(\d+)", err) or re.search(r"task[_\s-]?id[=:\s]+(\d+)", err, re.I)
        if match:
            return match.group(1)
        jid = str(job.get("id") or "")
        if jid.isdigit() and len(jid) >= 10:
            return jid
    return None


def existing_scene_clip_path(ep, scene_id: int) -> Optional[str]:
    """Return a playable on-disk scene MP4 owned by this episode, else None."""
    import os

    from app.paths import find_existing, media_belongs_to_episode, scene_file_candidates

    sid = int(scene_id)
    folder = getattr(ep, "output_folder", None)
    title = getattr(ep, "title", None)
    path = find_existing(
        scene_file_candidates(ep.id, sid, folder_name=folder, title=title)
    )
    if (
        path
        and os.path.isfile(path)
        and os.path.getsize(path) > 1000
        and media_belongs_to_episode(path, episode_id=ep.id, folder_name=folder)
    ):
        return path
    for v in ep.scene_videos or []:
        try:
            if int(v.get("scene_id") or 0) != sid:
                continue
        except (TypeError, ValueError):
            continue
        lp = v.get("local_path") or ""
        if (
            lp
            and os.path.isfile(lp)
            and os.path.getsize(lp) > 1000
            and media_belongs_to_episode(lp, episode_id=ep.id, folder_name=folder)
        ):
            return lp
        break
    return None


def enqueue_missing_scene_clips(ep) -> Dict[str, Any]:
    """
    Queue Vidu jobs only for script scenes that do not already have a local clip.

    Used by Generate Video / Generate all. Per-scene regenerate still calls
    enqueue_background() directly and will re-render even if a clip exists.
    """
    from app.agents.agent_m_orchestrator import orchestrator

    scenes = (ep.script or {}).get("scenes") or []
    queued: List[Dict[str, Any]] = []
    skipped: List[int] = []
    errors: List[Dict[str, Any]] = []

    for sc in scenes:
        try:
            sid = int(sc.get("scene_id") or 0)
        except (TypeError, ValueError):
            continue
        if sid <= 0:
            continue
        existing = existing_scene_clip_path(ep, sid)
        if existing:
            skipped.append(sid)
            orchestrator.log(
                ep.id,
                f"Skipped Scene {sid} · clip already on disk",
            )
            continue
        try:
            job = enqueue_background(ep, sid)
            queued.append({"scene_id": sid, "job_id": job.get("id")})
            orchestrator.log(
                ep.id,
                f"Queued Scene {sid} · job={job.get('id')}",
            )
        except ValueError as exc:
            errors.append({"scene_id": sid, "error": str(exc)})
            orchestrator.log(ep.id, f"Scene {sid} not queued: {exc}")

    if queued:
        from app.studio.generation import set_production_status

        set_production_status(ep, "generating")
    elif skipped and not errors:
        # All clips already present — try stitching the master without new renders.
        _maybe_merge_when_ready(ep)

    return {
        "queued": queued,
        "skipped": skipped,
        "errors": errors,
        "queued_count": len(queued),
        "skipped_count": len(skipped),
    }


def enqueue_background(ep, scene_id: int) -> Dict[str, Any]:
    from app.engines.factory import video_engine_mode
    from app.paths import find_existing, scene_file_candidates
    from app.studio.generation import archive_clip_before_regen, enqueue_job
    from app.state import state_manager

    sid = int(scene_id)
    with _episode_lock(ep.id):
        job = enqueue_job(ep, sid)
        # If a prior attempt already created a Vidu task but failed while polling/downloading,
        # resume that task instead of spending another ~99 credits.
        existing = find_existing(
            scene_file_candidates(ep.id, sid, folder_name=ep.output_folder, title=ep.title)
        )
        if not existing:
            prior = _prior_vidu_task_id(ep, sid, exclude_job_id=job.get("id"))
            if prior:
                job["resume_task_id"] = prior
                job["vidu_task_id"] = prior
                logger.info(
                    "Queue Scene %s with Vidu resume task_id=%s ep=%s",
                    sid,
                    prior,
                    ep.id,
                )
        # Clear stale/mock media after the job is accepted so the UI shows % loading
        # instead of the previous MOCK SCENE clip while waiting for the worker.
        scenes = (ep.script or {}).get("scenes") or []
        target = next((sc for sc in scenes if int(sc.get("scene_id", 0)) == sid), None) or {}
        prompt = target.get("vidu_prompt") or target.get("source_prompt") or ""
        archive_clip_before_regen(ep, sid, prompt=prompt, engine=video_engine_mode())
        state_manager.save_episode(ep.id)
    start_worker()
    return job
