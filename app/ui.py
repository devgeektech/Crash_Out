"""
Jinja + HTMX UI helpers and routes for the Crash Out HITL hub.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import timezone
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

logger = logging.getLogger("app.ui")

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app.agents.agent_0_trend_ingest import trend_ingest_agent
from app.agents.agent_1_scriptwriter import scriptwriter_agent
from app.agents.agent_3_publisher import publisher_agent
from app.agents.agent_4_seeder import seeder_agent
from app.agents.agent_m_orchestrator import orchestrator
from app.core.catalog import (
    add_manual_catalog_video,
    concepts_for_catalog,
    delete_manual_catalog_video,
    get_catalog_item,
    get_hoa_q4_prompt_episode,
    is_empty_concept,
    list_catalog_items,
    prompt_file_path,
    refresh_hoa_q4_prompt_episode,
    update_catalog_concept,
    update_custom_scene_prompt,
)
from app.config import CHARACTERS, config
from app.studio.characters import (
    BIO_MAX_CHARS,
    create_character,
    delete_character,
    format_speed_hint,
    get_character,
    list_characters,
    normalize_pitch_hint,
    save_character_audio,
    save_character_image,
    update_character,
)
from app.studio.character_media import height_ref_status, save_height_ref_image
from app.studio.audio import (
    sync_dialogue_timing_from_script,
    update_dialogue_timing_row,
    voice_library_snapshot,
)
from app.studio.export import export_16x9_letterbox, export_episode_zip, list_downloadable_assets
from app.studio.generation import (
    PRODUCTION_STATUSES,
    add_revision_note,
    cost_summary,
    find_job,
    list_final_episodes_sorted,
    mark_episode_final,
    restore_clip_version,
    restore_script_version,
    save_script_version,
    studio_dashboard_snapshot,
    set_production_status,
    update_job,
)
from app.studio.prompt_library import combine_prompt, list_templates, upsert_template
from app.studio.qa import ensure_qa, extract_last_frame, update_qa
from app.studio.worker import enqueue_background, list_notifications, mark_notifications_read
from app.paths import (
    OUTPUT_DIR,
    abspath_from_public,
    ensure_episode_output_folder,
    find_existing,
    merged_file_candidates,
    public_url,
    relpath_from_outputs,
    build_episode_folder_name,
    scene_file_candidates,
)
from app.auth.middleware import get_current_user
from app.access import can_access_episode
from app.state import Episode, state_manager

TEMPLATES_DIR = os.path.join(os.path.dirname(__file__), "templates")
STATIC_CSS_PATH = os.path.join(os.path.dirname(__file__), "static", "css", "app.css")
templates = Jinja2Templates(directory=TEMPLATES_DIR)


def _static_cache_bust() -> str:
    try:
        # Newest of the stylesheet and script, so a change to either reaches the browser.
        js_path = os.path.join(os.path.dirname(__file__), "static", "js", "ui.js")
        return str(int(max(os.path.getmtime(STATIC_CSS_PATH), os.path.getmtime(js_path))))
    except OSError:
        return "1"


_SHELL_STATS_TTL_SEC = 45.0
_shell_stats_cache: Dict[str, Any] = {
    "credits": None,
    "credits_at": 0.0,
    "vidu_balance": None,  # last good Vidu reading
    "unread": {},  # user_id -> (count, built_at)
    "hitl": {},  # user_id -> (count, built_at)
}


def _get_total_credits_used() -> float:
    """Calculate cumulative credits consumed across all episodes."""
    now = time.time()
    cached = _shell_stats_cache.get("credits")
    if cached is not None and (now - float(_shell_stats_cache.get("credits_at") or 0)) < _SHELL_STATS_TTL_SEC:
        return float(cached)
    try:
        from app.state import state_manager
        from app.studio.generation import render_costs

        total = round(sum(row[1] for row in render_costs(state_manager.episodes.values())), 1)
    except Exception:
        total = 0.0
    _shell_stats_cache["credits"] = total
    _shell_stats_cache["credits_at"] = now
    return total


def _get_vidu_credit_balance() -> Dict[str, Any]:
    """Vidu balance already read. Never calls the Vidu API."""
    from app.engines.vidu_credits import peek_vidu_credit_balance

    latest = peek_vidu_credit_balance()
    if latest and latest.get("available") and latest.get("remaining") is not None:
        _shell_stats_cache["vidu_balance"] = latest
        return dict(latest)
    # A failed read keeps showing the last good figure.
    last_good = _shell_stats_cache.get("vidu_balance")
    if last_good:
        return dict(last_good)
    if latest:
        return latest
    return {
        "ok": False,
        "available": False,
        "remaining": None,
        "threshold": 5000,
        "is_low": False,
        "error": "loading",
        "mode": "loading",
    }


def _load_vidu_credit_balance() -> Dict[str, Any]:
    """Read the balance from Vidu once, with no retry."""
    try:
        from app.engines.vidu_credits import fetch_vidu_credit_balance

        fetch_vidu_credit_balance(force=True, maybe_alert=True)
    except Exception:
        logger.exception("Vidu credit balance load failed")
    return _get_vidu_credit_balance()


def _get_pending_hitl_count(user_id: Optional[int] = None) -> int:
    """Count episodes currently requiring human-in-the-loop sign-off."""
    key = int(user_id) if user_id is not None else 0
    now = time.time()
    hitl_cache = _shell_stats_cache["hitl"]
    cached = hitl_cache.get(key)
    if cached and (now - float(cached[1])) < _SHELL_STATS_TTL_SEC:
        return int(cached[0])
    try:
        from app.agents.agent_m_orchestrator import orchestrator
        count = len(orchestrator.get_pending_hitl_assignments(user_id=user_id))
    except Exception:
        count = 0
    hitl_cache[key] = (count, now)
    return count


def _get_unread_notifications_count(user_id: Optional[int] = None) -> int:
    """Count unread push/system notifications."""
    key = int(user_id) if user_id is not None else 0
    now = time.time()
    unread_cache = _shell_stats_cache["unread"]
    cached = unread_cache.get(key)
    if cached and (now - float(cached[1])) < _SHELL_STATS_TTL_SEC:
        return int(cached[0])
    try:
        from app.infra.notifications import get_unread_notifications_count
        count = get_unread_notifications_count(user_id)
    except Exception:
        count = 0
    unread_cache[key] = (count, now)
    return count


from app.studio.naming import episode_date, episode_title_only, strip_stamps
from app.studio.rename import rename_everywhere
from app.studio.naming import pitch_name_only as _pitch_name_only
from app.studio.naming import youtube_title_only as _youtube_title_only

templates.env.globals["static_cache_bust"] = _static_cache_bust


def _punchline_picker(ep, current=""):
    from app.merch import suggestions

    return suggestions.view(ep, current)


templates.env.globals["punchline_picker"] = _punchline_picker
templates.env.globals["get_total_credits_used"] = _get_total_credits_used
templates.env.globals["get_vidu_credit_balance"] = _get_vidu_credit_balance
templates.env.globals["get_pending_hitl_count"] = _get_pending_hitl_count
templates.env.globals["get_unread_notifications_count"] = _get_unread_notifications_count
templates.env.globals["pitch_name_only"] = _pitch_name_only
templates.env.globals["youtube_title_only"] = _youtube_title_only
templates.env.filters["episode_title"] = episode_title_only
templates.env.filters["episode_date"] = episode_date
templates.env.filters["strip_stamps"] = strip_stamps
# The Newsletter page is built but held back for a later release. Signups are still collected.
NEWSLETTER_PAGE_ENABLED = False
templates.env.globals["newsletter_page_enabled"] = lambda: NEWSLETTER_PAGE_ENABLED

from app.agents.agent_m_orchestrator import renumber_legacy_agent_text as _renumber_legacy_agent_text

templates.env.filters["renumber_legacy_agent_text"] = _renumber_legacy_agent_text

# Settings renders the same base.html from its own Jinja environment, so give it every
# helper registered here. A missing one turns /settings into a 500.
from app.auth.routes import templates as _settings_templates

for _name, _fn in templates.env.filters.items():
    _settings_templates.env.filters.setdefault(_name, _fn)
for _name, _fn in templates.env.globals.items():
    _settings_templates.env.globals.setdefault(_name, _fn)

router = APIRouter(tags=["ui"])


def _public_output_url(rel_or_filename: str, file_path: Optional[str] = None) -> str:
    if file_path and os.path.exists(file_path):
        try:
            rel = relpath_from_outputs(file_path)
        except ValueError:
            rel = rel_or_filename.replace("\\", "/").lstrip("/")
        path = file_path
    else:
        rel = rel_or_filename.replace("\\", "/").lstrip("/")
        if rel.startswith("outputs/"):
            rel = rel[len("outputs/") :]
        path = os.path.join(OUTPUT_DIR, rel.replace("/", os.sep))
    url = public_url(rel)
    if path and os.path.exists(path):
        try:
            url = f"{url}?v={int(os.path.getmtime(path))}"
        except OSError:
            pass
    return url


def _episode_folder(ep: Episode) -> str:
    """Resolve folder name without creating directories (UI-safe)."""
    if ep.output_folder:
        return ep.output_folder
    return build_episode_folder_name(ep.id, ep.title or ep.id)


def _scene_file_candidates(ep: Episode, scene_id: int) -> list[str]:
    return scene_file_candidates(
        ep.id, scene_id, folder_name=_episode_folder(ep), title=ep.title
    )


def _path_belongs_to_episode(ep: Episode, path: str) -> bool:
    """Reject cross-episode leftovers (e.g. old MOCK paths from another folder)."""
    from app.paths import media_belongs_to_episode

    return media_belongs_to_episode(
        path,
        episode_id=str(getattr(ep, "id", "") or ""),
        folder_name=_episode_folder(ep),
    )


def _resolve_scene_playable(ep: Episode, scene_id: int, sv: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Prefer a local /outputs file so the browser can always play the clip."""
    local_path = (sv or {}).get("local_path") or ""
    video_url = (sv or {}).get("video_url") or ""

    candidates = []
    if local_path and _path_belongs_to_episode(ep, local_path):
        candidates.append(local_path)
    candidates.extend(_scene_file_candidates(ep, scene_id))

    from app.infra.storage import video_exists

    for path in candidates:
        if path and video_exists(path) and _path_belongs_to_episode(ep, path):
            return {
                "has_video": True,
                "playable_url": _public_output_url(relpath_from_outputs(path), path),
                "local_path": path,
                "source": "local" if os.path.exists(path) else "s3",
            }

    if video_url and _path_belongs_to_episode(ep, video_url):
        if video_url.startswith("/outputs/"):
            path = abspath_from_public(video_url)
            if video_exists(path) and _path_belongs_to_episode(ep, path):
                return {
                    "has_video": True,
                    "playable_url": _public_output_url(relpath_from_outputs(path), path),
                    "local_path": path,
                    "source": "local" if os.path.exists(path) else "s3",
                }
            return {
                "has_video": True,
                "playable_url": _public_output_url(
                    video_url.split("/outputs/", 1)[-1] if "/outputs/" in video_url else video_url,
                    path if path and os.path.exists(path) else None,
                ),
                "local_path": None,
                "source": "mounted",
            }
        if video_url.startswith("http"):
            return {
                "has_video": True,
                "playable_url": video_url,
                "local_path": None,
                "source": "remote",
            }

    return {
        "has_video": False,
        "playable_url": None,
        "local_path": None,
        "source": None,
    }


def _scene_job_progress(job: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Estimate clip progress for the Animation loading UI."""
    if not job:
        return {
            "job_status": None,
            "job_error": None,
            "progress_pct": 0,
            "is_loading": False,
            "is_failed": False,
        }
    status = str(job.get("status") or "").lower()
    err = job.get("error")
    now = time.time()
    started = float(job.get("updated_at") or job.get("created_at") or now)
    created = float(job.get("created_at") or started)
    resume_attempts = int(job.get("resume_attempts") or 0)
    is_reconnecting = status == "waiting" and resume_attempts > 0
    if status == "waiting":
        pct = 8 if not is_reconnecting else int(min(40, 10 + resume_attempts * 4))
    elif status == "processing":
        # Typical Vidu Q4 clip is ~2–3 minutes; cap under 95 until complete.
        elapsed = max(0.0, now - started)
        pct = int(min(95, 12 + (elapsed / 180.0) * 83))
    elif status == "failed":
        pct = 100
    elif status == "completed":
        pct = 100
    else:
        pct = 0
    return {
        "job_status": status or None,
        "job_error": err,
        "job_id": job.get("id"),
        "progress_pct": pct,
        "is_loading": status in {"waiting", "processing"},
        "is_reconnecting": is_reconnecting,
        "resume_attempts": resume_attempts,
        "is_failed": status == "failed",
        "job_age_sec": int(max(0.0, now - created)),
    }


def _latest_jobs_by_scene(ep: Episode) -> Dict[int, Dict[str, Any]]:
    latest: Dict[int, Dict[str, Any]] = {}
    for job in ep.generation_jobs or []:
        try:
            sid = int(job.get("scene_id") or 0)
        except (TypeError, ValueError):
            continue
        if sid <= 0:
            continue
        prev = latest.get(sid)
        if prev is None or float(job.get("updated_at") or job.get("created_at") or 0) >= float(
            prev.get("updated_at") or prev.get("created_at") or 0
        ):
            latest[sid] = job
    return latest


def _build_scene_cards(ep: Episode) -> list[Dict[str, Any]]:
    from app.studio.generation import cost_summary, sanitize_foreign_scene_media

    scrub = sanitize_foreign_scene_media(ep)
    if scrub.get("changed"):
        try:
            state_manager.save_episode(ep.id)
        except Exception:
            pass

    c_summary = cost_summary(ep)
    by_scene_credits = c_summary.get("by_scene") or {}
    jobs_by_scene = _latest_jobs_by_scene(ep)

    scenes = (ep.script or {}).get("scenes") or []
    by_id: Dict[int, Dict[str, Any]] = {}
    for sv in ep.scene_videos or []:
        try:
            by_id[int(sv.get("scene_id", 0))] = sv
        except (TypeError, ValueError):
            continue

    # Backfill kinetic captions on existing single-scene clips that missed burn-in.
    try:
        from app.media.captions import ensure_scene_captions

        caption_dirty = False
        for sid, sv in list(by_id.items()):
            if not sid or sv.get("kinetic_captions"):
                continue
            job = jobs_by_scene.get(sid)
            if job and str(job.get("status") or "").lower() in {"waiting", "processing"}:
                continue
            media = _resolve_scene_playable(ep, sid, sv)
            path = media.get("local_path") or sv.get("local_path")
            if not path:
                continue
            cap = ensure_scene_captions(ep, sid, path)
            if cap.get("success") and not cap.get("skipped"):
                caption_dirty = True
                sv["kinetic_captions"] = True
        if caption_dirty:
            state_manager.save_episode(ep.id)
    except Exception:
        pass

    def _card_for(sid: int, sc: Optional[Dict[str, Any]], sv: Dict[str, Any]) -> Dict[str, Any]:
        job = jobs_by_scene.get(sid)
        progress = _scene_job_progress(job)
        media = _resolve_scene_playable(ep, sid, sv)
        # While regenerating, never show stale/mock MP4 — show percent loader instead.
        if progress.get("is_loading"):
            media = {
                "has_video": False,
                "playable_url": None,
                "local_path": None,
                "source": None,
            }
        # Failed job with no current-episode file → error card.
        # If the MP4 is already on disk (poll/network fail then later recovery), show it.
        elif progress.get("is_failed") and media.get("has_video"):
            progress = {
                **progress,
                "is_failed": False,
                "job_error": None,
                "job_status": "completed",
                "progress_pct": 100,
            }
        err = str(progress.get("job_error") or "")
        err_l = err.lower()
        audit_failed = bool(progress.get("is_failed")) and (
            "AuditSubmitIllegal" in err or "content audit" in err_l
        )
        audio_format_failed = bool(progress.get("is_failed")) and (
            "AudioFormatInvalid" in err or "audioformatinvalid" in err_l
        )
        network_failed = bool(progress.get("is_failed")) and any(
            token in err_l
            for token in (
                "ssl",
                "tls",
                "max retries",
                "unexpected_eof",
                "timed out",
                "timeout",
                "api.vidu.com",
                "connection",
                "network error",
            )
        )
        scene_credits = float(by_scene_credits.get(str(sid), 0.0))
        if audit_failed:
            failure_label = "AuditSubmitIllegal"
        elif audio_format_failed:
            failure_label = "AudioFormatInvalid"
        elif network_failed:
            failure_label = "Vidu connection error"
        elif progress.get("is_failed"):
            failure_label = "Render failed"
        else:
            failure_label = None
        return {
            "scene_id": sid,
            "title": (sc or {}).get("title") or sv.get("title") or f"Clip {sid}",
            "time_range": (sc or {}).get("time_range") or sv.get("time_range") or "",
            "duration_sec": (sc or {}).get("duration_sec") or sv.get("duration_sec") or 11,
            "latency_sec": None if progress.get("is_loading") else sv.get("latency_sec"),
            "vidu_mode": None if progress.get("is_loading") else sv.get("vidu_mode"),
            "credits": scene_credits,
            "audit_failed": audit_failed,
            "audio_format_failed": audio_format_failed,
            "failure_label": failure_label,
            "prompt": (
                (sc or {}).get("source_prompt")
                or (sc or {}).get("vidu_prompt")
                or (sc or {}).get("visual_prompt")
                or sv.get("prompt")
                or ""
            ),
            **media,
            **progress,
        }

    cards: list[Dict[str, Any]] = []
    if scenes:
        for sc in scenes:
            try:
                sid = int(sc.get("scene_id", 0))
            except (TypeError, ValueError):
                continue
            cards.append(_card_for(sid, sc, by_id.get(sid) or {}))
    else:
        # Record / legacy episodes may have renders without a script package.
        for sid in sorted(by_id.keys()) or [1, 2, 3, 4, 5]:
            cards.append(_card_for(sid, None, by_id.get(sid) or {}))
    return cards


def _resolve_master_video(ep: Episode) -> Dict[str, Any]:
    """Resolve THIS episode's merged master only — never a sibling/title-collision file."""
    from app.media.merger import media_file_looks_valid
    from app.paths import media_belongs_to_episode

    folder = _episode_folder(ep)
    eid = str(getattr(ep, "id", "") or "")

    def _owns(path_or_url: Optional[str]) -> bool:
        return media_belongs_to_episode(
            path_or_url, episode_id=eid, folder_name=folder
        )

    candidates = []
    if ep.merged_video_url and str(ep.merged_video_url).startswith("/outputs/"):
        if _owns(ep.merged_video_url):
            candidates.append(abspath_from_public(str(ep.merged_video_url)))
    if ep.video_url and str(ep.video_url).startswith("/outputs/"):
        if _owns(ep.video_url):
            candidates.append(abspath_from_public(str(ep.video_url)))
    candidates.extend(
        merged_file_candidates(
            ep.id, folder_name=folder, title=ep.title
        )
    )

    seen = set()
    for path in candidates:
        if not path or path in seen:
            continue
        seen.add(path)
        from app.infra.storage import video_exists

        if not video_exists(path):
            continue
        # Reject title-only / sibling folders that share a sanitized title.
        if not _owns(path):
            continue
        if not media_file_looks_valid(path):
            # Truncated merge left a non-playable MP4 — ignore so UI stays "Pending"
            # and ensure_master_merged_async can re-stitch.
            continue
        return {
            "has_video": True,
            "playable_url": _public_output_url(relpath_from_outputs(path), path),
            "merged": True,
        }

    for url in (ep.merged_video_url, ep.video_url):
        if url and str(url).startswith("http") and _owns(url):
            return {"has_video": True, "playable_url": url, "merged": bool(ep.scenes_merged)}

    return {"has_video": False, "playable_url": None, "merged": False}


def _sync_ready_episode_playback_state(ep: Episode, scene_cards: list[Dict[str, Any]]) -> None:
    """
    When Vidu finished and local MP4s exist, stop leaving the episode stuck on
    `generating` so Animation UI unlocks players / download actions.
    """
    if not ep or not scene_cards:
        return
    clips_ready = all(
        bool(c.get("has_video")) and not c.get("is_loading") and not c.get("is_failed")
        for c in scene_cards
    )
    if not clips_ready:
        return
    master = _resolve_master_video(ep)
    dirty = False
    if master.get("has_video"):
        if not ep.scenes_merged:
            ep.scenes_merged = True
            dirty = True
        if master.get("playable_url") and not ep.merged_video_url:
            # Store stable path without cache-buster query.
            url = str(master["playable_url"]).split("?", 1)[0]
            ep.merged_video_url = url
            dirty = True
        prod = str(getattr(ep, "production_status", "") or "").strip().lower()
        if prod in {"", "generating", "scripting", "draft"}:
            set_production_status(ep, "review")
            dirty = True
        # Gateway 3 = animation review once clips exist.
        try:
            gw = int(getattr(ep, "current_gateway", 0) or 0)
        except (TypeError, ValueError):
            gw = 0
        if gw < 3:
            ep.current_gateway = 3
            dirty = True
    if dirty:
        try:
            state_manager.save_episode(ep.id)
        except Exception:
            pass

STAGE_LABELS = {
    0: "Approved Pitches",
    1: "Approved Pitches",
    2: "Scriptwriter",
    3: "Animation & Rendering",
    4: "Publishing & Merchandising",
    5: "Community & Promotion",
}

# Letter marks shown in the stepper (A0 / A1 / A2 / A3 / A4)
# Stage 3 = Agent 2 (Animation & Rendering).
# Stage 4 = Agent 3 (Publishing & Merchandising).
# Stage 5 = Agent 4 (Community & Promotion).
STAGE_MARKS = {
    0: "A0",
    1: "A0",
    2: "A1",
    3: "A2",
    4: "A3",
    5: "A4",
}

# Gates not ready yet — shown in stepper but not clickable (A4 seeding still stubbed)
DISABLED_STAGES = {5}

PUBLISH_APPROVAL_KEYS = ("youtube_shorts", "tiktok", "instagram_reels", "shopify")
SOCIAL_PUBLISH_KEYS = ("youtube_shorts", "tiktok", "instagram_reels")
PUBLISH_CHANNEL_LABELS = {
    "youtube_shorts": "YouTube Shorts",
    "tiktok": "TikTok",
    "instagram_reels": "Instagram Reels",
    "shopify": "Shopify listing",
}


def _default_publish_approvals() -> Dict[str, bool]:
    return {key: False for key in PUBLISH_APPROVAL_KEYS}


def _ensure_publish_approvals(ep: Episode) -> Dict[str, bool]:
    current = dict(getattr(ep, "publish_approvals", None) or {})
    changed = False
    for key in PUBLISH_APPROVAL_KEYS:
        if key not in current:
            current[key] = False
            changed = True
    if changed or ep.publish_approvals != current:
        ep.publish_approvals = current
    return current


def _ensure_publish_results(ep: Episode) -> Dict[str, Any]:
    current = dict(getattr(ep, "publish_results", None) or {})
    if ep.publish_results != current:
        ep.publish_results = current
    return current


def _channel_is_published(ep: Episode, channel: str) -> bool:
    result = (_ensure_publish_results(ep).get(channel) or {})
    return str(result.get("status") or "").lower() == "published"


def _all_publish_channels_approved(ep: Episode) -> bool:
    approvals = _ensure_publish_approvals(ep)
    return all(bool(approvals.get(key)) for key in SOCIAL_PUBLISH_KEYS)


def _all_publish_channels_published(ep: Episode) -> bool:
    return all(_channel_is_published(ep, key) for key in SOCIAL_PUBLISH_KEYS)


def _parse_publish_tags(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    return [part.strip() for part in str(raw or "").split(",") if part.strip()]


def _wants_json(request: Request) -> bool:
    accept = str(request.headers.get("accept") or "").lower()
    return "application/json" in accept


def _publish_approval_payload(ep: Episode, message: str) -> Dict[str, Any]:
    approvals = _ensure_publish_approvals(ep)
    return {
        "ok": True,
        "message": message,
        "approvals": {key: bool(approvals.get(key)) for key in PUBLISH_APPROVAL_KEYS},
        "social_all_approved": _all_publish_channels_approved(ep),
    }


def _apply_social_form(ep: Episode, form: Any) -> None:
    """Save Gate 4 social copy from the editable platform cards."""
    if form is None:
        return
    posts = dict(ep.social_posts or {}) if isinstance(ep.social_posts, dict) else {}
    yt = dict(posts.get("youtube_shorts") or {}) if isinstance(posts.get("youtube_shorts"), dict) else {}
    tt = dict(posts.get("tiktok") or {}) if isinstance(posts.get("tiktok"), dict) else {}
    ig = dict(posts.get("instagram_reels") or {}) if isinstance(posts.get("instagram_reels"), dict) else {}
    if "yt_title" in form:
        yt["title"] = _youtube_title_only(str(form.get("yt_title") or ""))
    if "yt_description" in form:
        yt["description"] = str(form.get("yt_description") or "").strip()
    if "yt_tags" in form:
        yt["tags"] = _parse_publish_tags(form.get("yt_tags"))
    if "tt_caption" in form:
        tt["caption"] = str(form.get("tt_caption") or "").strip()
    if "ig_caption" in form:
        ig["caption"] = str(form.get("ig_caption") or "").strip()
    posts["youtube_shorts"] = yt
    posts["tiktok"] = tt
    posts["instagram_reels"] = ig
    ep.social_posts = posts


def _merch_publishes_with_episode() -> bool:
    try:
        from app.merch.pipeline import stores_ready
        from app.publish.service import publish_mode

        return publish_mode() != "dummy" and stores_ready()
    except Exception:
        return False


def _finalize_gateway_4(ep: Episode) -> None:
    orchestrator.approve_gateway(ep.id, 4, {"social": ep.social_posts, "merch": ep.merch_listing})
    orchestrator.log(ep.id, "Agent 4 drafting community seeding responses...")
    seeding_campaign = seeder_agent.generate_seeding_campaign(
        episode_title=ep.title,
        merch_punchline=ep.merch_punchline or "Capitalism Broke My Dad",
    )
    ep.seeding_drafts = seeding_campaign
    ep.status = "WAITING_GATEWAY_5"
    ep.current_gateway = 5
    ep.studio_ui_stage = 4
    if _merch_publishes_with_episode():
        try:
            from app.merch.pipeline import publish_episode_design

            if publish_episode_design(ep):
                orchestrator.log(ep.id, "Sending the merch image to Printify and Shopify...")
        except Exception:
            logger.exception("Merch publishing could not start for %s", ep.id)


def _publish_tab_from_request(request: Request, override: Optional[str] = None) -> str:
    raw = str(override or request.query_params.get("publish_tab") or "social").strip().lower()
    return "shopify" if raw == "shopify" else "social"

FAMILY = [
    {"id": "gary", "name": "Gary", "age": 44, "role": "Father"},
    {"id": "linda", "name": "Linda", "age": 42, "role": "Mother"},
    {"id": "chris", "name": "Chris", "age": 15, "role": "Son"},
    {"id": "chloe", "name": "Chloe", "age": 11, "role": "Daughter"},
]

SCENE_BOUNDS = [
    {"id": 1, "start": 0, "label": "Clip 1"},
    {"id": 2, "start": 11, "label": "Clip 2"},
    {"id": 3, "start": 22, "label": "Clip 3"},
    {"id": 4, "start": 33, "label": "Clip 4"},
    {"id": 5, "start": 44, "label": "Clip 5"},
]


def _ensure_episode(user_id: Optional[int] = None) -> Episode:
    ep = state_manager.get_active_episode(user_id=user_id)
    if not ep:
        from app.engines.factory import video_engine_mode

        ep = state_manager.create_episode(
            "Episode 1: The HOA Violation", engine=video_engine_mode(), user_id=user_id
        )
        # Do not auto-score pitches on episode bootstrap — only Create top 5 pitches does.
        ep.available_concepts = trend_ingest_agent.concepts_from_latest_run()
        state_manager.save()
    return ep


def _platform_status() -> Dict[str, Any]:
    """Local engine badge for shell context — never network-probe on navigation."""
    from app.engines.factory import engine_display_name, video_engine_mode

    has_key = bool(config.vidu_api_key)
    return {
        "video_engine": video_engine_mode(),
        "engine_name": engine_display_name(),
        "vidu_model": config.vidu_model,
        "vidu_reference_model": config.vidu_reference_model,
        "vidu_has_key": has_key,
        # Shell assumes key presence ≈ ready; Settings can still run a live probe.
        "vidu_connected": has_key or video_engine_mode() == "mock",
        "vidu_authenticated": has_key or video_engine_mode() == "mock",
        "vidu_resolution": config.vidu_resolution,
        "vidu_email": config.vidu_email,
    }


def _selected_concept_index(ep: Episode) -> Optional[int]:
    concepts = ep.available_concepts or []
    if not concepts:
        return None
    if ep.selected_concept and not is_empty_concept(ep.selected_concept):
        for i, c in enumerate(concepts):
            if c.get("id") == ep.selected_concept.get("id") or c.get("title") == ep.selected_concept.get(
                "title"
            ):
                return i
    return None


def _script_ready(ep: Optional[Episode]) -> bool:
    """True once Agent 1 has written the episode script."""
    if not ep:
        return False
    script = getattr(ep, "script", None)
    if isinstance(script, dict) and (
        script.get("scenes") or script.get("dialogue_lines") or script.get("clips")
    ):
        return True
    return bool(script)


def _video_pipeline_unlocked(ep: Optional[Episode]) -> bool:
    """True once Animation & Rendering (A2) should be clickable."""
    if not ep:
        return False
    if int(getattr(ep, "current_gateway", 1) or 1) >= 3:
        return True
    prod = str(getattr(ep, "production_status", "") or "").strip().lower()
    if prod in {"generating", "review", "published"}:
        return True
    status_raw = str(getattr(ep, "status", "") or "").upper()
    if status_raw in {"SCRIPT_APPROVED", "WAITING_GATEWAY_3", "COMPLETED"}:
        return True
    if ep.scene_videos:
        return True
    for job in ep.generation_jobs or []:
        if str(job.get("status") or "").lower() in {
            "waiting",
            "processing",
            "completed",
            "failed",
        }:
            return True
    return False


def _effective_gateway_for_ui(ep: Optional[Episode]) -> int:
    """Gateway used for stepper lock + stage clamp (includes video-start unlock)."""
    if not ep:
        return 1
    gw = int(getattr(ep, "current_gateway", 1) or 1)
    if gw < 2 and _script_ready(ep):
        gw = 2
    if gw < 3 and _video_pipeline_unlocked(ep):
        return 3
    return gw


def _unlock_video_stage(ep: Episode) -> None:
    """Advance episode into Animation & Rendering after a clip is queued/generated."""
    if int(getattr(ep, "current_gateway", 1) or 1) < 3:
        ep.current_gateway = 3
    status_raw = str(getattr(ep, "status", "") or "").upper()
    if status_raw in {"", "DRAFT", "WAITING_GATEWAY_2"}:
        ep.status = "SCRIPT_APPROVED"
    set_production_status(ep, "generating")


def _resolve_viewing_stage(ep: Episode, viewing_stage: Optional[int]) -> int:
    gw = _effective_gateway_for_ui(ep)
    if viewing_stage is not None:
        stage = max(0, min(5, viewing_stage))
        if stage in DISABLED_STAGES:
            return min(3, gw)
        # Agent 0 tabs (Trend research / Approve pitch) are always reachable.
        if stage <= 1:
            return stage
        # Prevent jumping ahead to unapproved production stages.
        if stage > gw:
            return gw
        return stage
    # Default landing: Trend research
    return 0


def _sync_q4_scene_titles(ep: Episode) -> None:
    """Align live Q4 episode titles with catalog clip labels (one-time soft migrate)."""
    if (ep.script_key or "") != "hoa_q4_prompts" or not ep.script:
        return
    scenes = ep.script.get("scenes") or []
    if not scenes:
        return
    catalog_scenes = get_hoa_q4_prompt_episode().get("scenes") or []
    changed = False
    for sc, cat in zip(scenes, catalog_scenes):
        new_title = cat.get("title")
        if new_title and sc.get("title") != new_title:
            # Only rewrite legacy beat labels / missing titles.
            old = str(sc.get("title") or "")
            if old.startswith("Clip ") or old in {
                "Hook & Setup",
                "Conflict & Escalation",
                "The Crack / Breakdown",
                "Merch Punchline & Outro",
                "",
            }:
                sc["title"] = new_title
                changed = True
    if changed:
        state_manager.save()


def _script_scene_bundle(ep: Episode, script_scene: Optional[int]) -> Dict[str, Any]:
    _sync_q4_scene_titles(ep)
    scenes = (ep.script or {}).get("scenes") or []
    lines = (ep.script or {}).get("dialogue_lines") or []
    ids = [int(sc.get("scene_id", i + 1)) for i, sc in enumerate(scenes)]
    active = int(script_scene or (ids[0] if ids else 1))
    if ids and active not in ids:
        active = ids[0]
    active_scene = next((sc for sc in scenes if int(sc.get("scene_id", 0)) == active), None)
    if active_scene is not None:
        # Heal mid-truncated Scene Action & Blocking (old [:160] slices like "soft nod sna").
        try:
            from app.agents.agent_1_scriptwriter import Agent1Scriptwriter

            before_action = str(active_scene.get("scene_action") or "")
            looks_cut = bool(
                before_action
                and (
                    (not before_action.endswith((".", "!", "?")) and len(before_action) >= 80)
                    or re.search(
                        r"(?i)\b(?:soft nod sn|snaps to\.?|accord|dim chest-phon)\b",
                        before_action,
                    )
                    or re.search(
                        r"(?i)(?:Gary|Linda|Chris|Chloe):\s*\S{0,12}$",
                        before_action,
                    )
                )
            )
            if looks_cut or any(
                str((sc or {}).get("scene_action") or "").endswith((" sna", " sn", " f", " accord"))
                for sc in scenes
            ):
                roster = [
                    str(c).lower().strip()
                    for c in (
                        active_scene.get("characters")
                        or (ep.script or {}).get("characters_involved")
                        or ["gary", "linda", "chris", "chloe"]
                    )
                    if str(c).strip()
                ]
                Agent1Scriptwriter()._ensure_persona_visible_actions(scenes, roster)
                if str(active_scene.get("scene_action") or "") != before_action:
                    try:
                        state_manager.save_episode(ep.id)
                    except Exception:
                        pass
        except Exception as heal_exc:
            logger.warning("scene_action truncation heal failed: %s", heal_exc)

        # Debug .txt archives the structured script fields (complete). The Vidu textarea
        # must be rebuilt from those fields — never keep a mid-truncated cached prompt.
        from app.core.prompts import build_scene_prompt, format_vidu_prompt, prompt_char_count

        has_dialogue = any(
            str((d or {}).get("text") or "").strip()
            for d in (active_scene.get("dialogue") or [])
        )
        raw_p = (active_scene.get("source_prompt") or active_scene.get("vidu_prompt") or "").strip()
        if has_dialogue:
            try:
                rebuilt = build_scene_prompt(active_scene, prefer_source=False)
            except Exception as rebuild_exc:
                # Never 500 the Studio page on prompt rebuild — keep last usable prompt.
                logger.warning("Vidu prompt rebuild failed for scene UI: %s", rebuild_exc)
                rebuilt = raw_p or format_vidu_prompt(
                    str(active_scene.get("vidu_prompt") or active_scene.get("source_prompt") or "")
                )
            if rebuilt:
                active_scene["source_prompt"] = rebuilt
                active_scene["vidu_prompt"] = rebuilt
                active_scene["vidu_prompt_chars"] = prompt_char_count(rebuilt)
                # Persist when replacing an old truncated cache so Generate uses the full prompt.
                if "…" in raw_p or raw_p != rebuilt:
                    try:
                        state_manager.save()
                    except Exception:
                        pass
        elif raw_p:
            active_scene["source_prompt"] = format_vidu_prompt(raw_p)
            active_scene["vidu_prompt"] = active_scene["source_prompt"]
    from app.media.captions import dialogue_lines_for_scene

    scene_lines = dialogue_lines_for_scene(lines, active, script_scenes=scenes)
    # Stamp clip-local timing onto per-scene dialogue so Dialogue Review can show clocks
    # even when scene.dialogue rows omit time_start/time_end.
    if active_scene is not None:
        dlg = list(active_scene.get("dialogue") or [])
        stamped: list = []
        clip_dur = float(active_scene.get("duration_sec") or 11)
        n = max(len(dlg), 1)
        step = clip_dur / n
        for i, row in enumerate(dlg):
            item = dict(row or {})
            timed = scene_lines[i] if i < len(scene_lines) else None
            if timed is not None:
                try:
                    item["time_start"] = float(timed.get("time_start") or 0.0)
                    item["time_end"] = float(timed.get("time_end") or (item["time_start"] + step))
                except (TypeError, ValueError):
                    item["time_start"] = round(i * step, 1)
                    item["time_end"] = round((i + 1) * step, 1)
            elif "time_start" not in item or "time_end" not in item:
                item["time_start"] = round(i * step, 1)
                item["time_end"] = round((i + 1) * step, 1)
            stamped.append(item)
        active_scene = dict(active_scene)
        active_scene["dialogue"] = stamped
    clip_ready = False
    clip_playable_url = None
    for sv in ep.scene_videos or []:
        try:
            sid = int(sv.get("scene_id", 0))
        except (TypeError, ValueError):
            continue
        if sid == active and (sv.get("video_url") or sv.get("local_path")):
            clip_ready = True
            media = _resolve_scene_playable(ep, active, sv)
            clip_playable_url = media.get("playable_url")
            clip_ready = bool(media.get("has_video") and clip_playable_url)
            break
    return {
        "script_scene": active,
        "script_scene_ids": ids,
        "active_script_scene": active_scene,
        "active_script_lines": scene_lines,
        "active_script_clip_ready": clip_ready,
        "active_script_clip_url": clip_playable_url,
    }


def _scene_bounds_for_ep(ep: Episode) -> list:
    scenes = (ep.script or {}).get("scenes") or []
    if not scenes:
        return SCENE_BOUNDS
    bounds = []
    for sc in scenes:
        title = str(sc.get("title") or f"Clip {sc.get('scene_id')}")
        # Prefer "Clip 1" / first two tokens so Q4 titles stay readable in tabs.
        parts = title.split()
        label = " ".join(parts[:2]) if len(parts) >= 2 else (parts[0] if parts else f"S{sc.get('scene_id')}")
        bounds.append(
            {
                "id": int(sc.get("scene_id", len(bounds) + 1)),
                "start": int(sc.get("time_start_sec", 0)),
                "label": label,
            }
        )
    return bounds


def _related_episodes_for_item(item: Dict[str, Any]) -> list[Episode]:
    catalog_id = item.get("id")
    script_key = item.get("script_key")
    related = []
    for ep in state_manager.episodes.values():
        if catalog_id and ep.catalog_id == catalog_id:
            related.append(ep)
        elif script_key and ep.script_key == script_key:
            related.append(ep)
    return related


def _episode_has_local_renders(ep: Episode) -> bool:
    from app.paths import media_belongs_to_episode

    folder = getattr(ep, "output_folder", None) or _episode_folder(ep)
    title = getattr(ep, "title", None)
    eid = str(getattr(ep, "id", "") or "")

    def _owns(path_or_url: Optional[str]) -> bool:
        return media_belongs_to_episode(
            path_or_url, episode_id=eid, folder_name=folder
        )

    merged = find_existing(merged_file_candidates(ep.id, folder_name=folder, title=title))
    if merged and _owns(merged):
        return True
    from app.config import config as _cfg
    for sid in range(1, int(_cfg.total_scenes) + 1):
        path = find_existing(
            scene_file_candidates(ep.id, sid, folder_name=folder, title=title)
        )
        if path and _owns(path):
            return True
    if ep.merged_video_url or ep.scenes_merged or (ep.scene_videos or []):
        for sv in ep.scene_videos or []:
            path = (sv or {}).get("local_path") or ""
            from app.infra.storage import video_exists

            if path and video_exists(path) and _owns(path):
                return True
        if ep.merged_video_url and str(ep.merged_video_url).startswith("/outputs/"):
            path = abspath_from_public(str(ep.merged_video_url))
            from app.infra.storage import video_exists

            if video_exists(path) and _owns(path):
                return True
    return False


def _episode_render_score(ep: Episode) -> float:
    from app.paths import media_belongs_to_episode

    score = 0.0
    folder = getattr(ep, "output_folder", None) or _episode_folder(ep)
    title = getattr(ep, "title", None)
    eid = str(getattr(ep, "id", "") or "")

    def _owns(path_or_url: Optional[str]) -> bool:
        return media_belongs_to_episode(
            path_or_url, episode_id=eid, folder_name=folder
        )

    merged = find_existing(merged_file_candidates(ep.id, folder_name=folder, title=title))
    if merged and _owns(merged):
        score += 200
    if (ep.scenes_merged or ep.merged_video_url) and _owns(ep.merged_video_url or ep.video_url):
        score += 100
    score += len(ep.scene_videos or []) * 10
    from app.config import config as _cfg
    for sid in range(1, int(_cfg.total_scenes) + 1):
        path = find_existing(
            scene_file_candidates(ep.id, sid, folder_name=folder, title=title)
        )
        if path and _owns(path):
            score += 15
    # Prefer mid-pipeline progress (script approved) over a fresh Gate 1 shell.
    if ep.script:
        score += 50
    score += max(0, int(ep.current_gateway or 1) - 1) * 5
    score += (getattr(ep, "updated_at", 0) or 0) / 1e12
    return score


def _pick_best_related_episode(related: list[Episode]) -> Optional[Episode]:
    if not related:
        return None
    return max(related, key=_episode_render_score)


def _attach_local_renders(ep: Episode) -> bool:
    """If scene/master files exist for this episode id, reflect them on the episode."""
    from app.paths import media_belongs_to_episode

    changed = False
    scene_videos = list(ep.scene_videos or [])
    by_id = {}
    for sv in scene_videos:
        try:
            by_id[int(sv.get("scene_id", 0))] = dict(sv)
        except (TypeError, ValueError):
            continue

    folder = getattr(ep, "output_folder", None) or ensure_episode_output_folder(ep)
    eid = str(getattr(ep, "id", "") or "")

    def _owns(path_or_url: Optional[str]) -> bool:
        return media_belongs_to_episode(
            path_or_url, episode_id=eid, folder_name=folder
        )

    from app.config import config as _cfg
    for sid in range(1, int(_cfg.total_scenes) + 1):
        path = find_existing(
            scene_file_candidates(ep.id, sid, folder_name=folder, title=ep.title)
        )
        if path and not _owns(path):
            path = None
        if not path:
            # Caption burn can leave only *.pre_captions.bak if replace failed mid-flight.
            for cand in scene_file_candidates(
                ep.id, sid, folder_name=folder, title=ep.title
            ):
                if not _owns(cand):
                    continue
                bak = f"{cand}.pre_captions.bak"
                if os.path.isfile(bak) and os.path.getsize(bak) > 1000:
                    try:
                        os.replace(bak, cand)
                        path = cand
                        changed = True
                        break
                    except OSError:
                        try:
                            import shutil

                            shutil.copy2(bak, cand)
                            path = cand
                            changed = True
                            break
                        except OSError:
                            continue
        if not path or not _owns(path):
            continue
        rel = relpath_from_outputs(path)
        existing = by_id.get(sid) or {"scene_id": sid}
        if existing.get("local_path") != path or existing.get("status") != "completed":
            existing.update(
                {
                    "scene_id": sid,
                    "local_path": path,
                    "video_url": public_url(rel),
                    "status": "completed",
                }
            )
            by_id[sid] = existing
            changed = True

    if by_id:
        scene_videos = [by_id[k] for k in sorted(by_id)]
        if scene_videos != (ep.scene_videos or []):
            ep.scene_videos = scene_videos
            changed = True

    merged = find_existing(
        merged_file_candidates(ep.id, folder_name=folder, title=ep.title)
    )
    if merged and not _owns(merged):
        merged = None
    if merged:
        url = public_url(relpath_from_outputs(merged))
        if ep.merged_video_url != url or not ep.scenes_merged:
            ep.merged_video_url = url
            ep.video_url = url
            ep.scenes_merged = True
            changed = True
    else:
        # Don't keep a sibling/foreign master URL that blocks auto-merge.
        foreign = ep.merged_video_url or ""
        owns = _owns(foreign) if foreign else False
        if ep.scenes_merged or (foreign and not owns):
            ep.scenes_merged = False
            if foreign and not owns:
                ep.merged_video_url = None
                if ep.video_url == foreign:
                    ep.video_url = None
            changed = True
    return changed


def _hydrate_renders_from_siblings(ep: Episode) -> bool:
    """
    Optionally copy script/merch from a related episode — never scene/master media.

    Cross-episode media copy made Animation show another episode's Full episode
    while this episode's clips were still rendering.
    """
    if int(getattr(ep, "current_gateway", 1) or 1) < 3:
        return False
    _attach_local_renders(ep)

    # Never import another episode's MP4s / merge URLs onto this one.
    if ep.script:
        return False

    siblings = [
        other
        for other in state_manager.episodes.values()
        if other.id != ep.id
        and (
            (ep.catalog_id and other.catalog_id == ep.catalog_id)
            or (ep.script_key and other.script_key == ep.script_key)
        )
    ]
    donor = _pick_best_related_episode(siblings)
    if not donor or not donor.script:
        return False

    # Only copy script if the episode is already at Gateway 2 or beyond
    if int(getattr(ep, "current_gateway", 1) or 1) >= 2:
        ep.script = donor.script
        ep.merch_punchline = donor.merch_punchline or ep.merch_punchline
        return True
    return False


def _video_ready_for_review(ep: Episode) -> bool:
    """True when clips/master exist and Animation HITL can review (not still rendering)."""
    prod = str(getattr(ep, "production_status", "") or "").strip().lower()
    if prod == "review":
        return True
    if bool(getattr(ep, "scenes_merged", False)):
        return True
    if getattr(ep, "merged_video_url", None):
        return True
    master = _resolve_master_video(ep)
    if master.get("has_video"):
        return True
    clips = list(getattr(ep, "scene_videos", None) or [])
    if not clips:
        return False
    script_scenes = ((ep.script or {}).get("scenes") or []) if ep.script else []
    needed = {
        int(sc.get("scene_id") or 0)
        for sc in script_scenes
        if int(sc.get("scene_id") or 0) > 0
    }
    if not needed:
        needed = {
            int(sv.get("scene_id") or 0)
            for sv in clips
            if int(sv.get("scene_id") or 0) > 0
        }
    ready = set()
    for sv in clips:
        try:
            sid = int(sv.get("scene_id") or 0)
        except (TypeError, ValueError):
            continue
        if sid <= 0:
            continue
        media = _resolve_scene_playable(ep, sid, sv)
        if media.get("has_video"):
            ready.add(sid)
    return bool(needed) and needed.issubset(ready)


def _format_queue_status(ep: Optional[Episode]) -> str:
    """Format step-by-step user-friendly queue status."""
    if not ep:
        return "Not started"
    prod = str(getattr(ep, "production_status", None) or "").strip().lower()
    gw = int(getattr(ep, "current_gateway", 1) or 1)
    status_raw = str(getattr(ep, "status", "") or "").upper()

    if prod == "published" or status_raw == "COMPLETED" or gw >= 6:
        return "Published"
    if gw == 1 or status_raw == "WAITING_GATEWAY_1" or (not ep.script and gw < 2):
        # Mockup ingest shells have no pitches until Create top 5 pitches.
        if not (ep.available_concepts or []):
            return "Waiting Topic Selection"
        return "Waiting Pitch Approving"
    if gw == 2 or status_raw == "WAITING_GATEWAY_2" or (prod == "scripting" and gw < 3):
        # Script already generated → Gate 2 HITL review, not "still writing".
        has_script = bool(
            ep.script
            and (
                (ep.script.get("scenes") or [])
                or (ep.script.get("dialogue_lines") or [])
            )
        )
        if has_script:
            return "Waiting for Script Approval"
        return "Waiting for Scriptwriting"
    if (
        gw == 3
        or status_raw in {"WAITING_GATEWAY_3", "SCRIPT_APPROVED"}
        or prod in {"generating", "review"}
    ):
        # Clips/master already on disk → Gateway 3 HITL, not "still generating".
        if prod == "review" or _video_ready_for_review(ep):
            if prod in {"", "draft", "scripting", "generating"}:
                try:
                    set_production_status(ep, "review")
                    state_manager.save_episode(ep.id)
                except Exception:
                    pass
            return "Waiting for Video Review"
        return "Waiting for Video Generation"
    if gw == 4 or status_raw == "WAITING_GATEWAY_4":
        return "Waiting for Merch Sign-Off"
    if gw == 5 or status_raw == "WAITING_GATEWAY_5":
        return "Waiting for Publishing Sign-Off"
    return status_raw.replace("_", " ").title() if status_raw else "Draft"


_AGENT_LABELS = {
    0: "A0 Approved Pitches",
    1: "A1 Scriptwriter",
    2: "A2 Animation & Rendering",
    3: "A3 Publishing & Merchandising",
    4: "A4 Community & Promotion",
}


def _format_agent_status(ep: Optional[Episode]) -> str:
    """The agent an episode is at, named like the studio steps (A0 to A4)."""
    if not ep:
        return "Not started"
    prod = str(getattr(ep, "production_status", None) or "").strip().lower()
    gw = int(getattr(ep, "current_gateway", 1) or 1)
    if prod == "published" or str(getattr(ep, "status", "") or "").upper() == "COMPLETED" or gw >= 6:
        return "Published"
    # Studio stages 1 to 5 are agents A0 to A4; stage 0 is Trend Research, before A0.
    return _AGENT_LABELS.get(max(0, _stage_for_selected_episode(ep) - 1), _AGENT_LABELS[0])


def _catalog_cards(user_id: Optional[int] = None) -> list:
    cards = []
    for index, item in enumerate(list_catalog_items(user_id=user_id), start=1):
        related = _related_episodes_for_item(item)
        if user_id is not None:
            related = [e for e in related if can_access_episode(e.user_id, user_id)]
        latest = _pick_best_related_episode(related)
        if latest:
            _attach_local_renders(latest)
        display_title = (
            latest.title
            if latest and (latest.title or "").strip()
            else str(item.get("title") or "Untitled")
        )
        # Determine the true episode ID/number (never overwrite with enumerate index)
        import re
        card_id_num = None
        if latest and getattr(latest, "episode_number", None):
            card_id_num = int(latest.episode_number)
        elif item.get("episode_number"):
            card_id_num = int(item["episode_number"])
        else:
            m = re.search(r'\bEP-(\d+)\b', display_title, re.IGNORECASE)
            if m:
                card_id_num = int(m.group(1))
            else:
                card_id_num = index

        cards.append(
            {
                **item,
                "title": display_title,
                "list_number": card_id_num,
                "id_num": card_id_num,
                "episode": latest,
                "concepts": (latest.available_concepts if latest and latest.available_concepts else None) or concepts_for_catalog(item.get("id")),
                "episode_status": _format_agent_status(latest),
                "gateway": latest.current_gateway if latest else None,
            }
        )
    # Newer catalog entries first (highest ID on top).
    cards.sort(key=lambda c: int(c.get("list_number") or 0), reverse=True)
    return cards


def _studio_queue_cards(user_id: Optional[int] = None) -> list:
    """Studio queue only: in-progress catalog rows + orphan studio episodes (never published)."""
    from app.studio.generation import is_final_episode, normalize_production_status

    def _published(ep: Optional[Episode]) -> bool:
        if not ep:
            return False
        if normalize_production_status(getattr(ep, "production_status", None)) == "published":
            return True
        return is_final_episode(ep)

    cards: list = []
    seen_ep_ids: set[str] = set()
    for card in _catalog_cards(user_id=user_id):
        ep = card.get("episode")
        if _published(ep):
            continue
        # Two catalog rows can resolve to the same studio episode — keep one row only.
        if ep and ep.id in seen_ep_ids:
            continue
        cards.append(card)
        if ep:
            seen_ep_ids.add(ep.id)

    # Draft / scripting / generating episodes that are not represented by a catalog row.
    extras: list = []
    for ep in state_manager.list_episodes_sorted(user_id=user_id):
        if ep.id in seen_ep_ids or _published(ep):
            continue
        ep_num = int(ep.episode_number or 0)
        if not ep_num:
            import re
            m = re.search(r'\bEP-(\d+)\b', ep.title or "", re.IGNORECASE)
            ep_num = int(m.group(1)) if m else 0
        extras.append(
            {
                "id": ep.catalog_id or ep.id,
                "title": ep.title,
                "subtitle": "In studio",
                "duration_label": "—",
                "list_number": ep_num,
                "id_num": ep_num,
                "episode": ep,
                "concepts": ep.available_concepts or (concepts_for_catalog(ep.catalog_id) if ep.catalog_id else []),
                "episode_status": _format_agent_status(ep),
                "gateway": ep.current_gateway,
                "custom": bool(ep.catalog_id and str(ep.catalog_id).startswith("custom_")),
            }
        )
        seen_ep_ids.add(ep.id)

    all_cards = cards + extras

    # Final safety: one Work history / queue row per episode id.
    deduped: list = []
    kept_ids: set[str] = set()
    for card in all_cards:
        ep = card.get("episode")
        ep_id = str(getattr(ep, "id", "") or "").strip()
        if ep_id:
            if ep_id in kept_ids:
                continue
            kept_ids.add(ep_id)
        deduped.append(card)
    all_cards = deduped

    # Sort newest first: highest episode number / creation time on top
    def _card_sort_key(c: dict) -> tuple:
        ep = c.get("episode")
        created_val = 0.0
        if ep and getattr(ep, "created_at", None):
            try:
                created_val = float(ep.created_at)
            except (ValueError, TypeError):
                created_val = 0.0
        elif c.get("created_at"):
            try:
                created_val = float(c["created_at"])
            except (ValueError, TypeError):
                created_val = 0.0
        list_num = int(c.get("list_number") or (ep.episode_number if ep else 0) or 0)
        return (list_num, created_val)

    all_cards.sort(key=_card_sort_key, reverse=True)
    return all_cards



def _agent0_tab_from_request(request: Request, stage: int) -> str:
    """Agent 0 inner view: research | approve | history (Approved Pitches)."""
    if int(stage) == 1:
        return "approve"
    return "history" if _research_view_from_request(request) == "history" else "research"


def _page_path(request: Request) -> str:
    """Path of the page the user is on (for HTMX calls, not the called URL)."""
    current = request.headers.get("hx-current-url") if request.headers.get("hx-request") else None
    return urlsplit(current).path if current else request.url.path


def _research_view_from_request(request: Request) -> str:
    """"today" on the Trend Research page, "history" (Approved Pitches) in the studio."""
    forced = getattr(request.state, "research_view", None)
    if forced:
        return forced
    qp = (request.query_params.get("research") or "").strip().lower()
    if qp:
        return "history" if qp in {"history", "trend-history", "28"} else "today"
    return "today" if _page_path(request) == "/trend-research" else "history"


def _episode_pitch_approved(ep: Optional[Episode]) -> bool:
    """True once Gate 1 (Approve Pitch) has passed — Work history entry gate."""
    if not ep:
        return False
    if int(getattr(ep, "current_gateway", 1) or 1) >= 2:
        return True
    if getattr(ep, "script", None):
        return True
    status = str(getattr(ep, "status", None) or "").upper()
    return status not in {"", "DRAFT", "WAITING_GATEWAY_1"}


def _script_pending_script_approval(ep: Optional[Episode]) -> bool:
    """True when a script exists but Gate 2 (Approve Script) has not passed yet."""
    if not ep or not getattr(ep, "script", None):
        return False
    gw = int(getattr(ep, "current_gateway", 1) or 1)
    status = str(getattr(ep, "status", "") or "").upper()
    if gw >= 3 or status in {"SCRIPT_APPROVED", "WAITING_GATEWAY_3", "COMPLETED"}:
        return False
    prod = str(getattr(ep, "production_status", "") or "").lower()
    if prod in {"generating", "review", "published"}:
        return False
    return True


def _show_new_pitch_for_selection(
    selected_ids: list,
    user_id: Optional[int] = None,
) -> bool:
    """
    Research detail buttons:
      - Create Pitch → only before any episode/pitch exists for this topic
        (fresh board after scheduler / Mockup)
      - View Pitch only → pitch created, not yet Gate-1 approved
      - New Pitch + View Pitch → ≥1 approved pitch for this topic
        (includes script pending/done; stays even if a newer draft exists)
    """
    if _pitch_btn_mode_for_selection(selected_ids, user_id=user_id) != "view":
        return False
    sid = str((selected_ids or [None])[0] or "").strip()
    if not sid:
        return False
    return any(
        _episode_pitch_approved(ep)
        for ep in _episodes_for_pitch_signal(sid, user_id=user_id)
    )


def _reset_episode_for_new_pitch(ep: Episode) -> None:
    """Drop pending script and roll Gate 1 back so a fresh pitch can be approved again.

    Only used for unapproved draft shells. Approved episodes are never reset —
    New Pitch spawns a new episode instead.
    """
    ep.script = None
    ep.current_gateway = 1
    ep.status = "WAITING_GATEWAY_1"
    set_production_status(ep, "draft")
    try:
        ep.scene_videos = []
        ep.merged_video_url = None
        ep.scenes_merged = False
    except Exception:
        pass


def _signal_ids_for_episode(ep: Optional[Episode]) -> list[str]:
    if not ep:
        return []
    out: list[str] = []
    concepts = []
    if isinstance(ep.selected_concept, dict):
        concepts.append(ep.selected_concept)
    for c in ep.available_concepts or []:
        if isinstance(c, dict):
            concepts.append(c)
    for concept in concepts:
        sid = str(concept.get("source_signal_id") or "").strip()
        if sid and sid not in out:
            out.append(sid)
    return out


def _episodes_for_pitch_signal(signal_id: str, user_id: Optional[int] = None) -> list:
    """All episodes linked to this research signal (newest first)."""
    sid = str(signal_id or "").strip()
    if not sid:
        return []
    out = []
    for ep in state_manager.list_episodes_sorted(user_id=user_id):
        if ep.user_id is not None and not can_access_episode(ep.user_id, user_id):
            continue
        if sid in _signal_ids_for_episode(ep):
            out.append(ep)
    return out


def _approved_episodes_for_pitch_signal(
    signal_id: str, user_id: Optional[int] = None
) -> list:
    """Approved (Gate 1+) episodes for this signal — View Pitch carousel source."""
    sid = str(signal_id or "").strip()
    if not sid:
        return []
    out = []
    for ep in _episodes_for_pitch_signal(sid, user_id=user_id):
        if not _episode_pitch_approved(ep):
            continue
        # Require the active/selected pitch to carry this exact signal id
        # (avoid loose matches from stale available_concepts).
        pitch = _pitch_from_episode(ep) or {}
        pitch_sid = str(
            pitch.get("source_signal_id") or pitch.get("signal_id") or ""
        ).strip()
        if pitch_sid == sid:
            out.append(ep)
    return out


def _episode_for_pitch_signal(signal_id: str, user_id: Optional[int] = None) -> Optional[Episode]:
    """Latest episode that owns a research pitch for this signal (newest first)."""
    owned = _episodes_for_pitch_signal(signal_id, user_id=user_id)
    return owned[0] if owned else None


def _work_history_cards(cards: list) -> list:
    """Episodes that passed Approve Pitch. Draft Create Pitch shells stay out.

    Keeps the queue order (newest episode first). ``updated_at`` cannot order this
    list: every full save rewrites it on all episodes.
    """
    rows = [
        card
        for card in (cards or [])
        if isinstance(card, dict) and _episode_pitch_approved(card.get("episode"))
    ]

    # One row per episode id (catalog can link the same ep twice).
    deduped: list = []
    seen: set[str] = set()
    for card in rows:
        ep = card.get("episode")
        ep_id = str(getattr(ep, "id", "") or "").strip()
        if ep_id:
            if ep_id in seen:
                continue
            seen.add(ep_id)
        deduped.append(card)
    rows = deduped

    return rows


def _history_cards_28d(cards: list) -> list:
    """Back-compat alias — work history is no longer capped at 28 days."""
    return _work_history_cards(cards)


def _pitch_btn_mode_for_selection(selected_ids: list, user_id: Optional[int] = None) -> str:
    """
    Create / view / disabled for the Trend Research detail CTA.

    Create Pitch is only for topics with no Studio episode yet (post-Mockup /
    scheduler virgin topic). Once Create Pitch (or Approve) has produced an
    episode for the signal — including after script generation — always use
    View Pitch. Hydrate the in-memory pitch cache from the episode so reloads
    do not flip the button back to Create Pitch.
    """
    from app.trends.research_ui import (
        clear_pitch_for_signal,
        get_pitch_for_signal,
        set_pitch_for_signal,
    )

    selected = [str(s).strip() for s in (selected_ids or []) if str(s).strip()]
    if not selected:
        return "disabled"
    sid = selected[0]
    ep = _episode_for_pitch_signal(sid, user_id=user_id)
    cached = get_pitch_for_signal(sid, user_id=user_id)

    if ep:
        if not cached:
            pitch = _pitch_from_episode(ep)
            if pitch:
                set_pitch_for_signal(sid, pitch, user_id=user_id)
        return "view"

    # No episode for this topic — Create Pitch only if there is also no orphan cache.
    if cached:
        clear_pitch_for_signal(sid, user_id=user_id)
    return "create"


def _research_reset_requested(request: Request) -> bool:
    return str(request.query_params.get("reset_signal") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "mockup",
    }


def _research_context_for_request(request: Request) -> Dict[str, Any]:
    from app.auth.middleware import current_user_id
    from app.trends.research_ui import (
        build_research_context,
        consume_research_focus_reset,
        focus_research_on_top_signal,
        get_active_signal_id,
        get_research_filter,
        get_research_query,
        get_selected_signal_ids,
        mark_research_focus_reset,
        remember_research_prefs,
        set_selected_signal_ids,
    )

    qp_filter = request.query_params.get("filter")
    qp_q = request.query_params.get("q")
    if qp_filter is not None or qp_q is not None:
        remember_research_prefs(
            request.session,
            filter_bucket=qp_filter if qp_filter is not None else None,
            query=qp_q if qp_q is not None else None,
        )
    user_id = current_user_id(request)
    if _research_reset_requested(request):
        # Survives deferred board polls after Mockup (board may still be warming).
        mark_research_focus_reset(request.session)
    reset_signal = consume_research_focus_reset(request.session)
    filter_bucket = get_research_filter(request.session, qp_filter or "all")
    if reset_signal:
        # Mockup just rebuilt the board — drop the previous Trend Signal focus so
        # the detail card follows the new #1 viral topic.
        focus_research_on_top_signal(request.session, user_id=user_id, top_signal_id=None)
        selected = []
        active = None
    else:
        # Persist user picks across refresh; never auto-select — only ids the user toggled.
        selected = get_selected_signal_ids(request.session, user_id=user_id)
        active = get_active_signal_id(request.session)
    # Selection UI only on All signals and Manual / Suggestions; keep stored picks
    # so refresh/All tab restore them.
    pickable = str(filter_bucket or "all").lower() in {"all", "manual"}
    display_selected = selected if pickable else []
    pitched_ids = _signal_ids_with_pitch(user_id)
    ctx = build_research_context(
        selected_ids=display_selected,
        active_id=active,
        filter_bucket=filter_bucket,
        query=get_research_query(request.session, qp_q or ""),
        user_id=user_id,
        pitched_ids=pitched_ids,
    )
    if reset_signal:
        top = (ctx.get("signals") or [None])[0] or ctx.get("active_signal") or {}
        top_id = str(top.get("id") or "").strip()
        if top_id:
            focus_research_on_top_signal(
                request.session, user_id=user_id, top_signal_id=top_id
            )
            # Rebuild once so list selection flags + Create Pitch match the new #1.
            display_selected = [top_id] if pickable else []
            ctx = build_research_context(
                selected_ids=display_selected,
                active_id=top_id,
                filter_bucket=filter_bucket,
                query=get_research_query(request.session, qp_q or ""),
                user_id=user_id,
                pitched_ids=pitched_ids,
            )
    # A pick that has left the board (e.g. a cleared pasted topic) must not drive the buttons.
    on_board = {str(c.get("id")) for c in ctx.get("all_signals") or []}
    if display_selected and display_selected[0] not in on_board:
        display_selected = []
        set_selected_signal_ids(request.session, [], user_id=user_id)
        ctx["selected_signal_id"] = ""
    if str(filter_bucket or "").lower() == "manual":
        # The detail card shows one of this tab's topics; act on that same one.
        shown_id = str((ctx.get("active_signal") or {}).get("id") or "")
        display_selected = [shown_id] if shown_id else []
        if shown_id:
            set_selected_signal_ids(request.session, display_selected, user_id=user_id)
        ctx["selected_signal_id"] = shown_id
    mode = _pitch_btn_mode_for_selection(display_selected, user_id=user_id)
    ctx["pitch_btn_mode"] = mode
    ctx["has_pitch_for_selection"] = mode == "view"
    selected_sid = str((display_selected or [None])[0] or "").strip()
    pitch_ep = (
        _episode_for_pitch_signal(selected_sid, user_id=user_id) if selected_sid and mode == "view" else None
    )
    ctx["show_new_pitch"] = _show_new_pitch_for_selection(display_selected, user_id=user_id)
    ctx["pitch_episode_id"] = getattr(pitch_ep, "id", "") if pitch_ep else ""
    return ctx


def _website_form(ep: Episode) -> Optional[Dict[str, Any]]:
    """"Website details" on the Publishing page; the page still works if it is unavailable."""
    try:
        from app.public_api.services import admin as website_admin

        return website_admin.studio_form(ep)
    except Exception:
        logger.warning("Website details are unavailable", exc_info=True)
        return None


def build_context(
    request: Request,
    viewing_stage: Optional[int] = None,
    *,
    toast: Optional[str] = None,
    toast_kind: str = "info",
    char_id: str = "gary",
    script_scene: Optional[int] = None,
    error: Optional[str] = None,
    **extra: Any,
) -> Dict[str, Any]:
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    stage = _resolve_viewing_stage(ep, viewing_stage)
    # Queue selection must stay light — only hydrate when entering pipeline stages.
    if stage != 0:
        if _attach_local_renders(ep) or _hydrate_renders_from_siblings(ep):
            state_manager.save()
    # Load Gate 1 cards once; edits are owned by the episode (Refresh replaces them).
    if stage == 1 and ep.catalog_id and not (ep.available_concepts or []):
        fresh = concepts_for_catalog(str(ep.catalog_id))
        if fresh:
            ep.available_concepts = fresh
            state_manager.save()
    completed = (ep.current_gateway or 1) >= 6 or (ep.status or "").upper() == "COMPLETED"
    show_completed = completed and viewing_stage is None

    char_id = (char_id or "gary").lower()
    if char_id not in CHARACTERS:
        char_id = "gary"

    catalog_cards = _studio_queue_cards(user_id=user_id)
    from app.trends.mockup_job import get_mockup_job

    mockup_job = get_mockup_job(user_id=user_id)
    mockup_searching = bool(mockup_job.get("running"))
    research_view = _research_view_from_request(request)
    agent0_tab = _agent0_tab_from_request(request, stage)
    if agent0_tab == "history":
        research_view = "history"
    elif agent0_tab == "research" and int(stage) == 0:
        # Keep explicit today from URL/session; do not clobber history.
        if research_view != "history":
            research_view = "today"
    empty_research = {
        "signals": [],
        "selected_count": 0,
        "can_create_pitches": False,
        "max_selected": 1,
        "pitch_btn_mode": "disabled",
        "selected_signal_id": "",
        "has_pitch_for_selection": False,
        "show_new_pitch": False,
        "pitch_episode_id": "",
        "total_count": 0,
        "filter_bucket": "all",
        "query": "",
        "active_signal": None,
        "character_count": 0,
        "mainstream_count": 0,
        "social_count": 0,
        "deferred": False,
    }
    if int(stage) == 0 and agent0_tab == "research" and research_view != "history":
        from app.trends.research_ui import (
            board_cache_ready,
            mark_research_focus_reset,
            _refresh_board_cache_background,
        )

        # Mockup completion may race the board warm — stash focus reset so the
        # deferred research poll still opens the new #1 Trend Signal card.
        if _research_reset_requested(request):
            mark_research_focus_reset(request.session)

        if board_cache_ready():
            research = _research_context_for_request(request)
            research["deferred"] = False
        else:
            # Don't block Studio navigation on a cold 10–20s board rebuild.
            _refresh_board_cache_background()
            research = {
                **empty_research,
                "deferred": True,
                "day_label": "Loading…",
                "board_policy_label": "Preparing today's viral topics",
            }
    else:
        research = empty_research

    ctx = {
        "request": request,
        "user": get_current_user(request),
        "pending_hitl_count": _get_pending_hitl_count(user_id),
        "unread_notifications_count": _get_unread_notifications_count(user_id),
        "total_credits_used": _get_total_credits_used(),
        "vidu_credit_balance": _get_vidu_credit_balance(),
        "ep": ep,
        "viewing_stage": stage,
        "show_completed": show_completed,
        "stage_labels": STAGE_LABELS,
        "stage_marks": STAGE_MARKS,
        "disabled_stages": DISABLED_STAGES,
        # Stepper lock uses this so A2 unlocks as soon as a clip is queued.
        "ui_gateway": _effective_gateway_for_ui(ep),
        # The agent the episode is actually at, even while an earlier tab is open.
        "progress_stage": _stage_for_selected_episode(ep) if ep else 0,
        "video_pipeline_unlocked": _video_pipeline_unlocked(ep),
        "family": FAMILY,
        "scene_bounds": _scene_bounds_for_ep(ep),
        "platform": _platform_status(),
        "selected_concept_index": _selected_concept_index(ep),
        "active_char": char_id,
        "active_char_meta": CHARACTERS.get(char_id, {}),
        "toast": error or toast,
        "toast_kind": "error" if error else toast_kind,
        "scene_cards": _build_scene_cards(ep),
        "all_clips_ready": False,  # set below after cards built
        "master_video": _resolve_master_video(ep),
        "catalog_cards": catalog_cards,
        "history_cards": _work_history_cards(catalog_cards),
        "agent0_tab": agent0_tab,
        "research_view": research_view,
        "research": research,
        "mockup_searching": mockup_searching,
        "mockup_job": mockup_job,
        "page": "studio",
        "episode_list": state_manager.list_episodes_sorted(user_id=user_id),
        "production_statuses": list(PRODUCTION_STATUSES),
        "generation_jobs": list(reversed(ep.generation_jobs or []))[:20],
        "has_active_render_jobs": any(
            str(j.get("status") or "").lower() in {"waiting", "processing"}
            for j in (ep.generation_jobs or [])
        ),
        "revision_notes": list(reversed(list(ep.revision_notes or [])))[:20],
        "clip_history": ep.clip_history or {},
        "library_characters": list_characters(),
        "script_versions": list(reversed(ep.script_versions or []))[:20],
        "prompt_templates": list_templates(),
        "cost_summary": cost_summary(ep),
        "export_assets": list_downloadable_assets(ep),
        "voice_library": voice_library_snapshot(),
        "dialogue_timing": ep.dialogue_timing or [],
        "notifications": list_notifications(unread_only=True),
        "qa_scene": ensure_qa(ep, script_scene or 1),
        "continuity_frames": ep.continuity_frames or {},
        # Always define Gate 2 tab vars before bundle merge (avoids Jinja UndefinedError)
        "script_scene": 1,
        "script_scene_ids": [],
        "active_script_scene": None,
        "active_script_lines": [],
        "active_script_clip_ready": False,
        "publish_approvals": _ensure_publish_approvals(ep),
        "publish_results": _ensure_publish_results(ep),
        "publish_all_approved": _all_publish_channels_approved(ep),
        "publish_all_published": _all_publish_channels_published(ep),
        "publish_package_ready": bool(ep.social_posts),
        "merch_drop": {"status": "none", "designs": [], "urls": []},
        "publish_credentials": {},
        "publish_mode": "auto",
    }
    try:
        from app.publish.credentials import publishing_credentials_status
        from app.publish.service import publish_mode as _publish_mode

        ctx["publish_credentials"] = publishing_credentials_status()
        ctx["publish_mode"] = _publish_mode()
    except Exception:
        pass
    ctx.update(_script_scene_bundle(ep, script_scene))
    cards = ctx.get("scene_cards") or []
    ctx["all_clips_ready"] = bool(cards) and all(
        bool(c.get("has_video"))
        and not c.get("is_loading")
        and not c.get("is_failed")
        for c in cards
    )
    # Vidu may finish while Crash Out still shows `generating` — sync local playback state.
    try:
        _sync_ready_episode_playback_state(ep, cards)
        ctx["master_video"] = _resolve_master_video(ep)
        ctx["all_clips_ready"] = bool(cards) and all(
            bool(c.get("has_video"))
            and not c.get("is_loading")
            and not c.get("is_failed")
            for c in cards
        )
    except Exception:
        pass
    any_clip_loading = any(bool(c.get("is_loading")) for c in cards)
    has_active_jobs = bool(ctx.get("has_active_render_jobs"))
    # While THIS episode's clips are still rendering, never surface a stale/sibling
    # master MP4 in the Full episode panel — wait until all 5 clips finish + merge.
    if any_clip_loading or has_active_jobs or not ctx.get("all_clips_ready"):
        ctx["master_video"] = {"has_video": False, "playable_url": None, "merged": False}
    master = ctx.get("master_video") or {}
    master_ready = bool(master.get("has_video") and master.get("playable_url"))
    ctx["awaiting_master"] = bool(
        (not master_ready)
        and (
            any_clip_loading
            or has_active_jobs
            or ctx.get("all_clips_ready")
        )
    )
    # Allow partials (e.g. single scene card) to inject extra template vars.
    if extra:
        ctx.update(extra)
    ctx["publish_tab"] = _publish_tab_from_request(request, ctx.get("publish_tab"))
    ctx["publish_approvals"] = _ensure_publish_approvals(ep)
    ctx["publish_results"] = _ensure_publish_results(ep)
    ctx["publish_all_approved"] = _all_publish_channels_approved(ep)
    ctx["publish_all_published"] = _all_publish_channels_published(ep)
    ctx["publish_package_ready"] = bool(ep.social_posts)
    if stage == 4 and ctx["publish_package_ready"]:
        ctx["web_form"] = _website_form(ep)
        try:
            from app.merch.pipeline import episode_design_view

            ctx["merch_drop"] = episode_design_view(ep)
        except Exception:
            logger.exception("Could not load the merch image for %s", ep.id)
        ctx["merch_publish_on_authorize"] = _merch_publishes_with_episode()
    try:
        from app.publish.credentials import publishing_credentials_status
        from app.publish.service import publish_mode

        ctx["publish_credentials"] = publishing_credentials_status()
        ctx["publish_mode"] = publish_mode()
    except Exception:
        ctx["publish_credentials"] = {}
        ctx["publish_mode"] = "auto"
    ctx["studio_nav_url"] = _studio_resume_url(ep, user_id)
    return ctx


def render(
    request: Request,
    template_name: str,
    viewing_stage: Optional[int] = None,
    **kwargs: Any,
) -> HTMLResponse:
    ctx = build_context(request, viewing_stage, **kwargs)
    # Starlette 1.x: TemplateResponse(request, name, context)
    # Pass a plain dict copy so every template key is present.
    response = templates.TemplateResponse(request, template_name, dict(ctx))
    # Keep /studio?stage=N[&scene=][&research=] in the address bar so hard refresh resumes here.
    push_templates = {
        "partials/htmx_workspace.html",
        "partials/script_scene_block.html",
    }
    if viewing_stage is not None and template_name in push_templates:
        scene = kwargs.get("script_scene")
        if scene is None and int(viewing_stage) == 2:
            scene = ctx.get("script_scene")
        ep_obj = ctx.get("ep")
        ep_id = getattr(ep_obj, "id", None) if ep_obj else None
        research_view = ctx.get("research_view")
        focus = kwargs.get("script_focus") or ctx.get("script_focus")
        response.headers["HX-Push-Url"] = _studio_push_url(
            int(viewing_stage),
            scene,
            ep_id=ep_id,
            research=research_view if int(viewing_stage) == 0 else None,
            focus=focus if int(viewing_stage) == 2 else None,
        )
    return response


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


def _shell_context(request: Request, page: str, **extra: Any) -> Dict[str, Any]:
    """Shared chrome context for non-pipeline pages (nav, toast, engine badge)."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ctx = {
        "request": request,
        "user": user,
        "page": page,
        "pending_hitl_count": _get_pending_hitl_count(user_id),
        "unread_notifications_count": _get_unread_notifications_count(user_id),
        "total_credits_used": _get_total_credits_used(),
        "vidu_credit_balance": _get_vidu_credit_balance(),
        "platform": _platform_status(),
        "toast": extra.pop("toast", None),
        "toast_kind": extra.pop("toast_kind", "info"),
        "viewing_stage": extra.pop("viewing_stage", 0),
        "studio_nav_url": _studio_resume_url(user_id=user_id),
        # Safe defaults so base/partials never hit UndefinedError
        "revision_notes": [],
        "production_statuses": PRODUCTION_STATUSES,
        "library_characters": [],
        "episode_list": [],
    }
    ctx.update(extra)
    return ctx


@router.get("/", response_class=HTMLResponse)
def ui_home(request: Request, timeframe: str = "24h"):
    """Production dashboard — overview of pipeline health, social tracking, and Shopify revenue."""
    from app.core.catalog import list_catalog_items
    from app.studio.analytics import get_shopify_store_metrics

    user = get_current_user(request)
    user_id = user.id if user else None
    snap = studio_dashboard_snapshot(user_id=user_id)
    queue = _studio_queue_cards(user_id=user_id)
    shopify_data = get_shopify_store_metrics(timeframe=timeframe)
    try:
        from app.merch.store import dashboard_snapshot

        merch_dash = dashboard_snapshot()
    except Exception:
        merch_dash = {
            "connected": False,
            "live_product_count": 0,
            "live_drop_count": 0,
            "shop_name": "",
            "catalog_url": "/merch-products",
            "store_url": "",
        }

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        _shell_context(
            request,
            "dashboard",
            dashboard=snap,
            catalog_count=len(queue),
            catalog_cards=queue[:8],
            shopify_metrics=shopify_data,
            merch_dash=merch_dash,
            selected_timeframe=timeframe,
            metrics_loading=True,
        ),
    )


@router.get("/ui/dashboard/channel-metrics", response_class=HTMLResponse)
def ui_dashboard_channel_metrics(request: Request, timeframe: str = "24h"):
    """Load channel performance cards after the dashboard page has rendered."""
    from app.studio.analytics import get_social_engagement_metrics

    timeframe = timeframe.lower() if timeframe in {"24h", "7d", "30d"} else "24h"
    try:
        social_data = get_social_engagement_metrics(timeframe=timeframe)
        context = {
            "request": request,
            "social_metrics": social_data,
            "selected_timeframe": timeframe,
            "metrics_loading": False,
            "metrics_error": False,
        }
    except Exception:
        logger.exception("Dashboard channel metrics failed")
        context = {
            "request": request,
            "social_metrics": {"channels": [], "any_live": False},
            "selected_timeframe": timeframe,
            "metrics_loading": False,
            "metrics_error": True,
        }
    return templates.TemplateResponse(
        request,
        "partials/dashboard_channel_metrics.html",
        context,
    )


def _select_top_queue_item(user_id: Optional[int] = None) -> Optional[Episode]:
    """Select the first (top) Studio queue row so Queue always has an active video."""
    cards = _studio_queue_cards(user_id=user_id)
    if not cards:
        return None
    top = cards[0]
    ep = top.get("episode")
    if ep is not None and getattr(ep, "id", None):
        selected = state_manager.set_active(ep.id)
        if selected:
            return selected
    item_id = str(top.get("id") or "").strip()
    if not item_id:
        return None
    try:
        return _select_queue_item(item_id)
    except HTTPException:
        return None


def _select_newest_pitch(user_id: Optional[int] = None) -> None:
    """Select the top row of Approved Pitches: the newest episode."""
    rows = _work_history_cards(_studio_queue_cards(user_id=user_id))
    if rows:
        state_manager.set_active(rows[0]["episode"].id)


def _remember_studio_ui(
    ep: Episode,
    stage: Optional[int],
    scene: Optional[int] = None,
    *,
    persist: bool = True,
) -> None:
    """Persist last Studio stage/scene so hard refresh can restore it."""
    if stage is None:
        return
    ep.studio_ui_stage = int(stage)
    if scene is not None:
        ep.studio_ui_scene = int(scene)
    ep.updated_at = time.time()
    if persist:
        state_manager.save()


def _studio_resume_url(ep: Optional[Episode] = None, user_id: Optional[int] = None) -> str:
    """Studio link that returns to the stage and episode last opened."""
    if ep is None:
        ep = state_manager.get_active_episode(user_id=user_id)
    if not ep:
        return "/studio?stage=0"
    saved = getattr(ep, "studio_ui_stage", None)
    stage = int(saved) if saved is not None else _stage_for_selected_episode(ep)
    stage = max(0, min(5, stage))
    url = f"/studio?stage={stage}&episode={ep.id}"
    if stage == 2 and getattr(ep, "studio_ui_scene", None):
        url += f"&scene={int(ep.studio_ui_scene)}"
    return url


def _studio_push_url(
    stage: int,
    scene: Optional[int] = None,
    ep_id: Optional[str] = None,
    research: Optional[str] = None,
    focus: Optional[str] = None,
) -> str:
    url = f"/studio?stage={int(stage)}"
    if int(stage) == 2 and scene is not None:
        url += f"&scene={int(scene)}"
    focus_clean = str(focus or "").strip().lower()
    if int(stage) == 2 and focus_clean in {"vidu", "vidu-prompt", "prompt"}:
        url += "&focus=vidu"
    if int(stage) == 0:
        view = str(research or "").strip().lower()
        if view not in {"history", "trend-history", "28"}:
            return f"/trend-research?episode={ep_id}" if ep_id else "/trend-research"
        # An unapproved episode in the URL would reopen on Trend Research.
        if ep_id and _episode_pitch_approved(state_manager.episodes.get(ep_id)):
            url += f"&episode={ep_id}"
    return url


def _parse_credits_window(request: Request, days: int = 7) -> int:
    from app.infra.openai_usage import normalize_usage_window

    raw_days = request.query_params.get("days", days)
    try:
        raw_days_int = int(float(str(raw_days).strip()))
    except (TypeError, ValueError):
        raw_days_int = 7
    return int(normalize_usage_window(raw_days_int))


def _credits_openai_payload(*, user_id: Optional[int], window_days: int) -> Dict[str, Any]:
    """Local + cached live OpenAI usage for the Credits OpenAI card."""
    from app.infra.openai_usage import summarize_openai_usage_with_live

    try:
        openai_usage = summarize_openai_usage_with_live(
            user_id=user_id,
            days=window_days,
            force=False,
        )
    except TypeError:
        # Older process still missing `force=` during hot-reload races.
        openai_usage = summarize_openai_usage_with_live(user_id=user_id, days=window_days)
    openai_usage["window_days"] = int(window_days)
    openai_usage["window_options"] = [int(x) for x in (openai_usage.get("window_options") or [1, 7, 30, 90])]
    return openai_usage


@router.get("/credits", response_class=HTMLResponse)
def ui_credits_page(request: Request, days: int = 7, page: int = 1, q: str = ""):
    """Episode-by-episode credits usage and Video Generations details."""
    from urllib.parse import quote

    from app.agents.agent_m_orchestrator import paginate_items
    from app.infra.openai_usage import tokens_by_episode
    from app.studio.generation import render_costs

    window_days = _parse_credits_window(request, days)
    user = get_current_user(request)
    if not user:
        next_url = quote(f"/credits?days={window_days}", safe="")
        return RedirectResponse(url=f"/login?next={next_url}", status_code=303)

    user_eps = [ep for ep in state_manager.episodes.values() if can_access_episode(ep.user_id, user.id)]
    # Split legacy pitch-keyed Agent 1 rows onto the correct same-day episode by create time.
    openai_by_ep = tokens_by_episode(user_eps, days=window_days, remap_legacy=True)

    breakdown = []
    total = 0.0
    for ep, ep_total, by_scene in render_costs(user_eps):
        total += ep_total
        breakdown.append(
            {
                "id": ep.id,
                "title": ep.title or ep.id,
                "created_at": ep.created_at,
                "episode_number": ep.episode_number,
                "status": getattr(ep, "production_status", None) or getattr(ep, "status", None) or "draft",
                "by_scene": by_scene,
                "total_credits": ep_total,
                "openai_tokens": int(openai_by_ep.get(ep.id, 0) or 0),
            }
        )
    breakdown.sort(key=lambda r: (r["total_credits"], r.get("openai_tokens") or 0, r.get("episode_number") or 0), reverse=True)

    query = q.strip()
    matches = [
        r
        for r in breakdown
        if query.lower()
        in f"{episode_title_only(r['title'])} {episode_date(r['title'], r['created_at'])} {r['id']} {r['status']}".lower()
    ]

    return templates.TemplateResponse(
        request,
        "credits.html",
        _shell_context(
            request,
            "credits",
            total_credits=round(total, 1),
            episode_breakdown=breakdown,
            credits_page=paginate_items(matches, page=page, page_size=10),
            credits_query=query,
            vidu_credit_balance=_get_vidu_credit_balance(),
            credits_window_days=int(window_days),
            credits_window_options=[1, 7, 30, 90],
            openai_usage=None,
        ),
    )


@router.get("/ui/shell/credits-panel", response_class=HTMLResponse)
def ui_shell_credits_panel(request: Request, page: str = ""):
    """HTMX partial: read the Vidu balance once for the sidebar Available Credits."""
    user = get_current_user(request)
    if not user:
        return HTMLResponse("", status_code=401)
    balance = _load_vidu_credit_balance()
    response = templates.TemplateResponse(
        request,
        "partials/sidebar_credits_panel.html",
        {
            "request": request,
            "user": user,
            "page": "credits" if page == "credits" else "",
            "total_credits_used": _get_total_credits_used(),
            "vidu_credit_balance": balance,
            "credits_loaded": True,
        },
    )
    # The Credits page Vidu card listens for this and fills in from the cache.
    response.headers["HX-Trigger"] = "viduBalanceLoaded"
    return response


@router.get("/ui/credits/openai-panel", response_class=HTMLResponse)
def ui_credits_openai_panel(request: Request, days: int = 7):
    """HTMX partial: OpenAI Usage card with live Admin spend for the selected window."""
    user = get_current_user(request)
    if not user:
        return HTMLResponse("", status_code=401)

    window_days = _parse_credits_window(request, days)
    openai_usage = _credits_openai_payload(user_id=user.id, window_days=window_days)
    return templates.TemplateResponse(
        request,
        "partials/credits_openai_card.html",
        {
            "request": request,
            "credits_window_days": int(window_days),
            "credits_window_options": openai_usage.get("window_options") or [1, 7, 30, 90],
            "openai_usage": openai_usage,
        },
    )


def _remember_agent_m_pages(
    request: Request,
    *,
    hitl_page: Optional[int] = None,
    incidents_page: Optional[int] = None,
) -> tuple[int, int]:
    """Persist Agent M HITL/incident pager across the 15s telemetry auto-refresh."""
    sess = request.session

    def _coerce(raw: Any, fallback: int = 1) -> int:
        try:
            return max(1, int(raw))
        except (TypeError, ValueError):
            return fallback

    if hitl_page is not None:
        sess["agent_m_hitl_page"] = _coerce(hitl_page)
    if incidents_page is not None:
        sess["agent_m_incidents_page"] = _coerce(incidents_page)
    return (
        _coerce(sess.get("agent_m_hitl_page"), 1),
        _coerce(sess.get("agent_m_incidents_page"), 1),
    )


@router.get("/agent-m", response_class=HTMLResponse)
@router.get("/orchestrator", response_class=HTMLResponse)
async def ui_agent_m_page(
    request: Request,
    hitl_page: int = 1,
    incidents_page: int = 1,
):
    """Agent M: Master Orchestrator, Temporal telemetry, and HITL Gateway Approvals."""
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login?next=/agent-m", status_code=303)

    user_id = user.id if user else None
    hitl_page, incidents_page = _remember_agent_m_pages(
        request,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )
    # First paint must not wait on Temporal gRPC — HTMX refreshes telemetry on load.
    telemetry = orchestrator.peek_temporal_telemetry() or orchestrator.offline_temporal_telemetry()
    overview = orchestrator.get_orchestration_overview(
        user_id=user_id,
        temporal_info=telemetry,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )

    return templates.TemplateResponse(
        request,
        "agent_m.html",
        _shell_context(
            request,
            "agent_m",
            overview=overview,
        ),
    )


@router.get("/tasks", response_class=HTMLResponse)
@router.get("/tasks-schedule", response_class=HTMLResponse)
async def ui_tasks_schedule_page(
    request: Request,
    agent_id: str = "all",
    page: int = 1,
    page_size: int = 6,
    today_page: int = 1,
    tomorrow_page: int = 1,
):
    """Dedicated page for Per-Agent Task Transparency & Schedule (Agent M + Agents 0–5)."""
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url=f"/login?next=/tasks?agent_id={agent_id}", status_code=303)

    user_id = user.id if user else None
    agent_tasks = orchestrator.get_agent_tasks_transparency(
        user_id=user_id,
        agent_id=agent_id,
        page=page,
        page_size=page_size,
        today_page=today_page,
        tomorrow_page=tomorrow_page,
    )

    return templates.TemplateResponse(
        request,
        "tasks_schedule.html",
        _shell_context(
            request,
            "tasks",
            agent_tasks=agent_tasks,
            selected_agent=agent_id,
        ),
    )


def _signal_ids_with_pitch(user_id: Optional[int] = None) -> set:
    """Topic ids that still have a pitch on an episode (any user's, or this user's)."""
    return {
        sid
        for ep in state_manager.list_episodes_sorted(user_id=user_id)
        if ep.user_id is None or can_access_episode(ep.user_id, user_id)
        for sid in _signal_ids_for_episode(ep)
    }


def _suggestions_view(
    q: str, category: str, status: str, page: int, sort: str = ""
) -> Dict[str, Any]:
    """Template values shared by the Suggestions page and its HTMX list."""
    from app.infra.suggestions import (
        SORT_OPTIONS,
        STATUSES,
        list_reviewed_pitches,
        list_suggestions,
        normalize_sort,
        reset_to_new,
    )

    # A pitch deleted before approval puts its suggestion back to New.
    pitched = _signal_ids_with_pitch()
    for row in list_reviewed_pitches():
        if row["pitch_signal_id"] not in pitched:
            reset_to_new(row["id"])

    sort = normalize_sort(sort)
    suggestions = list_suggestions(
        page=page, category=category, search=q, status=status, sort=sort
    )
    for item in suggestions["items"]:
        item["has_pitch"] = item["pitch_signal_id"] in pitched

    return {
        "suggestions": suggestions,
        "search": q.strip(),
        "selected_category": category.strip(),
        "selected_status": status if status in STATUSES else "",
        "selected_sort": sort,
        "statuses": STATUSES,
        "sort_options": SORT_OPTIONS,
    }


def _suggestions_list_response(request: Request, view: Dict[str, Any], toast: str, kind: str):
    return templates.TemplateResponse(
        request,
        "partials/suggestions_list.html",
        {"request": request, **view, "oob_toast": True, "toast": toast, "toast_kind": kind},
    )


@router.get("/suggestions/list", response_class=HTMLResponse)
def ui_suggestions_list(
    request: Request,
    q: str = "",
    category: str = "",
    status: str = "",
    sort: str = "",
    page: int = 1,
):
    """HTMX: refreshed Suggestions table for live search and filters."""
    if not get_current_user(request):
        return HTMLResponse("", status_code=401)

    return templates.TemplateResponse(
        request,
        "partials/suggestions_list.html",
        {"request": request, **_suggestions_view(q, category, status, page, sort)},
    )


@router.get("/suggestions", response_class=HTMLResponse)
def ui_suggestions_page(
    request: Request,
    q: str = "",
    category: str = "",
    status: str = "",
    sort: str = "",
    page: int = 1,
):
    """Submissions from the public website's suggestion form."""
    if not get_current_user(request):
        return RedirectResponse(url="/login?next=/suggestions", status_code=303)

    return templates.TemplateResponse(
        request,
        "suggestions.html",
        _shell_context(
            request, "suggestions", **_suggestions_view(q, category, status, page, sort)
        ),
    )


@router.post("/suggestions/{suggestion_id}/create-pitch", response_class=HTMLResponse)
def ui_suggestion_create_pitch(
    request: Request,
    suggestion_id: int,
    q: str = "",
    category: str = "",
    status: str = "",
    sort: str = "",
    page: int = 1,
):
    """HTMX: create a pitch from a suggestion (same path as a Trend Research manual topic)."""
    from app.infra.suggestions import get_suggestion, mark_suggestion_pitched

    user = get_current_user(request)
    if not user:
        return HTMLResponse("", status_code=401)

    def _done(toast: str, kind: str):
        return _suggestions_list_response(
            request, _suggestions_view(q, category, status, page, sort), toast, kind
        )

    row = get_suggestion(suggestion_id)
    if not row or row["status"] != "New":
        return _done("A pitch can only be created for a new suggestion", "info")
    story = " ".join(row["message"].split())
    if len(story) < 12:
        return _done("This story is too short to create a pitch from", "error")

    try:
        # Only the story and category are sent on; never the visitor's name or email.
        signal_id, _ep = _create_pitch_from_brief(
            request,
            f"Website visitor story ({row['category']}): {story}",
            title=story.split(". ")[0],
            user_id=user.id,
            log_note=f"Created pitch from website suggestion {suggestion_id}, topic",
            keep_existing_draft=True,
            origin="suggestion",
        )
    except Exception as exc:
        logger.exception("[suggestion-pitch] failed · %s", exc)
        return _done(str(exc) or "Could not create a pitch from this suggestion", "error")

    mark_suggestion_pitched(suggestion_id, signal_id)
    return _done("Pitch created. Open it with the eye icon to approve.", "ok")


@router.get("/suggestions/{suggestion_id}/pitch", response_class=HTMLResponse)
def ui_suggestion_view_pitch(request: Request, suggestion_id: int):
    """The suggestion's pitch popup, shown on the Suggestions page itself."""
    from app.infra.suggestions import get_suggestion

    user = get_current_user(request)
    if not user:
        return HTMLResponse("", status_code=401)

    row = get_suggestion(suggestion_id)
    signal_id = str((row or {}).get("pitch_signal_id") or "")
    ep = _episode_for_pitch_signal(signal_id, user_id=user.id) if signal_id else None
    pitch = _pitch_from_episode(ep)
    if not pitch:
        raise HTTPException(status_code=404, detail="No pitch for this suggestion")
    return _pitch_modal_response(
        request, pitch=pitch, signal_id=signal_id, ep=ep, user_id=user.id
    )


@router.post("/suggestions/{suggestion_id}/reject", response_class=HTMLResponse)
def ui_reject_suggestion(
    request: Request,
    suggestion_id: int,
    q: str = "",
    category: str = "",
    status: str = "",
    sort: str = "",
    page: int = 1,
):
    """HTMX: mark one suggestion Rejected and return the refreshed list."""
    from app.infra.suggestions import reject_suggestion

    if not get_current_user(request):
        return HTMLResponse("", status_code=401)

    rejected = reject_suggestion(suggestion_id)
    return _suggestions_list_response(
        request,
        _suggestions_view(q, category, status, page, sort),
        "Suggestion rejected" if rejected else "This suggestion can no longer be rejected",
        "ok" if rejected else "info",
    )


@router.post("/suggestions/{suggestion_id}/delete", response_class=HTMLResponse)
def ui_delete_suggestion(
    request: Request,
    suggestion_id: int,
    q: str = "",
    category: str = "",
    status: str = "",
    sort: str = "",
    page: int = 1,
):
    """HTMX: delete one suggestion and return the refreshed list with a toast."""
    from app.infra.suggestions import delete_suggestion

    if not get_current_user(request):
        return HTMLResponse("", status_code=401)

    deleted = delete_suggestion(suggestion_id)
    return _suggestions_list_response(
        request,
        _suggestions_view(q, category, status, page, sort),
        "Suggestion deleted" if deleted else "That suggestion was already deleted",
        "ok" if deleted else "info",
    )


_NEWSLETTER_PAGE_SIZE = 15


def _require_newsletter_page() -> None:
    if not NEWSLETTER_PAGE_ENABLED:
        raise HTTPException(status_code=404)


_NEWSLETTER_GATE = [Depends(_require_newsletter_page)]


def _newsletter_view(q: str, page: int) -> Dict[str, Any]:
    """Template values shared by the Newsletter page and its HTMX list."""
    from zoneinfo import ZoneInfo

    from app.public_api import repository

    total = repository.count_subscribers(q)
    total_pages = max(1, (total + _NEWSLETTER_PAGE_SIZE - 1) // _NEWSLETTER_PAGE_SIZE)
    page = min(max(1, page), total_pages)
    rows = repository.list_subscribers(
        search=q, limit=_NEWSLETTER_PAGE_SIZE, offset=(page - 1) * _NEWSLETTER_PAGE_SIZE
    )
    eastern = ZoneInfo("America/New_York")
    for row in rows:
        row["created_at"] = row["created_at"].astimezone(eastern)
    return {
        "subscribers": rows,
        "search": q.strip(),
        "total_items": total,
        "total_pages": total_pages,
        "current_page": page,
    }


@router.get("/newsletter", response_class=HTMLResponse, dependencies=_NEWSLETTER_GATE)
def ui_newsletter_page(request: Request, q: str = "", page: int = 1):
    """Email signups from the public website."""
    if not get_current_user(request):
        return RedirectResponse(url="/login?next=/newsletter", status_code=303)
    return templates.TemplateResponse(
        request,
        "newsletter.html",
        _shell_context(request, "newsletter", **_newsletter_view(q, page)),
    )


@router.get("/newsletter/export.csv", dependencies=_NEWSLETTER_GATE)
def ui_newsletter_export(request: Request):
    import csv
    import io

    from app.public_api import repository

    if not get_current_user(request):
        return RedirectResponse(url="/login?next=/newsletter", status_code=303)

    def _cell(value: str) -> str:
        # Visitors type these, so stop a spreadsheet from running one as a formula.
        return f"'{value}" if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value

    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["email", "source", "signed_up_utc"])
    for row in repository.list_subscribers():
        signed_up = row["created_at"].astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        writer.writerow([_cell(row["email"]), _cell(row["source"]), signed_up])
    return Response(
        content=out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="newsletter_subscribers.csv"'},
    )


@router.post("/newsletter/{subscriber_id}/delete", response_class=HTMLResponse, dependencies=_NEWSLETTER_GATE)
def ui_newsletter_delete(request: Request, subscriber_id: int, q: str = "", page: int = 1):
    """HTMX: remove one signup and return the refreshed list."""
    from app.public_api import repository

    if not get_current_user(request):
        return HTMLResponse("", status_code=401)
    deleted = repository.delete_subscriber(subscriber_id)
    return templates.TemplateResponse(
        request,
        "partials/newsletter_list.html",
        {
            "request": request,
            **_newsletter_view(q, page),
            "oob_toast": True,
            "toast": "Subscriber removed" if deleted else "That subscriber was already removed",
            "toast_kind": "ok" if deleted else "info",
        },
    )


def _own_episode(request: Request, episode_id: str) -> Episode:
    user = get_current_user(request)
    ep = state_manager.episodes.get(episode_id)
    if not user or not ep or (ep.user_id is not None and not can_access_episode(ep.user_id, user.id)):
        raise HTTPException(status_code=404, detail="Episode not found")
    return ep


@router.post("/episodes/{episode_id}/website", response_class=HTMLResponse)
def ui_episode_website_save(
    request: Request,
    episode_id: str,
    title: str = Form(""),
    slug: str = Form(""),
    synopsis: str = Form(""),
    description: str = Form(""),
    category: str = Form(""),
    character_ids: List[str] = Form([]),
):
    from app.public_api.services import admin as website_admin

    ep = _own_episode(request, episode_id)
    note, kind = "Website details saved", "ok"
    try:
        website_admin.save_episode_details(
            ep,
            title=title,
            slug=slug,
            synopsis=synopsis,
            description=description,
            category=category,
            character_ids=character_ids,
        )
    except ValueError as exc:
        note, kind = str(exc), "error"
    if request.headers.get("hx-request"):
        # Saved from the Publishing page. A new title shows in several places, so redraw it all.
        if kind == "error":
            return templates.TemplateResponse(
                request,
                "partials/toast_oob.html",
                {"request": request, "toast": note, "toast_kind": kind},
                headers={"HX-Reswap": "none"},  # keep what was typed
            )
        state_manager.set_active(ep.id)
        return render(
            request, "partials/htmx_workspace.html", viewing_stage=4, toast=note, toast_kind=kind
        )
    query = urlencode({"toast": note, "toast_kind": kind})
    return RedirectResponse(url=f"/episodes/{episode_id}?{query}#website", status_code=303)


@router.post("/episodes/{episode_id}/website-visibility", response_class=HTMLResponse)
def ui_episode_website_visibility(request: Request, episode_id: str, visible: int = 0):
    """HTMX: show or hide one episode on the website."""
    from app.public_api.services import admin as website_admin

    ep = _own_episode(request, episode_id)
    saved = website_admin.set_episode_visible(episode_id, bool(visible))
    if not saved:
        toast, kind = "This episode has no finished video yet", "info"
    elif visible:
        toast, kind = "Episode is now shown on the website", "ok"
    else:
        toast, kind = "Episode is now hidden from the website", "ok"
    return templates.TemplateResponse(
        request,
        "partials/episode_visibility.html",
        {
            "request": request,
            "ep": ep,
            "web_record": website_admin.episode_records().get(episode_id),
            "oob_toast": True,
            "toast": toast,
            "toast_kind": kind,
        },
    )


@router.get("/notifications", response_class=HTMLResponse)
async def ui_notifications_page(
    request: Request,
    category: str = "all",
    unread: int = 0,
    page: int = 1,
    page_size: int = 6,
):
    """
    Dedicated notifications & mobile push alerts page displaying HITL approval gates,
    critical errors & SLA incidents, and live publishing confirmations.
    """
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url=f"/login?next=/notifications", status_code=303)

    user_id = user.id if user else None
    from app.infra.notifications import list_notifications

    is_unread_only = bool(unread)
    notifs_data = list_notifications(
        user_id=user_id,
        category=None if category.lower() == "all" else category,
        unread_only=is_unread_only,
        page=page,
        page_size=page_size,
    )
    # The bell must agree with the list, so don't use the cached count here.
    _shell_stats_cache["unread"].clear()

    return templates.TemplateResponse(
        request,
        "notifications.html",
        _shell_context(
            request,
            "notifications",
            notifications=notifs_data,
            selected_category=category.lower(),
            unread_only=is_unread_only,
        ),
    )


@router.post("/notifications/{notification_id}/read")
async def ui_notification_mark_read(
    request: Request,
    notification_id: int,
):
    """Mark an individual notification as read."""
    user = get_current_user(request)
    user_id = user.id if user else None
    from app.infra.notifications import mark_notification_read
    mark_notification_read(notification_id, user_id=user_id)
    return _back_to_notifications(request)


@router.post("/notifications/read-all")
async def ui_notifications_mark_all_read(
    request: Request,
):
    """Mark all notifications as read."""
    user = get_current_user(request)
    user_id = user.id if user else None
    from app.infra.notifications import mark_all_notifications_read
    mark_all_notifications_read(user_id=user_id)
    return _back_to_notifications(request)


def _back_to_notifications(request: Request) -> RedirectResponse:
    """Same tab and page of the list again, with a fresh unread count."""
    _shell_stats_cache["unread"].clear()
    query = request.url.query
    return RedirectResponse(url="/notifications" + (f"?{query}" if query else ""), status_code=303)



@router.get("/ui/agent-m/telemetry", response_class=HTMLResponse)
async def ui_agent_m_telemetry_partial(
    request: Request,
    hitl_page: Optional[int] = None,
    incidents_page: Optional[int] = None,
    fresh: int = 0,
):
    """Live partial refresh endpoint for Agent M telemetry, HITL gates, and incident board."""
    user = get_current_user(request)
    user_id = user.id if user else None
    # Auto-refresh omits page params — restore last pager from session so page 2/3 stick.
    hitl_page, incidents_page = _remember_agent_m_pages(
        request,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )
    telemetry = await orchestrator.get_temporal_telemetry(force=bool(fresh))
    overview = orchestrator.get_orchestration_overview(
        user_id=user_id,
        temporal_info=telemetry,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )

    return templates.TemplateResponse(
        request,
        "partials/agent_m_telemetry.html",
        {
            "request": request,
            "user": user,
            "overview": overview,
            # Also refresh the header figures and tab counts above the sections.
            "oob": True,
        },
    )


@router.get("/ui/agent-m/hitl", response_class=HTMLResponse)
async def ui_agent_m_hitl_partial(
    request: Request,
    page: int = 1,
    incidents_page: Optional[int] = None,
):
    """Paginated partial for HITL Assignments list."""
    user = get_current_user(request)
    user_id = user.id if user else None
    hitl_page, incidents_page = _remember_agent_m_pages(
        request,
        hitl_page=page,
        incidents_page=incidents_page,
    )
    telemetry = await orchestrator.get_temporal_telemetry()
    overview = orchestrator.get_orchestration_overview(
        user_id=user_id,
        temporal_info=telemetry,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )

    return templates.TemplateResponse(
        request,
        "partials/agent_m_hitl_section.html",
        {
            "request": request,
            "user": user,
            "overview": overview,
        },
    )


@router.get("/ui/agent-m/incidents", response_class=HTMLResponse)
async def ui_agent_m_incidents_partial(
    request: Request,
    page: int = 1,
    hitl_page: Optional[int] = None,
):
    """Paginated partial for System Error & Incident Log Board."""
    user = get_current_user(request)
    user_id = user.id if user else None
    hitl_page, incidents_page = _remember_agent_m_pages(
        request,
        hitl_page=hitl_page,
        incidents_page=page,
    )
    telemetry = await orchestrator.get_temporal_telemetry()
    overview = orchestrator.get_orchestration_overview(
        user_id=user_id,
        temporal_info=telemetry,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )

    return templates.TemplateResponse(
        request,
        "partials/agent_m_incidents_section.html",
        {
            "request": request,
            "user": user,
            "overview": overview,
        },
    )


@router.get("/ui/agent-m/agent-tasks", response_class=HTMLResponse)
async def ui_agent_m_tasks_partial(
    request: Request,
    agent_id: str = "all",
    page: int = 1,
    page_size: int = 6,
    today_page: int = 1,
    tomorrow_page: int = 1,
):
    """Paginated partial for Per-Agent Task Transparency & Schedule."""
    user = get_current_user(request)
    user_id = user.id if user else None
    agent_tasks = orchestrator.get_agent_tasks_transparency(
        user_id=user_id,
        agent_id=agent_id,
        page=page,
        page_size=page_size,
        today_page=today_page,
        tomorrow_page=tomorrow_page,
    )

    return templates.TemplateResponse(
        request,
        "partials/agent_m_tasks_section.html",
        {
            "request": request,
            "user": user,
            "agent_tasks": agent_tasks,
        },
    )


@router.post("/agent-m/incidents/{incident_id}/retry", response_class=HTMLResponse)
async def ui_agent_m_retry_incident(
    request: Request,
    incident_id: str,
    hitl_page: Optional[int] = None,
    incidents_page: Optional[int] = None,
):
    """One-click / manual task retry — never blocks the event loop on Agent 0/1 work."""
    user = get_current_user(request)
    user_id = user.id if user else None
    actor = user.email if user else "Admin"

    success, message = orchestrator.retry_task(incident_id, actor=actor)
    hitl_page, incidents_page = _remember_agent_m_pages(
        request,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )
    # Fast path: do not wait on Temporal for log-board swaps (keeps nav responsive).
    telemetry = orchestrator.peek_temporal_telemetry() or orchestrator.offline_temporal_telemetry()
    overview = orchestrator.get_orchestration_overview(
        user_id=user_id,
        temporal_info=telemetry,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )

    template_name = "partials/agent_m_incidents_section.html" if request.headers.get("hx-target") == "system-log-board" else "partials/agent_m_telemetry.html"
    resp = templates.TemplateResponse(
        request,
        template_name,
        {
            "request": request,
            "user": user,
            "overview": overview,
            "toast": message,
            "toast_kind": "ok" if success else "error",
        },
    )
    if not request.headers.get("hx-request"):
        return RedirectResponse(url="/agent-m", status_code=303)
    return resp


@router.post("/agent-m/incidents/{incident_id}/clear", response_class=HTMLResponse)
async def ui_agent_m_clear_incident(
    request: Request,
    incident_id: str,
    hitl_page: Optional[int] = None,
    incidents_page: Optional[int] = None,
):
    """Clear a single incident log row from the Agent M log board."""
    user = get_current_user(request)
    user_id = user.id if user else None
    actor = user.email if user else "Admin"

    success, message = orchestrator.clear_incident(incident_id, actor=actor)
    hitl_page, incidents_page = _remember_agent_m_pages(
        request,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )
    telemetry = orchestrator.peek_temporal_telemetry() or orchestrator.offline_temporal_telemetry()
    overview = orchestrator.get_orchestration_overview(
        user_id=user_id,
        temporal_info=telemetry,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )
    resp = templates.TemplateResponse(
        request,
        "partials/agent_m_incidents_section.html",
        {
            "request": request,
            "user": user,
            "overview": overview,
            "toast": message,
            "toast_kind": "ok" if success else "error",
        },
    )
    if not request.headers.get("hx-request"):
        return RedirectResponse(url="/agent-m", status_code=303)
    return resp


@router.post("/agent-m/gateways/{episode_id}/approve", response_class=HTMLResponse)
async def ui_agent_m_approve_gateway(
    request: Request,
    episode_id: str,
    gateway: Optional[int] = None,
    hitl_page: Optional[int] = None,
    incidents_page: Optional[int] = None,
):
    """Direct approval of an episode gateway from the Agent M supervisor board."""
    user = get_current_user(request)
    user_id = user.id if user else None
    hitl_page, incidents_page = _remember_agent_m_pages(
        request,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )

    ep = state_manager.episodes.get(episode_id)
    if ep:
        target_gw = int(gateway or ep.current_gateway or 1)
        payload: Dict[str, Any] = {}

        if target_gw == 1:
            concept = ep.selected_concept or (ep.available_concepts[0] if ep.available_concepts else None)
            if not concept:
                from app.agents.agent_0_trend_ingest import trend_ingest_agent
                pitches = trend_ingest_agent.fetch_daily_pitches().get("pitches", [])
                concept = pitches[0] if pitches else {
                    "title": ep.title,
                    "premise": "Suburban satire meltdown",
                    "cultural_hook": "Viral social trend",
                    "characters_involved": ["gary", "linda", "chris", "chloe"],
                }
            payload["selected_concept"] = concept
        elif target_gw == 2:
            payload["script"] = ep.script
        elif target_gw == 3:
            payload["video_url"] = ep.video_url or ep.merged_video_url
        elif target_gw == 4:
            payload["social"] = ep.social_posts
            payload["merch"] = ep.merch_listing
        elif target_gw == 5:
            payload["seeding"] = ep.seeding_drafts

        try:
            orchestrator.approve_gateway(episode_id, target_gw, payload)
        except Exception as exc:
            logger.warning("Agent M approval note for %s (GW %d): %s", episode_id, target_gw, exc)

    telemetry = await orchestrator.get_temporal_telemetry()
    overview = orchestrator.get_orchestration_overview(
        user_id=user_id,
        temporal_info=telemetry,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )

    template_name = "partials/agent_m_hitl_section.html" if request.headers.get("hx-target") == "hitl-assignments" else "partials/agent_m_telemetry.html"
    resp = templates.TemplateResponse(
        request,
        template_name,
        {
            "request": request,
            "user": user,
            "overview": overview,
        },
    )
    if not request.headers.get("hx-request"):
        return RedirectResponse(url="/agent-m", status_code=303)
    return resp


@router.post("/agent-m/test-incident", response_class=HTMLResponse)
async def ui_agent_m_test_incident(
    request: Request,
    hitl_page: Optional[int] = None,
    incidents_page: Optional[int] = None,
):
    """Generate a test incident for verification of the incident recovery board."""
    user = get_current_user(request)
    user_id = user.id if user else None
    actor = user.email if user else "Admin"

    from app.db import log_system_incident
    episodes = state_manager.list_episodes_sorted(user_id=user_id)
    ep = episodes[0] if episodes else None
    ep_title = ep.title if ep else "Episode 3 - The Strands Hint Breakdown"
    ep_id = ep.id if ep else "ep_test"

    log_system_incident(
        event_type="INCIDENT_VIDU_RENDER_TIMEOUT",
        actor=actor,
        details={
            "task_name": "Clip 3 Vidu Q4 Video Render",
            "category": "Vidu Q4 Preview API",
            "error": "HTTP 504 Gateway Timeout during frame interpolation (retry limit exceeded)",
            "retry_count": 2,
            "episode_id": ep_id,
            "episode_title": ep_title,
            "scene_id": 3,
        },
    )

    hitl_page, incidents_page = _remember_agent_m_pages(
        request,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )
    telemetry = await orchestrator.get_temporal_telemetry()
    overview = orchestrator.get_orchestration_overview(
        user_id=user_id,
        temporal_info=telemetry,
        hitl_page=hitl_page,
        incidents_page=incidents_page,
    )

    template_name = "partials/agent_m_incidents_section.html" if request.headers.get("hx-target") == "system-log-board" else "partials/agent_m_telemetry.html"
    resp = templates.TemplateResponse(
        request,
        template_name,
        {
            "request": request,
            "user": user,
            "overview": overview,
        },
    )
    if not request.headers.get("hx-request"):
        return RedirectResponse(url="/agent-m", status_code=303)
    return resp


@router.get("/trend-research", response_class=HTMLResponse)
def ui_trend_research(request: Request, episode: Optional[str] = None):
    """Today's research board (Agent 0), with its own sidebar entry."""
    request.state.research_view = "today"
    if not (episode and state_manager.set_active(episode)) and not state_manager.get_active_episode():
        _select_top_queue_item()
    ep = state_manager.get_active_episode()
    if ep:
        _remember_studio_ui(ep, 0)
    return render(request, "studio.html", viewing_stage=0, page="research")


@router.get("/studio", response_class=HTMLResponse)
def ui_studio(
    request: Request,
    stage: Optional[int] = None,
    scene: Optional[int] = None,
    episode: Optional[str] = None,
    catalog: Optional[str] = None,
):
    """HITL production studio.

    Bare ``/studio`` (nav / other pages) opens Approved Pitches on the newest
    episode. Pass ``stage=``
    to keep a pipeline tab on hard refresh. ``episode`` / ``catalog`` selects
    that item. Research links and pitches still awaiting approval go to
    ``/trend-research``.
    """
    linked = state_manager.episodes.get(episode) if episode else None
    old_research_link = (request.query_params.get("research") or "").lower() == "today"
    if old_research_link or (stage in (None, 0) and linked and not _episode_pitch_approved(linked)):
        keep = {k: v for k, v in request.query_params.items() if k in {"episode", "filter", "reset_signal"}}
        query = f"?{urlencode(keep)}" if keep else ""
        return RedirectResponse(url=f"/trend-research{query}", status_code=303)
    request.state.research_view = "history"
    if episode:
        if not state_manager.set_active(episode):
            # Graceful fallback: if requested episode is missing/archived, select top queue item
            ep_active = state_manager.get_active_episode()
            if not ep_active:
                _select_top_queue_item()
    elif catalog:
        _select_queue_item(catalog)
    elif stage in (None, 0):
        # Opened from the menu: start on the newest episode, not the last one used.
        user = get_current_user(request)
        _select_newest_pitch(user.id if user else None)

    if stage in (None, 0):
        stage = 0
        if not state_manager.get_active_episode():
            _select_top_queue_item()

    ep = state_manager.get_active_episode()

    # Waiting Pitch Approving used to open the pitch-card page. Send that status to Trend Research.
    if stage == 1 and ep and _format_queue_status(ep) == "Waiting Pitch Approving":
        return RedirectResponse(
            url=f"/trend-research?episode={ep.id}",
            status_code=303,
        )

    if scene is None and stage == 2 and ep and getattr(ep, "studio_ui_scene", None):
        scene = int(ep.studio_ui_scene)

    if ep:
        _remember_studio_ui(ep, stage, scene if stage == 2 else None)

    focus_clean = str(request.query_params.get("focus") or "").strip().lower()
    if focus_clean not in {"vidu", "vidu-prompt", "prompt"}:
        focus_clean = None
    else:
        focus_clean = "vidu"

    return render(
        request,
        "studio.html",
        viewing_stage=stage,
        script_scene=scene,
        script_focus=focus_clean if int(stage or 0) == 2 else None,
    )


@router.get("/queue", response_class=HTMLResponse)
def ui_queue_redirect(request: Request):
    """Legacy URL — Queue was renamed to Studio."""
    return RedirectResponse(url="/studio?stage=0", status_code=303)


def _apply_catalog_concepts(ep: Episode, catalog_id: str) -> None:
    concepts = concepts_for_catalog(catalog_id)
    ep.available_concepts = concepts


def _activate_catalog_item(item: Dict[str, Any], user_id: Optional[int] = None) -> Episode:
    from app.studio.naming import make_studio_episode_name

    catalog_id = str(item["id"])
    related = _related_episodes_for_item(item)
    if user_id is not None:
        related = [e for e in related if can_access_episode(e.user_id, user_id)]
    ep = _pick_best_related_episode(related)
    if ep:
        state_manager.set_active(ep.id)
        ep.catalog_id = catalog_id
        ep.script_key = str(item.get("script_key") or catalog_id)
        if user_id is not None and ep.user_id is None:
            ep.user_id = user_id
        # Keep Episode_Date_Time naming; do not overwrite with catalog marketing titles.
        if not (ep.title or "").strip():
            ep.title = make_studio_episode_name(serial_number=ep.episode_number)
        # Refresh concept cards, but do not rewind an already-approved episode.
        already_past_gate1 = bool(ep.script) or int(ep.current_gateway or 1) >= 2
        if not already_past_gate1:
            _apply_catalog_concepts(ep, catalog_id)
        else:
            # Keep concept list fresh for UI, preserve selected_concept + script progress.
            concepts = concepts_for_catalog(catalog_id)
            if concepts:
                ep.available_concepts = concepts
        _hydrate_renders_from_siblings(ep)
        state_manager.save()
        orchestrator.log(ep.id, f"Selected queue video '{ep.title}'.")
        return ep

    from app.studio.generation import next_episode_number
    target_num = next_episode_number()
    ep = state_manager.create_episode(
        title=make_studio_episode_name(serial_number=target_num),
        engine="vidu",
        catalog_id=catalog_id,
        script_key=str(item.get("script_key") or catalog_id),
        episode_number=target_num,
        user_id=user_id,
    )
    _apply_catalog_concepts(ep, catalog_id)
    state_manager.save()
    orchestrator.log(ep.id, f"Selected queue video '{ep.title}' → Gate 1.")
    return ep


def _activate_catalog_video(catalog_id: str) -> Episode:
    item = get_catalog_item(catalog_id)
    if not item:
        raise HTTPException(status_code=404, detail="Video not found in catalog")
    return _activate_catalog_item(item)


def _select_queue_item(item_id: str, user_id: Optional[int] = None) -> Episode:
    """Select a queue row only — set active episode, no render hydrate / stage jump."""
    from app.studio.generation import is_final_episode, normalize_production_status

    item = get_catalog_item(item_id)
    if item:
        related = [
            ep
            for ep in _related_episodes_for_item(item)
            if normalize_production_status(getattr(ep, "production_status", None)) != "published"
            and not is_final_episode(ep)
            and can_access_episode(ep.user_id, user_id)
        ]
        ep = _pick_best_related_episode(related)
        if ep:
            state_manager.set_active(ep.id)
            if not ep.catalog_id:
                ep.catalog_id = str(item["id"])
                state_manager.save()
            return ep
        # First select of a catalog row: create a draft shell so selection sticks.
        from app.studio.generation import next_episode_number
        from app.studio.naming import make_studio_episode_name

        target_num = next_episode_number()
        ep = state_manager.create_episode(
            title=make_studio_episode_name(serial_number=target_num),
            engine="vidu",
            catalog_id=str(item["id"]),
            script_key=str(item.get("script_key") or item["id"]),
            episode_number=target_num,
            user_id=user_id,
        )
        _apply_catalog_concepts(ep, str(item["id"]))
        state_manager.save()
        return ep

    ep = state_manager.set_active(item_id)
    if not ep or not can_access_episode(ep.user_id, user_id):
        raise HTTPException(status_code=404, detail="Queue item not found")
    return ep


def _stage_for_selected_episode(ep: Episode) -> int:
    """
    Map episode progress → studio stage for Work history Open.
    Matches queue status labels from _format_queue_status.
    """
    gw = int(ep.current_gateway or 1)
    prod = str(getattr(ep, "production_status", None) or "").lower()
    status_raw = str(getattr(ep, "status", "") or "").upper()

    # Published / complete → Video stage (furthest unlocked production view)
    if prod == "published" or status_raw == "COMPLETED" or gw >= 6:
        return 3
    # Merch / Publishing (soon stages still capped at unlocked)
    if gw >= 5 and 5 not in DISABLED_STAGES:
        return 5
    if gw >= 4 and 4 not in DISABLED_STAGES:
        return 4
    # Waiting for Video Generation
    if gw >= 3 or prod == "generating" or status_raw in {"WAITING_GATEWAY_3", "SCRIPT_APPROVED"}:
        return 3
    # Waiting for Scriptwriting
    if gw >= 2 or prod == "scripting" or status_raw == "WAITING_GATEWAY_2" or bool(ep.script):
        return 2
    # Gateway 1: Waiting Topic Selection and Waiting Pitch Approving both open Trend Research.
    return 0


def _render_agent0_workspace(request: Request, *, stage: int = 0, toast: Optional[str] = None, toast_kind: str = "info", error: Optional[str] = None):
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=stage,
        toast=toast,
        toast_kind=toast_kind,
        error=error,
    )


def _render_research_panel(request: Request, *, toast: Optional[str] = None, toast_kind: str = "info") -> HTMLResponse:
    """Fast path: only the Today's research panel (no full studio workspace rebuild)."""
    from app.trends.research_ui import (
        board_cache_ready,
        get_research_filter,
        get_research_query,
        remember_research_prefs,
        _refresh_board_cache_background,
    )

    remember_research_prefs(request.session, view="today")
    # Never block this HTMX poll on an 8–20s board rebuild — keep the deferred shell
    # and let the background warmer finish, then swap in the real panel.
    if not board_cache_ready():
        _refresh_board_cache_background()
        research = {
            "signals": [],
            "selected_count": 0,
            "can_create_pitches": False,
            "max_selected": 1,
            "pitch_btn_mode": "disabled",
            "selected_signal_id": "",
            "has_pitch_for_selection": False,
            "show_new_pitch": False,
            "pitch_episode_id": "",
            "total_count": 0,
            "filter_bucket": get_research_filter(request.session, "all"),
            "query": get_research_query(request.session, ""),
            "active_signal": None,
            "character_count": 0,
            "mainstream_count": 0,
            "social_count": 0,
            "pasted_count": 0,
            "deferred": True,
            "poll": True,
            "day_label": "Loading…",
            "board_policy_label": "Preparing today's viral topics",
        }
    else:
        research = _research_context_for_request(request)
        research["deferred"] = False
    response = templates.TemplateResponse(
        request,
        "partials/stages/stage_0_research.html",
        {
            "request": request,
            "research": research,
            "toast": toast,
            "toast_kind": toast_kind,
        },
    )
    return response


@router.get("/ui/agent0/research", response_class=HTMLResponse)
def ui_agent0_research(
    request: Request,
    research: str = "today",
    filter: str = "all",
    q: str = "",
    signal: Optional[str] = None,
    partial: int = 0,
):
    """Trend Research panel (today's signals or 28-day history)."""
    from app.trends.research_ui import remember_research_prefs, set_active_signal

    remember_research_prefs(request.session, view=research, filter_bucket=filter, query=q)
    if signal:
        set_active_signal(request.session, signal)
    view = "history" if str(research).lower() in {"history", "trend-history", "28"} else "today"
    # Checkbox / filter / open interactions only need the research panel.
    if partial or (view == "today" and request.headers.get("hx-target") == "research-root"):
        return _render_research_panel(request)
    return _render_agent0_workspace(request, stage=0)


@router.post("/ui/agent0/signals/{signal_id}/delete", response_class=HTMLResponse)
def ui_agent0_delete_signal(request: Request, signal_id: str):
    """Remove one Manual topic or Suggestion from Trend Research after confirmation."""
    from app.auth.middleware import current_user_id
    from app.trends.research_ui import (
        _cached_board_base,
        _topic_id_for,
        clear_raw_feed_cache,
        get_active_signal_id,
        get_selected_signal_ids,
        set_active_signal,
        set_selected_signal_ids,
        signal_id_for,
    )
    from app.trends.store import delete_manual_brief, load_manual_briefs

    sid = str(signal_id or "").strip()
    brief = next(
        (
            item
            for item in load_manual_briefs()
            if sid in {signal_id_for(item), _topic_id_for([item])}
        ),
        None,
    )
    if not brief or not delete_manual_brief(url=str(brief.get("url") or ""), manual_id=str(brief.get("manual_id") or "")):
        return _render_research_panel(request, toast="That topic is no longer on the board.", toast_kind="error")

    user_id = current_user_id(request)
    selected = [item for item in get_selected_signal_ids(request.session, user_id=user_id) if item != sid]
    set_selected_signal_ids(request.session, selected, user_id=user_id)
    if str(get_active_signal_id(request.session) or "") == sid:
        set_active_signal(request.session, "")
    clear_raw_feed_cache()
    _cached_board_base(force=True)
    return _render_research_panel(request, toast="Topic deleted.", toast_kind="ok")


@router.post("/ui/agent0/signals/{signal_id}/open", response_class=HTMLResponse)
def ui_agent0_open_signal(request: Request, signal_id: str):
    """Open detail and single-select this topic on All signals (no Select button)."""
    from app.auth.middleware import current_user_id
    from app.trends.research_ui import (
        get_research_filter,
        set_active_signal,
        set_selected_signal_ids,
    )

    set_active_signal(request.session, signal_id)
    user_id = current_user_id(request)
    filter_bucket = str(get_research_filter(request.session, "all") or "all").lower()
    if filter_bucket in {"all", "manual"}:
        set_selected_signal_ids(request.session, [signal_id], user_id=user_id)
    return _render_research_panel(request)


@router.post("/ui/agent0/signals/{signal_id}/toggle", response_class=HTMLResponse)
def ui_agent0_toggle_signal(request: Request, signal_id: str):
    """
    Single-select toggle without remounting the research panel.
    Selection is only allowed on the All signals tab.
    """
    from app.auth.middleware import current_user_id
    from app.trends.research_ui import (
        MAX_SELECTED_SIGNALS,
        get_research_filter,
        get_selected_signal_ids,
        toggle_signal_selection,
    )

    user_id = current_user_id(request)
    filter_bucket = str(get_research_filter(request.session, "all") or "all").lower()
    before = set(get_selected_signal_ids(request.session, user_id=user_id))
    if filter_bucket not in {"all", "manual"}:
        after = list(before)
        toast = "Switch to All signals to select a topic"
        kind = "error"
    else:
        after = toggle_signal_selection(request.session, signal_id, user_id=user_id)
        toast = None
        kind = "info"
        if signal_id in before and signal_id not in after:
            toast = "Selection cleared"
        elif signal_id not in before and signal_id in after:
            toast = "Topic selected"
        elif signal_id not in before and signal_id not in after:
            toast = "Could not select topic"
            kind = "error"

    mode = _pitch_btn_mode_for_selection(after, user_id=user_id)
    show_new_pitch = _show_new_pitch_for_selection(after, user_id=user_id)
    selected_sid = str((after or [None])[0] or "").strip()
    pitch_ep = (
        _episode_for_pitch_signal(selected_sid, user_id=user_id)
        if selected_sid and mode == "view"
        else None
    )
    response = HTMLResponse(content="")
    response.headers["HX-Trigger"] = json.dumps(
        {
            "researchSelectionUpdated": {
                "selected": after,
                "max": MAX_SELECTED_SIGNALS,
                "toggled": str(signal_id),
                "pitch_btn_mode": mode,
                "show_new_pitch": show_new_pitch,
                "pitch_episode_id": getattr(pitch_ep, "id", "") if pitch_ep else "",
                "toast": toast,
                "toast_kind": kind,
            }
        }
    )
    return response


@router.post("/ui/agent0/create-pitches", response_class=HTMLResponse)
@router.post("/ui/agent0/create-pitch", response_class=HTMLResponse)
def ui_agent0_create_pitches(request: Request):
    """Create one pitch from the single selected All-signals topic (stay on research)."""
    from app.auth.middleware import current_user_id
    from app.studio.naming import make_studio_episode_name
    from app.trends.research_ui import (
        MAX_SELECTED_SIGNALS,
        create_pitches_from_signal_ids,
        get_selected_signal_ids,
        set_pitch_for_signal,
    )

    user_id = current_user_id(request)
    selected = get_selected_signal_ids(request.session, user_id=user_id)
    if len(selected) != MAX_SELECTED_SIGNALS:
        response = HTMLResponse(content="")
        response.headers["HX-Trigger"] = json.dumps(
            {
                "researchPitchError": {
                    "message": "Select one topic from All signals first.",
                }
            }
        )
        return response

    signal_id = selected[0]
    logger.info("[create-pitch] UI request · signal_id=%s · user_id=%s", signal_id, user_id)
    try:
        result = create_pitches_from_signal_ids(selected)
    except Exception as exc:
        logger.exception("[create-pitch] UI failed · signal_id=%s · error=%s", signal_id, exc)
        response = HTMLResponse(content="")
        response.headers["HX-Trigger"] = json.dumps(
            {"researchPitchError": {"message": str(exc)}}
        )
        return response

    concepts = result.get("concepts") or []
    if not concepts:
        logger.error("[create-pitch] UI · no concept card returned for signal_id=%s", signal_id)
        response = HTMLResponse(content="")
        response.headers["HX-Trigger"] = json.dumps(
            {"researchPitchError": {"message": "Pitch generation returned no card."}}
        )
        return response

    ep, _concept = _attach_created_pitch(
        request,
        concept=dict(concepts[0]),
        signal_id=signal_id,
        user_id=user_id,
        run=result.get("run") or {},
        log_note=f"Created pitch from selected research topic {signal_id}.",
    )
    response = HTMLResponse(content="")
    response.headers["HX-Trigger"] = json.dumps(
        {
            "researchPitchReady": {
                "signal_id": signal_id,
                "pitch_btn_mode": "view",
                "show_new_pitch": False,
                "pitch_episode_id": ep.id,
                "toast": "Pitch ready",
                "toast_kind": "success",
                "episode_id": ep.id,
            }
        }
    )
    return response


def _is_pasted_signal(signal_id: str) -> bool:
    """True for a topic made from a Manual topic brief or a website suggestion."""
    from app.infra.suggestions import is_suggestion_signal
    from app.trends.research_ui import group_items_by_presence
    from app.trends.store import load_manual_briefs

    sid = str(signal_id or "").strip()
    if not sid:
        return False
    topics = group_items_by_presence(load_manual_briefs())
    return any(str(t.get("id")) == sid for t in topics) or is_suggestion_signal(sid)


def _attach_created_pitch(
    request: Request,
    *,
    concept: Dict[str, Any],
    signal_id: str,
    user_id: Optional[int],
    run: Dict[str, Any],
    log_note: str,
    keep_existing_draft: bool = False,
):
    """Store a newly generated pitch on a draft episode, same path for trend and manual topics."""
    from app.studio.naming import make_studio_episode_name
    from app.trends.research_ui import set_pitch_for_signal

    concept = dict(concept)
    episode_name = str(
        concept.get("episode_name") or concept.get("headline") or concept.get("title") or ""
    ).strip()
    # Merch punchline is always the episode name.
    if episode_name:
        concept["episode_name"] = episode_name
        concept["headline"] = episode_name
        concept["title"] = episode_name
        concept["merch_punchline"] = episode_name
    concept["source_signal_id"] = signal_id
    set_pitch_for_signal(signal_id, concept, user_id=user_id)
    logger.info(
        "[create-pitch] UI success · signal_id=%s · episode_name=%s",
        signal_id,
        episode_name[:100],
    )

    headline = episode_name
    merch = episode_name

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = state_manager.get_active_episode(user_id=user_id)
    reuse_shell = bool(
        ep
        and (user_id is None or ep.user_id == user_id)
        and int(ep.current_gateway or 1) <= 1
        and not ep.script
    )
    if reuse_shell and ep.selected_concept and not is_empty_concept(ep.selected_concept):
        # Never overwrite a pending pitch made from a Manual topic or website
        # suggestion, and never let a suggestion pitch overwrite another one.
        if keep_existing_draft or _is_pasted_signal(
            str(ep.selected_concept.get("source_signal_id") or "")
        ):
            reuse_shell = False
    if reuse_shell:
        ep.available_concepts = [concept]
        ep.selected_concept = concept
        if headline:
            ep.title = headline
        if merch:
            ep.merch_punchline = merch
        set_production_status(ep, "draft")
        state_manager.save()
        state_manager.set_active(ep.id)
    else:
        item = add_manual_catalog_video(
            title=headline or "Selected Trend Pitch",
            subtitle=f"Agent 0 selected topic pitch · {run.get('run_date') or ''}",
            merch=merch or "Capitalism broke my dad",
            user_id=user_id,
        )
        from app.studio.generation import next_episode_number

        target_num = next_episode_number()
        ep = state_manager.create_episode(
            title=make_studio_episode_name(serial_number=target_num),
            engine="vidu",
            catalog_id=str(item["id"]),
            script_key=str(item.get("script_key") or item["id"]),
            episode_number=target_num,
            user_id=user_id,
        )
        ep.available_concepts = [concept]
        ep.selected_concept = concept
        set_production_status(ep, "draft")
        state_manager.save()
        state_manager.set_active(ep.id)

    orchestrator.log(ep.id, log_note)
    return ep, concept


def _create_pitch_from_brief(
    request: Request,
    text: str,
    *,
    title: str = "",
    user_id: Optional[int],
    log_note: str,
    keep_existing_draft: bool = False,
    origin: str = "manual",
):
    """Turn a pasted brief into a pitch on a draft episode. Returns (signal_id, episode)."""
    from app.trends.research_ui import (
        _research_feed_items,
        clear_raw_feed_cache,
        create_pitches_from_signal_ids,
        group_items_by_presence,
        set_active_signal,
        set_selected_signal_ids,
        signal_id_for,
    )
    from app.trends.store import load_raw_items, save_manual_brief

    item = save_manual_brief(text, title=title, user_id=user_id, origin=origin)
    clear_raw_feed_cache()
    member_id = signal_id_for(item)
    bundle = load_raw_items()
    topics = group_items_by_presence(_research_feed_items(bundle.get("items") or []))
    signal_id = ""
    for topic in topics:
        if any(signal_id_for(member) == member_id for member in topic.get("members") or []):
            signal_id = str(topic.get("id") or "")
            break
    if not signal_id:
        raise ValueError("Could not add the brief to today's research topics.")
    set_selected_signal_ids(request.session, [signal_id], user_id=user_id)
    set_active_signal(request.session, signal_id)
    result = create_pitches_from_signal_ids([signal_id])

    concepts = result.get("concepts") or []
    if not concepts:
        raise ValueError("Pitch generation returned no card for this brief.")

    ep, _concept = _attach_created_pitch(
        request,
        concept=dict(concepts[0]),
        signal_id=signal_id,
        user_id=user_id,
        run=result.get("run") or {},
        log_note=f"{log_note} {signal_id}.",
        keep_existing_draft=keep_existing_draft,
    )
    return signal_id, ep


@router.post("/ui/agent0/manual-pitch", response_class=HTMLResponse)
def ui_agent0_manual_pitch(
    request: Request,
    brief: str = Form(""),
    title: str = Form(""),
):
    """Create a pitch from a summary or brief pasted on Trend Research."""
    from app.auth.middleware import current_user_id

    user_id = current_user_id(request)
    text = (brief or "").strip()

    def _error(message: str) -> HTMLResponse:
        response = HTMLResponse(content="")
        response.headers["HX-Trigger"] = json.dumps(
            {"researchPitchError": {"message": message}, "manualPitchError": {"message": message}}
        )
        return response

    if len(text) < 12:
        return _error("Paste a summary or brief of at least a sentence about the topic.")
    if len(text) > 8000:
        return _error("The brief is too long. Keep it under 8,000 characters.")

    try:
        signal_id, ep = _create_pitch_from_brief(
            request,
            text,
            title=title,
            user_id=user_id,
            log_note="Created pitch from manual topic brief",
        )
    except Exception as exc:
        logger.exception("[manual-pitch] failed · %s", exc)
        return _error(str(exc) or "Could not create a pitch from this brief.")

    response = HTMLResponse(content="")
    response.headers["HX-Trigger"] = json.dumps(
        {
            "researchPitchReady": {
                "signal_id": signal_id,
                "pitch_btn_mode": "view",
                "show_new_pitch": False,
                "pitch_episode_id": ep.id,
                "toast": "Pitch ready from your brief",
                "toast_kind": "success",
                "episode_id": ep.id,
                "manual": True,
            }
        }
    )
    return response


def _pitch_from_episode(ep: Optional[Episode]) -> Optional[Dict[str, Any]]:
    if not ep:
        return None
    if ep.selected_concept and not is_empty_concept(ep.selected_concept):
        return dict(ep.selected_concept)
    if ep.available_concepts:
        return dict((ep.available_concepts or [None])[0] or {})
    return None


def _pitch_modal_nav(
    *,
    signal_id: str,
    ep: Optional[Episode],
    user_id: Optional[int],
    is_approved: bool,
) -> Dict[str, Any]:
    """Prev/next among approved pitches for this signal (arrows when count >= 2)."""
    sid = str(signal_id or "").strip()
    approved = _approved_episodes_for_pitch_signal(sid, user_id=user_id) if sid else []
    total = len(approved)
    nav: Dict[str, Any] = {
        "show_arrows": bool(sid and is_approved and total >= 2),
        "index": 0,
        "total": total,
        "prev_episode_id": "",
        "next_episode_id": "",
    }
    if not nav["show_arrows"] or not ep:
        return nav
    ids = [str(x.id) for x in approved]
    try:
        idx = ids.index(str(ep.id))
    except ValueError:
        nav["show_arrows"] = False
        return nav
    nav["index"] = idx
    nav["prev_episode_id"] = ids[(idx - 1) % total]
    nav["next_episode_id"] = ids[(idx + 1) % total]
    return nav


def _on_suggestions_page(request: Request) -> bool:
    """True when the request was made from the Suggestions page."""
    current = request.headers.get("hx-current-url") or request.headers.get("referer") or ""
    return urlsplit(current).path == "/suggestions"


def _suggestions_after_action(request: Request, toast: str, kind: str):
    """Refreshed list for an action taken in the popup, keeping the page's filters."""
    query = parse_qs(urlsplit(request.headers.get("hx-current-url") or "").query)
    first = {key: values[0] for key, values in query.items()}
    page = first.get("page", "")
    view = _suggestions_view(
        first.get("q", ""),
        first.get("category", ""),
        first.get("status", ""),
        int(page) if page.isdigit() else 1,
        first.get("sort", ""),
    )
    return _suggestions_list_response(request, view, toast, kind)


def _pitch_modal_response(
    request: Request,
    *,
    pitch: Dict[str, Any],
    signal_id: str = "",
    ep: Optional[Episode] = None,
    user_id: Optional[int] = None,
    this_episode_only: bool = False,
) -> HTMLResponse:
    sid = signal_id or str((pitch or {}).get("source_signal_id") or "")
    is_approved = bool(ep and _episode_pitch_approved(ep))
    # No arrows when the popup belongs to one episode, not to its topic.
    nav = {} if this_episode_only else _pitch_modal_nav(
        signal_id=sid, ep=ep, user_id=user_id, is_approved=is_approved
    )
    return templates.TemplateResponse(
        request,
        "partials/research_pitch_modal.html",
        {
            "request": request,
            "pitch": pitch,
            "signal_id": sid,
            "episode_id": getattr(ep, "id", "") if ep else "",
            "is_approved": is_approved,
            "ep": ep,
            "pitch_nav": nav,
            # Off the studio there is no workspace to swap, so buttons differ.
            "on_suggestions": _on_suggestions_page(request),
            "studio_url": (
                f"/studio?stage={_stage_for_selected_episode(ep)}&episode={ep.id}" if ep else ""
            ),
        },
    )


@router.get("/ui/agent0/pitch-modal", response_class=HTMLResponse)
def ui_agent0_pitch_modal(
    request: Request,
    signal_id: str = "",
    episode_id: str = "",
):
    """Popup pitch detail card for the selected All-signals topic."""
    from app.auth.middleware import current_user_id
    from app.trends.research_ui import get_pitch_for_signal, get_selected_signal_ids

    user_id = current_user_id(request)
    sid = str(signal_id or "").strip()
    eid = str(episode_id or "").strip()
    if not sid:
        selected = get_selected_signal_ids(request.session, user_id=user_id)
        sid = selected[0] if selected else ""

    # Explicit episode (carousel / Work history) wins when it belongs to this signal.
    if eid:
        ep = state_manager.episodes.get(eid)
        if not ep or not can_access_episode(ep.user_id, user_id):
            raise HTTPException(status_code=404, detail="Episode not found")
        if sid and sid not in _signal_ids_for_episode(ep):
            # Still allow episode pitch when opened without/wrong signal.
            sid = sid or next(iter(_signal_ids_for_episode(ep)), "")
        pitch = _pitch_from_episode(ep)
        if not pitch:
            return HTMLResponse(
                '<div class="research-pitch-modal-empty muted">No pitch on this episode yet.</div>'
            )
        return _pitch_modal_response(
            request, pitch=pitch, signal_id=sid, ep=ep, user_id=user_id
        )

    pitch = get_pitch_for_signal(sid, user_id=user_id) if sid else None
    ep = _episode_for_pitch_signal(sid, user_id=user_id)
    if pitch and not ep:
        from app.trends.research_ui import clear_pitch_for_signal

        clear_pitch_for_signal(sid, user_id=user_id)
        pitch = None
    if not pitch and ep:
        pitch = _pitch_from_episode(ep)
    if not pitch:
        return HTMLResponse(
            '<div class="research-pitch-modal-empty muted">No pitch for this selection yet. Click Create Pitch.</div>'
        )
    return _pitch_modal_response(
        request, pitch=pitch, signal_id=sid, ep=ep, user_id=user_id
    )


@router.get("/ui/episodes/{episode_id}/pitch-modal", response_class=HTMLResponse)
def ui_episode_pitch_modal(request: Request, episode_id: str):
    """Approved Pitches Pitch column → popup with this episode's own pitch."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = state_manager.episodes.get(episode_id)
    if not ep or not can_access_episode(ep.user_id, user_id):
        raise HTTPException(status_code=404, detail="Episode not found")
    pitch = _pitch_from_episode(ep)
    if not pitch:
        return HTMLResponse(
            '<div class="research-pitch-modal-empty muted">No pitch on this episode yet.</div>'
        )
    return _pitch_modal_response(
        request,
        pitch=pitch,
        signal_id=str(pitch.get("source_signal_id") or ""),
        ep=ep,
        user_id=user_id,
        this_episode_only=True,
    )


def _spawn_episode_for_new_pitch(
    *,
    concept: Dict[str, Any],
    signal_id: str,
    user_id: Optional[int],
    episode_name: str,
) -> Episode:
    """Create a fresh draft episode for New Pitch — prior approved episodes stay intact."""
    from app.studio.generation import next_episode_number
    from app.studio.naming import make_studio_episode_name

    item = add_manual_catalog_video(
        title=episode_name or "Selected Trend Pitch",
        subtitle=f"Agent 0 New Pitch · signal {signal_id}",
        merch=episode_name or "Capitalism broke my dad",
        user_id=user_id,
    )
    target_num = next_episode_number()
    ep = state_manager.create_episode(
        title=make_studio_episode_name(serial_number=target_num),
        engine="vidu",
        catalog_id=str(item["id"]),
        script_key=str(item.get("script_key") or item["id"]),
        episode_number=target_num,
        user_id=user_id,
    )
    ep.available_concepts = [concept]
    ep.selected_concept = concept
    if episode_name:
        ep.title = episode_name
        ep.merch_punchline = episode_name
    set_production_status(ep, "draft")
    ep.current_gateway = 1
    ep.status = "WAITING_GATEWAY_1"
    state_manager.save()
    state_manager.set_active(ep.id)
    return ep


def _apply_regenerated_pitch(
    *,
    concept: Dict[str, Any],
    signal_id: str,
    ep: Optional[Episode],
    user_id: Optional[int],
    mode: str,
    guidance: str,
) -> Episode:
    """Persist regenerated/improved pitch onto signal cache + episode.

    If the current episode already passed Approve Pitch (or has a script/video),
    spawn a NEW episode so the previous script/video are never wiped.
    """
    from app.trends.research_ui import set_pitch_for_signal

    episode_name = str(
        concept.get("episode_name") or concept.get("headline") or concept.get("title") or ""
    ).strip()
    if episode_name:
        concept["episode_name"] = episode_name
        concept["headline"] = episode_name
        concept["title"] = episode_name
        concept["merch_punchline"] = episode_name
    if signal_id:
        concept["source_signal_id"] = signal_id
        set_pitch_for_signal(signal_id, concept, user_id=user_id)

    if not ep:
        ep = _ensure_episode(user_id=user_id)

    # Prefer the signal-owned episode when deciding whether to spawn.
    owned = _episode_for_pitch_signal(signal_id, user_id=user_id) if signal_id else None
    decision_ep = owned or ep
    spawn_new = bool(
        decision_ep
        and (
            _episode_pitch_approved(decision_ep)
            or getattr(decision_ep, "script", None)
            or int(getattr(decision_ep, "current_gateway", 1) or 1) >= 2
        )
    )

    if spawn_new:
        ep = _spawn_episode_for_new_pitch(
            concept=concept,
            signal_id=signal_id,
            user_id=user_id,
            episode_name=episode_name,
        )
        note = (
            "New Pitch — new episode created (prior approved pitch preserved)"
            if mode == "fresh"
            else "Improved pitch on new episode (prior approved pitch preserved)"
        )
    else:
        # Unapproved draft shell: update in place (HITL regenerate before Approve).
        ep.available_concepts = [concept]
        ep.selected_concept = concept
        if episode_name:
            ep.title = episode_name
            ep.merch_punchline = episode_name
        set_production_status(ep, "draft")
        state_manager.save()
        state_manager.set_active(ep.id)
        note = (
            "Regenerated pitch from scratch"
            if mode == "fresh"
            else "Improved pitch with HITL notes"
        )

    try:
        from app.studio.episode_text_archive import write_episode_archive

        write_episode_archive(ep, concept=concept, script=getattr(ep, "script", None))
    except Exception:
        pass
    if guidance:
        note = f"{note}: {guidance}"
    orchestrator.log(ep.id, note)
    return ep


@router.post("/ui/agent0/regenerate-pitch", response_class=HTMLResponse)
def ui_agent0_regenerate_pitch(
    request: Request,
    signal_id: str = Form(""),
    episode_id: str = Form(""),
    mode: str = Form("fresh"),
    guidance: str = Form(""),
):
    """
    HITL while approving: regenerate completely, or improve with human notes.
    Returns the Episode Pitch modal HTML (modal stays open).
    """
    from app.auth.middleware import current_user_id
    from app.trends.research_ui import (
        create_pitches_from_signal_ids,
        get_pitch_for_signal,
        get_selected_signal_ids,
    )

    user = get_current_user(request)
    user_id = user.id if user else current_user_id(request)
    hitl_mode = str(mode or "fresh").strip().lower()
    if hitl_mode not in {"fresh", "improve", "revise", "edit"}:
        hitl_mode = "fresh"
    notes = str(guidance or "").strip()
    if hitl_mode in {"improve", "revise", "edit"} and not notes:
        return HTMLResponse(
            content=(
                '<div class="research-pitch-modal-empty muted">'
                "Add improvement notes, then click Improve pitch."
                "</div>"
            ),
            status_code=400,
        )

    sid = str(signal_id or "").strip()
    ep: Optional[Episode] = None
    eid = str(episode_id or "").strip()
    if eid:
        ep = state_manager.episodes.get(eid)
        if not ep or not can_access_episode(ep.user_id, user_id):
            raise HTTPException(status_code=404, detail="Episode not found")
        state_manager.set_active(ep.id)
    else:
        ep = state_manager.get_active_episode(user_id=user_id)

    prior: Optional[Dict[str, Any]] = None
    if sid:
        prior = get_pitch_for_signal(sid, user_id=user_id)
    if not prior and ep and ep.selected_concept and not is_empty_concept(ep.selected_concept):
        prior = dict(ep.selected_concept)
        sid = sid or str(prior.get("source_signal_id") or "")
    if not sid:
        selected = get_selected_signal_ids(request.session, user_id=user_id)
        sid = selected[0] if selected else ""
    if not sid:
        return HTMLResponse(
            content='<div class="research-pitch-modal-empty muted">No topic linked to this pitch.</div>',
            status_code=400,
        )

    # Prefer the episode that owns this signal (New Pitch from research after script gen).
    if sid:
        owned = _episode_for_pitch_signal(sid, user_id=user_id)
        if owned:
            ep = owned
            state_manager.set_active(ep.id)

    # New Pitch may run while Agent 1 is still writing a script for a prior
    # approved episode — that job is per-user background work and must not block pitch HITL.

    try:
        result = create_pitches_from_signal_ids(
            [sid],
            mode=hitl_mode,
            guidance=notes,
            prior_pitch=prior,
        )
    except Exception as exc:
        logger.exception("[regenerate-pitch] failed · signal_id=%s · mode=%s · %s", sid, hitl_mode, exc)
        response = HTMLResponse(content="")
        response.headers["HX-Trigger"] = json.dumps(
            {"researchPitchError": {"message": str(exc)}}
        )
        return response

    concepts = result.get("concepts") or []
    if not concepts:
        response = HTMLResponse(content="")
        response.headers["HX-Trigger"] = json.dumps(
            {"researchPitchError": {"message": "Regeneration returned no pitch card."}}
        )
        return response

    concept = dict(concepts[0])
    ep = _apply_regenerated_pitch(
        concept=concept,
        signal_id=sid,
        ep=ep,
        user_id=user_id,
        mode=hitl_mode,
        guidance=notes,
    )
    approved_siblings = _approved_episodes_for_pitch_signal(sid, user_id=user_id)
    toast = (
        "New pitch ready — previous episode kept in Approved Pitches"
        if hitl_mode == "fresh"
        and not _episode_pitch_approved(ep)
        and bool(approved_siblings)
        else ("Pitch regenerated" if hitl_mode == "fresh" else "Pitch improved")
    )
    response = _pitch_modal_response(
        request, pitch=concept, signal_id=sid, ep=ep, user_id=user_id
    )
    response.headers["HX-Trigger"] = json.dumps(
        {
            "researchPitchReady": {
                "signal_id": sid,
                "pitch_btn_mode": "view",
                "show_new_pitch": _show_new_pitch_for_selection([sid], user_id=user_id),
                "pitch_episode_id": ep.id,
                "toast": toast,
                "toast_kind": "success",
                "episode_id": ep.id,
                "keep_modal_open": True,
            }
        }
    )
    return response


@router.post("/ui/agent0/approve-pitch", response_class=HTMLResponse)
async def ui_agent0_approve_pitch(request: Request, signal_id: str = Form("")):
    """
    Approve Episode Pitch → kick Agent 1 script generation in the background.
    UI polls /ui/queue/script/status and opens Scriptwriter when done.
    """
    from app.auth.middleware import current_user_id
    from app.studio.script_job import get_script_job, start_script_job
    from app.trends.research_ui import get_pitch_for_signal, get_selected_signal_ids, remember_research_prefs
    from app.trends.schema import is_sensitive_pitch

    user = get_current_user(request)
    user_id = user.id if user else current_user_id(request)
    sid = str(signal_id or "").strip()
    if not sid:
        selected = get_selected_signal_ids(request.session, user_id=user_id)
        sid = selected[0] if selected else ""
    pitch = get_pitch_for_signal(sid, user_id=user_id) if sid else None
    # Prefer the latest episode for this signal (New Pitch draft), not an unrelated active shell.
    ep = _episode_for_pitch_signal(sid, user_id=user_id) if sid else None
    if not ep:
        ep = state_manager.get_active_episode(user_id=user_id)
    if not ep:
        ep = _ensure_episode(user_id=user_id)
    if ep:
        state_manager.set_active(ep.id)
    if not pitch and ep and (ep.available_concepts or []):
        pitch = dict((ep.available_concepts or [None])[0] or {})
    on_suggestions = _on_suggestions_page(request)
    if not pitch or is_empty_concept(pitch):
        if on_suggestions:
            return _suggestions_after_action(request, "No pitch to approve for this suggestion.", "error")
        return _render_agent0_workspace(request, stage=0, error="No pitch to approve for this selection.")

    ep.available_concepts = [pitch]
    ep.selected_concept = pitch
    if sid:
        pitch["source_signal_id"] = sid
    episode_name = str(
        pitch.get("episode_name") or pitch.get("headline") or pitch.get("title") or ""
    ).strip()
    if episode_name:
        ep.title = episode_name
        ep.merch_punchline = episode_name
    else:
        ep.merch_punchline = str(pitch.get("merch_punchline") or "").strip()
    try:
        if is_sensitive_pitch(pitch):
            orchestrator.log(
                ep.id,
                f"SENSITIVE_REVIEW pitch approved by human: {pitch.get('headline') or pitch.get('title')}",
            )
        orchestrator.approve_gateway(ep.id, 1, {"selected_concept": pitch})
        ep.script_key = pitch.get("script_key") or ep.script_key or "hoa_violation"
        set_production_status(ep, "scripting")
        state_manager.save()
        # Starts now, or queues behind an in-flight Agent 1 job (New Pitch in parallel).
        job = start_script_job(
            episode_id=ep.id,
            concept=dict(pitch),
            user_id=user_id,
            episode_name=episode_name or ep.title,
        )
    except Exception as exc:
        logger.exception("Approve pitch → script job start failed: %s", exc)
        if on_suggestions:
            return _suggestions_after_action(request, str(exc), "error")
        return _render_agent0_workspace(request, stage=0, error=str(exc))

    # Approved Pitches lists this episode; script continues in background.
    request.state.research_view = "history"
    _remember_studio_ui(ep, 0, persist=False)
    state_manager.save()
    if job.get("queued"):
        msg = (
            f"Pitch approved · queued behind current script"
            f" ({job.get('message') or 'Generating Script…'})"
        )
    else:
        msg = job.get("message") or f"Agent 1 writing script for {episode_name or ep.title}"
    if on_suggestions:
        response = _suggestions_after_action(request, "Pitch approved. Agent 1 is writing the script.", "ok")
    else:
        response = _render_agent0_workspace(
            request,
            stage=0,
            toast=msg,
            toast_kind="info",
        )
    response.headers["HX-Trigger"] = json.dumps(
        {
            "scriptGenerationStarted": {
                "id": job.get("id") or "",
                "already_running": bool(job.get("already_running")),
                "queued": bool(job.get("queued")),
                "episode_id": job.get("episode_id") or ep.id,
                "message": msg,
                # After Approve Pitch this topic permanently leaves Create Pitch.
                "signal_id": sid,
                "pitch_btn_mode": "view",
                "show_new_pitch": True,
                "pitch_episode_id": ep.id,
            }
        }
    )
    return response

def _mockup_button_html(*, searching: bool) -> str:
    label = "Searching..." if searching else "Find Trends"
    disabled = " disabled" if searching else ""
    searching_cls = " is-searching" if searching else ""
    return (
        f'<button id="research-mockup-btn" type="button" '
        f'class="btn btn-primary btn-sm{searching_cls}"'
        f'{disabled} '
        f'hx-post="/ui/queue/mockup?research=today" '
        f'hx-target="#research-mockup-btn" '
        f'hx-swap="outerHTML" '
        f'hx-indicator="#busy" '
        f'hx-disabled-elt="this" '
        f'data-mockup-btn="1" '
        f'title="Scrape Mainstream (A) + Social Proof (B) in the background and refresh today\'s signals">'
        f"{label}</button>"
    )


@router.post("/ui/queue/mockup", response_class=HTMLResponse)
def ui_mockup_queue_scheduler(request: Request):
    """
    Start Agent 0 Mockup ingest in a background thread and return immediately.
    Job keeps running if the user switches pages; UI polls until done then refreshes.
    """
    import json as _json

    from app.trends.mockup_job import start_mockup_job
    from app.trends.research_ui import remember_research_prefs

    remember_research_prefs(request.session, view="today")
    user = get_current_user(request)
    user_id = user.id if user else None
    job = start_mockup_job(user_id=user_id)
    response = HTMLResponse(_mockup_button_html(searching=True))
    response.headers["HX-Trigger"] = _json.dumps(
        {
            "mockupSearchStarted": {
                "id": job.get("id") or "",
                "already_running": bool(job.get("already_running")),
                "message": job.get("message") or "Searching for Trending Topics...",
            }
        }
    )
    return response


@router.get("/ui/queue/script/status")
def ui_script_status(request: Request):
    """Poll background Agent 1 script generation (survives page navigation)."""
    from app.studio.script_job import ack_script_job, get_script_job

    user = get_current_user(request)
    user_id = user.id if user else None
    job = get_script_job(user_id=user_id)
    status = str(job.get("status") or "idle")
    if request.query_params.get("ack") in {"1", "true", "yes"} and status in {"done", "error"}:
        ack_script_job(user_id=user_id)
        job = get_script_job(user_id=user_id)
    return JSONResponse(job)


@router.get("/ui/queue/mockup/status")
def ui_mockup_status(request: Request):
    """Poll background Mockup ingest status (survives page navigation)."""
    from app.trends.mockup_job import ack_mockup_job, get_mockup_job

    user = get_current_user(request)
    user_id = user.id if user else None
    job = get_mockup_job(user_id=user_id)
    status = str(job.get("status") or "idle")
    # After the client refreshes on done/error, clear so the next Mockup can start.
    if status in {"done", "error"} and (request.query_params.get("ack") or "").strip() in {
        "1",
        "true",
        "yes",
    }:
        ack_mockup_job(user_id=user_id)
        job = get_mockup_job(user_id=user_id)
    return JSONResponse(
        {
            "id": job.get("id") or "",
            "status": job.get("status") or "idle",
            "running": bool(job.get("running")),
            "message": job.get("message") or "",
            "error": job.get("error") or "",
            "raw_count": int(job.get("raw_count") or 0),
            "episode_id": job.get("episode_id") or "",
            "episode_title": job.get("episode_title") or "",
        }
    )


@router.post("/ui/queue/add", response_class=HTMLResponse)
@router.post("/ui/catalog/add", response_class=HTMLResponse)
def ui_add_catalog_video(
    request: Request,
    title: str = Form(""),
    subtitle: str = Form(""),
):
    """Manually add a video to the queue (newest on top)."""
    if not (title or "").strip():
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=0,
            error="Title is required to add a video.",
        )
    user = get_current_user(request)
    user_id = user.id if user else None
    try:
        item = add_manual_catalog_video(title=title, subtitle=subtitle, user_id=user_id)
        ep = _activate_catalog_item(item, user_id=user_id)
    except Exception as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=0,
            error=f"Could not add video: {exc}",
        )
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=0,
        toast=f"Added · {ep.title}",
        toast_kind="ok",
    )


@router.post("/ui/queue/{catalog_id}/delete", response_class=HTMLResponse)
@router.post("/ui/catalog/{catalog_id}/delete", response_class=HTMLResponse)
def ui_delete_catalog_video(request: Request, catalog_id: str):
    """Delete a queue video or active episode."""
    from app.trends.research_ui import clear_pitch_for_signal

    user = get_current_user(request)
    user_id = user.id if user else None
    item = get_catalog_item(catalog_id)
    ep_by_id = state_manager.episodes.get(catalog_id)
    title = (item.get("title") if item else (ep_by_id.title if ep_by_id else catalog_id))

    if not item and not ep_by_id:
        # Check if catalog_id matches any episode catalog_id
        matching_ep = next((e for e in state_manager.episodes.values() if e.catalog_id == catalog_id), None)
        if not matching_ep:
            return render(
                request,
                "partials/htmx_workspace.html",
                viewing_stage=0,
                error="Video not found.",
            )

    # Clear research pitch caches tied to deleted episodes so View Pitch / Approved state dies with them.
    signal_ids: list[str] = []
    for ep in list(state_manager.episodes.values()):
        if ep.catalog_id == catalog_id or ep.id == catalog_id:
            for sid in _signal_ids_for_episode(ep):
                if sid not in signal_ids:
                    signal_ids.append(sid)

    delete_manual_catalog_video(catalog_id)
    for ep_id, ep in list(state_manager.episodes.items()):
        if ep.catalog_id == catalog_id or ep.id == catalog_id:
            del state_manager.episodes[ep_id]
            if state_manager.active_episode_id == ep_id:
                state_manager.active_episode_id = None

    for sid in signal_ids:
        clear_pitch_for_signal(sid, user_id=user_id)

    if not state_manager.get_active_episode(user_id=user_id) and state_manager.episodes:
        # Prefer another episode owned by this user when possible.
        nxt = next(
            (
                e
                for e in state_manager.episodes.values()
                if e.user_id is None or can_access_episode(e.user_id, user_id)
            ),
            None,
        )
        state_manager.active_episode_id = nxt.id if nxt else next(iter(state_manager.episodes), None)
    state_manager.save()
    _ensure_episode(user_id=user_id)
    try:
        from app.infra.notifications import resolve_stale_notifications

        resolve_stale_notifications()
    except Exception:
        pass

    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=0,
        toast=f"Deleted '{title}'",
        toast_kind="ok",
    )


@router.post("/ui/queue/{item_id}/rename", response_class=HTMLResponse)
@router.post("/ui/catalog/{item_id}/rename", response_class=HTMLResponse)
def ui_rename_queue_video(request: Request, item_id: str, title: str = Form(...)):
    """Rename a queue item / episode from the Agent 0 table."""
    new_title = (title or "").strip()
    if not new_title:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=0,
            error="Title cannot be empty.",
        )

    # 1. Check if item_id is a direct episode
    ep = state_manager.episodes.get(item_id)
    if not ep:
        # Check if item_id matches an episode's catalog_id
        ep = next((e for e in state_manager.episodes.values() if e.catalog_id == item_id), None)

    if ep:
        rename_everywhere(ep, new_title)

    # 2. Also update in catalog if custom catalog item exists
    from app.core.catalog import _load_custom_catalog, _save_custom_catalog
    items = _load_custom_catalog()
    changed = False
    for it in items:
        if it.get("id") == item_id or (ep and it.get("id") == ep.catalog_id):
            it["title"] = ep.title if ep else new_title
            changed = True
            break
    if changed:
        _save_custom_catalog(items)

    state_manager.save()
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=0,
        toast=f"Renamed to '{new_title}'",
        toast_kind="ok",
    )


@router.post("/ui/queue/{item_id}/select", response_class=HTMLResponse)
@router.post("/ui/catalog/{item_id}/select", response_class=HTMLResponse)
def ui_select_queue_video(request: Request, item_id: str):
    """Row click: select only — stay on Studio queue, do not open/load stages."""
    user = get_current_user(request)
    user_id = user.id if user else None
    _select_queue_item(item_id, user_id=user_id)
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=0,
    )


@router.post("/ui/episodes/{episode_id}/select", response_class=HTMLResponse)
def ui_select_episode(request: Request, episode_id: str):
    """Select an existing episode in the Studio queue (no pipeline load)."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = state_manager.episodes.get(episode_id)
    if not ep or not can_access_episode(ep.user_id, user_id):
        raise HTTPException(status_code=404, detail="Episode not found")
    state_manager.set_active(episode_id)
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=0,
    )


@router.post("/ui/episodes/{episode_id}/research", response_class=HTMLResponse)
def ui_open_episode_research(request: Request, episode_id: str):
    """Work history Open → activate THIS episode and open its Trend Research page."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = state_manager.episodes.get(episode_id)
    if not ep or not can_access_episode(ep.user_id, user_id):
        raise HTTPException(status_code=404, detail="Episode not found")
    state_manager.set_active(episode_id)
    request.state.research_view = "today"
    _remember_studio_ui(ep, 0)
    response = render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=0,
        toast=f"Trend Research · {ep.title}",
        toast_kind="ok",
    )
    response.headers["HX-Push-Url"] = f"/trend-research?episode={ep.id}"
    return response


@router.post("/ui/catalog/{catalog_id}/research", response_class=HTMLResponse)
def ui_open_catalog_research(request: Request, catalog_id: str):
    """Work history Open for catalog-only rows → Trend Research for that item."""
    user = get_current_user(request)
    user_id = user.id if user else None
    item = get_catalog_item(catalog_id)
    if not item:
        raise HTTPException(status_code=404, detail="Video not found in catalog")
    ep = _activate_catalog_item(item, user_id=user_id)
    request.state.research_view = "today"
    _remember_studio_ui(ep, 0)
    response = render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=0,
        toast=f"Trend Research · {ep.title}",
        toast_kind="ok",
    )
    response.headers["HX-Push-Url"] = f"/trend-research?episode={ep.id}"
    return response


@router.post("/ui/episodes/{episode_id}/studio", response_class=HTMLResponse)
def ui_open_episode_in_studio(request: Request, episode_id: str):
    """Work history Open → resume at the episode's current status stage."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = state_manager.episodes.get(episode_id)
    if not ep or not can_access_episode(ep.user_id, user_id):
        raise HTTPException(status_code=404, detail="Episode not found")
    state_manager.set_active(episode_id)
    stage = _stage_for_selected_episode(ep)
    if stage <= 1:
        request.state.research_view = "today"
    _remember_studio_ui(ep, stage)
    status_label = _format_queue_status(ep)
    gate_label = {
        0: "Trend Research",
        1: "Approve Pitch",
        2: "Script",
        3: "Video",
        4: "Publish",
        5: "Seeding",
    }.get(stage, f"Stage {stage}")
    response = render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=stage,
        toast=f"{gate_label} · {status_label}",
        toast_kind="ok",
    )
    if stage == 0:
        response.headers["HX-Push-Url"] = f"/trend-research?episode={ep.id}"
    else:
        response.headers["HX-Push-Url"] = f"/studio?stage={stage}&episode={ep.id}"
    return response


@router.post("/ui/catalog/{catalog_id}/open", response_class=HTMLResponse)
@router.post("/ui/catalog/{catalog_id}/gate1", response_class=HTMLResponse)
def ui_open_catalog_video(request: Request, catalog_id: str):
    """Work history Open for catalog rows → current status stage."""
    user = get_current_user(request)
    user_id = user.id if user else None
    item = get_catalog_item(catalog_id)
    if not item:
        raise HTTPException(status_code=404, detail="Video not found in catalog")
    ep = _activate_catalog_item(item, user_id=user_id)
    stage = _stage_for_selected_episode(ep)
    if stage <= 1:
        request.state.research_view = "today"
    _remember_studio_ui(ep, stage)
    status_label = _format_queue_status(ep)
    gate_label = {
        0: "Trend Research",
        1: "Approve Pitch",
        2: "Script",
        3: "Video",
        4: "Publish",
        5: "Seeding",
    }.get(stage, f"Stage {stage}")
    response = render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=stage,
        toast=f"{gate_label} · {status_label}",
        toast_kind="ok",
    )
    if stage == 0:
        response.headers["HX-Push-Url"] = f"/trend-research?episode={ep.id}"
    else:
        response.headers["HX-Push-Url"] = f"/studio?stage={stage}&episode={ep.id}"
    return response


@router.post("/ui/episodes/{episode_id}/pitches", response_class=HTMLResponse)
def ui_open_episode_pitches(request: Request, episode_id: str):
    """Open pitch page directly for an episode (Stage 1 concept cards)."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = state_manager.episodes.get(episode_id)
    if not ep or not can_access_episode(ep.user_id, user_id):
        raise HTTPException(status_code=404, detail="Episode not found")
    state_manager.set_active(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    _remember_studio_ui(ep, 1)
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=1,
        toast=f"Pitches · {ep.title}",
        toast_kind="ok",
    )


@router.post("/ui/catalog/{catalog_id}/pitches", response_class=HTMLResponse)
def ui_open_catalog_pitches(request: Request, catalog_id: str):
    """Open pitch page directly for a catalog video (Stage 1 concept cards)."""
    ep = _activate_catalog_video(catalog_id)
    _remember_studio_ui(ep, 1)
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=1,
        toast=f"Pitches · {ep.title}",
        toast_kind="ok",
    )


@router.get("/ui/workspace", response_class=HTMLResponse)
def ui_workspace(request: Request, stage: Optional[int] = None, char: str = "gary"):
    return render(request, "partials/htmx_workspace.html", viewing_stage=stage, char_id=char)


@router.get("/ui/stage/{stage_num}", response_class=HTMLResponse)
def ui_stage(
    request: Request,
    stage_num: int,
    char: str = "gary",
    scene: Optional[int] = None,
    focus: Optional[str] = None,
    publish_tab: Optional[str] = None,
):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    if stage_num == 1 and _format_queue_status(ep) == "Waiting Pitch Approving":
        request.state.research_view = "today"
        stage_num = 0
    if scene is None and stage_num == 2 and getattr(ep, "studio_ui_scene", None):
        scene = int(ep.studio_ui_scene)
    focus_clean = str(focus or request.query_params.get("focus") or "").strip().lower()
    if focus_clean not in {"vidu", "vidu-prompt", "prompt"}:
        focus_clean = None
    else:
        focus_clean = "vidu"
    tab = _publish_tab_from_request(request, publish_tab)
    _remember_studio_ui(ep, stage_num, scene if stage_num == 2 else None)
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=stage_num,
        char_id=char,
        script_scene=scene,
        script_focus=focus_clean,
        publish_tab=tab,
    )


@router.get("/ui/script/scene/{scene_id}", response_class=HTMLResponse)
def ui_script_scene(request: Request, scene_id: int):
    """Gate 2: swap only the active scene panel + tab strip."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    _remember_studio_ui(ep, 2, scene_id)
    return render(
        request,
        "partials/script_scene_block.html",
        viewing_stage=2,
        script_scene=scene_id,
    )


@router.post("/ui/script/scene/{scene_id}/generate", response_class=HTMLResponse)
def ui_generate_script_scene_clip(
    request: Request,
    scene_id: int,
    source_prompt: str = Form(""),
):
    """Queue a single clip for the active script scene, then open Animation & Rendering."""
    from app.studio.worker import enqueue_background

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    if not ep.script or not (ep.script.get("scenes") or []):
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=2,
            script_scene=scene_id,
            error="No script loaded. Approve a pitch first.",
        )

    # Persist the textarea prompt first so this clip uses the latest screenplay text.
    prompt_text = (source_prompt or "").strip()
    if prompt_text:
        scenes = (ep.script or {}).get("scenes") or []
        scene = next((sc for sc in scenes if int(sc.get("scene_id", 0)) == scene_id), None)
        if scene is not None:
            from app.core.prompts import (
                build_scene_prompt,
                format_vidu_prompt,
                merge_dialogue_preserve_staging,
                parse_vidu_prompt_fields,
                prompt_char_count,
            )

            clean_prompt = format_vidu_prompt(prompt_text)
            scene["source_prompt"] = clean_prompt
            scene["vidu_prompt"] = clean_prompt
            fields = parse_vidu_prompt_fields(clean_prompt)
            previous_dialogue = list(scene.get("dialogue") or [])
            scene["dialogue"] = merge_dialogue_preserve_staging(
                list(fields.get("dialogue") or []),
                previous_dialogue,
            )
            scene["characters"] = list(fields.get("characters") or []) or [
                str(d.get("character") or "").lower()
                for d in scene["dialogue"]
                if d.get("character")
            ]
            if fields.get("scene_action"):
                scene["scene_action"] = fields["scene_action"]
            if fields.get("camera_cue"):
                scene["camera_cue"] = fields["camera_cue"]
            if fields.get("sfx"):
                scene["sfx"] = fields["sfx"]
            enriched = build_scene_prompt(scene, prefer_source=False)
            scene["source_prompt"] = enriched
            scene["vidu_prompt"] = enriched
            scene["vidu_prompt_chars"] = prompt_char_count(enriched)
            state_manager.save()

    try:
        # Unlock A2 before queueing so stepper / stage clamp both allow Video.
        from app.studio.worker import existing_scene_clip_path

        _unlock_video_stage(ep)
        state_manager.save_episode(ep.id)
        has_clip = bool(existing_scene_clip_path(ep, scene_id))
        job = enqueue_background(
            ep,
            scene_id,
            prefer_resume=not has_clip,
            force_new_vidu=has_clip,
        )
        if job.get("recovered_from_backup"):
            orchestrator.log(
                ep.id,
                f"Clip {scene_id} restored from caption backup · no Vidu credits used",
            )
        elif job.get("resume_task_id") and not has_clip:
            orchestrator.log(
                ep.id,
                f"Queued Clip {scene_id} resume · task={job.get('resume_task_id')} "
                f"(no new create credits)",
            )
        else:
            orchestrator.log(
                ep.id,
                f"Queued Clip {scene_id} from Scriptwriter · job={job.get('id')}",
            )
        state_manager.save()
    except ValueError as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=2,
            script_scene=scene_id,
            error=str(exc),
        )
    except Exception as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=2,
            script_scene=scene_id,
            error=str(exc),
        )

    _remember_studio_ui(ep, 3, scene_id, persist=True)
    response = render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        script_scene=scene_id,
        toast=f"Clip {scene_id} queued",
        toast_kind="ok",
    )
    response.headers["HX-Push-Url"] = f"/studio?stage=3&episode={ep.id}"
    return response


@router.post("/ui/script/scene/{scene_id}/save", response_class=HTMLResponse)
def ui_save_script_scene(
    request: Request,
    scene_id: int,
    source_prompt: str = Form(""),
):
    """Persist editable scene prompt (autosave or Save). Parses and synchronizes dialogue and directions."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    scenes = (ep.script or {}).get("scenes") or []
    scene = next((sc for sc in scenes if int(sc.get("scene_id", 0)) == scene_id), None)
    if not scene:
        return HTMLResponse('<span class="badge badge-warn">Clip not found</span>', status_code=404)

    from app.core.prompts import (
        build_scene_prompt,
        format_vidu_prompt,
        merge_dialogue_preserve_staging,
        parse_vidu_prompt_fields,
        prompt_char_count,
    )
    clean_prompt = format_vidu_prompt(source_prompt.strip())
    scene["source_prompt"] = clean_prompt
    scene["vidu_prompt"] = clean_prompt
    scene["vidu_prompt_chars"] = len(clean_prompt)

    # Top prompt drives speakers/lines; preserve voice/camera/gesture if prompt omitted them.
    fields = parse_vidu_prompt_fields(clean_prompt)
    previous_dialogue = list(scene.get("dialogue") or [])
    scene["dialogue"] = merge_dialogue_preserve_staging(
        list(fields.get("dialogue") or []),
        previous_dialogue,
    )
    scene["characters"] = list(fields.get("characters") or []) or [
        str(d.get("character") or "").lower()
        for d in scene["dialogue"]
        if d.get("character")
    ]
    if fields.get("scene_action"):
        scene["scene_action"] = fields["scene_action"]
    if fields.get("camera_cue"):
        scene["camera_cue"] = fields["camera_cue"]
    if fields.get("sfx"):
        scene["sfx"] = fields["sfx"]

    # Re-embed full staging into the Vidu prompt so cards + prompt stay aligned.
    enriched = build_scene_prompt(scene, prefer_source=False)
    scene["source_prompt"] = enriched
    scene["vidu_prompt"] = enriched
    scene["vidu_prompt_chars"] = prompt_char_count(enriched)

    # Keep flat dialogue_lines aligned for this scene.
    script = ep.script or {}
    sid = int(scene.get("scene_id") or scene_id)
    other_lines = [
        ln for ln in (script.get("dialogue_lines") or [])
        if int(ln.get("scene_id") or 0) != sid
    ]
    rebuilt = []
    for i, d in enumerate(scene.get("dialogue") or [], start=1):
        rebuilt.append(
            {
                "index": i,
                "line_id": f"scene{sid}_line_{i}",
                "scene_id": sid,
                "character": str(d.get("character") or "gary").lower(),
                "text": str(d.get("text") or "").strip(),
                "camera_cue": d.get("camera_cue") or "",
                "voice_tag": d.get("voice_tag") or "",
                "emotion": d.get("voice_tag") or "",
                "action": d.get("action") or "",
                "vidu_action": d.get("action") or "",
                "sfx": d.get("sfx") or "",
            }
        )
    merged = other_lines + rebuilt
    for i, ln in enumerate(merged, start=1):
        ln["index"] = i
        ln["line_id"] = ln.get("line_id") or f"line_{i}"
    script["dialogue_lines"] = merged
    ep.script = script

    fname = scene.get("source_prompt_file")
    if fname:
        path = prompt_file_path(str(fname))
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(clean_prompt)
            refresh_hoa_q4_prompt_episode()
        except OSError:
            pass

    if ep.catalog_id and str(ep.catalog_id).startswith("custom_"):
        update_custom_scene_prompt(str(ep.catalog_id), scene_id, clean_prompt)

    state_manager.save()
    orchestrator.log(ep.id, f"Script clip {scene_id} prompt updated ({len(clean_prompt)} chars).")

    hx_target = (request.headers.get("hx-target") or "").lstrip("#")
    if hx_target == "script-save-status":
        return HTMLResponse("Saved")

    return render(
        request,
        "partials/script_scene_block.html",
        viewing_stage=2,
        script_scene=scene_id,
        toast="Dialogue Review updated from Vidu prompt",
        toast_kind="ok",
    )


@router.get("/ui/character/{char_id}", response_class=HTMLResponse)
def ui_character(request: Request, char_id: str):
    return render(request, "partials/character_panel.html", viewing_stage=3, char_id=char_id)


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


@router.post("/ui/episode/reset", response_class=HTMLResponse)
def ui_reset_episode(request: Request):
    """Return to the video queue (stage 0)."""
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=0,
        toast="Back to video queue",
        toast_kind="ok",
    )


@router.post("/ui/concepts/refresh", response_class=HTMLResponse)
@router.post("/ui/scheduler/mock-run", response_class=HTMLResponse)
def ui_mock_scheduler_run(request: Request):
    """
    Manually triggers the Agent 0 daily ingest (06:00 EST job): scrape feeds only.
    Pitch cards are created later from selected Trend Research topics.
    """
    from app.trends.scheduler import run_daily_agent0_job
    from app.trends.research_ui import clear_raw_feed_cache

    request.state.research_view = "today"
    try:
        result = run_daily_agent0_job()
        clear_raw_feed_cache()
        raw_count = int(
            (result.get("meta") or {}).get("raw_count")
            or len(result.get("items") or [])
        )
        toast = f"Signals refreshed · {raw_count} raw hits · select 5 topics to create pitches"
        response = render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=0,
            toast=toast,
            toast_kind="ok",
        )
        response.headers["HX-Push-Url"] = "/trend-research"
        return response
    except Exception as exc:
        logger.exception("Mock scheduler raw ingest failed: %s", exc)
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=0,
            error=f"Mock scheduler error: {exc}",
        )


def _split_source_csv(raw: str) -> list[str]:
    return [part.strip() for part in (raw or "").split(",") if part.strip()]


def _apply_concept_edits(
    concept: Dict[str, Any],
    *,
    headline: str = "",
    episode_name: str = "",
    youth_sentiment_summary: str = "",
    comedy_angle: str = "",
    crash_out_angle: str = "",
    possible_storyline: str = "",
    proposed_merch_hook: str = "",
    merch_punchline: str = "",
    episode_potential: str = "",
    character_involvement: str = "",
    tone: str = "",
    conflict: str = "",
    synopsis: str = "",
    mainstream_sources: str = "",
    youth_sources: str = "",
    touch_sources: bool = False,
) -> Dict[str, Any]:
    updated = dict(concept or {})
    title = (episode_name or headline or "").strip()
    # Merch punchline stays identical to episode name.
    merch = title or (merch_punchline or proposed_merch_hook or "").strip()
    comedy = (comedy_angle or youth_sentiment_summary or "").strip()
    storyline = (possible_storyline or crash_out_angle or "").strip()
    potential = (episode_potential or "").strip()
    characters = (character_involvement or "").strip()
    tone_val = (tone or "").strip()
    conflict_val = (conflict or "").strip()
    synopsis_val = (synopsis or "").strip()

    updated["episode_name"] = title
    updated["headline"] = title
    updated["title"] = title
    updated["merch_punchline"] = merch
    updated["comedy_angle"] = comedy
    updated["possible_storyline"] = storyline
    updated["premise"] = synopsis_val or storyline
    updated["synopsis"] = synopsis_val or storyline
    updated["conflict"] = conflict_val or storyline
    updated["episode_potential"] = potential
    updated["character_involvement"] = characters
    updated["tone"] = tone_val
    # Drop legacy alias keys if present on edited cards.
    for legacy in (
        "proposed_merch_hook",
        "suggested_merch",
        "youth_sentiment_summary",
        "cultural_hook",
        "crash_out_angle",
    ):
        updated.pop(legacy, None)
    if touch_sources:
        mainstream = _split_source_csv(mainstream_sources)
        youth_list = _split_source_csv(youth_sources)
        updated["sources"] = {
            "mainstream": mainstream,
            "youth_social": youth_list,
        }
        updated["source_trends"] = (mainstream + youth_list)[:4]
    if title:
        updated["empty"] = False
    elif updated.get("manual"):
        updated["empty"] = True
    return updated


@router.post("/ui/concepts/{index}/update", response_class=HTMLResponse)
def ui_update_concept(
    request: Request,
    index: int,
    headline: str = Form(""),
    episode_name: str = Form(""),
    youth_sentiment_summary: str = Form(""),
    comedy_angle: str = Form(""),
    crash_out_angle: str = Form(""),
    possible_storyline: str = Form(""),
    proposed_merch_hook: str = Form(""),
    merch_punchline: str = Form(""),
    episode_potential: str = Form(""),
    character_involvement: str = Form(""),
    tone: str = Form(""),
    conflict: str = Form(""),
    synopsis: str = Form(""),
    mainstream_sources: str = Form(""),
    youth_sources: str = Form(""),
    action: str = Form("save"),
):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    # If Gateway 1 is already approved, lock pitches from edits
    if int(ep.current_gateway or 1) >= 2 or bool(ep.script):
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=1,
            error="Pitch already approved and locked.",
        )
    concepts = list(ep.available_concepts or [])
    if index < 0 or index >= len(concepts):
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=1,
            error="Invalid pitch card",
        )
    updated = _apply_concept_edits(
        concepts[index],
        headline=headline,
        episode_name=episode_name,
        youth_sentiment_summary=youth_sentiment_summary,
        comedy_angle=comedy_angle,
        crash_out_angle=crash_out_angle,
        possible_storyline=possible_storyline,
        proposed_merch_hook=proposed_merch_hook,
        merch_punchline=merch_punchline,
        episode_potential=episode_potential,
        character_involvement=character_involvement,
        tone=tone,
        conflict=conflict,
        synopsis=synopsis,
        mainstream_sources=mainstream_sources,
        youth_sources=youth_sources,
        touch_sources=False,
    )
    concepts[index] = updated
    ep.available_concepts = concepts

    # Persist primary manual card back into custom catalog.
    if ep.catalog_id and str(ep.catalog_id).startswith("custom_") and index == 0:
        update_catalog_concept(str(ep.catalog_id), updated)

    select = (action or "save").strip().lower() == "select"
    if select:
        if is_empty_concept(updated):
            return render(
                request,
                "partials/htmx_workspace.html",
                viewing_stage=1,
                error="Add a headline before selecting this card",
            )
        ep.selected_concept = updated
        if updated.get("script_key"):
            ep.script_key = str(updated["script_key"])
    elif ep.selected_concept:
        # Keep selected_concept in sync when editing the active card.
        same_id = ep.selected_concept.get("id") and ep.selected_concept.get("id") == updated.get("id")
        same_idx = _selected_concept_index(ep) == index
        if same_id or same_idx:
            ep.selected_concept = updated

    state_manager.save()
    # Inline card autosave: keep focus (no workspace remount). Select still reloads.
    if not select and (
        (request.headers.get("HX-Request") or "").lower() == "true"
        and "workspace" not in (request.headers.get("HX-Target") or "")
    ):
        return HTMLResponse("")
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=1,
        toast="Pitch selected" if select else "Pitch saved",
        toast_kind="ok",
    )


@router.post("/ui/concepts/select", response_class=HTMLResponse)
def ui_select_concept(request: Request, index: int = Form(...)):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    # If Gateway 1 is already approved, prevent selecting another pitch
    if int(ep.current_gateway or 1) >= 2 or bool(ep.script):
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=1,
            error="Pitch already approved and locked.",
        )
    concepts = ep.available_concepts or []
    if index < 0 or index >= len(concepts):
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=1,
            error="Invalid pitch selection",
        )
    chosen = concepts[index]
    if is_empty_concept(chosen):
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=1,
            error="Add a headline before selecting this card",
        )
    ep.selected_concept = chosen
    if chosen.get("script_key"):
        ep.script_key = str(chosen["script_key"])
    state_manager.save()
    return render(request, "partials/htmx_workspace.html", viewing_stage=1)


@router.post("/ui/gateway/1/approve", response_class=HTMLResponse)
def ui_approve_gateway_1(request: Request):
    """Approve Gate 1 pitch and generate the script in the background."""
    from app.studio.script_job import get_script_job, start_script_job
    from app.trends.schema import is_sensitive_pitch

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    selected = ep.selected_concept
    if not selected or is_empty_concept(selected):
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=1,
            error="Please select one of the pitches first before approving",
        )
    ep.selected_concept = selected

    running = get_script_job(user_id=user_id)
    if running.get("running"):
        response = render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=1,
            toast=running.get("message") or "Script already generating…",
            toast_kind="info",
        )
        response.headers["HX-Trigger"] = json.dumps(
            {
                "scriptGenerationStarted": {
                    "id": running.get("id") or "",
                    "already_running": True,
                    "episode_id": running.get("episode_id") or ep.id,
                    "message": running.get("message") or "Generating Script…",
                }
            }
        )
        return response

    try:
        if is_sensitive_pitch(selected):
            orchestrator.log(
                ep.id,
                f"SENSITIVE_REVIEW pitch approved by human: {selected.get('headline') or selected.get('title')}",
            )
        orchestrator.approve_gateway(ep.id, 1, {"selected_concept": selected})
        ep.script_key = selected.get("script_key") or ep.script_key or "hoa_violation"
        set_production_status(ep, "scripting")
        state_manager.save()
        pitch_label = str(selected.get("headline") or selected.get("title") or "").strip()
        job = start_script_job(
            episode_id=ep.id,
            concept=dict(selected),
            user_id=user_id,
            episode_name=pitch_label or ep.title,
        )
    except Exception as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=1,
            error=str(exc),
        )

    _remember_studio_ui(ep, 1, persist=False)
    state_manager.save()
    response = render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=1,
        toast=job.get("message") or "Generating Script…",
        toast_kind="info",
    )
    response.headers["HX-Trigger"] = json.dumps(
        {
            "scriptGenerationStarted": {
                "id": job.get("id") or "",
                "already_running": bool(job.get("already_running")),
                "episode_id": ep.id,
                "message": job.get("message") or "Generating Script…",
            }
        }
    )
    return response


@router.post("/ui/merch/update", response_class=HTMLResponse)
def ui_update_merch(request: Request, punchline: str = Form(...)):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    cleaned = " ".join(punchline.split())
    if cleaned:
        # Same limits as the script check run by Generate Video.
        if len(cleaned) < 5 or len(cleaned) > 60 or len(re.findall(r"[A-Za-z0-9']+", cleaned)) > 8:
            return render(
                request,
                "partials/htmx_workspace.html",
                viewing_stage=2,
                script_scene=getattr(ep, "studio_ui_scene", None),
                error="Merch punchline must be 5 to 60 characters and at most 8 words.",
            )
        ep.merch_punchline = cleaned
        if ep.script:
            ep.script["merch_punchline_trigger"] = cleaned
            ep.script["merch_punchline_edited"] = True
        state_manager.save()
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=2,
        script_scene=getattr(ep, "studio_ui_scene", None),
        toast="Merch line updated",
        toast_kind="ok",
    )


@router.post("/ui/gateway/2/approve", response_class=HTMLResponse)
def ui_approve_gateway_2(request: Request):
    """Approve script and enqueue missing scene renders (skip clips already on disk)."""
    from app.engines.factory import engine_display_name, video_engine_mode
    from app.studio.generation import invalidate_merged_master, sanitize_foreign_scene_media
    from app.studio.worker import enqueue_missing_scene_clips

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    queue_result: Dict[str, Any] = {"queued_count": 0, "skipped_count": 0}
    try:
        if not ep.script or not (ep.script.get("scenes") or []):
            raise HTTPException(status_code=400, detail="No script loaded. Approve a pitch first.")
        orchestrator.approve_gateway(ep.id, 2, {"script": ep.script})
        # Keep SCRIPT_APPROVED visible after Generate Video (do not overwrite with WAITING_GATEWAY_3).
        ep.status = "SCRIPT_APPROVED"
        ep.current_gateway = 3
        mode = video_engine_mode()
        ep.selected_engine = mode
        ep.native_audio_enabled = True
        ep.video_engine_used = engine_display_name()
        # Drop sibling/title-collision masters so Full episode stays Pending until
        # THIS episode's 5 clips finish and FFmpeg stitches them.
        scrub = sanitize_foreign_scene_media(ep)
        if scrub.get("changed") or ep.scenes_merged or ep.merged_video_url:
            invalidate_merged_master(ep, reason="Generate Video · clear foreign/stale master")
        state_manager.save()

        scenes = ep.script.get("scenes") or []
        orchestrator.log(
            ep.id,
            f"Gateway 2 approved · Generate Video via {engine_display_name()} "
            f"({len(scenes)} clip(s); skip existing clips)",
        )
        queue_result = enqueue_missing_scene_clips(ep)
        state_manager.save()
    except HTTPException as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=2,
            error=str(exc.detail),
        )
    except Exception as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=2,
            error=str(exc),
        )

    queued_n = int(queue_result.get("queued_count") or 0)
    skipped_n = int(queue_result.get("skipped_count") or 0)
    if queued_n and skipped_n:
        toast = f"Queued {queued_n} clip(s), skipped {skipped_n} already rendered"
    elif queued_n:
        toast = f"Rendering {queued_n} clip(s) in background"
    elif skipped_n:
        toast = f"All {skipped_n} clips already rendered — nothing queued"
    else:
        toast = "No clips to render"

    from app.studio import artwork_store

    if (artwork_store.get(ep.id) or {}).get("busy"):
        toast += " · creating the banner and poster"

    _remember_studio_ui(ep, 3, persist=False)
    state_manager.save()
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        toast=toast,
        toast_kind="ok",
    )


def _scene_card_or_none(ep: Episode, scene_id: int) -> Optional[Dict[str, Any]]:
    sid = int(scene_id)
    for card in _build_scene_cards(ep):
        if int(card.get("scene_id") or 0) == sid:
            return card
    return None


@router.get("/ui/video/scene-card/{scene_id}", response_class=HTMLResponse)
def ui_video_scene_card(request: Request, scene_id: int):
    """HTMX poll for one loading clip — leaves other players untouched."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    _remember_studio_ui(ep, 3, persist=False)
    card = _scene_card_or_none(ep, scene_id)
    if not card:
        raise HTTPException(status_code=404, detail=f"Clip {scene_id} not found")
    response = render(
        request,
        "partials/scene_video_card.html",
        viewing_stage=3,
        card=card,
    )
    # Nudge the master panel as soon as a clip leaves the loading state.
    if card and not card.get("is_loading") and card.get("has_video"):
        response.headers["HX-Trigger"] = json.dumps({"clipReady": {"scene_id": int(scene_id)}})
    return response


@router.get("/ui/video/master-panel", response_class=HTMLResponse)
def ui_video_master_panel(request: Request):
    """HTMX poll for the Full episode player while clips/merge finish."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    _remember_studio_ui(ep, 3, persist=False)
    # Kick merge off-request if all clips are ready but the master is still missing.
    try:
        from app.studio.worker import ensure_master_merged_async

        ensure_master_merged_async(ep)
    except Exception:
        pass
    response = render(
        request,
        "partials/master_video_panel.html",
        viewing_stage=3,
    )
    # Toast only when THIS episode's clips are all done and its own master exists.
    ctx_cards = _build_scene_cards(ep)
    clips_ready = bool(ctx_cards) and all(
        bool(c.get("has_video")) and not c.get("is_loading") and not c.get("is_failed")
        for c in ctx_cards
    )
    master = _resolve_master_video(ep) if clips_ready else {}
    if clips_ready and master.get("has_video") and master.get("playable_url"):
        # One-shot toast when the panel flips to Ready (client may ignore duplicates).
        response.headers["HX-Trigger"] = json.dumps(
            {
                "masterReady": {
                    "episode_id": ep.id,
                    "message": "Full episode ready",
                }
            }
        )
    return response


def _artwork_panel(request: Request, ep: Episode, notice: str = "") -> HTMLResponse:
    from app.studio import artwork, artwork_store

    row = artwork_store.get(ep.id) or {}
    items = []
    for kind, label in (("hero", "Hero banner"), ("poster", "Poster")):
        name = row.get(f"{kind}_file")
        items.append({"kind": kind, "label": label, "url": f"/api/v1/public/media/{name}" if name else ""})
    busy = bool(row.get("busy"))
    return templates.TemplateResponse(
        request,
        "partials/episode_artwork_panel.html",
        {
            "episode_id": ep.id,
            "items": items,
            "busy": busy,
            "has_images": all(item["url"] for item in items),
            "has_script": bool((ep.script or {}).get("scenes")) and artwork.enabled(),
            "error_message": row.get("error") if row.get("status") == "failed" else "",
            "notice": notice,
        },
    )


def _artwork_episode(request: Request, episode_id: str) -> Episode:
    """The episode a panel belongs to (record page), else the Studio's active one."""
    user = get_current_user(request)
    user_id = user.id if user else None
    if not episode_id:
        return _ensure_episode(user_id=user_id)
    ep = state_manager.episodes.get(episode_id)
    if not ep or not can_access_episode(ep.user_id, user_id):
        raise HTTPException(status_code=404, detail="Episode not found")
    return ep


@router.get("/ui/video/artwork-panel", response_class=HTMLResponse)
def ui_video_artwork_panel(request: Request, episode_id: str = ""):
    """Website hero banner and poster for review; polled while they are made."""
    return _artwork_panel(request, _artwork_episode(request, episode_id))


@router.post("/ui/video/artwork/{kind}", response_class=HTMLResponse)
def ui_video_artwork_regenerate(request: Request, kind: str, episode_id: str = ""):
    """Make (or remake) the hero banner or poster."""
    from app.studio import artwork

    if kind not in artwork.KINDS:
        raise HTTPException(status_code=404, detail="Unknown artwork")
    ep = _artwork_episode(request, episode_id)
    notice = ""
    if not artwork.generate(ep, [kind], force=True):
        if not artwork.api_key_for(ep):
            notice = "Add an OpenAI key in Settings to create images."
    return _artwork_panel(request, ep, notice)


@router.get("/ui/video/scene-grid", response_class=HTMLResponse)
def ui_video_scene_grid(request: Request):
    """Full clip grid (legacy / manual refresh). Prefer per-card polling while rendering."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    _remember_studio_ui(ep, 3, persist=False)
    return render(
        request,
        "partials/scene_videos_grid.html",
        viewing_stage=3,
    )


@router.get("/ui/video/render-status", response_class=HTMLResponse)
def ui_video_render_status(request: Request):
    """Legacy poll endpoint — returns the scene grid only."""
    return ui_video_scene_grid(request)


@router.post("/ui/video/generate-all", response_class=HTMLResponse)
def ui_generate_all_scenes(request: Request):
    from app.engines.factory import engine_display_name
    from app.studio.generation import invalidate_merged_master, sanitize_foreign_scene_media
    from app.studio.worker import enqueue_missing_scene_clips

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    scenes = (ep.script or {}).get("scenes") or []
    if not scenes:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            error="No script clips to render.",
        )
    scrub = sanitize_foreign_scene_media(ep)
    if scrub.get("changed") or ep.scenes_merged or ep.merged_video_url:
        invalidate_merged_master(ep, reason="Generate all · clear foreign/stale master")
    orchestrator.log(
        ep.id,
        f"Generate all · via {engine_display_name()} "
        f"({len(scenes)} clip(s); skip existing clips)",
    )
    result = enqueue_missing_scene_clips(ep)
    state_manager.save()
    queued = int(result.get("queued_count") or 0)
    skipped = int(result.get("skipped_count") or 0)
    if queued and skipped:
        toast = f"Queued {queued} clip(s), skipped {skipped} already rendered"
    elif queued:
        toast = f"Queued {queued} clip(s)"
    elif skipped:
        toast = f"All {skipped} clips already rendered — nothing queued"
    else:
        toast = "No clips to render"
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        toast=toast,
        toast_kind="ok",
    )


@router.post("/ui/video/generate-scene/{scene_id}", response_class=HTMLResponse)
def ui_generate_scene(request: Request, scene_id: int):
    """Queue one clip and swap only that card — other players keep playing."""
    from app.studio.worker import enqueue_background, existing_scene_clip_path

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    try:
        _unlock_video_stage(ep)
        state_manager.save_episode(ep.id)
        # If the clip is already on disk, this is an intentional paid re-render.
        # If missing (bak / lost file), resume/recover first — do not burn Vidu credits.
        has_clip = bool(existing_scene_clip_path(ep, scene_id))
        job = enqueue_background(
            ep,
            scene_id,
            prefer_resume=not has_clip,
            force_new_vidu=has_clip,
        )
        if job.get("recovered_from_backup"):
            orchestrator.log(
                ep.id,
                f"Clip {scene_id} restored from caption backup · no Vidu credits used",
            )
        elif job.get("resume_task_id") and not has_clip:
            orchestrator.log(
                ep.id,
                f"Queued Clip {scene_id} resume · task={job.get('resume_task_id')} "
                f"(no new create credits)",
            )
        else:
            orchestrator.log(
                ep.id,
                f"Queued Clip {scene_id} regenerate · job={job.get('id')}",
            )
        state_manager.save()
    except ValueError as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            error=str(exc),
        )
    except Exception as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            error=str(exc),
        )

    card = _scene_card_or_none(ep, scene_id)
    if not card:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            toast=f"Clip {scene_id} queued",
            toast_kind="ok",
        )
    # OOB toast so the single-card swap can still show feedback.
    return render(
        request,
        "partials/scene_video_card_with_toast.html",
        viewing_stage=3,
        card=card,
        toast=f"Clip {scene_id} queued",
        toast_kind="ok",
    )


@router.post("/ui/video/merge", response_class=HTMLResponse)
def ui_merge_scenes(request: Request):
    from app.main import merge_episode_scenes

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    try:
        merge_res = merge_episode_scenes(ep)
        if not merge_res.get("success"):
            raise HTTPException(status_code=500, detail=merge_res.get("error") or "Merge failed")
    except HTTPException as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            error=str(exc.detail),
        )
    except Exception as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            error=str(exc),
        )
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        toast="Master cut merged",
        toast_kind="ok",
    )


@router.post("/ui/video/lock-vidu", response_class=HTMLResponse)
def ui_lock_vidu(request: Request):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    ep.selected_engine = "vidu"
    ep.final_platform_decision = "vidu"
    state_manager.log_qa(ep.id, "Production platform locked: Vidu Q4 Preview API.")
    state_manager.save()
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        toast="Vidu confirmed",
        toast_kind="ok",
    )


@router.post("/ui/video/import", response_class=HTMLResponse)
async def ui_import_video(
    request: Request,
    file: UploadFile = File(...),
):
    from app.main import import_video_file

    try:
        await import_video_file(file=file, platform_source="Vidu Q4 Preview")
    except HTTPException as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            error=str(exc.detail),
        )
    except Exception as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            error=str(exc),
        )
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        toast="Video imported",
        toast_kind="ok",
    )


@router.post("/ui/gateway/3/approve", response_class=HTMLResponse)
def ui_approve_gateway_3(request: Request):
    """
    Gate 3: approve master video → stay in Studio for Publishing (Gate 4).
    Only Gate 5 moves the episode into Episode Management.
    """
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    try:
        # Never finalize / leave Studio while clips are still missing.
        if not _video_ready_for_review(ep):
            return render(
                request,
                "partials/htmx_workspace.html",
                viewing_stage=3,
                error="Finish generating all clips (and the merged episode) before approving video.",
            )
        orchestrator.approve_gateway(ep.id, 3, {"video_url": ep.video_url or ep.merged_video_url})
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
        ep.publish_approvals = _default_publish_approvals()
        ep.publish_results = {}
        # Stay in Studio — published library is Gate 5 only.
        set_production_status(ep, "review")
        ep.studio_ui_stage = 4
        state_manager.save()
    except Exception as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            error=str(exc),
        )
    _remember_studio_ui(ep, 4, persist=False)
    state_manager.save()
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=4,
        publish_tab="social",
        toast="Video approved · Publishing unlocked",
        toast_kind="ok",
    )


@router.post("/ui/publish/social", response_class=HTMLResponse)
async def ui_save_publish_social(request: Request):
    """Save edited YouTube / TikTok / Instagram copy from Gate 4."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    if not ep.social_posts:
        return JSONResponse({"ok": False, "error": "Publish package is not ready yet."}, status_code=400)
    form = await request.form()
    _apply_social_form(ep, form)
    state_manager.save()
    return JSONResponse({"ok": True})


@router.post("/ui/publish/approve/{channel}")
async def ui_approve_publish_channel(request: Request, channel: str):
    """Mark one social platform or Shopify listing as approved for Gate 4."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    key = str(channel or "").strip().lower()
    wants_json = _wants_json(request)
    if key not in PUBLISH_APPROVAL_KEYS:
        if wants_json:
            return JSONResponse({"ok": False, "error": "Unknown publish channel."}, status_code=400)
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            publish_tab=_publish_tab_from_request(request),
            error="Unknown publish channel.",
        )
    if not ep.social_posts:
        message = "Publish package is not ready yet. Approve the master video first."
        if wants_json:
            return JSONResponse({"ok": False, "error": message}, status_code=400)
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            publish_tab="shopify" if key == "shopify" else "social",
            error=message,
        )
    form = await request.form()
    _apply_social_form(ep, form)
    approvals = _ensure_publish_approvals(ep)
    approvals[key] = True
    ep.publish_approvals = approvals
    state_manager.save_episode(ep.id)
    orchestrator.log(ep.id, f"Gate 4 channel approved: {PUBLISH_CHANNEL_LABELS.get(key, key)}")
    label = PUBLISH_CHANNEL_LABELS.get(key, key)
    if wants_json:
        return JSONResponse(_publish_approval_payload(ep, f"{label} approved"))
    tab = "shopify" if key == "shopify" else "social"
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=4,
        publish_tab=tab,
        toast=f"{label} approved",
        toast_kind="ok",
    )


@router.post("/ui/publish/run/{channel}", response_class=HTMLResponse)
def ui_publish_single_channel(request: Request, channel: str):
    """Publish one approved Gate 4 channel (YouTube/TikTok live; IG/Shopify stub)."""
    from app.publish.service import publish_channel, publish_mode

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    key = str(channel or "").strip().lower()
    if key not in PUBLISH_APPROVAL_KEYS:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error="Unknown publish channel.",
        )
    if not ep.social_posts:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error="Publish package is not ready yet.",
        )
    approvals = _ensure_publish_approvals(ep)
    if not approvals.get(key):
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error=f"Approve {PUBLISH_CHANNEL_LABELS.get(key, key)} before publishing.",
        )
    if _channel_is_published(ep, key):
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            toast=f"{PUBLISH_CHANNEL_LABELS.get(key, key)} already published",
            toast_kind="info",
        )

    label = PUBLISH_CHANNEL_LABELS.get(key, key)
    try:
        result = publish_channel(ep, key)
    except Exception as exc:
        from urllib.parse import urlencode

        from app.publish.tiktok import TikTokReconnectRequired

        resumed = str(request.query_params.get("resumed") or "") == "1"
        if key == "tiktok" and isinstance(exc, TikTokReconnectRequired) and not resumed:
            logger.info("TikTok authorization needs renewal before publishing; starting reconnect")
            return_to = "/studio?" + urlencode(
                {
                    "stage": "4",
                    "episode": str(ep.id),
                    "tiktok_publish": "resume",
                }
            )
            oauth_url = "/oauth/tiktok/start?" + urlencode({"next": return_to})
            if request.headers.get("HX-Request") == "true":
                return HTMLResponse("", headers={"HX-Redirect": oauth_url})
            return RedirectResponse(oauth_url, status_code=303)

        logger.exception("Publish %s failed", key)
        results = _ensure_publish_results(ep)
        results[key] = {
            "status": "failed",
            "mode": publish_mode(),
            "message": str(exc),
            "published_at": None,
        }
        ep.publish_results = results
        state_manager.save()
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error=f"{label} publish failed: {exc}",
        )

    results = _ensure_publish_results(ep)
    results[key] = result
    ep.publish_results = results
    mode = str(result.get("mode") or publish_mode())
    orchestrator.log(ep.id, f"Gate 4 channel published ({mode}): {label}")
    state_manager.save()
    toast = str(result.get("message") or f"{label} published")
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=4,
        toast=toast,
        toast_kind="ok" if result.get("status") == "published" else "error",
    )


@router.post("/ui/publish/approve-social-all")
async def ui_approve_all_social_channels(request: Request):
    """Approve YouTube Shorts, TikTok, and Instagram Reels together."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    wants_json = _wants_json(request)
    if not ep.social_posts:
        message = "Publish package is not ready yet. Approve the master video first."
        if wants_json:
            return JSONResponse({"ok": False, "error": message}, status_code=400)
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error=message,
        )
    if int(getattr(ep, "current_gateway", 1) or 1) >= 5:
        if wants_json:
            return JSONResponse(_publish_approval_payload(ep, "Publish already authorized"))
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            toast="Publish already authorized",
            toast_kind="info",
        )
    form = await request.form()
    _apply_social_form(ep, form)
    approvals = _ensure_publish_approvals(ep)
    for key in SOCIAL_PUBLISH_KEYS:
        approvals[key] = True
    ep.publish_approvals = approvals
    state_manager.save_episode(ep.id)
    orchestrator.log(ep.id, "Gate 4 social channels approved (YouTube, TikTok, Instagram)")
    if wants_json:
        return JSONResponse(_publish_approval_payload(ep, "YouTube, TikTok & Instagram approved"))
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=4,
        toast="YouTube, TikTok & Instagram approved",
        toast_kind="ok",
    )


@router.post("/ui/publish/reset-social")
async def ui_reset_social_approvals(request: Request):
    """Clear YouTube, TikTok, and Instagram approvals so Gate 4 cards can be approved again."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    wants_json = _wants_json(request)
    if not ep.social_posts:
        message = "Publish package is not ready yet. Approve the master video first."
        if wants_json:
            return JSONResponse({"ok": False, "error": message}, status_code=400)
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error=message,
        )
    if int(getattr(ep, "current_gateway", 1) or 1) >= 5:
        message = "Publish is already authorized."
        if wants_json:
            return JSONResponse({"ok": False, "error": message}, status_code=400)
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            toast=message,
            toast_kind="info",
        )
    approvals = _ensure_publish_approvals(ep)
    for key in SOCIAL_PUBLISH_KEYS:
        approvals[key] = False
    ep.publish_approvals = approvals
    state_manager.save_episode(ep.id)
    orchestrator.log(ep.id, "Gate 4 social approvals reset")
    if wants_json:
        return JSONResponse(_publish_approval_payload(ep, "Social approvals reset"))
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=4,
        toast="Social approvals reset",
        toast_kind="info",
    )


@router.post("/ui/publish/run-social-all", response_class=HTMLResponse)
async def ui_publish_all_social_channels(request: Request):
    """Publish YouTube, TikTok, and Instagram, then sign off Gate 4."""
    from app.publish.service import publish_channel, publish_mode
    from app.publish.tiktok import TikTokReconnectRequired

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    if not ep.social_posts:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error="Publish package is not ready yet.",
        )
    if int(getattr(ep, "current_gateway", 1) or 1) >= 5:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            toast="Publish already authorized",
            toast_kind="info",
        )
    form = await request.form()
    _apply_social_form(ep, form)
    approvals = _ensure_publish_approvals(ep)
    if not _all_publish_channels_approved(ep):
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error="Approve YouTube, TikTok, and Instagram before publishing.",
        )
    state_manager.save()

    resumed = str(request.query_params.get("resumed") or "") == "1"
    for key in SOCIAL_PUBLISH_KEYS:
        if _channel_is_published(ep, key):
            continue
        label = PUBLISH_CHANNEL_LABELS.get(key, key)
        try:
            result = publish_channel(ep, key)
        except Exception as exc:
            if key == "tiktok" and isinstance(exc, TikTokReconnectRequired) and not resumed:
                logger.info("TikTok authorization needs renewal before publishing; starting reconnect")
                return_to = "/studio?" + urlencode(
                    {
                        "stage": "4",
                        "episode": str(ep.id),
                        "tiktok_publish": "resume",
                    }
                )
                oauth_url = "/oauth/tiktok/start?" + urlencode({"next": return_to})
                if request.headers.get("HX-Request") == "true":
                    return HTMLResponse("", headers={"HX-Redirect": oauth_url})
                return RedirectResponse(oauth_url, status_code=303)
            logger.exception("Publish %s failed", key)
            results = _ensure_publish_results(ep)
            results[key] = {
                "status": "failed",
                "mode": publish_mode(),
                "message": str(exc),
                "published_at": None,
            }
            ep.publish_results = results
            state_manager.save()
            return render(
                request,
                "partials/htmx_workspace.html",
                viewing_stage=4,
                error=f"{label} publish failed: {exc}",
            )
        results = _ensure_publish_results(ep)
        results[key] = result
        ep.publish_results = results
        mode = str(result.get("mode") or publish_mode())
        orchestrator.log(ep.id, f"Gate 4 channel published ({mode}): {label}")
        state_manager.save()

    if not _all_publish_channels_published(ep):
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error="YouTube, TikTok, and Instagram must publish before sign-off.",
        )
    try:
        _finalize_gateway_4(ep)
        state_manager.save()
    except Exception as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error=str(exc),
        )
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=4,
        toast="Published to YouTube, TikTok, and Instagram",
        toast_kind="ok",
    )


@router.post("/ui/publish/reset", response_class=HTMLResponse)
def ui_reset_publish_ui(request: Request):
    """TEMP: reset Gate 4 approvals so Publishing UI can be re-tested on one screen."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    ep.publish_approvals = _default_publish_approvals()
    ep.publish_results = {}
    # Roll Gate 4 authorize back if already signed off (keep package + seeding drafts).
    if int(getattr(ep, "current_gateway", 1) or 1) >= 5:
        ep.current_gateway = 4
        ep.status = "WAITING_GATEWAY_4"
    ep.studio_ui_stage = 4
    orchestrator.log(ep.id, "TEMP: Gate 4 publish UI reset for validation")
    state_manager.save()
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=4,
        toast="Publish UI reset",
        toast_kind="info",
    )


@router.post("/ui/publish/disconnect/{platform}", response_class=HTMLResponse)
def ui_publish_disconnect(request: Request, platform: str):
    """Clear YouTube / TikTok OAuth tokens so Gate 4 can Connect again with fresh scopes."""
    from app.auth.middleware import get_current_user
    from app.publish.tokens import clear_tiktok_tokens, clear_youtube_tokens

    key = str(platform or "").strip().lower()
    labels = {"youtube": "YouTube", "tiktok": "TikTok"}
    if key not in labels:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error="Unknown platform. Use youtube or tiktok.",
        )
    user = get_current_user(request)
    uid = user.id if user else None
    try:
        if key == "youtube":
            clear_youtube_tokens(user_id=uid)
        else:
            clear_tiktok_tokens(user_id=uid)
    except Exception as exc:
        logger.exception("Disconnect %s failed", key)
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            error=f"{labels[key]} disconnect failed: {exc}",
        )
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=4,
        toast=f"{labels[key]} disconnected — Connect again to authorize",
        toast_kind="info",
    )


@router.post("/ui/gateway/4/approve", response_class=HTMLResponse)
def ui_approve_gateway_4(request: Request):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    try:
        if not ep.social_posts:
            return render(
                request,
                "partials/htmx_workspace.html",
                viewing_stage=4,
                publish_tab=_publish_tab_from_request(request),
                error="Publish package missing. Approve the master video first.",
            )
        if not _all_publish_channels_published(ep):
            return render(
                request,
                "partials/htmx_workspace.html",
                viewing_stage=4,
                publish_tab=_publish_tab_from_request(request),
                error="Publish YouTube, TikTok, and Instagram before final sign-off.",
            )
        _finalize_gateway_4(ep)
        state_manager.save()
    except Exception as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=4,
            publish_tab=_publish_tab_from_request(request),
            error=str(exc),
        )
    # A4 remains disabled in the stepper — stay on Publishing with package authorized.
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=4,
        publish_tab=_publish_tab_from_request(request),
        toast="Publish complete",
        toast_kind="ok",
    )


@router.post("/ui/gateway/5/approve", response_class=HTMLResponse)
def ui_approve_gateway_5(request: Request):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    try:
        orchestrator.approve_gateway(ep.id, 5, {"seeding": ep.seeding_drafts})
        mark_episode_final(ep)
        state_manager.save()
    except Exception as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=5,
            error=str(exc),
        )
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=5,
        toast="Episode complete — moved to Episodes",
        toast_kind="ok",
    )


# ---------------------------------------------------------------------------
# Episodes dashboard + character library + production workflow
# ---------------------------------------------------------------------------


@router.get("/episodes", response_class=HTMLResponse)
def ui_episodes_page(request: Request):
    """Finished library only — in-progress work stays in Studio."""
    user = get_current_user(request)
    user_id = user.id if user else None
    _ensure_episode(user_id=user_id)
    try:
        from app.public_api.services import admin as website_admin

        web_records = website_admin.episode_records()
    except Exception:
        logger.exception("Website details are unavailable")
        web_records = None
    return templates.TemplateResponse(
        request,
        "episodes.html",
        _shell_context(
            request,
            "episodes",
            episodes=list_final_episodes_sorted(user_id=user_id),
            active_id=state_manager.active_episode_id,
            web_records=web_records,
        ),
    )


@router.get("/episodes/{episode_id}", response_class=HTMLResponse)
def ui_episode_record(
    request: Request, episode_id: str, toast: Optional[str] = None, toast_kind: str = "info"
):
    """Record view (video archive and website details) — does not open Studio."""
    from app.studio.generation import is_final_episode

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = state_manager.episodes.get(episode_id)
    if not ep or not can_access_episode(ep.user_id, user_id):
        raise HTTPException(status_code=404, detail="Episode not found")
    if not is_final_episode(ep):
        # In-progress shows belong in Studio, not the records library.
        stage = int(getattr(ep, "studio_ui_stage", None) or 3)
        if stage < 2 and ep.script:
            stage = 2
        if stage < 3 and _video_pipeline_unlocked(ep):
            stage = 3
        return RedirectResponse(
            url=f"/studio?stage={stage}&episode={ep.id}",
            status_code=303,
        )

    # Published-but-incomplete (legacy bug) → send back to Studio Animation.
    if _attach_local_renders(ep) or _hydrate_renders_from_siblings(ep):
        state_manager.save_episode(ep.id)
    if not _video_ready_for_review(ep):
        set_production_status(ep, "generating")
        ep.status = "SCRIPT_APPROVED"
        ep.current_gateway = 3
        ep.studio_ui_stage = 3
        state_manager.set_active(ep.id)
        state_manager.save()
        return RedirectResponse(
            url=f"/studio?stage=3&episode={ep.id}",
            status_code=303,
        )

    try:
        from app.public_api.services import admin as website_admin

        web_form = website_admin.episode_form(ep)
    except Exception:
        logger.exception("Website details are unavailable")
        web_form = None
    return templates.TemplateResponse(
        request,
        "episode_record.html",
        _shell_context(
            request,
            "episodes",
            ep=ep,
            scene_cards=_build_scene_cards(ep),
            master_video=_resolve_master_video(ep) or {"has_video": False, "playable_url": None, "merged": False},
            web_form=web_form,
            toast=toast,
            toast_kind=toast_kind or "info",
        ),
    )


@router.post("/ui/episodes/create", response_class=HTMLResponse)
def ui_episodes_create(request: Request, title: str = Form("New Episode")):
    from app.engines.factory import video_engine_mode

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = state_manager.create_episode(
        title=(title or "New Episode").strip() or "New Episode",
        engine=video_engine_mode(),
        user_id=user_id,
    )
    ep.available_concepts = trend_ingest_agent.fetch_trending_concepts()
    state_manager.save()
    orchestrator.log(ep.id, f"Created episode #{ep.episode_number}: {ep.title}")
    return RedirectResponse(url="/trend-research", status_code=303)


@router.post("/ui/episodes/{episode_id}/open", response_class=HTMLResponse)
def ui_episodes_open(request: Request, episode_id: str):
    """Legacy POST open → record page (not Studio)."""
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = state_manager.episodes.get(episode_id)
    if not ep or not can_access_episode(ep.user_id, user_id):
        raise HTTPException(status_code=404, detail="Episode not found")
    return RedirectResponse(url=f"/episodes/{episode_id}", status_code=303)


@router.post("/ui/episodes/{episode_id}/duplicate", response_class=HTMLResponse)
def ui_episodes_duplicate(request: Request, episode_id: str):
    user = get_current_user(request)
    user_id = user.id if user else None
    clone = state_manager.duplicate_episode(episode_id, user_id=user_id)
    if not clone:
        raise HTTPException(status_code=404, detail="Episode not found")
    orchestrator.log(clone.id, f"Duplicated from {episode_id} → #{clone.episode_number}")
    return RedirectResponse(url="/episodes", status_code=303)


@router.post("/ui/episodes/{episode_id}/rename", response_class=HTMLResponse)
def ui_episodes_rename(request: Request, episode_id: str, title: str = Form(...)):
    from app.studio.generation import is_final_episode

    ep = state_manager.episodes.get(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    rename_everywhere(ep, title)
    # Studio renames stay in Studio; published records return to the library view.
    if is_final_episode(ep):
        return RedirectResponse(url=f"/episodes/{episode_id}", status_code=303)
    stage = getattr(ep, "studio_ui_stage", None)
    if stage is None:
        stage = 0
    return RedirectResponse(url=f"/studio?stage={int(stage)}", status_code=303)


@router.post("/ui/episodes/{episode_id}/autosave", response_class=HTMLResponse)
def ui_episodes_autosave(
    request: Request,
    episode_id: str,
    title: Optional[str] = Form(None),
):
    ep = state_manager.episodes.get(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found")
    if title is not None and title.strip():
        ep.title = title.strip()
    state_manager.save_episode(episode_id)
    return HTMLResponse('<span class="autosave-ok">Saved</span>')


@router.post("/ui/production/status", response_class=HTMLResponse)
def ui_production_status(request: Request, status: str = Form(...)):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    try:
        set_production_status(ep, status)
        state_manager.save()
    except ValueError as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=0,
            error=str(exc),
        )
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=0,
        toast=f"Status → {status}",
        toast_kind="ok",
    )


@router.post("/ui/production/note", response_class=HTMLResponse)
def ui_production_note(
    request: Request,
    note: str = Form(...),
):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    add_revision_note(ep, note, author="")
    state_manager.save()
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=0,
        toast="Note saved",
        toast_kind="ok",
    )


@router.post("/ui/script/version", response_class=HTMLResponse)
def ui_script_version(request: Request, label: str = Form("")):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    scene = getattr(ep, "studio_ui_scene", None)
    try:
        save_script_version(ep, label=label)
        state_manager.save()
    except ValueError as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=2,
            script_scene=scene,
            error=str(exc),
        )
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=2,
        script_scene=scene,
        toast="Script version saved",
        toast_kind="ok",
    )


@router.post("/ui/jobs/{job_id}/retry", response_class=HTMLResponse)
def ui_job_retry(request: Request, job_id: str):
    from app.main import generate_single_scene

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    job = find_job(ep, job_id)
    if not job:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            error="Job not found",
        )
    if job.get("status") not in {"failed", "completed"}:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            error="Only failed/completed jobs can be retried",
        )
    # Clear in-flight lock by marking old job failed-done, then re-run scene.
    update_job(ep, job_id, status="failed", error="superseded by retry")
    state_manager.save()
    scene_id = int(job.get("scene_id") or 1)
    try:
        generate_single_scene({"scene_id": scene_id})
    except HTTPException as exc:
        return render(
            request,
            "partials/htmx_workspace.html",
            viewing_stage=3,
            error=str(exc.detail),
        )
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        toast=f"Retried clip {scene_id}",
        toast_kind="ok",
    )


@router.get("/characters", response_class=HTMLResponse)
def ui_characters_page(
    request: Request,
    char_id: str = "gary",
    toast: Optional[str] = None,
    toast_kind: str = "info",
):
    from app.studio import character_display

    cid = (char_id or "gary").lower()
    active = get_character(cid)
    user = get_current_user(request)
    try:
        from app.public_api.services import admin as website_admin

        website = website_admin.character_page(
            active["id"], list_final_episodes_sorted(user_id=user.id if user else None)
        )
    except Exception:
        logger.exception("Website details are unavailable")
        website = {"web_profile": None}
    return templates.TemplateResponse(
        request,
        "characters.html",
        _shell_context(
            request,
            "characters",
            characters=[character_display.with_display(c) for c in list_characters()],
            active=character_display.with_display(active),
            library_characters=list_characters(),
            height_ref=height_ref_status(),
            toast=toast,
            toast_kind=toast_kind or "info",
            bio_max_chars=BIO_MAX_CHARS,
            **website,
        ),
    )


def _character_dynamics(form: Any) -> List[Dict[str, str]]:
    return [
        {"title": title, "accent": accent, "body": body}
        for title, accent, body in zip(
            form.getlist("dynamic_title"), form.getlist("dynamic_accent"), form.getlist("dynamic_body")
        )
    ]


def _save_character_website(char_id: str, form: Any) -> None:
    from app.public_api.services import admin as website_admin

    website_admin.save_character_page(char_id, dict(form), _character_dynamics(form))


@router.post("/ui/characters/{char_id}/website", response_class=HTMLResponse)
async def ui_characters_website(request: Request, char_id: str):
    """Save the text of a character's page on the public website."""
    cid = (char_id or "").lower()
    if not get_current_user(request) or not any(c["id"] == cid for c in list_characters()):
        raise HTTPException(status_code=404, detail="Character not found")
    form = await request.form()
    note, kind = "Character saved", "ok"
    try:
        _save_character_website(cid, form)
    except ValueError as exc:
        note, kind = str(exc), "error"
    query = urlencode({"char_id": cid, "toast": note, "toast_kind": kind})
    return RedirectResponse(url=f"/characters?{query}", status_code=303)


@router.post("/ui/characters/height-ref", response_class=HTMLResponse)
async def ui_characters_height_ref(
    request: Request,
    image: UploadFile = File(...),
    char_id: str = Form("gary"),
):
    """Replace the cast height comparison chart used as a Vidu scale-only ref."""
    import tempfile
    from urllib.parse import quote

    suffix = os.path.splitext(image.filename or "")[1] or ".png"
    raw = await image.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty image file")
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(raw)
        tmp_path = tmp.name
    try:
        meta = save_height_ref_image(tmp_path)
        note = meta.get("message") or "Height reference saved."
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
    cid = (char_id or "gary").lower().strip() or "gary"
    return RedirectResponse(
        url=f"/characters?char_id={cid}&toast={quote(note)}&toast_kind=ok",
        status_code=303,
    )


@router.post("/ui/characters/new", response_class=HTMLResponse)
async def ui_characters_create(
    request: Request,
    name: str = Form(...),
    role: str = Form(""),
    archetype: str = Form(""),
    description: str = Form(""),
    personality: str = Form(""),
    visual_prompt: str = Form(""),
    voice_tone: str = Form(""),
    voice_speed: str = Form("1.00"),
    voice_pitch: str = Form("medium"),
    voice_delivery: str = Form(""),
    image: UploadFile = File(...),
    audio: UploadFile = File(...),
):
    try:
        if not image or not image.filename:
            raise ValueError("Reference portrait image is mandatory.")
        if not audio or not audio.filename:
            raise ValueError("Voice audio sample is mandatory.")
        if len((description or "").strip()) > BIO_MAX_CHARS:
            raise ValueError(f"Keep the bio to {BIO_MAX_CHARS} characters or fewer.")

        raw_img = await image.read()
        if not raw_img:
            raise ValueError("Uploaded image file is empty.")
        raw_aud = await audio.read()
        if not raw_aud:
            raise ValueError("Uploaded audio file is empty.")

        new_char = create_character(
            name=name,
            role=role,
            archetype=archetype,
            description=description,
            personality=personality,
            visual_prompt=visual_prompt,
            voice_tone=voice_tone,
            voice_speed=voice_speed,
            voice_pitch=voice_pitch,
            voice_delivery=voice_delivery,
        )
        cid = new_char["id"]
        try:
            from app.public_api.services import admin as website_admin

            website_admin.save_character_page(
                cid,
                {"bio": description, "is_visible": False, "stress_level": 50, "stress_accent": "pink"},
                [],
            )
        except Exception:
            logger.exception("Website text for new character %s was not saved", cid)

        import tempfile
        ext_img = os.path.splitext(image.filename)[1] or ".png"
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext_img) as tf:
            tf.write(raw_img)
            tmp_img = tf.name
        try:
            save_character_image(cid, tmp_img, ext=ext_img)
        finally:
            if os.path.exists(tmp_img):
                os.remove(tmp_img)

        ext_aud = os.path.splitext(audio.filename)[1] or ".mp3"
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext_aud) as tf:
            tf.write(raw_aud)
            tmp_aud = tf.name
        try:
            save_character_audio(cid, tmp_aud, ext=ext_aud)
        finally:
            if os.path.exists(tmp_aud):
                os.remove(tmp_aud)

        return RedirectResponse(url=f"/characters?char_id={cid}", status_code=303)
    except Exception as exc:
        logger.exception("Failed to create character: %s", exc)
        from app.studio import character_display

        return templates.TemplateResponse(
            request,
            "characters.html",
            _shell_context(
                request,
                "characters",
                characters=[character_display.with_display(c) for c in list_characters()],
                active=character_display.with_display(get_character("gary")),
                library_characters=list_characters(),
                height_ref=height_ref_status(),
                toast=f"{exc}",
                toast_kind="error",
                bio_max_chars=BIO_MAX_CHARS,
            ),
        )


@router.post("/ui/characters/{char_id}/delete", response_class=HTMLResponse)
def ui_characters_delete(request: Request, char_id: str):
    cid = (char_id or "").lower()
    delete_character(cid)
    remaining = list_characters()
    target_id = remaining[0]["id"] if remaining else "gary"
    return RedirectResponse(url=f"/characters?char_id={target_id}", status_code=303)


@router.post("/ui/characters/{char_id}/save", response_class=HTMLResponse)
async def ui_characters_save(request: Request, char_id: str):
    form = await request.form()
    personality = str(form.get("personality") or "")
    voice_tone = str(form.get("voice_tone") or "")
    note, kind = "Character saved", "ok"
    try:
        bio = str(form.get("bio") or "").strip()
        if len(bio) > BIO_MAX_CHARS:
            raise ValueError(f"Keep the bio to {BIO_MAX_CHARS} characters or fewer.")
        update_character(
            char_id,
            {
                "name": str(form.get("name") or ""),
                "role": str(form.get("role") or ""),
                "archetype": str(form.get("archetype") or ""),
                "personality": personality,
                "behavior": personality,
                "inner_conflict": str(form.get("inner_conflict") or ""),
                "visible_traits": str(form.get("visible_traits") or ""),
                "tone": voice_tone,
                "pacing": str(form.get("pacing") or ""),
                "voice": {
                    "tone": voice_tone,
                    "speed": format_speed_hint(str(form.get("voice_speed") or "")),
                    "pitch": normalize_pitch_hint(str(form.get("voice_pitch") or "")),
                    "delivery": str(form.get("voice_delivery") or ""),
                },
            },
        )
        _save_character_website(char_id, form)
    except ValueError as exc:
        note, kind = str(exc), "error"
    query = urlencode({"char_id": char_id, "toast": note, "toast_kind": kind})
    return RedirectResponse(url=f"/characters?{query}", status_code=303)


@router.post("/ui/characters/{char_id}/image", response_class=HTMLResponse)
async def ui_characters_image(
    request: Request,
    char_id: str,
    image: UploadFile = File(...),
):
    import tempfile
    from urllib.parse import quote

    suffix = os.path.splitext(image.filename or "")[1] or ".png"
    raw = await image.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty image file")
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(raw)
        tmp_path = tmp.name
    try:
        save_character_image(char_id, tmp_path, ext=suffix)
        note = ((get_character(char_id).get("image_meta") or {}).get("note") or "Portrait saved as Vidu-ready PNG.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
    return RedirectResponse(
        url=f"/characters?char_id={char_id}&toast={quote(note)}&toast_kind=ok",
        status_code=303,
    )


@router.post("/ui/characters/{char_id}/audio", response_class=HTMLResponse)
async def ui_characters_audio(
    request: Request,
    char_id: str,
    audio: UploadFile = File(...),
):
    import tempfile
    from urllib.parse import quote

    suffix = os.path.splitext(audio.filename or "")[1] or ".mp3"
    raw = await audio.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty audio file")
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(raw)
        tmp_path = tmp.name
    try:
        save_character_audio(char_id, tmp_path, ext=suffix)
        note = (
            ((get_character(char_id).get("voice") or {}).get("sample_note"))
            or "Voice saved as Vidu-ready MP3 (~8s)."
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
    return RedirectResponse(
        url=f"/characters?char_id={char_id}&toast={quote(note)}&toast_kind=ok",
        status_code=303,
    )


# ---------------------------------------------------------------------------
# Script versions, dialogue edit, templates, history restore, export, audio, QA
# ---------------------------------------------------------------------------


@router.post("/ui/script/version/{version_id}/restore", response_class=HTMLResponse)
def ui_script_version_restore(request: Request, version_id: str):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    try:
        restore_script_version(ep, version_id)
        state_manager.save()
    except ValueError as exc:
        return render(request, "partials/htmx_workspace.html", viewing_stage=2, error=str(exc))
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=2,
        toast="Script version restored",
        toast_kind="ok",
    )


@router.post("/ui/script/scene/{scene_id}/line/{line_index}", response_class=HTMLResponse)
def ui_script_line_save(
    request: Request,
    scene_id: int,
    line_index: int,
    text: str = Form(""),
    time_start: float = Form(0),
    time_end: float = Form(0),
    character: str = Form("gary"),
    voice_tag: str = Form(""),
    camera_cue: str = Form(""),
    action: str = Form(""),
    sfx: str = Form(""),
):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    scenes = (ep.script or {}).get("scenes") or []
    scene = next((sc for sc in scenes if int(sc.get("scene_id", 0)) == scene_id), None)
    if not scene:
        return render(request, "partials/htmx_workspace.html", viewing_stage=2, error="Clip not found")
    lines = list(scene.get("dialogue") or [])
    if line_index < 0 or line_index >= len(lines):
        return render(request, "partials/htmx_workspace.html", viewing_stage=2, error="Line not found")
    lines[line_index]["text"] = text.strip()
    if voice_tag:
        lines[line_index]["voice_tag"] = voice_tag.strip()
    if camera_cue:
        lines[line_index]["camera_cue"] = camera_cue.strip()
    if action:
        lines[line_index]["action"] = action.strip()
    if sfx:
        lines[line_index]["sfx"] = sfx.strip()
    lines[line_index]["character"] = (character or "gary").lower().strip()
    scene["dialogue"] = lines

    # Rebuild Vidu prompt from structured dialogue (keep Name + voice bindings).
    from app.core.prompts import build_scene_prompt, prompt_char_count
    new_prompt = build_scene_prompt(scene, prefer_source=False)
    scene["source_prompt"] = new_prompt
    scene["vidu_prompt"] = new_prompt
    scene["vidu_prompt_chars"] = prompt_char_count(new_prompt)

    state_manager.save()
    return render(
        request,
        "partials/script_scene_block.html",
        viewing_stage=2,
        script_scene=scene_id,
        toast="Dialogue line updated & prompt synced",
        toast_kind="ok",
    )


@router.post("/ui/templates/apply", response_class=HTMLResponse)
def ui_templates_apply(
    request: Request,
    template_id: str = Form(...),
    scene_id: int = Form(1),
    characters: str = Form("gary,linda,chris,chloe"),
):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    cast = [c.strip().lower() for c in characters.split(",") if c.strip()]
    scenes = (ep.script or {}).get("scenes") or []
    scene = next((sc for sc in scenes if int(sc.get("scene_id", 0)) == int(scene_id)), None)
    dialogue = (scene or {}).get("dialogue") or []
    prompt = combine_prompt(template_id=template_id, character_ids=cast, dialogue_lines=dialogue)
    if scene is not None:
        scene["source_prompt"] = prompt
        scene["vidu_prompt"] = prompt
        state_manager.save()
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=2,
        script_scene=int(scene_id),
        toast="Template applied to clip prompt",
        toast_kind="ok",
    )


@router.post("/ui/templates/save", response_class=HTMLResponse)
def ui_templates_save(
    request: Request,
    template_id: str = Form(""),
    name: str = Form(""),
    scene_type: str = Form("general"),
    camera: str = Form(""),
    scene_instructions: str = Form(""),
    dialogue_hint: str = Form(""),
):
    upsert_template(
        {
            "id": template_id or None,
            "name": name,
            "scene_type": scene_type,
            "camera": camera,
            "scene_instructions": scene_instructions,
            "dialogue_hint": dialogue_hint,
        }
    )
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=2,
        toast="Template saved",
        toast_kind="ok",
    )


@router.post("/ui/clips/{scene_id}/restore/{version}", response_class=HTMLResponse)
def ui_clip_restore(request: Request, scene_id: int, version: int):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    try:
        restore_clip_version(ep, scene_id, version)
        state_manager.save()
    except ValueError as exc:
        return render(request, "partials/htmx_workspace.html", viewing_stage=3, error=str(exc))
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        toast=f"Restored clip {scene_id} v{version}",
        toast_kind="ok",
    )


@router.post("/ui/jobs/enqueue/{scene_id}", response_class=HTMLResponse)
def ui_jobs_enqueue(request: Request, scene_id: int):
    from app.studio.worker import existing_scene_clip_path

    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    try:
        has_clip = bool(existing_scene_clip_path(ep, scene_id))
        enqueue_background(
            ep,
            scene_id,
            prefer_resume=not has_clip,
            force_new_vidu=has_clip,
        )
    except ValueError as exc:
        return render(request, "partials/htmx_workspace.html", viewing_stage=3, error=str(exc))
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        toast=f"Clip {scene_id} queued in background",
        toast_kind="ok",
    )


@router.post("/ui/notifications/read", response_class=HTMLResponse)
def ui_notifications_read(request: Request):
    mark_notifications_read()
    return render(request, "partials/htmx_workspace.html", viewing_stage=3, toast="Notifications cleared")


@router.post("/ui/export/zip", response_class=HTMLResponse)
def ui_export_zip(request: Request):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    res = export_episode_zip(ep)
    if not res.get("success"):
        return render(request, "partials/htmx_workspace.html", viewing_stage=3, error=res.get("error"))
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        toast=f"Zip ready: {res.get('url')}",
        toast_kind="ok",
    )


@router.post("/ui/export/16x9", response_class=HTMLResponse)
def ui_export_16x9(request: Request):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    res = export_16x9_letterbox(ep)
    if not res.get("success"):
        return render(request, "partials/htmx_workspace.html", viewing_stage=3, error=res.get("error"))
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        toast="16:9 export ready",
        toast_kind="ok",
    )


@router.post("/ui/audio/timing/sync", response_class=HTMLResponse)
def ui_audio_timing_sync(request: Request):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    sync_dialogue_timing_from_script(ep)
    state_manager.save()
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=2,
        toast="Dialogue timing synced for Vidu prompts",
        toast_kind="ok",
    )


@router.post("/ui/audio/timing/{row_id}", response_class=HTMLResponse)
def ui_audio_timing_row(
    request: Request,
    row_id: str,
    time_start: float = Form(0),
    time_end: float = Form(0),
    pause_after_sec: float = Form(0.15),
    speed: str = Form("1.0x"),
    text: str = Form(""),
):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    row = update_dialogue_timing_row(
        ep,
        row_id,
        {
            "time_start": time_start,
            "time_end": time_end,
            "pause_after_sec": pause_after_sec,
            "speed": speed,
            "text": text,
        },
    )
    if not row:
        return render(request, "partials/htmx_workspace.html", viewing_stage=2, error="Timing row not found")
    state_manager.save()
    return render(request, "partials/htmx_workspace.html", viewing_stage=2, toast="Timing updated", toast_kind="ok")


@router.post("/ui/qa/{scene_id}", response_class=HTMLResponse)
def ui_qa_update(
    request: Request,
    scene_id: int,
    section: str = Form(...),
    check_id: str = Form(...),
    passed: str = Form("true"),
    note: str = Form(""),
):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    flag = None if passed == "pending" else (passed.lower() == "true")
    update_qa(ep, scene_id, section=section, check_id=check_id, passed=flag, note=note)
    state_manager.save()
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        script_scene=scene_id,
        toast="QA updated",
        toast_kind="ok",
    )


@router.post("/ui/continuity/{scene_id}/extract", response_class=HTMLResponse)
def ui_continuity_extract(request: Request, scene_id: int):
    user = get_current_user(request)
    user_id = user.id if user else None
    ep = _ensure_episode(user_id=user_id)
    res = extract_last_frame(ep, scene_id)
    if not res.get("success"):
        return render(request, "partials/htmx_workspace.html", viewing_stage=3, error=res.get("error"))
    state_manager.save()
    return render(
        request,
        "partials/htmx_workspace.html",
        viewing_stage=3,
        toast=f"Last frame saved for clip {scene_id}",
        toast_kind="ok",
    )

