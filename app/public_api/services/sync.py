"""
Background job that keeps the website up to date.

Each new public episode gets spoiler-free copy and a category written by OpenAI.
Its images are normally made when the video is generated; any still missing (older
episodes) are made here. Failures are retried at most 3 times.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import requests

from app.config import config
from app.paths import abspath_from_public
from app.public_api import repository
from app.public_api.services import episodes as catalog
from app.studio import artwork

logger = logging.getLogger("app.public_api.sync")

_MAX_ATTEMPTS = 3
_RETRY_AFTER = timedelta(hours=1)
_INTERVAL_SEC = 60.0

_thread: Optional[threading.Thread] = None
_stop = threading.Event()
_run_lock = threading.Lock()

_COPY_PROMPT = (
    "You write website copy for Crash Out, a satirical animated family sitcom "
    "(Gary the dad, Linda the mom, Chris the teenage son, Chloe the young daughter). "
    "Return JSON with exactly these keys: "
    '"category": one of '
    + ", ".join(catalog.CATEGORIES)
    + "; "
    '"synopsis": one complete spoiler-free sentence, about 120 characters; '
    '"description": one or two complete sentences, about 280 characters. '
    "Never name real brands, publications, products, apps or real people."
)


def write_copy(record: Dict[str, Any], ep: Any, api_key: str) -> Dict[str, str]:
    model = (config.openai_model or "gpt-6-luna").strip()
    script = ep.script if isinstance(ep.script, dict) else {}
    brief = (
        f"Title: {record['title']}\n"
        f"Location: {script.get('location') or 'the family home'}\n"
        f"Characters: {', '.join(catalog.character_ids_of(ep))}\n"
        f"Story: {catalog.concept_text(ep)}\n"
    )
    resp = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _COPY_PROMPT},
                {"role": "user", "content": brief},
            ],
        },
        timeout=90,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"OpenAI returned {resp.status_code}: {resp.text[:300]}")
    body = resp.json()
    try:
        from app.infra.openai_usage import record_openai_usage

        record_openai_usage(
            body.get("usage") or {}, source="website_copy", model=model, episode_id=ep.id, user_id=ep.user_id
        )
    except Exception:
        logger.debug("OpenAI usage was not recorded", exc_info=True)

    data = json.loads(body["choices"][0]["message"]["content"])
    out = {key: " ".join(str(data.get(key) or "").split()) for key in ("synopsis", "description")}
    out = {key: value for key, value in out.items() if value}
    category = catalog.normalize_category(data.get("category"))
    if category in catalog.CATEGORIES:
        out["category"] = category
    return out


def _probe_duration(ep: Any) -> int:
    from app.infra.storage import presigned_video_url
    from app.studio.character_media import probe_audio_duration_sec

    local = abspath_from_public(catalog.video_url_of(ep))
    source = local if os.path.isfile(local) else presigned_video_url(local)
    seconds = probe_audio_duration_sec(source) if source else None
    return int(round(seconds)) if seconds else 0


def _may_try(record: Dict[str, Any]) -> bool:
    if record["attempts"] >= _MAX_ATTEMPTS:
        return False
    if not record["attempts"] or record["last_attempt_at"] is None:
        return True
    return datetime.now(timezone.utc) - record["last_attempt_at"] >= _RETRY_AFTER


def _write_missing_copy(record: Dict[str, Any], ep: Any) -> None:
    api_key = artwork.api_key_for(ep)
    if not api_key:
        return
    try:
        fields: Dict[str, Any] = dict(write_copy(record, ep, api_key))
        duration = _probe_duration(ep)
        if duration:
            fields["duration_sec"] = duration
        repository.update_episode_record(
            record["episode_id"], only_without_copy=True, ai_copy=True, attempts=0, last_error="", **fields
        )
    except Exception as exc:
        logger.warning("Website copy for %s failed: %s", record["slug"], exc)
        repository.update_episode_record(
            record["episode_id"], mark_attempt=True, attempts=record["attempts"] + 1,
            last_error=str(exc)[:500],
        )


_writing: set = set()
_writing_lock = threading.Lock()


def write_copy_soon(record: Dict[str, Any], ep: Any) -> None:
    """Write the copy now for a row the periodic job does not cover yet (episode still in the Studio)."""
    if record["ai_copy"] or not _may_try(record):
        return
    with _writing_lock:
        if ep.id in _writing:
            return
        _writing.add(ep.id)

    def _run() -> None:
        try:
            _write_missing_copy(record, ep)
        finally:
            with _writing_lock:
                _writing.discard(ep.id)

    threading.Thread(target=_run, daemon=True, name=f"website-copy-{ep.id}").start()


def run_once() -> None:
    """Add newly published episodes, then fill in whatever is still missing."""
    with _run_lock, repository.worker_lock() as owned:
        if not owned:
            return
        for record, ep in catalog.sync_records():
            if _stop.is_set():
                return
            if not record["ai_copy"] and _may_try(record):
                _write_missing_copy(record, ep)
            if not record["poster_file"] or not record["hero_file"]:
                try:
                    artwork.generate(ep, background=False)
                except Exception:
                    logger.warning("Artwork for %s failed", record["slug"], exc_info=True)


def start_website_sync() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()

    def _loop() -> None:
        _stop.wait(10)
        while not _stop.is_set():
            try:
                run_once()
            except Exception:
                logger.exception("Website sync failed")
            _stop.wait(_INTERVAL_SEC)

    _thread = threading.Thread(target=_loop, daemon=True, name="website-sync")
    _thread.start()


def stop_website_sync() -> None:
    _stop.set()
