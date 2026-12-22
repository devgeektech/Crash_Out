"""Mirror episode files into PostgreSQL so episode, pitch, and script tables stay current."""
from __future__ import annotations

import datetime
import json
import logging
import os
from typing import Any, Dict, Iterable, List, Optional

from app.db import get_conn, is_postgres

logger = logging.getLogger("app.studio.episode_db")

_PLATFORM_BY_CHANNEL = {
    "youtube_shorts": "youtube",
    "youtube": "youtube",
    "tiktok": "tiktok",
    "instagram_reels": "instagram",
    "instagram": "instagram",
    "shopify": "shopify",
}


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, default=str, ensure_ascii=False)


def _without_keys(value: Any, keys: Iterable[str]) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    removed = set(keys)
    return {key: item for key, item in value.items() if key not in removed}


_EPISODE_PAYLOAD_DUPLICATES = (
    "id",
    "title",
    "status",
    "current_gateway",
    "cultural_hook",
    "merch_punchline",
    "created_at",
    "updated_at",
    "episode_number",
    "user_id",
    "available_concepts",
    "script",
    "selected_concept",
)

_PITCH_PAYLOAD_DUPLICATES = (
    "title",
    "headline",
    "hook",
    "cultural_hook",
    "synopsis",
    "premise",
    "description",
    "target_audience",
    "youth_sentiment_summary",
    "merch_idea",
    "proposed_merch_hook",
    "suggested_merch",
    "pitch_number",
    "rank",
)

_SCRIPT_PAYLOAD_DUPLICATES = (
    "scene_title",
    "title",
    "dialogue",
    "visual_prompt",
    "vidu_prompt",
    "audio_prompt",
    "sfx",
    "duration_sec",
    "video_number",
    "scene_id",
    "characters",
    "character",
)


def pitch_payload(pitch: Dict[str, Any], title: str, merch_idea: str) -> Dict[str, Any]:
    """Drop pitch payload fields that repeat the title or merch_idea columns."""
    payload = _without_keys(pitch, _PITCH_PAYLOAD_DUPLICATES)
    if "episode_name" in payload and _text(payload.get("episode_name")) == title:
        payload.pop("episode_name", None)
    if "merch_punchline" in payload and _text(payload.get("merch_punchline")) == merch_idea:
        payload.pop("merch_punchline", None)
    return payload


def script_payload(scene: Dict[str, Any], visual_prompt: str, duration: int) -> Dict[str, Any]:
    """Drop script payload fields that repeat the visual_prompt or duration_sec columns."""
    payload = _without_keys(scene, _SCRIPT_PAYLOAD_DUPLICATES)
    if "source_prompt" in payload and _text(payload.get("source_prompt")) == visual_prompt:
        payload.pop("source_prompt", None)
    if "vidu_duration_sec" in payload:
        try:
            same_duration = int(payload.get("vidu_duration_sec")) == int(duration)
        except (TypeError, ValueError):
            same_duration = False
        if same_duration:
            payload.pop("vidu_duration_sec", None)
    return payload


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str, ensure_ascii=False)
    return str(value)


def _epoch(value: Any) -> Optional[datetime.datetime]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return datetime.datetime.fromtimestamp(number, tz=datetime.timezone.utc)


def _as_dict(ep: Any) -> Dict[str, Any]:
    if isinstance(ep, dict):
        return ep
    if hasattr(ep, "model_dump"):
        return ep.model_dump()
    if hasattr(ep, "dict"):
        return ep.dict()
    return {}


def platform_for_channel(channel: str) -> str:
    key = str(channel or "").strip().lower()
    return _PLATFORM_BY_CHANNEL.get(key, key)


def _selected_number(concepts: List[Dict[str, Any]], selected: Any) -> Optional[int]:
    if not isinstance(selected, dict):
        return None
    selected_id = selected.get("id")
    selected_title = selected.get("title") or selected.get("headline")
    for idx, concept in enumerate(concepts, start=1):
        if selected_id and concept.get("id") == selected_id:
            return int(concept.get("pitch_number") or concept.get("rank") or idx)
        title = concept.get("title") or concept.get("headline")
        if selected_title and title == selected_title:
            return int(concept.get("pitch_number") or concept.get("rank") or idx)
    return None


def sync_episode_record(ep: Any) -> None:
    """Upsert one episode and replace its pitch and script rows."""
    if not is_postgres():
        return
    data = _as_dict(ep)
    episode_id = str(data.get("id") or "").strip()
    if not episode_id:
        return
    try:
        with get_conn() as conn:
            _upsert_episode(conn, data)
            _replace_pitches(conn, data)
            _replace_scripts(conn, data)
            _sync_publish_results(conn, data)
    except Exception as exc:
        logger.warning("Could not mirror episode %s to PostgreSQL: %s", episode_id, exc)


def delete_episode_record(episode_id: str) -> None:
    if not is_postgres() or not episode_id:
        return
    try:
        with get_conn() as conn:
            conn.execute("DELETE FROM episodes WHERE id = ?", (str(episode_id),))
    except Exception as exc:
        logger.warning("Could not remove episode %s from PostgreSQL: %s", episode_id, exc)


def sync_episode_files() -> int:
    """Copy every saved episode.json into PostgreSQL."""
    if not is_postgres():
        return 0
    from app.paths import EPISODES_DIR, OUTPUT_DIR

    paths: List[str] = []
    for parent in (EPISODES_DIR, OUTPUT_DIR):
        if not os.path.isdir(parent):
            continue
        for name in os.listdir(parent):
            path = os.path.join(parent, name, "episode.json")
            if name.startswith("ep_") and os.path.isfile(path):
                paths.append(path)

    count = 0
    seen = set()
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as exc:
            logger.warning("Could not read %s: %s", path, exc)
            continue
        if not isinstance(data, dict):
            continue
        episode_id = str(data.get("id") or "")
        if not episode_id or episode_id in seen:
            continue
        seen.add(episode_id)
        sync_episode_record(data)
        count += 1
    return count


def _upsert_episode(conn, data: Dict[str, Any]) -> None:
    user_id = data.get("user_id")
    try:
        user_id = int(user_id) if user_id is not None else None
    except (TypeError, ValueError):
        user_id = None
    if user_id is not None:
        row = conn.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            user_id = None

    created = _epoch(data.get("created_at"))
    updated = _epoch(data.get("updated_at"))
    conn.execute(
        """
        INSERT INTO episodes (
            id, title, status, episode_number, current_gateway,
            cultural_hook, merch_punchline, payload, user_id, created_at, updated_at
        ) VALUES (
            ?, ?, ?, ?, ?,
            ?, ?, ?::jsonb, ?,
            COALESCE(?, NOW()), COALESCE(?, NOW())
        )
        ON CONFLICT (id) DO UPDATE SET
            title = EXCLUDED.title,
            status = EXCLUDED.status,
            episode_number = EXCLUDED.episode_number,
            current_gateway = EXCLUDED.current_gateway,
            cultural_hook = EXCLUDED.cultural_hook,
            merch_punchline = EXCLUDED.merch_punchline,
            payload = EXCLUDED.payload,
            user_id = EXCLUDED.user_id,
            created_at = EXCLUDED.created_at,
            updated_at = EXCLUDED.updated_at
        """,
        (
            str(data.get("id")),
            str(data.get("title") or "Untitled Episode")[:255],
            str(data.get("status") or "DRAFT")[:50],
            int(data.get("episode_number") or 0),
            int(data.get("current_gateway") or 1),
            _text(data.get("cultural_hook")),
            _text(data.get("merch_punchline")),
            _json(_without_keys(data, _EPISODE_PAYLOAD_DUPLICATES)),
            user_id,
            created,
            updated,
        ),
    )


def _replace_pitches(conn, data: Dict[str, Any]) -> None:
    episode_id = str(data.get("id"))
    concepts = [c for c in (data.get("available_concepts") or []) if isinstance(c, dict)]
    selected = _selected_number(concepts, data.get("selected_concept"))
    conn.execute("DELETE FROM pitches WHERE episode_id = ?", (episode_id,))
    used = set()
    selected_written = False
    for idx, pitch in enumerate(concepts, start=1):
        number = int(pitch.get("pitch_number") or pitch.get("rank") or idx)
        if number in used:
            number = idx
            while number in used:
                number += 1
        used.add(number)
        if selected is not None:
            is_selected = selected == number
        else:
            is_selected = bool(pitch.get("is_selected")) and not selected_written
        title = str(pitch.get("title") or pitch.get("headline") or f"Pitch {number}")[:255]
        merch_idea = _text(
            pitch.get("merch_idea")
            or pitch.get("proposed_merch_hook")
            or pitch.get("suggested_merch")
            or pitch.get("merch_punchline")
        )
        conn.execute(
            """
            INSERT INTO pitches (
                episode_id, pitch_number, title, hook, synopsis,
                target_audience, merch_idea, is_selected, payload, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, NOW())
            """,
            (
                episode_id,
                number,
                title,
                _text(pitch.get("hook") or pitch.get("cultural_hook")),
                _text(pitch.get("synopsis") or pitch.get("premise") or pitch.get("description")),
                _text(pitch.get("target_audience") or pitch.get("youth_sentiment_summary"))[:255],
                merch_idea,
                is_selected,
                _json(pitch_payload(pitch, title, merch_idea)),
            ),
        )
        if is_selected:
            selected_written = True


def _replace_scripts(conn, data: Dict[str, Any]) -> None:
    episode_id = str(data.get("id"))
    script = data.get("script") if isinstance(data.get("script"), dict) else {}
    scenes = [s for s in (script.get("scenes") or []) if isinstance(s, dict)]
    conn.execute("DELETE FROM scripts WHERE episode_id = ?", (episode_id,))
    used = set()
    for idx, scene in enumerate(scenes, start=1):
        try:
            number = int(scene.get("video_number") or scene.get("scene_id") or idx)
        except (TypeError, ValueError):
            number = idx
        if number in used:
            number = idx
            while number in used:
                number += 1
        used.add(number)
        characters = scene.get("character") or scene.get("character_id") or scene.get("characters") or ""
        if isinstance(characters, list):
            names = []
            for item in characters:
                if isinstance(item, dict):
                    names.append(str(item.get("name") or item.get("character") or item.get("id") or ""))
                else:
                    names.append(str(item))
            characters = ", ".join(name for name in names if name)
        try:
            duration = int(scene.get("duration_sec") or scene.get("duration") or scene.get("vidu_duration_sec") or 11)
        except (TypeError, ValueError):
            duration = 11
        visual_prompt = _text(scene.get("visual_prompt") or scene.get("vidu_prompt") or scene.get("prompt") or scene.get("video_prompt"))
        conn.execute(
            """
            INSERT INTO scripts (
                episode_id, video_number, scene_title, character, dialogue,
                visual_prompt, audio_prompt, duration_sec, payload, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, NOW())
            """,
            (
                episode_id,
                number,
                str(scene.get("scene_title") or scene.get("title") or f"Scene {number}")[:255],
                _text(characters)[:100],
                _text(scene.get("dialogue") or scene.get("dialogue_text") or scene.get("text")),
                visual_prompt,
                _text(scene.get("audio_prompt") or scene.get("audio") or scene.get("sfx")),
                duration,
                _json(script_payload(scene, visual_prompt, duration)),
            ),
        )


def _sync_publish_results(conn, data: Dict[str, Any]) -> None:
    results = data.get("publish_results")
    if not isinstance(results, dict):
        return
    episode_id = str(data.get("id"))
    user_id = data.get("user_id")
    try:
        user_id = int(user_id) if user_id is not None else None
    except (TypeError, ValueError):
        user_id = None
    for channel, result in results.items():
        if not isinstance(result, dict):
            continue
        platform = platform_for_channel(str(channel))
        if platform not in {"youtube", "tiktok", "instagram", "shopify"}:
            continue
        status = str(result.get("status") or "pending")[:32]
        external_id = str(result.get("publish_id") or result.get("media_id") or result.get("video_id") or result.get("id") or "")
        existing = conn.execute(
            """
            SELECT id FROM publish_jobs
            WHERE episode_id = ? AND platform = ? AND status = ? AND external_media_id = ?
            LIMIT 1
            """,
            (episode_id, platform, status, external_id[:255]),
        ).fetchone()
        if existing:
            continue
        account_id = _active_account_id(conn, user_id, platform)
        published_at = _epoch(result.get("published_at")) if status == "published" else None
        stored = dict(result)
        stored.setdefault("channel", channel)
        if str(stored.get("status") or "") == status:
            stored.pop("status", None)
        if str(stored.get("platform") or "") == platform:
            stored.pop("platform", None)
        if str(stored.get("channel") or "") == platform:
            stored.pop("channel", None)
        conn.execute(
            """
            INSERT INTO publish_jobs (
                episode_id, user_id, platform, social_account_id, status,
                external_media_id, external_url, error_message, result,
                created_at, published_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, COALESCE(?, NOW()), ?)
            """,
            (
                episode_id,
                user_id,
                platform,
                account_id,
                status,
                external_id[:255],
                str(result.get("url") or ""),
                "" if status == "published" else str(result.get("message") or ""),
                _json(stored),
                published_at,
                published_at,
            ),
        )


def _active_account_id(conn, user_id: Optional[int], platform: str) -> Optional[int]:
    if user_id is None:
        return None
    row = conn.execute(
        """
        SELECT id FROM social_accounts
        WHERE user_id = ? AND platform = ? AND is_active = TRUE
        ORDER BY id DESC
        LIMIT 1
        """,
        (int(user_id), platform),
    ).fetchone()
    return int(row["id"]) if row else None


def sync_many(episodes: Iterable[Any]) -> None:
    for ep in episodes:
        sync_episode_record(ep)
