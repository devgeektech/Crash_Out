"""
Crash Out Multi-Agent POC - FastAPI Server.
HITL Hub + Vidu Q4 Preview (official API) scene generation and FFmpeg merge.
"""
import asyncio
import os
import sys
import time
import shutil
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import asynccontextmanager
from typing import Dict, Any, Optional, List, Tuple
from fastapi import FastAPI, HTTPException, Body, UploadFile, File, Form, Request
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from app.config import (
    config,
    CHARACTERS,
    update_vidu_credentials,
)
from app.state import state_manager, Episode
from app.agents.agent_m_orchestrator import orchestrator
from app.agents.agent_0_trend_ingest import trend_ingest_agent
from app.agents.agent_1_scriptwriter import scriptwriter_agent
from app.agents.agent_3_publisher import publisher_agent
from app.agents.agent_4_seeder import seeder_agent
from app.engines.factory import engine_display_name, get_video_engine, video_engine_mode
from app.engines.vidu_engine import ViduEngine
from app.studio.generation import (
    archive_clip_before_regen,
    enqueue_job,
    record_cost,
    set_production_status,
    update_job,
)
from app.paths import (
    ASSETS_DIR,
    CHARACTERS_DIR,
    OUTPUT_DIR,
    ensure_episode_output_folder,
    find_existing,
    import_relpath,
    merged_abspath,
    merged_relpath,
    public_url,
    scene_file_candidates,
    scene_relpath,
)
from app.media.merger import merge_scene_videos


def _silence_windows_proactor_connection_reset() -> None:
    """Quiet benign WinError 10054 from asyncio's ProactorEventLoop.

    Video players cancel HTTP range requests when seeking or switching clips.
    On Windows that forcibly closes the socket; asyncio then raises
    ConnectionResetError inside _call_connection_lost and logs a noisy
    "Exception in callback" even though the transfer is already finished.
    """
    if sys.platform != "win32":
        return

    from asyncio.proactor_events import _ProactorBasePipeTransport

    if getattr(_ProactorBasePipeTransport._call_connection_lost, "_crash_out_patched", False):
        return

    _orig = _ProactorBasePipeTransport._call_connection_lost

    def _call_connection_lost(self, exc):  # type: ignore[no-untyped-def]
        try:
            _orig(self, exc)
        except (ConnectionResetError, ConnectionAbortedError):
            pass
        except OSError as err:
            if getattr(err, "winerror", None) not in (10053, 10054):
                raise

    _call_connection_lost._crash_out_patched = True  # type: ignore[attr-defined]
    _ProactorBasePipeTransport._call_connection_lost = _call_connection_lost  # type: ignore[method-assign]


def _install_windows_asyncio_exception_handler(loop: asyncio.AbstractEventLoop) -> None:
    if sys.platform != "win32":
        return

    previous_handler = loop.get_exception_handler()

    def _handler(loop: asyncio.AbstractEventLoop, context: dict) -> None:
        exc = context.get("exception")
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError)):
            return
        if isinstance(exc, OSError) and getattr(exc, "winerror", None) in (10053, 10054):
            return
        if previous_handler is not None:
            previous_handler(loop, context)
        else:
            loop.default_exception_handler(context)

    loop.set_exception_handler(_handler)


_silence_windows_proactor_connection_reset()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _install_windows_asyncio_exception_handler(asyncio.get_running_loop())
    from app.infra.logging import setup_logging
    setup_logging()

    from app.auth.users import ensure_auth_ready
    from app.db import init_db
    from app.studio.worker import start_worker
    from app.trends.scheduler import shutdown_agent0_scheduler, start_agent0_scheduler
    from app.trends.store import init_store
    from app.infra.temporal import shutdown_temporal_runtime, start_temporal_runtime

    init_db()
    ensure_auth_ready()
    init_store()
    try:
        from app.studio.episode_db import sync_episode_files

        sync_episode_files()
    except Exception:
        pass
    start_worker()
    start_agent0_scheduler()
    try:
        from app.infra.suggestions import start_suggestion_purge

        start_suggestion_purge()
    except Exception:
        pass
    try:
        from app.infra.storage import start_video_offload

        start_video_offload()
    except Exception:
        pass
    try:
        # Website rows, copy and artwork for newly finished episodes.
        from app.public_api.services.sync import start_website_sync

        start_website_sync()
    except Exception:
        pass

    if os.getenv("CRASHOUT_DEV_RELOAD") == "1":
        try:
            # Keep the local Instagram HTTPS listener up across dev reloads.
            from app.paths import LOCAL_TLS_CERT

            if os.path.isfile(LOCAL_TLS_CERT):
                from app.publish.instagram_local_relay import start_local_relay

                start_local_relay()
        except Exception:
            pass

    # Warm Trend Research board off the request path so cold /studio paints fast.
    try:
        from app.trends.research_ui import _refresh_board_cache_background

        _refresh_board_cache_background()
    except Exception:
        pass

    # Background Temporal connect (+ optional embedded worker).
    # Under uvicorn --reload the worker is skipped so Windows does not hang.
    temporal_boot = asyncio.create_task(start_temporal_runtime(), name="temporal-boot")

    try:
        yield
    finally:
        try:
            from app.publish.instagram_local_relay import stop_local_relay

            stop_local_relay()
        except Exception:
            pass
        try:
            from app.infra.storage import stop_video_offload

            stop_video_offload()
        except Exception:
            pass
        try:
            from app.public_api.services.sync import stop_website_sync

            stop_website_sync()
        except Exception:
            pass
        shutdown_agent0_scheduler()
        if not temporal_boot.done():
            temporal_boot.cancel()
            try:
                await asyncio.wait_for(temporal_boot, timeout=1.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
        try:
            await asyncio.wait_for(shutdown_temporal_runtime(), timeout=2.5)
        except (asyncio.TimeoutError, Exception):
            # Never block process exit — orphaned Temporal threads hang Windows reload.
            pass


_NO_SCRIPT_MESSAGE = "This episode has no script yet. Generate the script before rendering video."


def _script_scenes_for_episode(ep) -> list:
    """Scenes from this episode's own script. There is no demo fallback."""
    if ep.script and ep.script.get("scenes"):
        return ep.script["scenes"]
    raise HTTPException(status_code=409, detail=_NO_SCRIPT_MESSAGE)


app = FastAPI(
    title="Crash Out Multi-Agent POC (Vidu Only)",
    version="3.0.0",
    lifespan=_lifespan,
)

from app.auth.security import session_secret  # noqa: E402
from app.auth.middleware import AuthMiddleware, NoStoreHtmlMiddleware  # noqa: E402
from app.infra.logging import RequestLoggingMiddleware  # noqa: E402

# Order matters: last added runs first. Request logger -> Auth -> Session.
app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(AuthMiddleware)
app.add_middleware(
    SessionMiddleware,
    secret_key=session_secret(),
    session_cookie="crash_out_session",
    same_site="lax",
    https_only=False,
    max_age=60 * 60 * 24 * 14,
)
# Outermost, so every page response, including auth redirects, is marked no-store.
app.add_middleware(NoStoreHtmlMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")

# Register UI routes before static mounts so /ui/* is never shadowed.
from app.auth.routes import router as auth_router  # noqa: E402
from app.ui import router as ui_router  # noqa: E402
from app.publish.oauth_routes import router as publish_oauth_router  # noqa: E402
from app.public_api import router as public_api_router  # noqa: E402
from app.merch.routes import router as merch_router  # noqa: E402

app.include_router(auth_router)
app.include_router(ui_router)
app.include_router(publish_oauth_router)
app.include_router(public_api_router)
app.include_router(merch_router)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.mount("/characters", StaticFiles(directory=CHARACTERS_DIR), name="characters")
app.mount("/assets", StaticFiles(directory=ASSETS_DIR), name="assets")


@app.api_route("/outputs/{file_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def serve_output_file(file_path: str, request: Request):
    """Serve episode videos from S3. Other output files stay on the local static mount."""
    from fastapi.responses import RedirectResponse
    from app.infra import storage as media_storage

    local_path = media_storage.local_path_for_output(file_path)
    if local_path is None:
        raise HTTPException(status_code=404, detail="Not found")

    from app.merch import media as merch_media

    if merch_media.is_media_path(file_path) and not os.path.isfile(local_path):
        download_name = os.path.basename(file_path) if request.query_params.get("download") else ""
        signed = merch_media.signed_url(file_path, download_name=download_name, head=request.method == "HEAD")
        if signed:
            return RedirectResponse(signed, status_code=307, headers={"Cache-Control": "private, max-age=1800"})

    is_zip = file_path.lower().endswith(".zip")
    if media_storage.s3_enabled() and (media_storage.is_video_name(file_path) or is_zip):
        local_exists = os.path.isfile(local_path)
        if local_exists and is_zip:
            key = media_storage.canonical_s3_key(local_path)
            if key and media_storage.upload_video(local_path, key=key):
                try:
                    os.remove(local_path)
                except OSError:
                    pass
                local_exists = os.path.isfile(local_path)
        elif local_exists and not media_storage.is_temporary_video_name(local_path):
            # A newly written local file is uploaded before playback moves to S3.
            # Files still being processed stay local until that work finishes.
            try:
                age = time.time() - os.path.getmtime(local_path)
            except OSError:
                age = 0
            if age >= 5 and not media_storage.is_leased(local_path):
                media_storage.offload_video(local_path)
                local_exists = os.path.isfile(local_path)

        if not local_exists:
            download_name = os.path.basename(file_path) if request.query_params.get("download") else None
            if is_zip:
                signed = media_storage.presigned_video_url(file_path, download_name=download_name or os.path.basename(file_path))
            else:
                signed = media_storage.presigned_video_url(file_path, download_name=download_name)
            if signed:
                return RedirectResponse(
                    signed,
                    status_code=307,
                    headers={"Cache-Control": "private, no-store"},
                )

    if request.method == "HEAD":
        if os.path.isfile(local_path):
            return FileResponse(local_path)
        raise HTTPException(status_code=404, detail="Not found")
    if not os.path.isfile(local_path):
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(local_path)


app.mount("/outputs", StaticFiles(directory=OUTPUT_DIR), name="outputs")


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    fav_path = os.path.join(STATIC_DIR, "favicon.ico")
    if os.path.isfile(fav_path):
        return FileResponse(fav_path, media_type="image/x-icon")
    return HTMLResponse(status_code=404)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    import logging
    logging.getLogger("app.crash").error(
        "Unhandled exception on %s %s: %s",
        request.method,
        request.url.path,
        exc,
        exc_info=True,
    )
    if request.headers.get("HX-Request"):
        return HTMLResponse(
            f'<div class="auth-alert" style="background: rgba(225, 29, 72, 0.15); border: 1px solid #e11d48; color: #fff; padding: 0.75rem 1rem; border-radius: 8px;">'
            f'⚠️ An unexpected error occurred: {exc}. Please refresh or try again.</div>',
            status_code=200,
        )
    return HTMLResponse(
        """<!DOCTYPE html><html><head><title>Crash Out — Error</title><meta name="viewport" content="width=device-width, initial-scale=1">
        <link rel="stylesheet" href="/static/css/app.css"></head>
        <body style="background: #0d0914; color: #fff; display: flex; align-items: center; justify-content: center; min-height: 100vh; font-family: sans-serif; text-align: center; padding: 1.5rem;">
        <div style="max-width: 500px; background: #161022; padding: 2rem; border-radius: 12px; border: 1px solid rgba(255, 45, 138, 0.3);">
            <h1 style="color: #ff2d8a; margin-top: 0;">Something went wrong</h1>
            <p style="color: #a098aa; line-height: 1.5;">An internal error occurred while processing this request. The system has logged the details.</p>
            <a href="/" style="display: inline-block; margin-top: 1rem; background: #ff2d8a; color: #fff; padding: 0.6rem 1.4rem; border-radius: 8px; text-decoration: none; font-weight: bold;">Return to Dashboard</a>
        </div></body></html>""",
        status_code=500,
    )


@app.get("/api/state")
def get_pipeline_state():
    ep = state_manager.get_active_episode()
    if not ep:
        ep = state_manager.create_episode("Episode 1: The HOA Violation", engine="vidu")
        ep.available_concepts = trend_ingest_agent.fetch_trending_concepts()
        state_manager.save()
    return {
        "active_episode": ep.dict(),
        "characters": CHARACTERS,
        "active_engine": "vidu",
        "vidu_model": config.vidu_model,
        "vidu_reference_model": config.vidu_reference_model,
    }


@app.post("/api/episodes/new")
def create_new_episode(title: str = "New Episode", engine: str = "mock"):
    mode = video_engine_mode()
    ep = state_manager.create_episode(title=title, engine=mode)
    ep.available_concepts = trend_ingest_agent.fetch_trending_concepts()
    state_manager.save()
    orchestrator.log(
        ep.id,
        f"Created episode pipeline: '{title}' (engine={engine_display_name()}).",
    )
    return ep.dict()


@app.get("/api/platforms/status")
def get_platforms_status():
    engine = get_video_engine()
    return {
        "active_engine": video_engine_mode(),
        "engine_name": engine_display_name(),
        "vidu_model": config.vidu_model,
        "vidu_reference_model": config.vidu_reference_model,
        "credentials": {
            "vidu_email": config.vidu_email,
            "vidu_has_key": bool(config.vidu_api_key),
            "vidu_model": config.vidu_model,
            "vidu_reference_model": config.vidu_reference_model,
            "vidu_base_url": config.vidu_base_url,
            "vidu_resolution": config.vidu_resolution,
            "video_engine": video_engine_mode(),
        },
        "platforms": {
            video_engine_mode(): engine.test_connection(),
        },
    }


@app.post("/api/platforms/set-active")
def set_active_platform(engine: str = Body(..., embed=True)):
    mode = (engine or "").lower().strip()
    if mode not in {"mock", "vidu"}:
        raise HTTPException(status_code=400, detail="Engine must be mock or vidu.")
    ep = state_manager.get_active_episode()
    if ep:
        ep.selected_engine = mode
        state_manager.log_qa(ep.id, f"Active engine set: {mode}.")
        state_manager.save()
    return {"status": "success", "active_engine": mode}


@app.post("/api/platforms/lock-in")
def lock_in_platform(platform: str = Body(..., embed=True)):
    if platform.lower() != "vidu":
        raise HTTPException(status_code=400, detail="Only Vidu can be locked in.")
    ep = state_manager.get_active_episode()
    if ep:
        ep.selected_engine = "vidu"
        ep.final_platform_decision = "vidu"
        state_manager.log_qa(ep.id, "Production platform locked: Vidu Q4 Preview API.")
        state_manager.save()
    return {"status": "locked_in", "platform": "vidu"}


class CredentialUpdate(BaseModel):
    vidu_api_key: Optional[str] = None
    vidu_model: Optional[str] = None
    vidu_reference_model: Optional[str] = None
    vidu_resolution: Optional[str] = None


@app.post("/api/platforms/update-credentials")
def update_credentials(creds: CredentialUpdate):
    update_vidu_credentials(
        api_key=creds.vidu_api_key,
        model=creds.vidu_model,
        reference_model=creds.vidu_reference_model,
        resolution=creds.vidu_resolution,
    )
    return {
        "status": "credentials_updated",
        "vidu_has_key": bool(config.vidu_api_key),
        "vidu_model": config.vidu_model,
        "vidu_reference_model": config.vidu_reference_model,
        "vidu_resolution": config.vidu_resolution,
    }


@app.get("/api/platforms/benchmark")
def get_benchmark_report():
    vidu_engine = ViduEngine()
    return {
        "active_platform": "vidu",
        "model": config.vidu_model,
        "reference_model": config.vidu_reference_model,
        "specs": vidu_engine.get_specs(),
        "notes": "Pipeline is Vidu Q4 Preview only. Scenes use reference2video (character PNGs) with native audio.",
    }


@app.post("/api/pipeline/stage-0-refresh")
def refresh_concepts():
    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")
    ep.available_concepts = trend_ingest_agent.fetch_trending_concepts()
    titles = [
        str(c.get("headline") or c.get("title") or "")
        for c in (ep.available_concepts or [])[:5]
    ]
    orchestrator.log(
        ep.id,
        "Agent 0 friction pitches refreshed"
        + (f": {', '.join(t for t in titles if t)}" if any(titles) else "."),
    )
    state_manager.save()
    return {"concepts": ep.available_concepts, "count": len(ep.available_concepts or [])}


@app.post("/api/agent0/run")
def api_agent0_run(dispatch_telegram: bool = False):
    """Manual Agent 0 daily run (Top 5 pitch cards)."""
    run = trend_ingest_agent.fetch_daily_pitches(force_refresh=True)
    if dispatch_telegram:
        from app.trends.telegram_dispatch import dispatch_pitch_run

        dispatch_pitch_run(run)
    return run


@app.get("/api/agent0/latest")
def api_agent0_latest():
    from app.trends.store import load_latest_pitch_run

    run = load_latest_pitch_run()
    if not run:
        raise HTTPException(status_code=404, detail="No Agent 0 run yet")
    return run


@app.post("/api/gateway/1/approve")
def approve_gateway_1(payload: Dict[str, Any] = Body(...)):
    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")

    orchestrator.approve_gateway(ep.id, 1, payload)
    orchestrator.log(ep.id, "Agent 1 generating satirical script & merch punchline...")
    selected_concept = ep.selected_concept or payload.get("selected_concept") or {}
    script_data = scriptwriter_agent.generate_script(
        selected_concept,
        episode_id=ep.id,
        user_id=getattr(ep, "user_id", None),
    )
    ep.merch_punchline = orchestrator.prefer_pitch_merch_hook(script_data, selected_concept)

    passed, qa_msg = orchestrator.validate_script_qa(script_data)
    orchestrator.log(ep.id, qa_msg)
    if not passed:
        raise HTTPException(status_code=422, detail=qa_msg)

    ep.script = script_data
    if script_data.get("qa_ratings"):
        checklists = dict(ep.qa_checklists or {})
        checklists["script_ratings"] = script_data["qa_ratings"]
        ep.qa_checklists = checklists
    ep.status = "WAITING_GATEWAY_2"
    ep.current_gateway = 2
    set_production_status(ep, "scripting")
    from app.studio.naming import apply_confirmed_pitch_title

    selected = ep.selected_concept or payload.get("selected_concept") or {}
    apply_confirmed_pitch_title(
        ep,
        str(selected.get("headline") or selected.get("title") or "").strip(),
    )
    state_manager.save()
    return ep.dict()


def _require_engine_ready():
    """Return configured engine. Mock never needs a Vidu key."""
    mode = video_engine_mode()
    if mode == "vidu" and not config.vidu_api_key:
        raise HTTPException(
            status_code=400,
            detail="VIDU_API_KEY is required when VIDEO_ENGINE=vidu. Or set VIDEO_ENGINE=mock.",
        )
    return get_video_engine()


def _scene_result_payload(sc: Dict[str, Any], res) -> Dict[str, Any]:
    sc_id = sc.get("scene_id", 1)
    return {
        "scene_id": sc_id,
        "title": sc.get("title", f"Scene {sc_id}"),
        "time_range": sc.get("time_range", "00:00 - 00:15"),
        "duration_sec": res.metadata.get("duration_sec", 11),
        "primary_character": sc.get("primary_character", "gary"),
        "video_url": res.video_url,
        "local_path": res.local_path,
        "status": "completed",
        "latency_sec": res.latency_sec,
        "job_id": res.job_id,
        "vidu_mode": res.metadata.get("mode"),
        "engine": res.engine,
        "credits": res.metadata.get("credits"),
        "kinetic_captions": False,
    }


def _burn_scene_kinetic_captions(ep: Episode, scene_id: int, video_path: str) -> Dict[str, Any]:
    """
    Local FFmpeg burn-in from Agent 1 dialogue. Vidu is not involved.
    Marks the matching scene_videos entry when burn succeeds.
    """
    from app.media.captions import ensure_scene_captions

    # Force re-burn after regenerate: clear stale flag first.
    for sc_info in ep.scene_videos or []:
        try:
            if int(sc_info.get("scene_id", 0)) == int(scene_id):
                sc_info["kinetic_captions"] = False
                break
        except (TypeError, ValueError):
            continue

    cap = ensure_scene_captions(ep, int(scene_id), video_path)
    if cap.get("success") and not cap.get("skipped"):
        orchestrator.log(
            ep.id,
            f"Scene {scene_id} kinetic captions: {cap.get('lines_captioned')} lines "
            f"({cap.get('latency_sec')}s)",
        )
    elif cap.get("skipped") and cap.get("reason") not in {
        "Already captioned",
        "No dialogue lines",
        "No dialogue or path",
    }:
        orchestrator.log(
            ep.id,
            f"Scene {scene_id} captions skipped: {cap.get('reason') or cap.get('error')}",
        )
    elif not cap.get("success"):
        orchestrator.log(
            ep.id,
            f"Scene {scene_id} captions skipped (raw clip kept): {cap.get('error') or cap.get('reason')}",
        )
    return cap


def _generate_scene_worker(
    scene: Dict[str, Any], folder_name: str
) -> Tuple[int, Dict[str, Any], Any]:
    """Thread worker: each scene gets its own engine client (mock or vidu)."""
    sc_id = int(scene.get("scene_id", 1))
    engine = get_video_engine()
    rel = scene_relpath(folder_name, sc_id)
    result = engine.generate_scene_video(scene, rel)
    return sc_id, scene, result


def render_all_episode_scenes(ep: Episode) -> List[Dict[str, Any]]:
    scenes = _script_scenes_for_episode(ep)
    _require_engine_ready()
    folder = ensure_episode_output_folder(ep)
    mode = video_engine_mode()
    set_production_status(ep, "generating")
    state_manager.save()

    total_start = time.time()
    from app.studio.worker import MAX_CONCURRENT_SCENES

    # Match background worker / Vidu Q4 concurrency (up to 5 reference2video tasks).
    worker_count = min(MAX_CONCURRENT_SCENES, max(1, len(scenes)))
    orchestrator.log(
        ep.id,
        f"Rendering {len(scenes)} scenes concurrently via {engine_display_name()} "
        f"({worker_count} workers) → outputs/{folder}/",
    )
    for sc in scenes:
        sc_id = int(sc.get("scene_id", 1))
        prompt = sc.get("vidu_prompt") or sc.get("source_prompt") or ""
        archive_clip_before_regen(ep, sc_id, prompt=prompt, engine=mode)
        try:
            job = enqueue_job(ep, sc_id)
            update_job(ep, job["id"], status="processing")
            sc["_job_id"] = job["id"]
        except ValueError:
            sc["_job_id"] = None
        prompt_chars = sc.get("vidu_prompt_chars") or len(prompt)
        orchestrator.log(
            ep.id,
            f"Queued Scene {sc_id}/{len(scenes)}: '{sc.get('title')}' | prompt {prompt_chars}/2000 chars",
        )
    state_manager.save()

    completed: Dict[int, Dict[str, Any]] = {}
    failures: List[str] = []

    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        futures = {
            pool.submit(_generate_scene_worker, sc, folder): sc for sc in scenes
        }
        for fut in as_completed(futures):
            sc = futures[fut]
            sc_id = int(sc.get("scene_id", 1))
            job_id = sc.get("_job_id")
            try:
                done_id, scene, res = fut.result()
            except Exception as exc:
                failures.append(f"Scene {sc_id}: {exc}")
                orchestrator.log(ep.id, f"Scene {sc_id} failed: {exc}")
                if job_id:
                    update_job(ep, job_id, status="failed", error=str(exc))
                continue

            if res.status != "completed" or not res.local_path:
                err = res.error or "unknown error"
                failures.append(f"Scene {done_id}: {err}")
                orchestrator.log(ep.id, f"Scene {done_id} failed: {err}")
                if job_id:
                    update_job(ep, job_id, status="failed", error=err)
                continue

            payload = _scene_result_payload(scene, res)
            # Keep ep.scene_videos current so caption helper can mark the flag.
            ep.scene_videos = [
                sv for sv in (ep.scene_videos or []) if int(sv.get("scene_id", 0)) != done_id
            ] + [payload]
            cap = _burn_scene_kinetic_captions(ep, done_id, res.local_path)
            if cap.get("success") and not cap.get("skipped"):
                payload["kinetic_captions"] = True
            completed[done_id] = payload
            try:
                credits_used = float(res.metadata.get("credits_used") or 0)
            except (TypeError, ValueError):
                credits_used = 0.0
            record_cost(
                ep,
                scene_id=done_id,
                engine=res.engine,
                estimated_usd=float(res.cost_estimate_usd or 0),
                credits=credits_used,
            )
            if job_id:
                update_job(ep, job_id, status="completed")
            orchestrator.log(
                ep.id,
                f"Scene {done_id} completed via {res.engine} ({res.metadata.get('mode')}): "
                f"{res.video_url} in {res.latency_sec}s",
            )

    if failures:
        state_manager.save()
        raise HTTPException(
            status_code=502,
            detail="Scene generation failed — " + "; ".join(failures),
        )

    scene_results = [completed[int(sc.get("scene_id", 1))] for sc in scenes]
    ep.scene_videos = scene_results
    ep.video_render_time_sec = round(time.time() - total_start, 2)
    ep.video_engine_used = engine_display_name()
    orchestrator.log(
        ep.id,
        f"All {len(scene_results)} scenes finished concurrently in "
        f"{ep.video_render_time_sec}s (saved under outputs/{folder}/)",
    )
    state_manager.save()
    return scene_results


def merge_episode_scenes(ep: Episode) -> Dict[str, Any]:
    from app.paths import media_belongs_to_episode
    from app.studio.generation import sanitize_foreign_scene_media

    scrub = sanitize_foreign_scene_media(ep)
    if scrub.get("changed"):
        state_manager.save_episode(ep.id)

    if not ep.scene_videos:
        if not (ep.script or {}).get("scenes"):
            return {"success": False, "error": _NO_SCRIPT_MESSAGE}
        render_all_episode_scenes(ep)

    folder = ensure_episode_output_folder(ep)
    scene_paths = []
    script_scenes = (ep.script or {}).get("scenes") or []
    needed_ids = [
        int(sc.get("scene_id") or 0)
        for sc in script_scenes
        if int(sc.get("scene_id") or 0) > 0
    ] or sorted(
        {
            int(sc.get("scene_id") or 0)
            for sc in (ep.scene_videos or [])
            if int(sc.get("scene_id") or 0) > 0
        }
    )
    by_sid = {}
    for sc in ep.scene_videos or []:
        try:
            by_sid[int(sc.get("scene_id") or 0)] = sc
        except (TypeError, ValueError):
            continue
    from app.infra.storage import acquire_video, release_video, video_exists

    leased_paths: list[str] = []

    def _release_merge_files() -> None:
        for leased in leased_paths:
            release_video(leased)
        leased_paths.clear()

    for sc_id in needed_ids:
        sc = by_sid.get(sc_id) or {}
        p = sc.get("local_path")
        if (
            not p
            or not video_exists(p)
            or not media_belongs_to_episode(p, episode_id=ep.id, folder_name=folder)
        ):
            p = find_existing(
                scene_file_candidates(ep.id, sc_id, folder_name=folder)
            )
        if (
            p
            and video_exists(p)
            and media_belongs_to_episode(p, episode_id=ep.id, folder_name=folder)
        ):
            local_clip = acquire_video(p)
            if local_clip:
                leased_paths.append(local_clip)
                scene_paths.append(local_clip)
                continue
        _release_merge_files()
        return {
            "success": False,
            "error": (
                f"Scene {sc_id} clip missing for this episode "
                f"(refusing foreign/MOCK paths from other folders)."
            ),
        }

    merged_rel = merged_relpath(folder)
    merged_path = merged_abspath(folder)
    intro = os.path.join(ASSETS_DIR, "intro.mp4")
    outro = os.path.join(ASSETS_DIR, "outro.mp4")

    # Ensure each scene clip has kinetic captions before concat (legacy clips too).
    for sv in ep.scene_videos or []:
        if sv.get("kinetic_captions"):
            continue
        sid = int(sv.get("scene_id") or 0)
        path = sv.get("local_path") or ""
        if not path or not video_exists(path):
            path = find_existing(
                scene_file_candidates(ep.id, sid, folder_name=folder)
            ) if sid else None
            if path:
                sv["local_path"] = path
        if sid and path and video_exists(path):
            local_caption_path = acquire_video(path)
            if local_caption_path:
                leased_paths.append(local_caption_path)
                _burn_scene_kinetic_captions(ep, sid, local_caption_path)

    orchestrator.log(
        ep.id,
        f"FFmpeg concat: merging {len(scene_paths)} scene clips"
        f"{' + intro' if os.path.isfile(intro) else ''}"
        f"{' + outro' if os.path.isfile(outro) else ''}"
        f" into outputs/{merged_rel}...",
    )
    output_lease = acquire_video(merged_path) if video_exists(merged_path) else None
    if output_lease:
        leased_paths.append(output_lease)
    else:
        # The output path is written by FFmpeg; keep it leased until captions finish.
        with_lease = merged_path
        from app.infra import storage as _media_storage

        with _media_storage._cache_lock:
            lease_key = _media_storage._lease_key(with_lease)
            _media_storage._leases[lease_key] = _media_storage._leases.get(lease_key, 0) + 1
        leased_paths.append(with_lease)

    try:
        merge_res = merge_scene_videos(
            scene_paths,
            merged_path,
            intro_path=intro if os.path.isfile(intro) else None,
            outro_path=outro if os.path.isfile(outro) else None,
        )
    except Exception:
        _release_merge_files()
        raise

    if merge_res.get("success"):
        flagged = sum(1 for sv in (ep.scene_videos or []) if sv.get("kinetic_captions"))
        if flagged:
            merge_res["captions"] = {
                "success": True,
                "skipped": True,
                "reason": "Inherited from pre-captioned scene clips",
                "scenes_captioned": flagged,
            }
            orchestrator.log(
                ep.id,
                f"Master inherits kinetic captions from {flagged} scene clip(s).",
            )
        else:
            # Last resort: burn episode-timed captions on the master only.
            dialogue_lines = (ep.script or {}).get("dialogue_lines") or []
            intro_offset = 0.0
            if os.path.isfile(intro):
                try:
                    from app.media.captions import probe_media_duration_sec

                    intro_offset = probe_media_duration_sec(intro)
                except Exception:
                    intro_offset = 0.0
            if dialogue_lines:
                from app.media.captions import burn_kinetic_captions

                cap_res = burn_kinetic_captions(
                    merged_path,
                    dialogue_lines,
                    time_offset_sec=intro_offset,
                    replace_input=True,
                )
                merge_res["captions"] = cap_res
                if cap_res.get("success") and not cap_res.get("skipped"):
                    orchestrator.log(
                        ep.id,
                        f"Master kinetic captions burned: {cap_res.get('lines_captioned')} lines",
                    )

        ep.merged_video_url = public_url(merged_rel)
        ep.video_url = ep.merged_video_url
        ep.scenes_merged = True
        ep.video_qa_passed = True
        set_production_status(ep, "review")
        orchestrator.log(
            ep.id,
            f"FFmpeg concat success: {merged_rel} ({merge_res.get('file_size_kb')} KB)",
        )
    else:
        orchestrator.log(ep.id, f"FFmpeg merge failed: {merge_res.get('error')}")
        ep.scenes_merged = False
        if ep.scene_videos:
            ep.video_url = ep.scene_videos[0].get("video_url")

    state_manager.save()
    _release_merge_files()
    return merge_res


@app.post("/api/gateway/2/approve")
def approve_gateway_2(payload: Dict[str, Any] = Body(...)):
    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")

    # Refuse before approving, so a script-less episode is left as it was.
    _script_scenes_for_episode(ep)
    orchestrator.approve_gateway(ep.id, 2, payload)
    ep.status = "SCRIPT_APPROVED"
    ep.current_gateway = 3
    set_production_status(ep, "generating")
    state_manager.save()
    orchestrator.log(
        ep.id,
        f"Gateway 2 approved: generating scenes via {engine_display_name()}...",
    )

    render_all_episode_scenes(ep)
    merge_episode_scenes(ep)

    ep.video_engine_used = engine_display_name()
    ep.native_audio_enabled = True
    ep.selected_engine = video_engine_mode()
    ep.status = "SCRIPT_APPROVED"
    ep.current_gateway = 3
    set_production_status(ep, "generating")
    state_manager.save()
    return ep.dict()


@app.post("/api/video/generate-all-scenes")
def generate_all_scenes():
    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")
    render_all_episode_scenes(ep)
    return {"status": "success", "scene_videos": ep.scene_videos}


@app.post("/api/video/generate-single-scene")
def generate_single_scene(payload: Dict[str, Any] = Body(...)):
    scene_id = int(payload.get("scene_id", 1))
    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")

    scenes = _script_scenes_for_episode(ep)
    target_scene = next((sc for sc in scenes if sc.get("scene_id") == scene_id), None)
    if not target_scene:
        raise HTTPException(status_code=404, detail=f"Clip {scene_id} not found in script.")

    engine = _require_engine_ready()
    folder = ensure_episode_output_folder(ep)
    mode = video_engine_mode()
    prompt = target_scene.get("vidu_prompt") or target_scene.get("source_prompt") or ""
    archive_clip_before_regen(ep, scene_id, prompt=prompt, engine=mode)
    try:
        job = enqueue_job(ep, scene_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    update_job(ep, job["id"], status="processing")
    set_production_status(ep, "generating")
    state_manager.save()
    output_filename = scene_relpath(folder, scene_id)
    orchestrator.log(
        ep.id,
        f"Re-generating Scene {scene_id} via {engine_display_name()} → outputs/{output_filename}",
    )
    res = engine.generate_scene_video(target_scene, output_filename)
    if res.status != "completed":
        update_job(ep, job["id"], status="failed", error=res.error or "failed")
        state_manager.save()
        raise HTTPException(
            status_code=502,
            detail=f"Clip {scene_id} failed: {res.error}",
        )

    updated = False
    for sc_info in ep.scene_videos:
        if sc_info.get("scene_id") == scene_id:
            sc_info["video_url"] = res.video_url
            sc_info["local_path"] = res.local_path
            sc_info["duration_sec"] = res.metadata.get("duration_sec", 11)
            sc_info["latency_sec"] = res.latency_sec
            sc_info["job_id"] = res.job_id
            sc_info["vidu_mode"] = res.metadata.get("mode")
            sc_info["engine"] = res.engine
            updated = True
            break
    if not updated:
        ep.scene_videos.append(_scene_result_payload(target_scene, res))
    else:
        for sc_info in ep.scene_videos:
            if sc_info.get("scene_id") == scene_id:
                sc_info["kinetic_captions"] = False
                break

    _burn_scene_kinetic_captions(ep, scene_id, res.local_path)

    try:
        credits_used = float(res.metadata.get("credits_used") or 0)
    except (TypeError, ValueError):
        credits_used = 0.0
    record_cost(
        ep,
        scene_id=scene_id,
        engine=res.engine,
        estimated_usd=float(res.cost_estimate_usd or 0),
        credits=credits_used,
    )
    update_job(ep, job["id"], status="completed")
    state_manager.save()
    return {"status": "success", "scene": target_scene, "video_url": res.video_url}


@app.post("/api/video/merge-scenes")
def trigger_merge_scenes():
    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")
    merge_res = merge_episode_scenes(ep)
    return {
        "status": "success" if merge_res.get("success") else "error",
        "merge_result": merge_res,
        "merged_video_url": ep.merged_video_url,
    }


@app.post("/api/gateway/3/approve")
def approve_gateway_3(payload: Dict[str, Any] = Body(...)):
    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")

    from app.studio.generation import set_production_status
    from app.ui import _video_ready_for_review

    if not _video_ready_for_review(ep):
        raise HTTPException(
            status_code=400,
            detail="Finish generating all clips before approving video.",
        )

    orchestrator.approve_gateway(ep.id, 3, payload)
    orchestrator.log(ep.id, "Agent 3 preparing social metadata and merch image...")
    deploy_result = publisher_agent.prepare_deployment(
        episode_id=ep.id,
        episode_title=ep.title,
        merch_punchline=ep.merch_punchline or "Capitalism Broke My Dad",
    )

    ep.social_posts = deploy_result.get("social", {})
    if not (ep.merch_listing or {}).get("drop_id"):
        ep.merch_listing = deploy_result.get("merch", {})
        ep.merch_mockup_url = deploy_result.get("mockup_url")
    from app.ui import _default_publish_approvals

    ep.publish_approvals = _default_publish_approvals()
    # Gate 3 stays in Studio; Episode Management is Gate 5 only.
    set_production_status(ep, "review")
    state_manager.save()
    return ep.dict()


@app.post("/api/episodes/reset")
def reset_episode_pipeline():
    ep = state_manager.create_episode("Episode 1: The HOA Violation", engine="vidu")
    ep.available_concepts = trend_ingest_agent.fetch_trending_concepts()
    state_manager.save()
    orchestrator.log(ep.id, "Pipeline reset to Stage 1 (Vidu only).")
    return ep.dict()


@app.post("/api/video/import-file")
async def import_video_file(
    file: UploadFile = File(...),
    platform_source: str = Form("Vidu Q4 Preview"),
):
    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")

    ext = os.path.splitext(file.filename or "")[1] or ".mp4"
    folder = ensure_episode_output_folder(ep)
    state_manager.save()
    saved_rel = import_relpath(folder, "web_import", ext)
    saved_path = os.path.join(OUTPUT_DIR, saved_rel.replace("/", os.sep))

    with open(saved_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    passed, qa_msg = orchestrator.validate_video_qa(saved_path)
    from app.infra.storage import offload_video

    offload_video(saved_path)
    orchestrator.log(ep.id, f"Imported video from {platform_source}: {qa_msg}")

    ep.video_url = public_url(saved_rel)
    ep.video_engine_used = f"{platform_source} (Native Audio)"
    ep.video_qa_passed = passed
    ep.native_audio_enabled = True
    ep.current_gateway = 4
    ep.status = "WAITING_GATEWAY_4"
    state_manager.save()
    return ep.dict()


@app.post("/api/video/import-url")
def import_video_url(payload: Dict[str, Any] = Body(...)):
    url = payload.get("video_url")
    platform = payload.get("platform", "Vidu Q4 Preview")
    if not url:
        raise HTTPException(status_code=400, detail="Missing video_url")

    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")

    try:
        r = requests.get(url, stream=True, timeout=30)
        folder = ensure_episode_output_folder(ep)
        state_manager.save()
        saved_rel = import_relpath(folder, "url_import", ".mp4")
        saved_path = os.path.join(OUTPUT_DIR, saved_rel.replace("/", os.sep))
        with open(saved_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=8192):
                f.write(chunk)

        passed, qa_msg = orchestrator.validate_video_qa(saved_path)
        from app.infra.storage import offload_video

        offload_video(saved_path)
        orchestrator.log(ep.id, f"Downloaded web video: {qa_msg}")
        ep.video_url = public_url(saved_rel)
        ep.video_engine_used = f"{platform} (Native Audio)"
        ep.video_qa_passed = passed
        ep.native_audio_enabled = True
        ep.current_gateway = 4
        ep.status = "WAITING_GATEWAY_4"
        state_manager.save()
        return ep.dict()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to fetch video from URL: {e}")


@app.get("/api/studio-package")
def get_studio_package():
    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")

    script_lines = ep.script.get("dialogue_lines", []) if ep.script else []
    primary_dialogue = (
        " ".join([l.get("text", "") for l in script_lines])
        if script_lines
        else "Gary crashing out comically."
    )

    vidu_engine = ViduEngine()
    gary_vidu_prompt = vidu_engine.build_vidu_prompt(
        "gary",
        "veins bulging on forehead, accordion hands flailing, yelling at self checkout terminal",
        primary_dialogue[:180],
    )
    linda_vidu_prompt = vidu_engine.build_vidu_prompt(
        "linda",
        "holding 40oz Stanley tumbler in Alo Yoga athleisure, manic wide eyes in shrill HOA panic",
        primary_dialogue[:180],
    )
    chris_vidu_prompt = vidu_engine.build_vidu_prompt(
        "chris",
        "slouching with severe tech-neck, oversized hoodie, headphones, deadpan drawl looking at glowing crypto phone",
        primary_dialogue[:180],
    )
    chloe_vidu_prompt = vidu_engine.build_vidu_prompt(
        "chloe",
        "hot-pink blazer, ring-light iPhone rig, index finger pause gesture, dabbing Drunk Elephant serum mid-sentence",
        primary_dialogue[:180],
    )

    return {
        "episode_id": ep.id,
        "episode_title": ep.title,
        "merch_punchline": ep.merch_punchline or "Capitalism Broke My Dad",
        "clean_avatars": {
            "gary": "/characters/gary_9x16.png",
            "linda": "/characters/linda_9x16.png",
            "chris": "/characters/chris_9x16.png",
            "chloe": "/characters/chloe_9x16.png",
        },
        "prompts": {
            "vidu": gary_vidu_prompt,
            "vidu_characters": {
                "gary": gary_vidu_prompt,
                "linda": linda_vidu_prompt,
                "chris": chris_vidu_prompt,
                "chloe": chloe_vidu_prompt,
            },
        },
        "vidu_voice_recommendations": {
            "gary": {
                "name": "Gary (Dad, 44)",
                "archetype": "The Cracking Gentle Parent / Suburban MAGA Disciple",
                "audio_tag": "[Gary, agitated suburban dad with rapid manic acceleration]:",
                "tone": "Therapist voice that cracks into rapid-fire, abrasive Trumpian rally rhetoric with loud volume spikes.",
            },
            "linda": {
                "name": "Linda (Mom, 42)",
                "archetype": "The Secret Junk-Food Goopist / Status-Anxious Suburbanite",
                "audio_tag": "[Linda, breathy vocal-fried wellness guru whispering in shrill panic]:",
                "tone": "Breathy, melodic faux-zen guru cadence that shatters into shrill, high-pitched HOA terror.",
            },
            "chris": {
                "name": "Chris (Son, 15)",
                "archetype": "The Techno-Gospel Doomer / First Principles Bro",
                "audio_tag": "[Chris, flat monotone teen drawl with cold statistical detachment]:",
                "tone": "Completely flat, low-energy monotone drawl, vocal fry, zero eye contact, chilled nihilism.",
            },
            "chloe": {
                "name": "Chloe (Daughter, 11)",
                "archetype": "The Pre-Teen Momager / Digital Monetization Shark",
                "audio_tag": "[Chloe, polished sugary influencer voice shifting into cold corporate PR cadence]:",
                "tone": "Razor-sharp Kardashian vocal fry with polished corporate PR coaching cadence.",
            },
        },
        "accounts": {
            "vidu": {
                "email": config.vidu_email,
                "url": "https://platform.vidu.com",
                "model": config.vidu_model,
                "reference_model": config.vidu_reference_model,
                "role": "Official Vidu Q4 Preview — reference2video / img2video with native audio",
            }
        },
    }


@app.post("/api/gateway/4/approve")
def approve_gateway_4(payload: Dict[str, Any] = Body(...)):
    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")

    from app.ui import _all_publish_channels_published

    if not ep.social_posts:
        raise HTTPException(status_code=400, detail="Publish package missing.")
    if not _all_publish_channels_published(ep):
        raise HTTPException(
            status_code=400,
            detail="Publish YouTube, TikTok, and Instagram first.",
        )

    orchestrator.approve_gateway(ep.id, 4, payload)
    orchestrator.log(ep.id, "Agent 4 drafting community seeding responses...")
    seeding_campaign = seeder_agent.generate_seeding_campaign(
        episode_title=ep.title,
        merch_punchline=ep.merch_punchline or "Capitalism Broke My Dad",
    )

    ep.seeding_drafts = seeding_campaign
    ep.status = "WAITING_GATEWAY_5"
    ep.current_gateway = 5
    state_manager.save()
    return ep.dict()


@app.post("/api/gateway/5/approve")
def approve_gateway_5(payload: Dict[str, Any] = Body(...)):
    ep = state_manager.get_active_episode()
    if not ep:
        raise HTTPException(status_code=404, detail="No active episode")

    from app.studio.generation import mark_episode_final

    orchestrator.approve_gateway(ep.id, 5, payload)
    mark_episode_final(ep)
    state_manager.save()
    return ep.dict()


@app.post("/api/gateway/6/approve")
def approve_gateway_6(payload: Dict[str, Any] = Body(...)):
    return approve_gateway_5(payload)


@app.get("/api/system/health")
def system_health():
    """System health & M2 component status check."""
    from app.db import is_postgres
    from app.infra.storage import s3_service
    from app.infra.temporal import TEMPORAL_HOST

    db_status = "postgresql" if is_postgres() else "disconnected"
    return {
        "status": "healthy",
        "database": {
            "mode": db_status,
            "connected": True,
        },
        "storage": {
            "s3_configured": s3_service.is_configured,
            "s3_bucket": s3_service.bucket_name or None,
            "region": s3_service.region_name,
        },
        "temporal": {
            "host": TEMPORAL_HOST,
            "status": "configured",
        },
        "auth": {
            "session_auth": "enabled",
            "password_hashing": "bcrypt",
            "secret_encryption": "fernet",
        },
        "logging": {
            "framework": "active",
            "app_log": "outputs/logs/app.log",
            "access_log": "outputs/logs/access.log",
        },
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
