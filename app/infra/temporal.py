"""
Temporal Orchestration & Workflow Setup for Crash Out Multi-Agent Pipelines.

Provides:
- Temporal Client initialization (with fallback to in-memory/direct execution)
- Workflows for Crash Out Episode Production (Gate 1 -> Gate 5)
- Activities for Agent 0, Agent 1, Vidu rendering, FFmpeg merge, Agent 3, Agent 4
- Worker process runner
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger("app.temporal")

TEMPORAL_HOST = os.getenv("TEMPORAL_HOST", "localhost:7233")
TEMPORAL_NAMESPACE = os.getenv("TEMPORAL_NAMESPACE", "default")
TEMPORAL_TASK_QUEUE = os.getenv("TEMPORAL_TASK_QUEUE", "crash-out-production-queue")

_temporal_client = None
_worker_task: Optional[asyncio.Task] = None
_worker_instance = None
_SHUTDOWN_TIMEOUT_SEC = 1.5


def _env_flag(name: str, default: str = "") -> str:
    return str(os.getenv(name, default) or "").strip().lower()


def should_embed_temporal_worker() -> bool:
    """
    In-process Temporal workers + uvicorn --reload hang on Windows:
    worker gRPC threads keep the child alive after lifespan exit, so the
    reloader never spawns a healthy new server (HTTP timeouts).

    Default: embed worker unless reload mode / explicit disable.
    Production systemd (no reload) keeps the embedded worker.
    """
    flag = _env_flag("CRASHOUT_EMBED_TEMPORAL_WORKER")
    if flag in {"1", "true", "yes", "on"}:
        return True
    if flag in {"0", "false", "no", "off"}:
        return False
    if _env_flag("UVICORN_RELOAD") in {"1", "true", "yes", "on"}:
        return False
    if _env_flag("CRASHOUT_DEV_RELOAD") in {"1", "true", "yes", "on"}:
        return False
    return True


_CONNECT_TIMEOUT_SEC = float(os.getenv("TEMPORAL_CONNECT_TIMEOUT_SEC", "2.0") or "2.0")


async def get_temporal_client():
    """Retrieve or initialize connected Temporal client."""
    global _temporal_client
    if _temporal_client is not None:
        return _temporal_client

    try:
        from temporalio.client import Client

        _temporal_client = await asyncio.wait_for(
            Client.connect(TEMPORAL_HOST, namespace=TEMPORAL_NAMESPACE),
            timeout=max(0.5, _CONNECT_TIMEOUT_SEC),
        )
        logger.info("Connected to Temporal server at %s (namespace: %s)", TEMPORAL_HOST, TEMPORAL_NAMESPACE)
        return _temporal_client
    except Exception as exc:
        logger.warning("Temporal server not reachable at %s: %s. Using local async worker fallback.", TEMPORAL_HOST, exc)
        return None


async def start_temporal_runtime() -> None:
    """Connect, register schedules, and optionally start the in-process Temporal worker."""
    global _worker_task
    client = await get_temporal_client()
    if not client:
        return
    await schedule_daily_agent0_cron()
    if not should_embed_temporal_worker():
        logger.info(
            "Temporal embedded worker skipped (reload/dev mode). "
            "Set CRASHOUT_EMBED_TEMPORAL_WORKER=1 to force-enable."
        )
        return
    if _worker_task is not None and not _worker_task.done():
        return
    _worker_task = asyncio.create_task(run_temporal_worker(), name="temporal-worker")


async def shutdown_temporal_runtime() -> None:
    """
    Stop the in-process Temporal worker quickly so uvicorn reload/CTRL+C
    cannot hang on worker cancellation (common on Windows).
    """
    global _worker_task, _temporal_client, _worker_instance
    worker = _worker_instance
    _worker_instance = None
    if worker is not None:
        try:
            await asyncio.wait_for(worker.shutdown(), timeout=_SHUTDOWN_TIMEOUT_SEC)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            logger.info("Temporal worker shutdown timed out; abandoning for process exit.")
        except Exception as exc:
            logger.debug("Temporal worker.shutdown() note: %s", exc)

    task = _worker_task
    _worker_task = None
    if task is not None and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=0.5)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
        except Exception as exc:
            logger.debug("Temporal worker task shutdown note: %s", exc)
        else:
            logger.info("Temporal worker stopped.")
    _temporal_client = None


# Import temporalio decorators safely
try:
    from temporalio import activity, workflow
    from temporalio.common import RetryPolicy

    # Agent M Retry Policy: 3 attempts with 1-minute gap
    AGENT_RETRY_POLICY = RetryPolicy(
        initial_interval=timedelta(minutes=1),
        backoff_coefficient=1.0,
        maximum_attempts=3,
    )

    @activity.defn
    async def run_trend_ingest_activity() -> Dict[str, Any]:
        """Activity: Agent 0 fetches trends, scores friction, and validates pitch uniqueness via pgvector."""
        from app.agents.agent_0_trend_ingest import trend_ingest_agent

        import time

        from app.trends.store import clear_manual_briefs_from_board

        logger.info("[Temporal Activity] Executing Agent 0 Trend Ingestion & Pitch Deduplication...")
        started = time.time()
        run = trend_ingest_agent.fetch_daily_pitches(force_refresh=True)
        concepts = trend_ingest_agent.fetch_trending_concepts()
        # Morning schedule clears Manual / Suggestions. Find Trends leaves them.
        clear_manual_briefs_from_board(started)
        return {"run_date": run.get("run_date"), "pitches": run.get("pitches") or [], "concepts": concepts}

    @activity.defn
    async def sync_episode_videos_to_s3_activity(episode_id: str) -> Dict[str, Any]:
        """Activity: Upload merged video and scene clips to Amazon S3."""
        from app.state import state_manager
        from app.infra.storage import s3_storage

        logger.info("[Temporal Activity] Syncing episode videos to S3 for episode %s...", episode_id)
        if not s3_storage.is_configured:
            logger.info("S3 storage not configured; skipping remote upload.")
            return {"status": "SKIPPED", "reason": "S3 not configured"}

        ep = state_manager.get_episode(episode_id)
        if not ep:
            return {"status": "FAILED", "error": "Episode not found"}

        res = s3_storage.sync_episode_outputs(episode_id)
        return {"status": "SUCCESS", "s3_sync": res}

    @activity.defn
    async def run_scriptwriter_activity(concept: Dict[str, Any], episode_id: str = "") -> Dict[str, Any]:
        """Activity: Agent 1 generates dialogue script & 4 scenes."""
        from app.agents.agent_1_scriptwriter import scriptwriter_agent

        logger.info("[Temporal Activity] Executing Agent 1 Scriptwriter...")
        script = scriptwriter_agent.generate_script(
            concept,
            episode_id=(episode_id or "").strip() or None,
        )
        return {"script": script}

    @activity.defn
    async def render_vidu_scene_activity(scene_index: int, episode_id: str) -> Dict[str, Any]:
        """Activity: Render scene with Vidu Q4 / mock engine."""
        logger.info("[Temporal Activity] Rendering scene %d for episode %s...", scene_index, episode_id)
        # Delegated to existing studio/generation workers
        return {"scene_index": scene_index, "status": "COMPLETED"}

    @activity.defn
    async def merge_episode_video_activity(episode_id: str) -> Dict[str, Any]:
        """Activity: FFmpeg merge 4 scenes into 9:16 master."""
        from app.state import state_manager
        from app.media.merger import merge_scene_videos

        logger.info("[Temporal Activity] Merging episode video for %s...", episode_id)
        ep = state_manager.get_episode(episode_id)
        if ep:
            from app.main import merge_episode_scenes
            res = merge_episode_scenes(ep)
            if res.get("success"):
                return {"output_path": ep.merged_video_url or res.get("output_path"), "count": len(ep.scene_videos), "status": "SUCCESS"}
            return {"status": "FAILED", "error": res.get("error")}
        return {"status": "FAILED", "error": "Episode not found"}

    @activity.defn
    async def run_publisher_activity(episode_id: str) -> Dict[str, Any]:
        """Activity: Agent 3 generates publishing copy & merch mockups."""
        from app.state import state_manager
        from app.agents.agent_3_publisher import publisher_agent

        logger.info("[Temporal Activity] Executing Agent 3 Publisher for %s...", episode_id)
        ep = state_manager.get_episode(episode_id)
        if ep:
            hook = getattr(ep, "cultural_hook", None)
            if not hook and getattr(ep, "selected_concept", None) and isinstance(ep.selected_concept, dict):
                hook = ep.selected_concept.get("cultural_hook") or ep.selected_concept.get("hook")
            package = publisher_agent.generate_publishing_package(
                episode_title=ep.title,
                concept_summary=hook or ep.title,
                merch_punchline=getattr(ep, "merch_punchline", None) or "Capitalism Broke My Dad",
            )
            return package
        return {}

    @activity.defn
    async def run_seeder_activity(episode_id: str) -> Dict[str, Any]:
        """Activity: Agent 4 creates guerrilla seeding drafts."""
        from app.state import state_manager
        from app.agents.agent_4_seeder import seeder_agent

        logger.info("[Temporal Activity] Executing Agent 4 Seeder for %s...", episode_id)
        ep = state_manager.get_episode(episode_id)
        if ep:
            campaign = seeder_agent.generate_seeding_campaign(
                episode_title=ep.title,
                merch_punchline=ep.merch_punchline or "Capitalism Broke My Dad",
            )
            return campaign
        return {}

    @workflow.defn
    class DailyAgent0Workflow:
        """Temporal Workflow running daily Agent 0 trend ingestion and deduplicated pitch generation."""

        @workflow.run
        async def run(self) -> Dict[str, Any]:
            logger.info("Executing scheduled DailyAgent0Workflow...")
            result = await workflow.execute_activity(
                run_trend_ingest_activity,
                start_to_close_timeout=timedelta(minutes=8),
                schedule_to_close_timeout=timedelta(minutes=15),
                retry_policy=AGENT_RETRY_POLICY,
            )
            return result

    @workflow.defn
    class CrashOutProductionWorkflow:
        """Temporal Workflow orchestrating end-to-end production with human approval pauses."""

        def __init__(self):
            self.approved_gateways = set()
            self.is_cancelled = False

        @workflow.signal
        def approve_gateway_signal(self, gateway_num: int):
            logger.info("Received approval signal for Gateway %d", gateway_num)
            self.approved_gateways.add(gateway_num)

        @workflow.run
        async def run(self, episode_id: str) -> Dict[str, Any]:
            logger.info("Starting CrashOutProductionWorkflow for episode: %s", episode_id)

            # Stage 0 -> 1: Trend Ingest
            trend_res = await workflow.execute_activity(
                run_trend_ingest_activity,
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=AGENT_RETRY_POLICY,
            )

            # Wait for Gateway 1 Human Approval
            await workflow.wait_condition(lambda: 1 in self.approved_gateways)

            # Stage 1 -> 2: Scriptwriting
            script_res = await workflow.execute_activity(
                run_scriptwriter_activity,
                args=[trend_res["concepts"][0] if trend_res.get("concepts") else {}],
                start_to_close_timeout=timedelta(minutes=3),
                retry_policy=AGENT_RETRY_POLICY,
            )

            # Wait for Gateway 2 Human Approval
            await workflow.wait_condition(lambda: 2 in self.approved_gateways)

            # Stage 2 -> 3: Video Rendering (5 × ~10s clips → ~55s master)
            for i in range(1, 6):
                await workflow.execute_activity(
                    render_vidu_scene_activity,
                    args=[i, episode_id],
                    start_to_close_timeout=timedelta(minutes=15),
                )

            # Merge scenes
            await workflow.execute_activity(
                merge_episode_video_activity,
                args=[episode_id],
                start_to_close_timeout=timedelta(minutes=5),
            )

            # Sync processed episode assets & merged video to AWS S3
            await workflow.execute_activity(
                sync_episode_videos_to_s3_activity,
                args=[episode_id],
                start_to_close_timeout=timedelta(minutes=10),
            )

            # Wait for Gateway 3 Human Approval (Video Review)
            await workflow.wait_condition(lambda: 3 in self.approved_gateways)

            # Stage 3 -> 4: Publisher
            await workflow.execute_activity(
                run_publisher_activity,
                args=[episode_id],
                start_to_close_timeout=timedelta(minutes=3),
            )

            # Wait for Gateway 4 Human Approval
            await workflow.wait_condition(lambda: 4 in self.approved_gateways)

            # Stage 4 -> 5: Seeder
            await workflow.execute_activity(
                run_seeder_activity,
                args=[episode_id],
                start_to_close_timeout=timedelta(minutes=3),
            )

            # Wait for Gateway 5 Final Sign-Off
            await workflow.wait_condition(lambda: 5 in self.approved_gateways)

            logger.info("CrashOutProductionWorkflow completed successfully for %s", episode_id)
            return {"episode_id": episode_id, "status": "PUBLISHED"}

except Exception as _temporal_import_err:
    logger.debug("Temporal workflow definition deferred: %s", _temporal_import_err)
    CrashOutProductionWorkflow = None  # type: ignore


async def schedule_daily_agent0_cron():
    """
    Register a recurring Temporal Schedule for 06:00 EST (America/New_York) daily Agent 0 run.
    Uses Temporal server's native Schedule client when available.
    """
    client = await get_temporal_client()
    if not client:
        return None

    try:
        from temporalio.client import Schedule, ScheduleActionStartWorkflow, ScheduleIntervalSpec, ScheduleSpec

        schedule_id = "agent0-daily-6am-est"
        try:
            handle = client.get_schedule_handle(schedule_id)
            desc = await handle.describe()
            logger.info("Temporal Schedule '%s' already registered (status: active)", schedule_id)
            return handle
        except Exception:
            # Not found; create it
            pass

        # Cron: 06:00 EST (America/New_York) every day -> minute 0, hour 6
        schedule = Schedule(
            action=ScheduleActionStartWorkflow(
                DailyAgent0Workflow.run,
                id=f"agent0-scheduled-run",
                task_queue=TEMPORAL_TASK_QUEUE,
            ),
            spec=ScheduleSpec(
                cron_expressions=["0 6 * * *"],
                time_zone_name="America/New_York",
            ),
        )
        handle = await client.create_schedule(schedule_id, schedule)
        logger.info("Created Temporal native Schedule '%s' at 06:00 EST daily", schedule_id)
        return handle
    except Exception as exc:
        logger.warning("Temporal native schedule registration note: %s", exc)
        return None


async def run_temporal_worker():
    """Start standalone worker listening on task queue."""
    global _worker_instance
    from temporalio.worker import Worker, UnsandboxedWorkflowRunner

    worker = None
    try:
        client = await get_temporal_client()
        if not client:
            logger.info("Temporal client not connected; worker will not start.")
            return

        worker = Worker(
            client,
            task_queue=TEMPORAL_TASK_QUEUE,
            workflows=[CrashOutProductionWorkflow, DailyAgent0Workflow],
            activities=[
                run_trend_ingest_activity,
                run_scriptwriter_activity,
                render_vidu_scene_activity,
                merge_episode_video_activity,
                sync_episode_videos_to_s3_activity,
                run_publisher_activity,
                run_seeder_activity,
            ],
            workflow_runner=UnsandboxedWorkflowRunner(),
            # Keep reload/CTRL+C snappy; activities are abandoned on local restart.
            graceful_shutdown_timeout=timedelta(seconds=0),
        )
        _worker_instance = worker
        logger.info("Starting Temporal Worker on queue: %s", TEMPORAL_TASK_QUEUE)
        await worker.run()
    except asyncio.CancelledError:
        # Expected when uvicorn reloads or the app lifespan exits.
        logger.info("Temporal worker cancelled (app reload/shutdown).")
        raise
    except Exception as exc:
        logger.warning("Temporal worker encountered note: %s", exc)
    finally:
        if _worker_instance is worker:
            _worker_instance = None
