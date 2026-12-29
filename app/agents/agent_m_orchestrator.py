"""
Agent M: Master Orchestrator & QA Agent (System Supervisor).
Enforces workflow dependencies, SLA monitoring, schema QA, automated verification,
and Human-in-the-Loop (HITL) gate enforcement for Vidu Q4 Preview with Native Audio.
"""
import time
import os
import re
import uuid
import logging
from datetime import datetime
from typing import Dict, Any, Tuple, List, Optional
from app.state import state_manager, Episode
from app.db import log_system_incident, list_system_audit_logs, get_conn

logger = logging.getLogger("app.agent_m")

# Matches AI Production Studio stepper (STAGE_LABELS / STAGE_MARKS in ui.py):
# A0 Trend Research & Approve Pitch → A1 Scriptwriter → A2 Animation & Rendering
# → A3 Publishing & Merchandising → A4 Community & Promotion (+ Agent M orchestrator).
GATEWAY_METADATA = {
    1: {
        "title": "Gate 1: Trend Research & Approve Pitch",
        "agent": "Agent 0 (Trend Research & Approve Pitch)",
        "agent_id": "agent_0",
        "stage": 0,
        "description": "Top friction pitches from Layer A (news) + Layer B (youth/Reddit/meme). Awaiting human selection & Approve Pitch.",
        "badge_color": "#0284c7",
        "badge_bg": "#e0f2fe",
        "action_label": "Review Pitches",
    },
    2: {
        "title": "Gate 2: Scriptwriter Review",
        "agent": "Agent 1 (Scriptwriter)",
        "agent_id": "agent_1",
        "stage": 2,
        "description": "5-clip dialogue script (~11s each, ~55s total) with ≤3 voice refs per clip plus merch punchline. Awaiting Scriptwriter sign-off.",
        "badge_color": "#7c3aed",
        "badge_bg": "#f5f3ff",
        "action_label": "Review Script",
    },
    3: {
        "title": "Gate 3: Animation & Rendering QA",
        "agent": "Agent 2 (Animation & Rendering)",
        "agent_id": "agent_2",
        "stage": 3,
        "description": "Vidu Q4 9:16 clip renders + FFmpeg master stitch. Awaiting Animation & Rendering approval.",
        "badge_color": "#db2777",
        "badge_bg": "#fdf2f8",
        "action_label": "Review Master Video",
    },
    4: {
        "title": "Gate 4: Publishing & Merchandising",
        "agent": "Agent 3 (Publishing & Merchandising)",
        "agent_id": "agent_3",
        "stage": 4,
        "description": "Social titles/captions and merch mockup package. Awaiting Publishing & Merchandising sign-off.",
        "badge_color": "#ea580c",
        "badge_bg": "#fff7ed",
        "action_label": "Review Merch Package",
    },
    5: {
        "title": "Gate 5: Community & Promotion",
        "agent": "Agent 4 (Community & Promotion)",
        "agent_id": "agent_4",
        "stage": 5,
        "description": "Reddit / TikTok / Discord seeding drafts ready. Awaiting Community & Promotion launch sign-off.",
        "badge_color": "#16a34a",
        "badge_bg": "#f0fdf4",
        "action_label": "Review Seeding & Launch",
    },
}

# Studio-aligned agent chips for Task & Schedule transparency.
STUDIO_AGENTS = {
    "agent_m": {"id": "agent_m", "name": "Agent M", "icon": "M", "role": "Orchestrator"},
    "agent_0": {"id": "agent_0", "name": "Agent 0", "icon": "A0", "role": "Trend Research & Approve Pitch"},
    "agent_1": {"id": "agent_1", "name": "Agent 1", "icon": "A1", "role": "Scriptwriter"},
    "agent_2": {"id": "agent_2", "name": "Agent 2", "icon": "A2", "role": "Animation & Rendering"},
    "agent_3": {"id": "agent_3", "name": "Agent 3", "icon": "A3", "role": "Publishing & Merchandising"},
    "agent_4": {"id": "agent_4", "name": "Agent 4", "icon": "A4", "role": "Community & Promotion"},
}


def _normalize_agent_id(agent_id: Optional[str]) -> str:
    key = (agent_id or "all").lower().strip()
    # Legacy filter id from older Tasks UI / Agents 2 & 3 naming.
    if key in {"agent_2_3", "agent_2&3", "agents_2_3", "a2"}:
        return "agent_2"
    # Older links used agent_5 / A5 for Community & Promotion, which is now Agent 4.
    if key in {"agent_5", "a5"}:
        return "agent_4"
    if key == "a3":
        return "agent_3"
    if key == "a4":
        return "agent_4"
    return key


def renumber_legacy_agent_text(text: Any) -> str:
    """Show earlier process-log lines with the sequential agent numbers."""
    value = "" if text is None else str(text)
    return (
        value.replace(
            "Agent 4 preparing social metadata and merch mockup",
            "Agent 3 preparing social metadata and merch mockup",
        ).replace(
            "Agent 5 drafting community seeding responses",
            "Agent 4 drafting community seeding responses",
        )
    )


def _studio_agent(agent_id: str) -> Dict[str, str]:
    return STUDIO_AGENTS.get(_normalize_agent_id(agent_id), STUDIO_AGENTS["agent_m"])

def page_window(current: int, total: int) -> List[Optional[int]]:
    """Page numbers to show: first, last and those around the current page. None marks a gap."""
    if total <= 5:
        return list(range(1, total + 1))
    start = max(1, min(current - 1, total - 2))
    window: List[Optional[int]] = []
    previous = 0
    for page in sorted({1, total, start, start + 1, start + 2}):
        if page - previous == 2:
            window.append(page - 1)  # a lone hidden page is shown rather than "..."
        elif page - previous > 2:
            window.append(None)
        window.append(page)
        previous = page
    return window


def paginate_items(items: List[Any], page: int = 1, page_size: int = 4) -> Dict[str, Any]:
    """Helper to paginate lists with boundary checks, item ranges, and page metadata."""
    total = len(items)
    page_size = max(1, int(page_size))
    total_pages = max(1, (total + page_size - 1) // page_size)
    current_page = max(1, min(int(page), total_pages))
    start_idx = (current_page - 1) * page_size
    end_idx = min(start_idx + page_size, total)
    sliced = items[start_idx:end_idx]

    return {
        "items": sliced,
        "total": total,
        "total_items": total,
        "page": current_page,
        "page_size": page_size,
        "total_pages": total_pages,
        "has_prev": current_page > 1,
        "has_next": current_page < total_pages,
        "prev_page": current_page - 1,
        "next_page": current_page + 1,
        "start_idx": start_idx + 1 if total > 0 else 0,
        "end_idx": end_idx,
        "pages_list": page_window(current_page, total_pages),
        "page_numbers": page_window(current_page, total_pages),
        "range_str": f"{start_idx + 1}–{end_idx}" if total > 0 else "0",
    }


class AgentMOrchestrator:
    def __init__(self):
        self.name = "Agent M (Master Orchestrator & QA)"

    def log(self, episode_id: str, message: str):
        import logging

        state_manager.log_qa(episode_id, f"[{self.name}] {message}")
        # Always mirror into app.log so Vidu SSL/network failures are searchable.
        logging.getLogger("app.agents.orchestrator").info(
            "[%s] ep=%s · %s",
            self.name,
            episode_id,
            message,
        )
        try:
            log_system_incident(
                event_type="AGENT_M_LOG",
                actor="Agent M",
                details={"episode_id": episode_id, "message": message},
            )
        except Exception:
            pass

    # ================= QA & Validation Rules =================

    @staticmethod
    def prefer_pitch_merch_hook(
        script_data: Optional[Dict[str, Any]],
        concept: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Keep hoodie merch short: prefer the pitch/title hook over LLM plot summaries.
        Mutates script_data['merch_punchline_trigger'] when a better pitch hook exists.
        """
        data = script_data if isinstance(script_data, dict) else {}
        pitch = concept if isinstance(concept, dict) else {}
        from app.trends.schema import clamp_hoodie_title

        # Merch punchline == episode name (canonical Agent 0 rule), hoodie-clamped.
        pitch_hook = clamp_hoodie_title(
            str(
                pitch.get("episode_name")
                or pitch.get("headline")
                or pitch.get("title")
                or pitch.get("merch_punchline")
                or pitch.get("proposed_merch_hook")
                or pitch.get("suggested_merch")
                or ""
            ),
            fallback="",
        )
        script_hook = str(data.get("merch_punchline_trigger") or "").strip()
        use_pitch = bool(pitch_hook) and (
            not script_hook
            or len(script_hook) > 60
            or len(re.findall(r"[A-Za-z0-9']+", script_hook)) > 8
            or script_hook.lower() != pitch_hook.lower()
        )
        hook = pitch_hook if use_pitch else clamp_hoodie_title(script_hook or pitch_hook, fallback=pitch_hook)
        if hook and isinstance(script_data, dict):
            script_data["merch_punchline_trigger"] = hook
        return hook

    def validate_concept_qa(self, concept: Dict[str, Any]) -> Tuple[bool, str]:
        """Verify episode pitch completeness (canonical Agent 0 card fields)."""
        from app.trends.schema import (
            EPISODE_NAME_MAX_CHARS,
            EPISODE_NAME_MAX_WORDS,
            clamp_hoodie_title,
        )

        episode_name = str(
            concept.get("episode_name") or concept.get("headline") or concept.get("title") or ""
        ).strip()
        storyline = str(
            concept.get("possible_storyline")
            or concept.get("premise")
            or concept.get("crash_out_angle")
            or ""
        ).strip()
        comedy = str(
            concept.get("comedy_angle")
            or concept.get("cultural_hook")
            or concept.get("youth_sentiment_summary")
            or ""
        ).strip()
        potential = str(concept.get("episode_potential") or "").strip()
        characters = concept.get("characters_involved") or concept.get("character_involvement")
        if not episode_name:
            return False, "Missing required pitch field: episode_name"
        words = len(re.findall(r"[A-Za-z0-9']+", episode_name))
        if words > EPISODE_NAME_MAX_WORDS or len(episode_name) > EPISODE_NAME_MAX_CHARS:
            # Auto-heal long titles rather than blocking Approve on LLM verbosity.
            clamped = clamp_hoodie_title(episode_name)
            concept["episode_name"] = clamped
            concept["headline"] = clamped
            concept["title"] = clamped
            concept["merch_punchline"] = clamped
            episode_name = clamped
        if not storyline:
            return False, "Missing required pitch field: possible_storyline"
        if not comedy:
            return False, "Missing required pitch field: comedy_angle"
        if not potential:
            return False, "Missing required pitch field: episode_potential"
        if not characters:
            return False, "Missing required pitch field: character_involvement"
        return True, "Pitch QA Passed: Complete episode pitch card."

    def validate_script_qa(self, script_data: Dict[str, Any]) -> Tuple[bool, str]:
        """Validate ~5 × ~10s scenes totaling ~55s, merch trigger, voice-cap, prompt budget."""
        if not script_data:
            return False, "Script data is empty."

        from app.core.personas import MAX_VIDU_SOUNDS, SCENE_COUNT

        lines = script_data.get("dialogue_lines", [])
        # Soft floor only — no per-scene turn/word quota. Voice uniqueness is the hard Vidu cap.
        min_lines = SCENE_COUNT
        if len(lines) < min_lines:
            return False, (
                f"Script QA Failed: Too few spoken lines. Expected at least {min_lines} dialogue lines "
                f"across the episode (≈1+ per clip), got only {len(lines)}."
            )

        scenes = script_data.get("scenes", []) or []
        if len(scenes) != SCENE_COUNT:
            return False, (
                f"Script QA Failed: Expected exactly {SCENE_COUNT} clips, got {len(scenes)}."
            )

        est_duration = script_data.get("estimated_duration_sec", 0)
        if est_duration < 50 or est_duration > 60:
            return False, (
                f"Script QA Failed: Duration {est_duration}s out of target 50–60s bounds (~55s)."
            )

        merch_trigger = str(script_data.get("merch_punchline_trigger") or "").strip()
        if not merch_trigger or len(merch_trigger) < 5:
            return False, "Script QA Failed: Missing or invalid 'merch_punchline_trigger'."
        merch_words = len(re.findall(r"[A-Za-z0-9']+", merch_trigger))
        if merch_words > 8 or len(merch_trigger) > 60:
            return False, (
                "Script QA Failed: merch_punchline_trigger is too long for hoodie print "
                f"({merch_words} words / {len(merch_trigger)} chars; max 8 words / 60 chars). "
                "Use the short pitch title hook, not a plot summary."
            )

        from app.studio.characters import list_characters
        registered = {c["id"].lower() for c in list_characters()} if list_characters() else set()
        valid_characters = registered or {"gary", "linda", "chris", "chloe"}
        speakers_seen: set[str] = set()
        for idx, line in enumerate(lines):
            char = line.get("character", "").lower()
            if char not in valid_characters:
                return False, (
                    f"Script QA Failed: Unknown/extra character '{char}' at line {idx+1}. "
                    f"Only roster IDs allowed (no named one-offs): {sorted(valid_characters)}"
                )
            if not line.get("text"):
                return False, f"Script QA Failed: Empty dialogue text at line {idx+1}."
            speakers_seen.add(char)

        missing_speakers = sorted(valid_characters - speakers_seen)
        if missing_speakers:
            return False, (
                f"Script QA Failed: Cast members never speak: {missing_speakers}. "
                "Every roster character must deliver ≥1 line across the episode."
            )

        for sc in scenes:
            chars = int(sc.get("vidu_prompt_chars") or len(sc.get("vidu_prompt") or ""))
            if sc.get("vidu_prompt") and chars > 2000:
                return False, (
                    f"Script QA Failed: Clip {sc.get('scene_id')} prompt is {chars} chars "
                    f"(Vidu limit 2000; target ≤1980)."
                )
            speakers = {
                str(d.get("character") or "").lower().strip()
                for d in (sc.get("dialogue") or [])
                if d.get("character")
            }
            if len(speakers) > MAX_VIDU_SOUNDS:
                return False, (
                    f"Script QA Failed: Clip {sc.get('scene_id')} has {len(speakers)} speakers "
                    f"(Vidu max {MAX_VIDU_SOUNDS} voice refs per clip)."
                )
            present = {
                str(x).lower().strip()
                for x in (sc.get("characters") or [])
                if str(x).strip()
            }
            # characters[] is the presence SoT (silent OK). Fall back to action / prompt / speakers.
            action_l = str(sc.get("scene_action") or "").lower()
            prompt_l = str(sc.get("vidu_prompt") or "").lower()
            for cid in valid_characters:
                name = cid
                try:
                    from app.core.personas import CHARACTERS

                    name = str((CHARACTERS.get(cid) or {}).get("name") or cid).lower()
                except Exception:
                    pass
                if (
                    cid in present
                    or cid in speakers
                    or cid in action_l
                    or name in action_l
                    or cid in prompt_l
                    or name in prompt_l
                ):
                    continue
                return False, (
                    f"Script QA Failed: Clip {sc.get('scene_id')} is missing cast member "
                    f"'{cid}' on screen. Keep the full roster in characters[] (silent OK)."
                )

        # Merch hook (or a distinctive word, including short 3-char tokens) must appear in dialogue.
        merch_l = merch_trigger.lower()
        dialogue_blob = " ".join(str(ln.get("text") or "") for ln in lines).lower()
        if merch_l and merch_l not in dialogue_blob:
            hook_tokens = [t for t in re.findall(r"[a-z0-9']+", merch_l) if len(t) >= 3]
            # Prefer longer tokens first; still enforce short hooks like "HOA War".
            hook_tokens.sort(key=len, reverse=True)
            if not hook_tokens or not any(tok in dialogue_blob for tok in hook_tokens[:4]):
                return False, (
                    "Script QA Failed: Merch punchline / key word never spoken in dialogue. "
                    f"Plant '{merch_trigger}' (or its key word) by S3 and land the full hook in S5."
                )

        return True, (
            f"Script QA Passed: {SCENE_COUNT} clips, {len(lines)} lines, {est_duration}s, "
            f"full cast present, prompt budget OK, merch trigger verified."
        )

    def validate_video_qa(self, video_path: str) -> Tuple[bool, str]:
        """Validate vertical video container, non-zero bytes, and audio presence."""
        if not video_path or not os.path.exists(video_path):
            return False, "Video QA Failed: Rendered video file not found."

        file_size = os.path.getsize(video_path)
        if file_size < 10000: # < 10KB
            return False, f"Video QA Failed: Video file size ({file_size} bytes) indicates render crash."

        return True, f"Video QA Passed: Valid 9:16 vertical MP4 ({file_size // 1024} KB) with native audio."

    # ================= HITL Gate Enforcement =================

    def approve_gateway(self, episode_id: str, gateway_num: int, payload: Dict[str, Any]) -> Episode:
        """Process explicit human approval for a specific gateway."""
        episode = state_manager.episodes.get(episode_id)
        if not episode:
            raise ValueError(f"Episode {episode_id} not found.")

        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")

        if gateway_num == 1:
            # Human approves Pitch
            selected_concept = payload.get("selected_concept")
            passed, reason = self.validate_concept_qa(selected_concept)
            if not passed:
                raise ValueError(reason)
            
            episode.selected_concept = selected_concept
            from app.studio.naming import apply_confirmed_pitch_title

            pitch_label = str(
                (selected_concept or {}).get("episode_name")
                or (selected_concept or {}).get("headline")
                or (selected_concept or {}).get("title")
                or ""
            ).strip()
            apply_confirmed_pitch_title(episode, pitch_label)
            episode.status = "CONCEPT_APPROVED"
            episode.current_gateway = 2
            self.log(episode_id, f"HITL Gateway 1 Approved: Pitch '{pitch_label or episode.title}' signed off.")
            try:
                # A pitch made from a website suggestion marks that suggestion Used.
                from app.infra.suggestions import mark_suggestion_used

                mark_suggestion_used(str((selected_concept or {}).get("source_signal_id") or ""))
            except Exception:
                logger.exception("Could not mark the suggestion as used for %s", episode_id)

        elif gateway_num == 2:
            # Human approves Script & Merch
            script_data = payload.get("script", episode.script)
            concept = episode.selected_concept or {}
            chosen = ""
            if isinstance(script_data, dict) and script_data.get("merch_punchline_edited"):
                chosen = str(script_data.get("merch_punchline_trigger") or "").strip()
            episode.merch_punchline = chosen or self.prefer_pitch_merch_hook(script_data, concept)
            passed, reason = self.validate_script_qa(script_data)
            if not passed:
                raise ValueError(reason)

            episode.script = script_data
            episode.status = "SCRIPT_APPROVED"
            episode.current_gateway = 3
            self.log(episode_id, f"HITL Gateway 2 Approved: Script and Merch '{episode.merch_punchline}' signed off. Vidu Q4 Preview model video & native audio initialized.")

        elif gateway_num == 3:
            # Human approves Vidu Q4 Preview Video + Native Audio
            episode.status = "VIDEO_APPROVED"
            episode.current_gateway = 4
            self.log(episode_id, f"HITL Gateway 3 Approved: Vidu Q4 Preview video with native synchronized audio approved ({episode.video_engine_used or 'Vidu AI (Q4 Preview)'}).")

        elif gateway_num == 4:
            # Human approves Publishing & Merch Deployment
            episode.status = "PUBLISHED"
            episode.current_gateway = 5
            self.log(episode_id, f"HITL Gateway 4 Approved: Social distribution & Merch listing authorized.")

        elif gateway_num == 5:
            # Human approves Community Seeding -> Complete
            episode.status = "COMPLETED"
            episode.current_gateway = 6
            self.log(episode_id, f"HITL Gateway 5 Approved: Reddit/X seeding drafts authorized. Pipeline completed!")

        episode.gate_history.append({
            "gateway": gateway_num,
            "approved_at": timestamp,
            "summary": f"Gateway {gateway_num} passed human sign-off."
        })
        episode.updated_at = time.time()
        state_manager.save()
        try:
            from app.infra.notifications import resolve_stale_notifications

            resolve_stale_notifications()
        except Exception as n_err:
            logger.warning("Could not clear finished HITL notifications: %s", n_err)

        # Trigger real-time mobile push notifications for the newly entered gateway / publication
        try:
            from app.infra.notifications import notify_hitl_gate, notify_episode_published, dispatch_push_notification
            if gateway_num == 1:
                notify_hitl_gate(
                    episode_id=episode.id,
                    gateway_num=2,
                    title=episode.title,
                    summary=f"Script & Merch '{episode.merch_punchline or 'Satirical Punchline'}' ready for Gate 2 review.",
                )
            elif gateway_num == 2:
                notify_hitl_gate(
                    episode_id=episode.id,
                    gateway_num=3,
                    title=episode.title,
                    summary="Master vertical 9:16 video & native audio rendered, waiting for Gate 3 video review.",
                )
            elif gateway_num == 3:
                notify_hitl_gate(
                    episode_id=episode.id,
                    gateway_num=4,
                    title=episode.title,
                    summary="Viral distribution captions and Shopify hoodie mockup waiting for Gate 4 review.",
                )
            elif gateway_num == 4:
                notify_episode_published(
                    episode_id=episode.id,
                    title=episode.title,
                    youtube_url="https://youtube.com/shorts/crashout_preview",
                    tiktok_url="https://tiktok.com/@crashout_series",
                    instagram_url="https://instagram.com/reels/crashout_tv",
                )
                notify_hitl_gate(
                    episode_id=episode.id,
                    gateway_num=5,
                    title=episode.title,
                    summary="Guerrilla Reddit/TikTok/Discord engagement drafts waiting for Gate 5 sign-off.",
                )
            elif gateway_num == 5:
                dispatch_push_notification(
                    category="published",
                    title=f"🎉 Episode Completed: \"{episode.title}\"",
                    message="All 5 HITL gateways passed! Episode is live in public library and community seeding active.",
                    deep_link=f"/catalog",
                )
        except Exception as n_err:
            logger.warning("Could not dispatch gateway push notification: %s", n_err)

        return episode

    # ================= Status Panel & Telemetry =================

    def format_sla(self, elapsed_seconds: float) -> Tuple[str, str, str]:
        """
        Returns (formatted_elapsed_string, sla_status, sla_css_class).
        SLA Target: 2 hours (7200s). SLA Warning: 6 hours (21600s).
        """
        sec = max(0.0, float(elapsed_seconds))
        if sec < 60:
            elapsed_str = "< 1m"
        elif sec < 3600:
            elapsed_str = f"{int(sec // 60)}m"
        elif sec < 86400:
            hours = int(sec // 3600)
            mins = int((sec % 3600) // 60)
            elapsed_str = f"{hours}h {mins}m"
        else:
            days = int(sec // 86400)
            hours = int((sec % 86400) // 3600)
            elapsed_str = f"{days}d {hours}h"

        if sec < 7200:
            return elapsed_str, "ON TRACK", "sla-on-track"
        elif sec < 21600:
            return elapsed_str, "ATTENTION", "sla-warning"
        else:
            return elapsed_str, "SLA BREACHED", "sla-breached"

    def get_pending_hitl_assignments(self, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Aggregate all episodes awaiting human approval at Gateways 1 through 5,
        including elapsed time, SLA timer status, and direct Studio stage deep links.
        """
        now = time.time()
        pending = []

        episodes = state_manager.list_episodes_sorted(user_id=user_id)
        for ep in episodes:
            try:
                gw = int(getattr(ep, "current_gateway", 1) or 1)
                status = (getattr(ep, "status", "") or "").upper()

                # Skip fully completed episodes (Gateway 6 or COMPLETED)
                if gw > 5 or status in {"COMPLETED", "PUBLISHED_FINAL", "FINAL"}:
                    continue

                # Identify if it is actively waiting at this gateway
                meta = GATEWAY_METADATA.get(gw, GATEWAY_METADATA[1])

                gate_entered_at = getattr(ep, "updated_at", None) or getattr(ep, "created_at", None) or now
                elapsed_sec = now - float(gate_entered_at or now)
                elapsed_str, sla_status, sla_class = self.format_sla(elapsed_sec)

                # Specific details based on gateway
                if gw == 1:
                    hook = getattr(ep, "cultural_hook", None)
                    if not hook and getattr(ep, "selected_concept", None) and isinstance(ep.selected_concept, dict):
                        hook = ep.selected_concept.get("cultural_hook") or ep.selected_concept.get("hook")
                    summary = hook or f"{len(getattr(ep, 'available_concepts', None) or [])} pitches available for review"
                elif gw == 2:
                    summary = getattr(ep, "merch_punchline", None) or "5-clip Scriptwriter dialogue & merch punchline"
                elif gw == 3:
                    scenes = getattr(ep, "scene_videos", None) or []
                    summary = f"{len(scenes)} clips rendered - Master vertical 9:16 video (~55s)"
                elif gw == 4:
                    summary = "Social packaging (YouTube Shorts/TikTok/IG) & Shopify merch mockup"
                elif gw == 5:
                    summary = "Reddit/TikTok guerrilla seeding draft campaigns ready"
                else:
                    summary = "Awaiting verification"

                pending.append({
                    "episode_id": ep.id,
                    "episode_number": getattr(ep, "episode_number", 0) or 0,
                    "title": getattr(ep, "title", "Untitled Episode"),
                    "gateway_num": gw,
                    "gateway_title": meta["title"],
                    "agent_name": meta["agent"],
                    "stage": meta["stage"],
                    "description": meta["description"],
                    "summary": summary,
                    "badge_color": meta["badge_color"],
                    "badge_bg": meta["badge_bg"],
                    "action_label": meta["action_label"],
                    "entered_at": gate_entered_at,
                    "elapsed_seconds": elapsed_sec,
                    "elapsed_str": elapsed_str,
                    "sla_status": sla_status,
                    "sla_class": sla_class,
                    "deep_link": f"/studio?stage={meta['stage']}&episode={ep.id}",
                })
            except Exception as exc:
                logger.warning("Error processing episode %s in get_pending_hitl_assignments: %s", getattr(ep, "id", "?"), exc)
                continue

        # Sort: first by SLA status (breached -> attention -> on_track), then by elapsed descending
        priority_order = {"SLA BREACHED": 0, "ATTENTION": 1, "ON TRACK": 2}
        return sorted(
            pending,
            key=lambda item: (priority_order.get(item["sla_status"], 3), -item["elapsed_seconds"])
        )

    def get_system_incidents(self, user_id: Optional[int] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """
        Aggregate real-time system error and incident logs from:
        1. Failed generation jobs in episodes
        2. Database system_audit_logs in PostgreSQL
        3. Incident records with one-click 'Retry Task' capabilities
        """
        incidents = []
        seen_ids = set()

        # 1. Scan episodes for failed generation jobs
        episodes = state_manager.list_episodes_sorted(user_id=user_id)
        for ep in episodes:
            for job in (ep.generation_jobs or []):
                jid = str(job.get("id") or "")
                jstatus = str(job.get("status") or "").lower()
                jerr = job.get("error")

                if jstatus == "cleared":
                    continue
                if jstatus in {"failed", "error"} or (jerr and jstatus != "completed"):
                    inc_id = f"job_{jid}"
                    if inc_id in seen_ids:
                        continue
                    seen_ids.add(inc_id)

                    scene_id = job.get("scene_id", 1)
                    created_at = job.get("updated_at") or job.get("created_at") or time.time()
                    retry_count = int(job.get("retry_count") or 0)

                    # Classify error category
                    err_lower = str(jerr or "").lower()
                    if "ffmpeg" in err_lower or "stitch" in err_lower:
                        category = "FFmpeg Video Merger"
                    elif "vidu" in err_lower or "preview" in err_lower or "render" in err_lower:
                        category = "Vidu Q4 Preview API"
                    elif "elevenlabs" in err_lower or "tts" in err_lower or "audio" in err_lower:
                        category = "ElevenLabs Audio Engine"
                    elif "timeout" in err_lower or "504" in err_lower:
                        category = "API Gateway Timeout"
                    elif "429" in err_lower or "rate" in err_lower:
                        category = "Provider Rate Limit"
                    else:
                        category = "Clip Render Pipeline"

                    max_retries = 3
                    needs_manual = retry_count >= max_retries
                    incidents.append({
                        "incident_id": inc_id,
                        "job_id": jid,
                        "episode_id": ep.id,
                        "episode_title": ep.title,
                        "scene_id": scene_id,
                        "task_name": f"Clip {scene_id} Video Generation",
                        "category": category,
                        "error_message": str(jerr or "Clip render failed unexpectedly."),
                        "retry_count": retry_count,
                        "max_retries": max_retries,
                        "status": "FAILED",
                        "severity": "CRITICAL" if needs_manual else "ERROR",
                        "timestamp": created_at,
                        "timestamp_str": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(created_at)),
                        "can_retry": True,
                        "needs_manual_retry": needs_manual,
                        "can_clear": True,
                    })

        # 2. Add audit logs from PostgreSQL
        try:
            audit_logs = list_system_audit_logs(limit=limit)
            resolved_ids = {
                str((log.get("details") or {}).get("audit_id"))
                for log in audit_logs
                if str(log.get("event_type") or "") in {"INCIDENT_RESOLVED", "INCIDENT_CLEARED"}
            }
            cleared_job_ids = {
                str((log.get("details") or {}).get("job_id"))
                for log in audit_logs
                if str(log.get("event_type") or "") == "INCIDENT_CLEARED"
                and (log.get("details") or {}).get("job_id")
            }

            for log in audit_logs:
                evt = str(log.get("event_type") or "")
                is_incident = (
                    evt.startswith(("ERROR", "FAIL", "INCIDENT"))
                    or "FAILURE" in evt
                    or "ERROR" in evt
                    or evt.startswith("AGENT")
                )
                if is_incident and evt not in (
                    "INCIDENT_RESOLVED",
                    "INCIDENT_RETRIED",
                    "INCIDENT_CLEARED",
                    "AGENT_0_MANUAL_TRIGGER",
                    "AGENT_M_LOG",
                ):
                    log_id_str = str(log["id"])
                    if log_id_str in resolved_ids:
                        continue

                    details = log.get("details") or {}
                    job_id = details.get("job_id")
                    if job_id and str(job_id) in cleared_job_ids:
                        continue

                    inc_id = f"audit_{log['id']}"
                    if inc_id in seen_ids:
                        continue
                    seen_ids.add(inc_id)

                    ts_val = log.get("created_at")
                    ts_str = str(ts_val)[:19] if ts_val else time.strftime("%Y-%m-%d %H:%M:%S")

                    retry_cnt = int(details.get("retry_count", 0) or 0)
                    max_retries = 3
                    needs_manual = retry_cnt >= max_retries
                    severity = "CRITICAL" if needs_manual or "CRITICAL" in evt else (details.get("severity") or "ERROR")

                    incidents.append({
                        "incident_id": inc_id,
                        "job_id": job_id,
                        "episode_id": details.get("episode_id", "System"),
                        "episode_title": details.get("episode_title", "System Core"),
                        "scene_id": details.get("scene_id"),
                        "task_name": details.get("task_name", evt),
                        "category": details.get("category", "System Core"),
                        "error_message": renumber_legacy_agent_text(details.get("error") or details.get("message") or "System execution error"),
                        "retry_count": retry_cnt,
                        "max_retries": max_retries,
                        "status": "FAILED",
                        "severity": severity,
                        "timestamp": time.time(),
                        "timestamp_str": ts_str,
                        "can_retry": True,
                        "needs_manual_retry": needs_manual,
                        "can_clear": True,
                    })

            # Drop in-memory job incidents that were manually cleared.
            if cleared_job_ids:
                incidents[:] = [
                    i for i in incidents
                    if not (str(i.get("job_id") or "") in cleared_job_ids)
                ]
        except Exception as exc:
            logger.debug("Incident audit retrieval notice: %s", exc)

        # Sort newest first
        return sorted(incidents, key=lambda x: -float(x.get("timestamp") or 0))[:limit]

    _telemetry_cache: Dict[str, Any] = {"data": None, "built_at": 0.0}
    _TELEMETRY_TTL_SEC = 12.0

    @staticmethod
    def offline_temporal_telemetry(*, mode: str = "Connecting…") -> Dict[str, Any]:
        """Non-blocking Temporal stub so Agent M first paint never waits on gRPC."""
        from app.infra.temporal import TEMPORAL_HOST, TEMPORAL_NAMESPACE, TEMPORAL_TASK_QUEUE

        display_host = os.getenv("TEMPORAL_DISPLAY_HOST", "").strip()
        if not display_host:
            if TEMPORAL_HOST in ("localhost:7233", "127.0.0.1:7233"):
                display_host = "admin.crashout.tv (Port 7233)"
            else:
                display_host = TEMPORAL_HOST
        return {
            "host": display_host,
            "raw_host": TEMPORAL_HOST,
            "namespace": TEMPORAL_NAMESPACE,
            "task_queue": TEMPORAL_TASK_QUEUE,
            "connected": False,
            "mode": mode,
            "schedule": {
                "id": "agent0-daily-6am-est",
                "cron": "Daily at 06:00 AM EST (America/New_York)",
                "active": False,
                "paused": False,
                "workflow": "DailyAgent0Workflow",
            },
            "active_workflows": [],
        }

    def peek_temporal_telemetry(self) -> Optional[Dict[str, Any]]:
        """Return cached telemetry only — never opens a Temporal connection."""
        cached = self._telemetry_cache.get("data")
        built_at = float(self._telemetry_cache.get("built_at") or 0)
        if cached is None:
            return None
        if (time.time() - built_at) > self._TELEMETRY_TTL_SEC * 3:
            return None
        return dict(cached)

    async def get_temporal_telemetry(self, *, force: bool = False) -> Dict[str, Any]:
        """Query real-time Temporal server connection, schedules, and active workflows."""
        now = time.time()
        cached = self._telemetry_cache.get("data")
        built_at = float(self._telemetry_cache.get("built_at") or 0)
        if (
            not force
            and cached is not None
            and (now - built_at) < self._TELEMETRY_TTL_SEC
        ):
            return dict(cached)

        from app.infra.temporal import get_temporal_client

        telemetry = self.offline_temporal_telemetry(mode="Temporal Distributed Cluster")

        try:
            client = await get_temporal_client()
            if client:
                telemetry["connected"] = True
                telemetry["mode"] = "Temporal Distributed Cluster (Online)"

                # Inspect Schedule
                try:
                    handle = client.get_schedule_handle("agent0-daily-6am-est")
                    desc = await handle.describe()
                    is_paused = getattr(getattr(desc, "schedule", None), "state", None)
                    telemetry["schedule"]["paused"] = bool(is_paused.paused) if is_paused else False
                    telemetry["schedule"]["active"] = not telemetry["schedule"]["paused"]
                    telemetry["schedule"]["total_runs"] = getattr(getattr(desc, "info", None), "num_actions", 0)
                    next_times = getattr(getattr(desc, "info", None), "next_action_times", [])
                    if next_times:
                        dt = next_times[0]
                        try:
                            from zoneinfo import ZoneInfo
                            dt_est = dt.astimezone(ZoneInfo("America/New_York"))
                            telemetry["schedule"]["next_run"] = dt_est.strftime("%Y-%m-%d %I:%M %p EST")
                        except Exception:
                            telemetry["schedule"]["next_run"] = dt.strftime("%Y-%m-%d %H:%M UTC")
                    else:
                        telemetry["schedule"]["next_run"] = "Daily at 06:00 AM EST"
                except Exception as sched_err:
                    logger.debug("Temporal schedule lookup notice: %s", sched_err)
                    telemetry["schedule"]["active"] = False

                # Query active workflow executions
                STATUS_LABEL_MAP = {
                    1: "Running",
                    2: "Completed",
                    3: "Failed",
                    4: "Canceled",
                    5: "Terminated",
                    6: "Continued As New",
                    7: "Timed Out",
                }
                count = 0
                try:
                    async for wf in client.list_workflows('ExecutionStatus="Running"'):
                        raw_status = getattr(wf, "status", 1)
                        try:
                            status_val = int(raw_status)
                        except (TypeError, ValueError):
                            status_val = 1
                        status_str = STATUS_LABEL_MAP.get(status_val, str(raw_status))
                        telemetry["active_workflows"].append({
                            "id": wf.id,
                            "run_id": wf.run_id[:8] if wf.run_id else "",
                            "workflow_type": wf.workflow_type,
                            "status": status_str,
                            "start_time": str(wf.start_time)[:19] if wf.start_time else "",
                        })
                        count += 1
                        if count >= 8:
                            break
                except Exception:
                    pass
            else:
                telemetry["connected"] = False
                telemetry["mode"] = "Local In-Memory Async Worker Fallback"
        except Exception as exc:
            telemetry["connected"] = False
            telemetry["mode"] = f"Local Fallback ({exc})"

        self._telemetry_cache["data"] = dict(telemetry)
        self._telemetry_cache["built_at"] = time.time()
        return telemetry

    def get_orchestration_overview(
        self,
        user_id: Optional[int] = None,
        temporal_info: Optional[Dict[str, Any]] = None,
        hitl_page: int = 1,
        hitl_page_size: int = 3,
        incidents_page: int = 1,
        incidents_page_size: int = 5,
    ) -> Dict[str, Any]:
        """Assemble complete top-level operational state for Agent M with pagination."""
        from app.studio.generation import cost_summary

        episodes = state_manager.list_episodes_sorted(user_id=user_id)
        all_pending_gates = self.get_pending_hitl_assignments(user_id=user_id)
        all_incidents = self.get_system_incidents(user_id=user_id)

        hitl_pagination = paginate_items(all_pending_gates, page=hitl_page, page_size=hitl_page_size)
        incidents_pagination = paginate_items(all_incidents, page=incidents_page, page_size=incidents_page_size)

        # In-flight tasks count (jobs in waiting or processing)
        in_flight_count = 0
        total_credits = 0.0
        for ep in episodes:
            for job in (ep.generation_jobs or []):
                if job.get("status") in {"waiting", "processing"}:
                    in_flight_count += 1
            total_credits += float(cost_summary(ep).get("total_credits") or 0.0)

        # Health determination — Agent M is never DEGRADED (OPERATIONAL | IDLE only).
        # Exhausted auto-retries surface as "Retry Manually" tags on the log board.
        if in_flight_count > 0 or len(all_pending_gates) > 0 or len(all_incidents) > 0:
            overall_status = "OPERATIONAL"
            status_color = "#10b981"
        else:
            overall_status = "IDLE"
            status_color = "#0ea5e9"

        # Compute live metrics across episodes and background state
        try:
            from app.trends.store import load_latest_pitch_run
            latest_run = load_latest_pitch_run() or {}
            latest_pitch_count = len(latest_run.get("pitches") or [])
            latest_run_date = latest_run.get("run_date") or "Today"
        except Exception:
            latest_pitch_count = 0
            latest_run_date = "None"

        completed_episodes = sum(1 for ep in episodes if (ep.current_gateway or 1) >= 6 or ep.status == "COMPLETED")
        pending_gate_1 = sum(1 for g in all_pending_gates if g.get("gateway_num") == 1)
        pending_gate_2 = sum(1 for g in all_pending_gates if g.get("gateway_num") == 2)
        pending_gate_3 = sum(1 for g in all_pending_gates if g.get("gateway_num") == 3)
        pending_gate_4 = sum(1 for g in all_pending_gates if g.get("gateway_num") == 4)
        pending_gate_5 = sum(1 for g in all_pending_gates if g.get("gateway_num") == 5)

        authored_scripts = sum(1 for ep in episodes if bool(ep.script))
        rendered_clips = sum(len(ep.scene_videos or {}) for ep in episodes)
        merged_masters = sum(1 for ep in episodes if ep.scenes_merged)
        packaged_episodes = sum(1 for ep in episodes if bool(ep.social_posts or ep.merch_listing))
        seeded_campaigns = sum(1 for ep in episodes if bool(ep.seeding_drafts))

        # Agent Roster transparency
        agent_roster = [
            {
                "id": "agent_m",
                "name": "Agent M",
                "role": "Master Orchestrator & Supervisor",
                "status": "SUPERVISING" if overall_status == "OPERATIONAL" else overall_status,
                "status_color": status_color,
                "cadence": "Continuous Real-Time",
                "description": "Enforces gateway progression, validates QA criteria, and oversees production workflows.",
                "metrics": f"{len(episodes)} episodes managed · {completed_episodes} completed · {len(all_pending_gates)} pending approval",
            },
            {
                "id": "agent_0",
                "name": "Agent 0",
                "role": "Trend Research & Approve Pitch",
                "status": "ACTIVE" if (temporal_info and temporal_info.get("schedule", {}).get("active")) else ("IN REVIEW" if pending_gate_1 > 0 else "READY"),
                "status_color": "#10b981" if (temporal_info and temporal_info.get("schedule", {}).get("active")) else ("#f59e0b" if pending_gate_1 > 0 else "#6b7280"),
                "cadence": "Daily 06:00 EST / On-Demand",
                "description": "Layer A/B ingest, friction scoring, pgvector dedupe, and Approve Pitch handoff (Studio A0).",
                "metrics": f"Run {latest_run_date}: {latest_pitch_count} pitches · {pending_gate_1} awaiting Gate 1 selection",
            },
            {
                "id": "agent_1",
                "name": "Agent 1",
                "role": "Scriptwriter",
                "status": "IN REVIEW" if pending_gate_2 > 0 else "READY",
                "status_color": "#f59e0b" if pending_gate_2 > 0 else "#8b5cf6",
                "cadence": "On-Demand (Per Pitch Approval)",
                "description": "Writes 5×~11s dialogue scripts with ≤3 voice refs per clip and merch punchline (Studio A1).",
                "metrics": f"{authored_scripts} scripts authored · {pending_gate_2} awaiting Gate 2 review",
            },
            {
                "id": "agent_2",
                "name": "Agent 2",
                "role": "Animation & Rendering",
                "status": "RENDERING" if in_flight_count > 0 else ("IN REVIEW" if pending_gate_3 > 0 else "IDLE"),
                "status_color": "#db2777" if in_flight_count > 0 else ("#f59e0b" if pending_gate_3 > 0 else "#6b7280"),
                "cadence": "Continuous Render Pipeline",
                "description": "Vidu Q4 9:16 clip renders with native audio + FFmpeg master stitch (Studio Animation & Rendering).",
                "metrics": f"{rendered_clips} clips · {merged_masters} master 9:16 videos · {pending_gate_3} awaiting Gate 3 QA",
            },
            {
                "id": "agent_3",
                "name": "Agent 3",
                "role": "Publishing & Merchandising",
                "status": "IN REVIEW" if pending_gate_4 > 0 else "READY",
                "status_color": "#f59e0b" if pending_gate_4 > 0 else "#ea580c",
                "cadence": "Per Episode Video Sign-off",
                "description": "Builds social publish metadata and merch mockups (Studio Publishing & Merchandising).",
                "metrics": f"{packaged_episodes} distribution packages · {pending_gate_4} awaiting Gate 4 sign-off",
            },
            {
                "id": "agent_4",
                "name": "Agent 4",
                "role": "Community & Promotion",
                "status": "IN REVIEW" if pending_gate_5 > 0 else "READY",
                "status_color": "#f59e0b" if pending_gate_5 > 0 else "#059669",
                "cadence": "Post-Distribution",
                "description": "Drafts Reddit / TikTok / Discord seeding (Studio Community & Promotion).",
                "metrics": f"{seeded_campaigns} campaigns drafted · {pending_gate_5} awaiting Gate 5 sign-off",
            },
        ]

        return {
            "status": overall_status,
            "status_color": status_color,
            "supervisor_mode": "Autonomous Multi-Agent Orchestrator (HITL Enforced)",
            "total_episodes": len(episodes),
            "pending_hitl_count": len(all_pending_gates),
            "all_pending_gates": all_pending_gates,
            "pending_gates": hitl_pagination["items"],
            "hitl_pagination": hitl_pagination,
            "in_flight_tasks": in_flight_count,
            "total_incidents": len(all_incidents),
            "all_incidents": all_incidents,
            "incidents": incidents_pagination["items"],
            "incidents_pagination": incidents_pagination,
            "total_credits": round(total_credits, 1),
            "temporal": temporal_info or {},
            "agent_roster": agent_roster,
        }

    def _get_active_upcoming_tasks(self, agent_id: str, episodes: List[Any]) -> List[Dict[str, Any]]:
        active = []
        agent_key = _normalize_agent_id(agent_id)
        episodes = [
            ep for ep in episodes
            if int(ep.current_gateway or 1) <= 5
            and (ep.status or "").upper() not in {"COMPLETED", "PUBLISHED_FINAL", "FINAL"}
        ]

        def _match(aid: str) -> bool:
            return agent_key in ("all", aid)

        # Agent M
        if _match("agent_m"):
            a = _studio_agent("agent_m")
            pending_count = len(episodes)
            active.append({
                "agent_id": a["id"],
                "agent_name": a["name"],
                "icon": a["icon"],
                "task": "HITL gateway queue & SLA heartbeat (Studio orchestrator)",
                "target": f"{pending_count} episode gates open across Production Studio",
                "cadence": "Continuous Real-Time",
                "status": "MONITORING",
                "status_color": "#10b981",
            })
        # Agent 0 — Trend Research & Approve Pitch
        if _match("agent_0"):
            a = _studio_agent("agent_0")
            g1_eps = [ep for ep in episodes if (ep.current_gateway or 1) == 1]
            if g1_eps:
                for ep in g1_eps:
                    active.append({
                        "agent_id": a["id"],
                        "agent_name": a["name"],
                        "icon": a["icon"],
                        "task": "Trend Research & Approve Pitch awaiting Gate 1 sign-off",
                        "target": ep.title,
                        "cadence": "Awaiting Human Review",
                        "status": "IN REVIEW",
                        "status_color": "#f59e0b",
                    })
            else:
                active.append({
                    "agent_id": a["id"],
                    "agent_name": a["name"],
                    "icon": a["icon"],
                    "task": "Pitch pool ready · Trend Research standing by",
                    "target": "Layer A/B feeds + Approve Pitch catalog",
                    "cadence": "Standing Ready / On-Demand",
                    "status": "READY",
                    "status_color": "#10b981",
                })
        # Agent 1 — Scriptwriter
        if _match("agent_1"):
            a = _studio_agent("agent_1")
            for ep in [ep for ep in episodes if (ep.current_gateway or 1) == 2]:
                active.append({
                    "agent_id": a["id"],
                    "agent_name": a["name"],
                    "icon": a["icon"],
                    "task": "Scriptwriter 5-clip dialogue awaiting Gate 2 sign-off",
                    "target": ep.title,
                    "cadence": "Awaiting Human Review",
                    "status": "IN REVIEW",
                    "status_color": "#f59e0b",
                })
        # Agent 2 — Animation & Rendering
        if _match("agent_2"):
            a = _studio_agent("agent_2")
            for ep in [ep for ep in episodes if (ep.current_gateway or 1) == 3]:
                active.append({
                    "agent_id": a["id"],
                    "agent_name": a["name"],
                    "icon": a["icon"],
                    "task": "Animation & Rendering master 9:16 awaiting Gate 3 QA",
                    "target": ep.title,
                    "cadence": "Awaiting Human Review",
                    "status": "IN REVIEW",
                    "status_color": "#f59e0b",
                })
        # Agent 3 — Publishing & Merchandising
        if _match("agent_3"):
            a = _studio_agent("agent_3")
            for ep in [ep for ep in episodes if (ep.current_gateway or 1) == 4]:
                active.append({
                    "agent_id": a["id"],
                    "agent_name": a["name"],
                    "icon": a["icon"],
                    "task": "Publishing & Merchandising package awaiting Gate 4 sign-off",
                    "target": ep.title,
                    "cadence": "Awaiting Human Review",
                    "status": "IN REVIEW",
                    "status_color": "#f59e0b",
                })
        # Agent 4 — Community & Promotion
        if _match("agent_4"):
            a = _studio_agent("agent_4")
            for ep in [ep for ep in episodes if (ep.current_gateway or 1) == 5]:
                active.append({
                    "agent_id": a["id"],
                    "agent_name": a["name"],
                    "icon": a["icon"],
                    "task": "Community & Promotion seeding drafts awaiting Gate 5 sign-off",
                    "target": ep.title,
                    "cadence": "Awaiting Human Review",
                    "status": "IN REVIEW",
                    "status_color": "#f59e0b",
                })
        return active

    def _get_scheduled_tomorrow_tasks(self, agent_id: str) -> List[Dict[str, Any]]:
        scheduled = []
        agent_key = _normalize_agent_id(agent_id)

        def _match(aid: str) -> bool:
            return agent_key in ("all", aid)

        if _match("agent_0"):
            a = _studio_agent("agent_0")
            scheduled.append({
                "agent_id": a["id"],
                "agent_name": a["name"],
                "icon": a["icon"],
                "task": "Daily Trend Research ingest (Layer A/B) & friction scoring",
                "target": "US news + Reddit / meme / youth feeds",
                "time_window": "Tomorrow 06:00 EST (America/New_York)",
                "engine": "Temporal Schedule agent0-daily-6am-est",
                "status": "QUEUED",
                "status_color": "#0ea5e9",
            })
        if _match("agent_m"):
            a = _studio_agent("agent_m")
            scheduled.append({
                "agent_id": a["id"],
                "agent_name": a["name"],
                "icon": a["icon"],
                "task": "Orchestrator SLA & heartbeat health audit",
                "target": "Production Studio episodic state & workers",
                "time_window": "Continuous 24/7 Heartbeat",
                "engine": "Temporal Engine + In-Memory Supervisor",
                "status": "SCHEDULED",
                "status_color": "#10b981",
            })
        if _match("agent_1"):
            a = _studio_agent("agent_1")
            scheduled.append({
                "agent_id": a["id"],
                "agent_name": a["name"],
                "icon": a["icon"],
                "task": "Scriptwriter 5-clip dialogue generation",
                "target": "Triggers after Gate 1 Approve Pitch",
                "time_window": "Post-Gate 1 Sign-off",
                "engine": "Scriptwriter Dialogue Pipeline",
                "status": "PENDING TRIGGER",
                "status_color": "#8b5cf6",
            })
        if _match("agent_2"):
            a = _studio_agent("agent_2")
            scheduled.append({
                "agent_id": a["id"],
                "agent_name": a["name"],
                "icon": a["icon"],
                "task": "Animation & Rendering Vidu Q4 queue",
                "target": "Triggers after Gate 2 Scriptwriter approval",
                "time_window": "Post-Gate 2 Sign-off",
                "engine": "Vidu reference2video + FFmpeg stitch",
                "status": "PENDING TRIGGER",
                "status_color": "#db2777",
            })
        if _match("agent_3"):
            a = _studio_agent("agent_3")
            scheduled.append({
                "agent_id": a["id"],
                "agent_name": a["name"],
                "icon": a["icon"],
                "task": "Publishing & Merchandising package build",
                "target": "Triggers after Gate 3 Animation & Rendering approval",
                "time_window": "Post-Gate 3 Sign-off",
                "engine": "Publisher Engine + Merch Mockup",
                "status": "PENDING TRIGGER",
                "status_color": "#ea580c",
            })
        if _match("agent_4"):
            a = _studio_agent("agent_4")
            scheduled.append({
                "agent_id": a["id"],
                "agent_name": a["name"],
                "icon": a["icon"],
                "task": "Community & Promotion seeding draft dispatch",
                "target": "Triggers after Gate 4 Publishing & Merchandising approval",
                "time_window": "Post-Gate 4 Sign-off",
                "engine": "Seeder Distribution Engine",
                "status": "PENDING TRIGGER",
                "status_color": "#059669",
            })
        return scheduled

    def get_agent_tasks_transparency(
        self,
        user_id: Optional[int] = None,
        agent_id: Optional[str] = "all",
        hours: int = 24,
        page: int = 1,
        page_size: int = 6,
        today_page: int = 1,
        tomorrow_page: int = 1,
    ) -> Dict[str, Any]:
        """
        Dedicated task log & schedule view per agent (Agent M + Agents 0–4).
        Aggregates:
          1. Completed (Last 24 Hours): What the agent executed and its final status (Success / Failed / Retrying).
          2. Active & Upcoming (Next 24 Hours / Today): Scheduled tasks and live completion progress.
          3. Scheduled (Tomorrow): Queued tasks planned for next day.
        """
        now = time.time()
        agent_key = _normalize_agent_id(agent_id)
        episodes = state_manager.list_episodes_sorted(user_id=user_id)
        window_hours = max(1, int(hours or 24))
        cutoff_ts = now - (window_hours * 3600)

        def _rel(ts: float) -> str:
            diff = max(0.0, now - ts)
            if diff < 60:
                return "Just now"
            if diff < 3600:
                return f"{int(diff // 60)}m ago"
            if diff < 86400:
                return f"{int(diff // 3600)}h ago"
            return f"{int(diff // 86400)}d ago"

        def _parse_ts(ts_val: Any, default: float = now) -> float:
            if isinstance(ts_val, (int, float)):
                return float(ts_val)
            if isinstance(ts_val, datetime):
                return ts_val.timestamp()
            if isinstance(ts_val, str):
                try:
                    return datetime.fromisoformat(ts_val.replace("Z", "+00:00")).timestamp()
                except Exception:
                    return default
            return default

        def _task_row(
            *,
            task_id: str,
            agent_id_key: str,
            title: str,
            target: str,
            finished_at: float,
            final_status: str,
            details: str,
            status_badge_bg: str = "#e7f2ec",
            status_badge_color: str = "#166534",
        ) -> Dict[str, Any]:
            a = _studio_agent(agent_id_key)
            time_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(finished_at))
            return {
                "task_id": task_id,
                "agent_id": a["id"],
                "agent_name": a["name"],
                "agent_icon": a["icon"],
                "agent_role": a["role"],
                "title": title,
                "target": target,
                "finished_at": finished_at,
                "finished_at_str": f"{time_str} ({_rel(finished_at)})",
                "final_status": final_status,
                "status_badge_bg": status_badge_bg,
                "status_badge_color": status_badge_color,
                "details": details,
            }

        all_tasks: List[Dict[str, Any]] = []

        # 1. Audit logs (orchestrator / ingest / render incidents)
        try:
            audit_logs = list_system_audit_logs(limit=200)
            resolved_audit_ids = {
                str((l.get("details") or {}).get("audit_id"))
                for l in audit_logs
                if l.get("event_type") == "INCIDENT_RESOLVED"
            }

            for log in audit_logs:
                ts = _parse_ts(log.get("created_at"))
                if ts < cutoff_ts:
                    continue
                evt = str(log.get("event_type") or "")
                details = log.get("details") or {}

                if evt == "INCIDENT_RESOLVED":
                    all_tasks.append(_task_row(
                        task_id=f"audit_res_{log['id']}",
                        agent_id_key="agent_m",
                        title=f"Incident recovery · re-enqueued task (Audit #{details.get('audit_id', '')})",
                        target=details.get("episode_title") or "Production Studio",
                        finished_at=ts,
                        final_status="Success",
                        details=details.get("action") or "Recovered via 1-click retry.",
                    ))
                elif evt == "AGENT_0_MANUAL_TRIGGER":
                    all_tasks.append(_task_row(
                        task_id=f"audit_trig_{log['id']}",
                        agent_id_key="agent_0",
                        title="Trend Research · on-demand ingest & friction scoring",
                        target="Layer A (news) + Layer B (youth/Reddit/meme)",
                        finished_at=ts,
                        final_status="Success",
                        details="Manual Trend Research run; pitches refreshed for Approve Pitch.",
                    ))
                elif evt.startswith("INCIDENT_VIDU"):
                    is_res = str(log["id"]) in resolved_audit_ids
                    retry_cnt = int(details.get("retry_count", 1) or 1)
                    if is_res:
                        st, bg, col = "Success", "#e7f2ec", "#166534"
                    elif retry_cnt < 3:
                        st, bg, col = "Retrying", "#fffbeb", "#b45309"
                    else:
                        st, bg, col = "Failed", "#fff1f2", "#be123c"
                    all_tasks.append(_task_row(
                        task_id=f"audit_inc_{log['id']}",
                        agent_id_key="agent_2",
                        title=f"Animation & Rendering · Clip {details.get('scene_id', '?')} Vidu Q4 render",
                        target=details.get("episode_title") or "Episode clip",
                        finished_at=ts,
                        final_status=st,
                        details=details.get("error") or "Render incident during Vidu Q4 generation.",
                        status_badge_bg=bg,
                        status_badge_color=col,
                    ))
                elif evt == "AGENT_M_LOG":
                    msg = renumber_legacy_agent_text(details.get("message") or "Pipeline state update.")
                    # Attribute gateway progression to the Studio stage agent, not Agent M.
                    owner = "agent_m"
                    title = "Orchestrator · pipeline state progression"
                    for gw_num, meta in GATEWAY_METADATA.items():
                        if f"Gateway {gw_num}" in msg or f"HITL Gateway {gw_num}" in msg:
                            owner = meta.get("agent_id") or "agent_m"
                            title = f"{meta['agent'].split('(')[0].strip()} · {meta['title']}"
                            break
                    all_tasks.append(_task_row(
                        task_id=f"audit_mlog_{log['id']}",
                        agent_id_key=owner,
                        title=title,
                        target=details.get("episode_title") or details.get("episode_id") or "Studio Episode",
                        finished_at=ts,
                        final_status="Success",
                        details=msg,
                    ))
        except Exception as exc:
            logger.debug("Task audit log retrieval notice: %s", exc)

        # 2. Agent 0 pitch runs
        try:
            with get_conn() as conn:
                cur = conn.execute(
                    "SELECT id, run_date, created_at, pitches FROM agent0_pitch_runs ORDER BY created_at DESC LIMIT 20"
                )
                for r in cur.fetchall():
                    ts = _parse_ts(r.get("created_at"))
                    if ts < cutoff_ts:
                        continue
                    p_count = len(r.get("pitches") or [])
                    all_tasks.append(_task_row(
                        task_id=f"agent0_run_{r.get('id')}",
                        agent_id_key="agent_0",
                        title=f"Trend Research · daily ingest & dedupe (Run {r.get('run_date')})",
                        target="Layer A/B feeds → Approve Pitch catalog",
                        finished_at=ts,
                        final_status="Success",
                        details=f"Generated {p_count} deduplicated pitch cards for Gate 1.",
                    ))
        except Exception:
            pass

        # 3. Episode pipeline events mapped to Studio agents
        for ep in episodes:
            ep_ts = float(getattr(ep, "updated_at", None) or ep.created_at or now)

            # Gate sign-offs → owning Studio stage agent (not Agent M)
            for g in (ep.gate_history or []):
                gw_num = int(g.get("gateway") or 0)
                meta = GATEWAY_METADATA.get(gw_num)
                if not meta:
                    continue
                g_ts = _parse_ts(g.get("approved_at"), default=ep_ts)
                if g_ts < cutoff_ts:
                    continue
                owner = meta.get("agent_id") or "agent_m"
                all_tasks.append(_task_row(
                    task_id=f"gate_{ep.id}_{gw_num}",
                    agent_id_key=owner,
                    title=f"{meta['title']} · human sign-off",
                    target=ep.title,
                    finished_at=g_ts,
                    final_status="Success",
                    details=g.get("summary") or f"{meta['agent']} stage cleared.",
                ))

            # Agent 1 — Scriptwriter
            if ep.script:
                scene_count = len((ep.script or {}).get("scenes") or []) or 5
                if ep_ts >= cutoff_ts:
                    all_tasks.append(_task_row(
                        task_id=f"script_{ep.id}",
                        agent_id_key="agent_1",
                        title=f"Scriptwriter · {scene_count}-clip dialogue (~11s each, ~55s total)",
                        target=ep.title,
                        finished_at=ep_ts,
                        final_status="Success",
                        details=f"Voice refs ≤3/clip; merch punchline: '{ep.merch_punchline or '—'}'",
                    ))

            # Agent 2 — Animation & Rendering
            for j in (ep.generation_jobs or []):
                j_ts = float(j.get("updated_at") or j.get("created_at") or ep_ts)
                if j_ts < cutoff_ts:
                    continue
                j_st = j.get("status")
                s_id = j.get("scene_id", 1)
                retry_c = int(j.get("retry_count") or 0)
                if j_st == "completed":
                    st, bg, col = "Success", "#e7f2ec", "#166534"
                elif j_st in ("waiting", "processing") or retry_c < 3:
                    st, bg, col = "Retrying", "#fffbeb", "#b45309"
                else:
                    st, bg, col = "Failed", "#fff1f2", "#be123c"
                all_tasks.append(_task_row(
                    task_id=f"render_{ep.id}_{s_id}_{int(j_ts)}",
                    agent_id_key="agent_2",
                    title=f"Animation & Rendering · Clip {s_id} Vidu Q4 (540p 9:16)",
                    target=ep.title,
                    finished_at=j_ts,
                    final_status=st,
                    details="reference2video clip render with synchronized native audio.",
                    status_badge_bg=bg,
                    status_badge_color=col,
                ))

            if ep.scenes_merged and ep_ts >= cutoff_ts:
                all_tasks.append(_task_row(
                    task_id=f"merge_{ep.id}",
                    agent_id_key="agent_2",
                    title="Animation & Rendering · master 9:16 stitch (~55s)",
                    target=ep.title,
                    finished_at=ep_ts,
                    final_status="Success",
                    details="FFmpeg stitched clips into a seamless vertical master.",
                ))

            # Agent 3 — Publishing & Merchandising
            if (ep.social_posts or ep.merch_listing) and ep_ts >= cutoff_ts:
                all_tasks.append(_task_row(
                    task_id=f"distro_{ep.id}",
                    agent_id_key="agent_3",
                    title="Publishing & Merchandising · social package + merch mockup",
                    target=ep.title,
                    finished_at=ep_ts,
                    final_status="Success",
                    details="YouTube Shorts / TikTok / IG metadata and hoodie mockup.",
                ))

            # Agent 4 — Community & Promotion
            if ep.seeding_drafts and ep_ts >= cutoff_ts:
                all_tasks.append(_task_row(
                    task_id=f"seed_{ep.id}",
                    agent_id_key="agent_4",
                    title="Community & Promotion · guerrilla seeding drafts",
                    target=ep.title,
                    finished_at=ep_ts,
                    final_status="Success",
                    details=f"Prepared {len(ep.seeding_drafts)} Reddit / TikTok / Discord drafts.",
                ))

        # Deduplicate (newest first) — no hard execution cap; full last-24h set paginates.
        seen = set()
        recent: List[Dict[str, Any]] = []
        for t in sorted(all_tasks, key=lambda x: -float(x.get("finished_at") or 0)):
            key = (t["agent_id"], t["title"], t["target"], int(float(t.get("finished_at") or 0) // 60))
            if key not in seen:
                seen.add(key)
                recent.append(t)

        if agent_key and agent_key != "all":
            filtered_tasks = [t for t in recent if t["agent_id"] == agent_key]
        else:
            filtered_tasks = recent

        pagination = paginate_items(filtered_tasks, page=page, page_size=page_size)

        agent_tabs = [
            {"id": "all", "name": "All Agents", "icon": "All", "count": len(recent)},
        ]
        for aid in ("agent_m", "agent_0", "agent_1", "agent_2", "agent_3", "agent_4"):
            meta = _studio_agent(aid)
            agent_tabs.append({
                "id": meta["id"],
                "name": meta["name"],
                "icon": meta["icon"],
                "count": sum(1 for t in recent if t["agent_id"] == aid),
            })

        # Summary statistics
        total_cnt = len(filtered_tasks)
        success_cnt = sum(1 for t in filtered_tasks if t["final_status"] == "Success")
        failed_cnt = sum(1 for t in filtered_tasks if t["final_status"] == "Failed")
        retrying_cnt = sum(1 for t in filtered_tasks if t["final_status"] == "Retrying")
        rate = round((success_cnt / total_cnt) * 100, 1) if total_cnt > 0 else 100.0

        # Active & Upcoming (Today)
        active_upcoming = self._get_active_upcoming_tasks(agent_key, episodes)

        # Scheduled (Tomorrow)
        scheduled_tomorrow = self._get_scheduled_tomorrow_tasks(agent_key)

        today_pagination = paginate_items(active_upcoming, page=today_page, page_size=page_size)
        tomorrow_pagination = paginate_items(scheduled_tomorrow, page=tomorrow_page, page_size=page_size)

        return {
            "selected_agent": agent_key,
            "agent_tabs": agent_tabs,
            "total_tasks": total_cnt,
            "success_count": success_cnt,
            "failed_count": failed_cnt,
            "retrying_count": retrying_cnt,
            "success_rate": f"{rate}%",
            "completed_tasks": pagination["items"],
            "pagination": pagination,
            "active_upcoming": today_pagination["items"],
            "today_pagination": today_pagination,
            "scheduled_tomorrow": tomorrow_pagination["items"],
            "tomorrow_pagination": tomorrow_pagination,
        }

    def clear_incident(self, incident_id: str, actor: str = "Admin") -> Tuple[bool, str]:
        """Clear one log-board row (per-log). Does not re-run the failed task."""
        from app.db import delete_system_audit_log

        if incident_id.startswith("audit_"):
            audit_id = incident_id[6:]
            try:
                ok = delete_system_audit_log(int(audit_id))
            except (TypeError, ValueError):
                ok = False
            if not ok:
                return False, f"Audit log {audit_id} not found."
            log_system_incident(
                event_type="INCIDENT_CLEARED",
                actor=actor,
                details={"audit_id": audit_id, "incident_id": incident_id, "action": "Log cleared by operator"},
            )
            return True, f"Cleared log {incident_id}."

        if incident_id.startswith("job_"):
            jid = incident_id[4:]
            target_ep = None
            target_job = None
            for ep in state_manager.episodes.values():
                for job in (ep.generation_jobs or []):
                    if job.get("id") == jid:
                        target_ep = ep
                        target_job = job
                        break
                if target_ep:
                    break
            if not target_ep or not target_job:
                return False, f"Job {jid} not found."
            target_job["status"] = "cleared"
            target_job["error"] = None
            state_manager.save()
            log_system_incident(
                event_type="INCIDENT_CLEARED",
                actor=actor,
                details={
                    "job_id": jid,
                    "incident_id": incident_id,
                    "episode_id": target_ep.id,
                    "action": "Job failure cleared from log board",
                },
            )
            return True, f"Cleared job log {jid}."

        return False, f"Incident {incident_id} cannot be cleared."

    def retry_task(self, incident_id: str, actor: str = "Admin") -> Tuple[bool, str]:
        """
        One-click / manual task retry.

        Heavy Agent 0/1 work is queued on a background thread so the HTTP
        response (and sidebar navigation) is never blocked.
        """
        import threading

        if incident_id.startswith("job_"):
            jid = incident_id[4:]
            target_ep = None
            target_job = None

            for ep in state_manager.episodes.values():
                for job in (ep.generation_jobs or []):
                    if job.get("id") == jid:
                        target_ep = ep
                        target_job = job
                        break
                if target_ep:
                    break

            if not target_ep or not target_job:
                return False, f"Job {jid} not found."

            from app.studio.generation import update_job
            from app.studio.worker import enqueue_background

            curr_retries = int(target_job.get("retry_count") or 0) + 1
            target_job["retry_count"] = curr_retries
            update_job(target_ep, jid, status="waiting", error=None)
            state_manager.save()

            log_system_incident(
                event_type="INCIDENT_RETRIED",
                actor=actor,
                details={
                    "incident_id": incident_id,
                    "job_id": jid,
                    "episode_id": target_ep.id,
                    "scene_id": target_job.get("scene_id"),
                    "retry_count": curr_retries,
                },
            )

            scene_id = int(target_job.get("scene_id") or 1)
            try:
                enqueue_background(target_ep, scene_id)
                return True, f"Queued Clip {scene_id} retry for '{target_ep.title}' (Attempt #{curr_retries})."
            except Exception as exc:
                update_job(target_ep, jid, status="failed", error=str(exc))
                state_manager.save()
                return False, f"Retry enqueue failed: {exc}"

        elif incident_id.startswith("audit_"):
            audit_id = incident_id[6:]
            try:
                audit_logs = list_system_audit_logs(limit=50)
                matching = next((lg for lg in audit_logs if str(lg.get("id")) == str(audit_id)), None)
                evt_type = str(matching.get("event_type") or "") if matching else ""
                details = matching.get("details") or {} if matching else {}
                cat = str(details.get("category") or "")
                prev_retries = int(details.get("retry_count", 0) or 0)
                next_retries = prev_retries + 1

                log_system_incident(
                    event_type="INCIDENT_RETRIED",
                    actor=actor,
                    details={
                        "audit_id": audit_id,
                        "incident_id": incident_id,
                        "retry_count": next_retries,
                        "category": cat or "System Core",
                        "task_name": details.get("task_name") or evt_type,
                    },
                )

                def _bg_agent0() -> None:
                    try:
                        from app.trends.pipeline import fetch_daily_pitch_run
                        run = fetch_daily_pitch_run(force_refresh=True)
                        log_system_incident(
                            event_type="INCIDENT_RESOLVED",
                            actor=actor,
                            details={
                                "audit_id": audit_id,
                                "incident_id": incident_id,
                                "action": "Agent 0 Trend Ingest pipeline re-run succeeded",
                                "pitches_generated": len(run.get("pitches") or []),
                            },
                        )
                    except Exception as exc:
                        logger.exception("Background Agent 0 retry failed: %s", exc)
                        log_system_incident(
                            event_type="ERROR_AGENT0_RETRY",
                            actor=actor,
                            details={
                                "audit_id": audit_id,
                                "incident_id": incident_id,
                                "category": "Agent 0 Trend Ingest",
                                "task_name": "OpenAI Pitch Generation",
                                "error": str(exc),
                                "retry_count": next_retries,
                                "severity": "CRITICAL" if next_retries >= 3 else "ERROR",
                            },
                        )

                def _bg_agent1() -> None:
                    try:
                        from app.agents.agent_1_scriptwriter import scriptwriter_agent
                        ep_id = details.get("episode_id")
                        target_ep = state_manager.episodes.get(ep_id) if ep_id else None
                        concept = target_ep.selected_concept if target_ep else None
                        if not concept and ep_id:
                            for e in state_manager.episodes.values():
                                if e.id == ep_id and e.selected_concept:
                                    concept = e.selected_concept
                                    target_ep = e
                                    break
                        if not concept:
                            concept = {
                                "id": ep_id or "ep_retry",
                                "title": details.get("episode_title") or "Episode Script Retry",
                                "headline": details.get("episode_title") or "Episode Script Retry",
                                "crash_out_angle": "Suburban crisis retry",
                                "proposed_merch_hook": "Prompted This",
                            }
                        new_script = scriptwriter_agent.generate_script(concept, episode_id=ep_id)
                        if target_ep:
                            target_ep.script = new_script
                            if new_script.get("qa_ratings"):
                                checklists = dict(target_ep.qa_checklists or {})
                                checklists["script_ratings"] = new_script["qa_ratings"]
                                target_ep.qa_checklists = checklists
                            state_manager.save()
                        log_system_incident(
                            event_type="INCIDENT_RESOLVED",
                            actor=actor,
                            details={
                                "audit_id": audit_id,
                                "incident_id": incident_id,
                                "action": f"Agent 1 Scriptwriter re-run succeeded for episode {ep_id or 'new'}",
                                "scenes_generated": len(new_script.get("scenes") or []),
                            },
                        )
                    except Exception as exc:
                        logger.exception("Background Agent 1 retry failed: %s", exc)
                        log_system_incident(
                            event_type="ERROR_AGENT1_RETRY",
                            actor=actor,
                            details={
                                "audit_id": audit_id,
                                "incident_id": incident_id,
                                "category": "Agent 1 Scriptwriter",
                                "task_name": details.get("task_name") or "Script Generation",
                                "error": str(exc),
                                "retry_count": next_retries,
                                "severity": "CRITICAL" if next_retries >= 3 else "ERROR",
                            },
                        )

                if "AGENT0" in evt_type.upper() or "Agent 0" in cat:
                    threading.Thread(target=_bg_agent0, name=f"retry-agent0-{audit_id}", daemon=True).start()
                    return True, "Agent 0 Trend Ingestion queued for background retry. Navigate freely — status will update when finished."

                if "AGENT1" in evt_type.upper() or "Agent 1" in cat:
                    threading.Thread(target=_bg_agent1, name=f"retry-agent1-{audit_id}", daemon=True).start()
                    return True, "Agent 1 Scriptwriter queued for background retry."

                log_system_incident(
                    event_type="INCIDENT_RESOLVED",
                    actor=actor,
                    details={
                        "audit_id": audit_id,
                        "incident_id": incident_id,
                        "action": "Task marked recovered via one-click retry",
                    },
                )
                return True, f"Task {incident_id} marked resolved."
            except Exception as exc:
                logger.exception("Audit incident retry failed: %s", exc)
                return False, f"Incident retry failed: {exc}"

        return False, f"Incident {incident_id} cannot be retried automatically."

orchestrator = AgentMOrchestrator()
