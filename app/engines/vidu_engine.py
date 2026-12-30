"""
Vidu AI video engine — Vidu Q4 Preview (Video) only.

Q4 Preview has no text-to-video. We use:
  POST /ent/v2/reference2video  (character PNGs + optional voice MP3s + prompt)
  GET  /ent/v2/tasks/{id}/creations

Each episode = ~5 × ~11s scenes with ≤3 voice refs per request, then FFmpeg merge to ~55s master.
"""
from __future__ import annotations

import base64
import logging
import mimetypes
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import requests
from requests.exceptions import RequestException, SSLError

from app.config import config
from app.engines.base import BaseVideoEngine, VideoJobResult
from app.paths import CHARACTERS_DIR, HEIGHT_REF_PATH, HEIGHT_REF_SOURCE_PATH, OUTPUT_DIR, public_url
from app.core.personas import (
    CHARACTERS,
    MAX_VIDU_SOUNDS,
    SCENE_DURATION_SEC,
    VIDU_PROMPT_MAX_CHARS,
    characters_in_scene,
    get_vidu_character_persona_prompt,
)
from app.core.prompts import (
    build_scene_prompt,
    ensure_height_ref_in_prompt,
    ordered_cast_for_vidu,
    prepare_api_prompt,
    should_attach_height_ref,
    speakers_in_scene,
)
from app.core.vidu_guardrails import apply_vidu_prompt_guardrails, audit_rejection_help

logger = logging.getLogger("app.engines.vidu")

CHAR_DIR = CHARACTERS_DIR
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(CHAR_DIR, exist_ok=True)

POLL_INTERVAL_SEC = 5
DOWNLOAD_RETRIES = 5
CREATE_NETWORK_RETRIES = 5
Q4_MODEL = "viduq4-preview"
MAX_REFERENCE_IMAGES = 7  # stay well under Q4's 15 + keep request body small
# Vidu docs: each reference audio 3–12s, mp3, ≤50MB; POST body ≤20MB.
# Encoding MUST be data:video/mp3;base64,... (not audio/mpeg).
_MAX_SOUND_BYTES = 4 * 1024 * 1024  # keep request lean (~4MB per sample)

_TRANSIENT_NET_MARKERS = (
    "ssleoferror",
    "unexpected_eof_while_reading",
    "eof occurred in violation of protocol",
    "ssl:",
    "sslerror",
    "max retries exceeded",
    "connectionreset",
    "connection aborted",
    "connectionreseterror",
    "remotdisconnected",
    "remote end closed",
    "timed out",
    "timeout",
    "temporarily unavailable",
    "name resolution",
    "nameresolutionerror",
    "getaddrinfo failed",
    "failed to resolve",
    "name or service not known",
    "nodename nor servname",
    "failed to establish a new connection",
)

_DNS_NET_MARKERS = (
    "nameresolutionerror",
    "getaddrinfo failed",
    "failed to resolve",
    "name or service not known",
    "nodename nor servname",
    "name resolution",
)


def is_dns_vidu_network_error(exc: BaseException | str) -> bool:
    """True when api.vidu.com cannot be resolved (offline / DNS / VPN blip)."""
    text = str(exc or "").lower()
    if not text:
        return False
    return any(m in text for m in _DNS_NET_MARKERS)


def is_transient_vidu_network_error(exc: BaseException | str) -> bool:
    """True for TLS/connect blips that are safe to retry (no Vidu task created yet)."""
    text = str(exc or "").lower()
    if not text:
        return False
    if any(m in text for m in _TRANSIENT_NET_MARKERS):
        return True
    return isinstance(
        exc,
        (
            SSLError,
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        ),
    )


def format_vidu_network_error(exc: BaseException, *, where: str = "Vidu API") -> str:
    """
    Short, actionable message for UI/jobs while keeping the raw exception in logs.
    """
    raw = str(exc).strip() or exc.__class__.__name__
    lower = raw.lower()
    if is_dns_vidu_network_error(exc):
        reason = (
            "DNS could not resolve api.vidu.com "
            "(check internet, VPN, or DNS settings)."
        )
    elif "unexpected_eof_while_reading" in lower or "ssleoferror" in lower:
        reason = (
            "TLS connection to api.vidu.com dropped mid-handshake "
            "(SSLEOFError / UNEXPECTED_EOF_WHILE_READING). "
            "Usually transient network, VPN, proxy, or antivirus HTTPS inspection."
        )
    elif "max retries exceeded" in lower:
        reason = (
            "Could not reach api.vidu.com after multiple connection attempts "
            "(Max retries exceeded)."
        )
    elif "timed out" in lower or "timeout" in lower:
        reason = "Timed out talking to api.vidu.com."
    elif isinstance(exc, SSLError) or "ssl" in lower:
        reason = "SSL/TLS error talking to api.vidu.com."
    else:
        reason = f"Network error talking to api.vidu.com ({exc.__class__.__name__})."
    snippet = raw.replace("\n", " ")
    return f"{where}: {reason} Detail: {snippet}"


def _request_with_retries(
    method: str,
    url: str,
    *,
    retries: int = CREATE_NETWORK_RETRIES,
    timeout: float | Tuple[float, float] = 120,
    label: str = "Vidu request",
    **kwargs: Any,
) -> requests.Response:
    """
    Retry transient SSL/connection failures. Does not retry HTTP 4xx/5xx bodies —
    those are returned so callers can raise domain-specific errors.

    DNS failures fail fast (no multi-second retry storm) and log without stack traces.
    """
    last_exc: Optional[BaseException] = None
    attempts = max(1, int(retries))
    for attempt in range(1, attempts + 1):
        try:
            logger.info(
                "%s · %s %s · attempt=%d/%d",
                label,
                method.upper(),
                url,
                attempt,
                attempts,
            )
            resp = requests.request(method, url, timeout=timeout, **kwargs)
            return resp
        except RequestException as exc:
            last_exc = exc
            transient = is_transient_vidu_network_error(exc)
            dns_fail = is_dns_vidu_network_error(exc)
            # DNS / expected connect blips: one-line warning (no traceback spam).
            # Unexpected errors keep a traceback on the final attempt only.
            logger.warning(
                "%s network failure · attempt=%d/%d · transient=%s · dns=%s · type=%s · %s",
                label,
                attempt,
                attempts,
                transient,
                dns_fail,
                exc.__class__.__name__,
                format_vidu_network_error(exc, where=label),
                exc_info=(not dns_fail and not transient and attempt >= attempts),
            )
            # DNS won't heal in 1.5s — stop immediately.
            if dns_fail or not transient or attempt >= attempts:
                break
            sleep_for = min(30.0, 1.5 * (2 ** (attempt - 1)))
            logger.info("%s retrying in %.1fs …", label, sleep_for)
            time.sleep(sleep_for)
    assert last_exc is not None
    raise last_exc


class ResumableViduError(RuntimeError):
    """Task exists on Vidu; safe to poll/download again without recreating."""

    def __init__(self, message: str, *, task_id: str, credits: Optional[float] = None):
        super().__init__(message)
        self.task_id = str(task_id)
        self.credits = credits
        self.resumable = True


class ViduEngine(BaseVideoEngine):
    def __init__(self):
        super().__init__(name="Vidu AI (Q4 Preview Video)", platform_id="vidu")
        self.base_url = config.vidu_base_url.rstrip("/")
        self.api_key = (config.vidu_api_key or "").strip()
        self.account_email = config.vidu_email
        self.model = (config.vidu_model or Q4_MODEL).strip() or Q4_MODEL
        self.reference_model = (
            (config.vidu_reference_model or self.model).strip() or self.model
        )
        self.resolution = config.vidu_resolution
        self.aspect_ratio = config.video_aspect_ratio
        self.poll_timeout_sec = config.vidu_poll_timeout_sec
        self.prompt_max_chars = int(
            getattr(config, "vidu_prompt_max_chars", VIDU_PROMPT_MAX_CHARS)
        )

    def _get_headers(self) -> Dict[str, str]:
        if not self.api_key:
            raise RuntimeError(
                "VIDU_API_KEY is missing. Add it in .env or studio settings."
            )
        return {
            "Content-Type": "application/json",
            "Authorization": f"Token {self.api_key}",
            "User-Agent": "CrashOut-Pipeline/3.2-Q4",
        }

    def test_connection(self) -> Dict[str, Any]:
        start = time.time()
        if not self.api_key:
            return {
                "connected": False,
                "platform": "Vidu AI",
                "model": self.model,
                "authenticated": False,
                "latency_sec": 0.0,
                "message": "No VIDU_API_KEY configured.",
                "prompt_max_chars": self.prompt_max_chars,
            }
        try:
            res = requests.get(
                f"{self.base_url}/ent/v2/tasks/healthcheck-probe/creations",
                headers=self._get_headers(),
                timeout=10,
            )
            latency = round(time.time() - start, 3)
            authenticated = res.status_code not in (401, 403)
            return {
                "connected": True,
                "platform": "Vidu AI",
                "model": self.model,
                "reference_model": self.reference_model,
                "status_code": res.status_code,
                "authenticated": authenticated,
                "latency_sec": latency,
                "prompt_max_chars": self.prompt_max_chars,
                "scene_duration_sec": SCENE_DURATION_SEC,
                "account": self.account_email,
                "message": (
                    f"Vidu Q4 Preview reachable. Auth "
                    f"{'OK' if authenticated else 'FAILED'}."
                ),
            }
        except Exception as exc:
            return {
                "connected": False,
                "platform": "Vidu AI",
                "model": self.model,
                "authenticated": False,
                "latency_sec": round(time.time() - start, 3),
                "error": str(exc),
                "message": "Could not reach Vidu API.",
            }

    def build_vidu_prompt(
        self, character_id: str, scene_action: str = "", script_text: str = ""
    ) -> str:
        # Never mid-string truncate — return the full persona prompt.
        return get_vidu_character_persona_prompt(character_id, script_text)

    def build_scene_prompt(self, scene_data: Dict[str, Any]) -> str:
        # Editable source prompts are sent complete (no strip / no truncate).
        source = (scene_data.get("source_prompt") or "").strip()
        if source:
            return source
        cast = ordered_cast_for_vidu(scene_data)
        prompt = prepare_api_prompt(
            scene_data, cast=cast, max_chars=self.prompt_max_chars
        ) or scene_data.get("vidu_prompt") or build_scene_prompt(
            scene_data, cast=cast, max_chars=self.prompt_max_chars
        )
        # Never mid-string slice with [:N] / "…". Over-budget prompts must already
        # have been rebuilt via whole-section omit in build_scene_prompt.
        return prompt or ""

    def _resolve_character_image(self, character_id: str) -> Optional[str]:
        cid = character_id.lower()
        candidates = [
            os.path.join(CHAR_DIR, f"{cid}_9x16.png"),
            # Legacy fallbacks (pre-dedupe) + static pack.
            os.path.join(CHAR_DIR, f"{cid}.png"),
            os.path.join(CHAR_DIR, f"{cid}_full.png"),
            os.path.join(CHAR_DIR, f"{cid}_avatar.png"),
            os.path.join(
                os.path.dirname(__file__),
                "..",
                "static",
                "assets",
                "characters",
                f"{cid}.png",
            ),
        ]
        for path in candidates:
            if path and os.path.exists(path) and os.path.getsize(path) > 1000:
                return path
        return None

    def _resolve_character_audio(self, character_id: str) -> Optional[str]:
        """Resolve uploaded voice sample path from Character Library / characters/."""
        cid = (character_id or "").lower().strip()
        if not cid:
            return None
        try:
            from app.studio.characters import find_character

            entry = find_character(cid) or {}
            sample = str((entry.get("voice") or {}).get("sample_file") or "").strip()
            if sample:
                path = sample if os.path.isabs(sample) else os.path.join(CHAR_DIR, sample)
                if os.path.isfile(path) and os.path.getsize(path) > 1000:
                    return path
        except Exception:
            pass
        # Filename fallbacks when library entry is missing sample_file.
        for name in (
            f"{cid}_voice_sample.mp3",
            f"{cid}_voice.mp3",
            f"{cid}_voice_sample.wav",
        ):
            path = os.path.join(CHAR_DIR, name)
            if os.path.isfile(path) and os.path.getsize(path) > 1000:
                return path
        return None

    def _image_to_data_uri(self, image_path: str, *, flatten_white: bool = False) -> str:
        mime, _ = mimetypes.guess_type(image_path)
        if mime not in {"image/png", "image/jpeg", "image/jpg", "image/webp"}:
            mime = "image/png"
        if flatten_white:
            from app.studio.character_media import flatten_portrait_on_white

            raw = flatten_portrait_on_white(image_path)
            mime = "image/png"
        else:
            with open(image_path, "rb") as fh:
                raw = fh.read()
        encoded = base64.b64encode(raw).decode("ascii")
        return f"data:{mime};base64,{encoded}"

    def _normalize_voice_for_vidu(self, audio_path: str) -> str:
        """
        Root fix for AudioFormatInvalid: library samples must be MP3 3–12s.
        Rewrite out-of-range files in place, then encode as data:video/mp3.
        """
        from app.studio.character_media import (
            VIDU_SOUND_TARGET_SEC,
            ensure_vidu_ready_voice_file,
            probe_audio_duration_sec,
            voice_duration_is_vidu_ready,
        )

        src = os.path.abspath(audio_path)
        try:
            meta = ensure_vidu_ready_voice_file(src, target_sec=VIDU_SOUND_TARGET_SEC)
        except ValueError as exc:
            raise RuntimeError(
                f"AudioFormatInvalid risk: {exc}. Re-upload a clean 3–12s MP3 "
                f"voice sample for this character."
            ) from exc

        prepared = os.path.abspath(str(meta.get("path") or src))
        dur = meta.get("duration_sec")
        if dur is None:
            dur = probe_audio_duration_sec(prepared)
        if not voice_duration_is_vidu_ready(dur):
            raise RuntimeError(
                f"AudioFormatInvalid risk: prepared voice is {dur}s "
                f"(Vidu requires 3–12s): {prepared}"
            )
        if os.path.getsize(prepared) > _MAX_SOUND_BYTES:
            raise RuntimeError(
                f"Voice sample too large for Vidu POST body: {prepared} "
                f"({os.path.getsize(prepared)} bytes > {_MAX_SOUND_BYTES})"
            )
        if meta.get("rewritten"):
            logger.info(
                "Vidu voice library rewritten · file=%s · dur=%.2fs · note=%s",
                os.path.basename(prepared),
                float(dur or 0),
                meta.get("message") or "",
            )
        return prepared

    def _audio_to_data_uri(self, audio_path: str) -> str:
        # Vidu docs require: data:video/mp3;base64,{base64}
        prepared = self._normalize_voice_for_vidu(audio_path)
        with open(prepared, "rb") as fh:
            raw = fh.read()
        encoded = base64.b64encode(raw).decode("ascii")
        return f"data:video/mp3;base64,{encoded}"

    def _resolve_height_ref_path(self) -> Optional[str]:
        """Prefer lean JPEG for POST size; fall back to master PNG."""
        for path in (HEIGHT_REF_PATH, HEIGHT_REF_SOURCE_PATH):
            if path and os.path.isfile(path) and os.path.getsize(path) > 1000:
                return path
        return None

    def _collect_reference_images(
        self, scene_data: Dict[str, Any]
    ) -> Tuple[List[str], List[str], int]:
        """Attach speakers first, then optional height chart (order = prompt bindings).

        Returns (image_data_uris, cast_ids_in_image_order, cast_image_count) where
        cast_image_count is the number of face/clothes slots before any height chart.
        """
        # Reserve one slot for the scale chart when ≥2 speakers share the clip.
        reserve = 1 if should_attach_height_ref(ordered_cast_for_vidu(scene_data)) else 0
        max_cast = max(1, MAX_REFERENCE_IMAGES - reserve)
        ordered = ordered_cast_for_vidu(
            scene_data, max_images=min(MAX_VIDU_SOUNDS, max_cast)
        )
        images: List[str] = []
        attached_cast: List[str] = []
        for cid in ordered:
            path = self._resolve_character_image(cid)
            if path:
                images.append(self._image_to_data_uri(path, flatten_white=True))
                attached_cast.append(cid)
        cast_image_count = len(images)
        if (
            cast_image_count >= 2
            and should_attach_height_ref(attached_cast)
            and len(images) < MAX_REFERENCE_IMAGES
        ):
            height_path = self._resolve_height_ref_path()
            if height_path:
                images.append(self._image_to_data_uri(height_path))
                logger.info(
                    "Vidu height ref attached · file=%s · slot=%d",
                    os.path.basename(height_path),
                    len(images),
                )
        logger.info(
            "Vidu reference images · cast=%s · attached=%d · height=%s",
            attached_cast,
            cast_image_count,
            len(images) > cast_image_count,
        )
        return images, attached_cast, cast_image_count

    def _collect_reference_sounds(
        self, scene_data: Dict[str, Any]
    ) -> Tuple[List[str], List[str]]:
        """
        Up to 3 voice samples for speakers in this clip.
        Returns (data_uris, character_ids_in_sounds_order).
        """
        speakers = speakers_in_scene(scene_data, max_speakers=MAX_VIDU_SOUNDS)
        if not speakers:
            speakers = characters_in_scene(scene_data)[:MAX_VIDU_SOUNDS]
        sounds: List[str] = []
        sound_cast: List[str] = []
        for cid in speakers:
            if len(sounds) >= MAX_VIDU_SOUNDS:
                break
            path = self._resolve_character_audio(cid)
            if not path:
                logger.warning("No voice sample for character=%s — skipping sounds[] slot", cid)
                continue
            try:
                from app.studio.character_media import probe_audio_duration_sec

                prepared = self._normalize_voice_for_vidu(path)
                prep_dur = probe_audio_duration_sec(prepared)
                sounds.append(self._audio_to_data_uri(path))
                sound_cast.append(cid)
                logger.info(
                    "Vidu sound ready · character=%s · src=%s · prepared=%s · dur=%s",
                    cid,
                    os.path.basename(path),
                    os.path.basename(prepared),
                    f"{prep_dur:.2f}s" if prep_dur is not None else "unknown",
                )
            except Exception as exc:
                logger.exception("Skipping voice for %s: %s", cid, exc)
                continue
        return sounds, sound_cast

    def _create_task(
        self,
        prompt: str,
        duration: int,
        images: List[str],
        sounds: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        if not images:
            raise RuntimeError(
                "Vidu Q4 Preview requires character reference images. "
                "Expected PNGs in characters/."
            )

        # Send prompt as-is (no strip / no hard truncate) — user-editable full text.
        prompt = prompt or ""

        duration = max(3, min(int(duration), 16))
        headers = self._get_headers()
        endpoint = f"{self.base_url}/ent/v2/reference2video"
        payload: Dict[str, Any] = {
            "model": self.reference_model,
            "prompt": prompt,
            "images": images[:MAX_REFERENCE_IMAGES],
            "duration": duration,
            "aspect_ratio": self.aspect_ratio,
            "resolution": self.resolution,
            "audio": True,
        }
        if sounds:
            payload["sounds"] = sounds[:MAX_VIDU_SOUNDS]
        mode = "reference2video"

        logger.info(
            "Vidu create · model=%s · resolution=%s · duration=%ss · images=%d · sounds=%d · prompt_chars=%d",
            payload.get("model"),
            payload.get("resolution"),
            duration,
            len(payload.get("images") or []),
            len(sounds or []),
            len(prompt),
        )
        try:
            resp = _request_with_retries(
                "POST",
                endpoint,
                headers=headers,
                json=payload,
                timeout=120,
                retries=CREATE_NETWORK_RETRIES,
                label="Vidu create reference2video",
            )
        except RequestException as exc:
            friendly = format_vidu_network_error(
                exc, where="Vidu create /ent/v2/reference2video"
            )
            logger.error(
                "Vidu create aborted after retries · %s · raw=%r",
                friendly,
                exc,
                exc_info=True,
            )
            raise RuntimeError(friendly) from exc

        if resp.status_code not in (200, 201):
            body = (resp.text or "")[:800]
            logger.error(
                "Vidu create HTTP %s · body=%s",
                resp.status_code,
                body,
            )
            raise RuntimeError(
                f"Vidu {mode} create failed HTTP {resp.status_code}: {body[:500]}"
            )

        data = resp.json()
        task_id = data.get("task_id") or data.get("id")
        if not task_id:
            logger.error("Vidu create response missing task_id · payload=%s", data)
            raise RuntimeError(f"Vidu create response missing task_id: {data}")
        logger.info("Vidu task created · task_id=%s", task_id)
        data["_mode"] = mode
        data["_endpoint"] = endpoint
        data["_model"] = payload.get("model")
        data["_prompt_chars"] = len(prompt)
        data["_sound_count"] = len(sounds or [])
        return data

    @staticmethod
    def _credits_from_vidu_response(*payloads: Any) -> Optional[float]:
        """Pick the dynamic credit charge Vidu returns (create and/or poll body)."""
        for data in payloads:
            if not isinstance(data, dict):
                continue
            # Prefer the documented field first.
            for key in ("credits", "credits_used", "credit", "consume_credits"):
                raw = data.get(key)
                if isinstance(raw, bool):
                    continue
                if isinstance(raw, (int, float)):
                    return float(raw)
                if isinstance(raw, str) and raw.strip():
                    try:
                        return float(raw.strip())
                    except ValueError:
                        continue
            usage = data.get("usage")
            if isinstance(usage, dict):
                for key in ("credits", "credits_used", "credit"):
                    raw = usage.get(key)
                    if isinstance(raw, (int, float)):
                        return float(raw)
        return None

    def _poll_task(self, task_id: str) -> Dict[str, Any]:
        """Poll until success/failed/deadline. Transient network errors never abort early."""
        headers = self._get_headers()
        url = f"{self.base_url}/ent/v2/tasks/{task_id}/creations"
        deadline = time.time() + self.poll_timeout_sec
        last_state = None
        network_failures = 0

        while time.time() < deadline:
            try:
                resp = requests.get(url, headers=headers, timeout=45)
            except requests.RequestException as exc:
                network_failures += 1
                # Keep waiting until the overall deadline — this is what lost Scene 3 before.
                sleep_for = min(45, POLL_INTERVAL_SEC * max(1, min(network_failures, 6)))
                logger.warning(
                    "Vidu poll network error · task_id=%s · streak=%d · retry_in=%ss · type=%s · %s",
                    task_id,
                    network_failures,
                    sleep_for,
                    exc.__class__.__name__,
                    format_vidu_network_error(exc, where="Vidu poll"),
                    exc_info=True,
                )
                time.sleep(sleep_for)
                continue

            if resp.status_code in (429, 500, 502, 503, 504):
                network_failures += 1
                sleep_for = min(45, POLL_INTERVAL_SEC * max(1, min(network_failures, 6)))
                logger.warning(
                    "Vidu poll HTTP %s · task_id=%s · streak=%d · retry_in=%ss",
                    resp.status_code,
                    task_id,
                    network_failures,
                    sleep_for,
                )
                time.sleep(sleep_for)
                continue

            if resp.status_code not in (200, 201):
                # Unexpected API response — still resumable later via task id.
                raise ResumableViduError(
                    f"Vidu poll failed HTTP {resp.status_code} for task {task_id}: "
                    f"{(resp.text or '')[:500]}",
                    task_id=task_id,
                )

            network_failures = 0
            data = resp.json() if resp.content else {}
            state = str(data.get("state", "")).lower()
            if state != last_state:
                logger.info(
                    "Vidu poll · task_id=%s · state=%s · credits=%s",
                    task_id,
                    state or "(empty)",
                    data.get("credits"),
                )
                last_state = state
            if state == "success":
                return data
            if state == "failed":
                err = data.get("err_code") or data.get("err_msg") or data.get("error") or data
                err_text = str(err)
                if "AuditSubmitIllegal" in err_text or "audit" in err_text.lower():
                    # Prefer the pre-guardrail text when available for better diagnostics.
                    raise RuntimeError(
                        audit_rejection_help(
                            getattr(self, "_last_raw_prompt", None)
                            or getattr(self, "_last_guarded_prompt", None)
                            or ""
                        )
                    )
                if "AudioFormatInvalid" in err_text:
                    raise RuntimeError(
                        "AudioFormatInvalid: Vidu rejected a reference voice sample. "
                        "Each sounds[] clip must be MP3 lasting 3–12 seconds "
                        "(data:video/mp3). Re-upload character voices or Retry after "
                        "library auto-normalize, then create a new task (do not resume)."
                    )
                raise RuntimeError(f"Vidu task {task_id} failed: {err}")
            time.sleep(POLL_INTERVAL_SEC)

        # Timed out while Vidu may still be rendering — keep task id for resume.
        raise ResumableViduError(
            f"Vidu task {task_id} still in progress after {self.poll_timeout_sec}s — will resume",
            task_id=task_id,
        )

    def _download_video(
        self,
        remote_url: str,
        output_filename: str,
        *,
        expected_duration_sec: Optional[int] = None,
    ) -> str:
        # Supports nested episode paths like "ep_123/scene_1.mp4".
        rel = output_filename.replace("\\", "/").lstrip("/")
        local_path = os.path.join(OUTPUT_DIR, rel.replace("/", os.sep))
        parent = os.path.dirname(local_path)
        if parent:
            os.makedirs(parent, exist_ok=True)

        from app.media.browser_mp4 import ensure_browser_playable
        from app.media.captions import probe_media_duration_sec

        last_err: Optional[Exception] = None
        min_ok_dur = (
            float(expected_duration_sec) * 0.95 if expected_duration_sec else None
        )
        for attempt in range(1, DOWNLOAD_RETRIES + 1):
            try:
                with requests.get(remote_url, stream=True, timeout=180) as resp:
                    resp.raise_for_status()
                    expected_bytes = resp.headers.get("Content-Length")
                    written = 0
                    with open(local_path, "wb") as fh:
                        for chunk in resp.iter_content(chunk_size=1024 * 256):
                            if chunk:
                                fh.write(chunk)
                                written += len(chunk)
                if written < 10000:
                    raise RuntimeError(f"Downloaded Vidu video looks empty: {local_path}")
                if expected_bytes:
                    try:
                        want = int(expected_bytes)
                    except (TypeError, ValueError):
                        want = 0
                    # Allow tiny header/chunk variance; flag clear shortfalls.
                    if want > 0 and written < int(want * 0.98):
                        raise RuntimeError(
                            f"Incomplete Vidu download ({written}/{want} bytes)"
                        )

                raw_dur = probe_media_duration_sec(local_path)
                if min_ok_dur and raw_dur > 0 and raw_dur < min_ok_dur:
                    raise RuntimeError(
                        f"Downloaded clip too short ({raw_dur:.2f}s < "
                        f"{expected_duration_sec}s requested)"
                    )

                try:
                    remux = ensure_browser_playable(local_path, replace=True)
                    if not remux.get("success"):
                        logger.warning(
                            "Vidu browser remux skipped · %s", remux.get("error")
                        )
                    else:
                        remux_dur = remux.get("duration_sec")
                        if (
                            min_ok_dur
                            and remux_dur
                            and float(remux_dur) < min_ok_dur
                        ):
                            raise RuntimeError(
                                f"Browser remux shortened clip to {float(remux_dur):.2f}s "
                                f"(expected ~{expected_duration_sec}s)"
                            )
                except RuntimeError:
                    raise
                except Exception as remux_exc:
                    logger.warning("Vidu browser remux skipped · %s", remux_exc)

                final_dur = probe_media_duration_sec(local_path)
                logger.info(
                    "Vidu download ok · bytes=%d · duration=%.2fs · expected=%ss",
                    written,
                    final_dur or raw_dur or 0.0,
                    expected_duration_sec if expected_duration_sec is not None else "?",
                )
                return local_path
            except Exception as exc:
                last_err = exc
                logger.warning(
                    "Vidu download retry · attempt=%d/%d · %s",
                    attempt,
                    DOWNLOAD_RETRIES,
                    exc,
                )
                try:
                    if os.path.isfile(local_path):
                        os.remove(local_path)
                except OSError:
                    pass
                time.sleep(min(20, attempt * 3))
        raise RuntimeError(f"Vidu download failed after {DOWNLOAD_RETRIES} tries: {last_err}")

    def generate_scene_video(
        self,
        scene_data: Dict[str, Any],
        output_filename: str,
        options: Optional[Dict[str, Any]] = None,
    ) -> VideoJobResult:
        options = options or {}
        start = time.time()
        duration = int(
            options.get("duration")
            or scene_data.get("vidu_duration_sec")
            or scene_data.get("duration_sec")
            or SCENE_DURATION_SEC
        )
        duration = max(3, min(duration, 16))
        scene_id = scene_data.get("scene_id") or "?"
        logger.info(
            "Vidu generate_scene_video start · scene=%s · duration=%ss · out=%s",
            scene_id,
            duration,
            output_filename,
        )
        images, attached_cast, cast_image_count = self._collect_reference_images(scene_data)
        sounds, sound_cast = self._collect_reference_sounds(scene_data)
        raw_prompt = options.get("prompt") or self.build_scene_prompt(scene_data)
        from app.core.prompts import apply_simplicity_lock

        try:
            sid = int(scene_data.get("scene_id") or 1)
        except (TypeError, ValueError):
            sid = 1
        # Align stored prompts with the appended height-chart image slot.
        raw_prompt = ensure_height_ref_in_prompt(
            raw_prompt,
            cast=attached_cast or ordered_cast_for_vidu(scene_data),
            cast_image_count=cast_image_count,
        )
        stored_prompt = raw_prompt
        raw_prompt = apply_simplicity_lock(raw_prompt, scene_id=sid, max_chars=self.prompt_max_chars)
        guarded = apply_vidu_prompt_guardrails(raw_prompt, max_chars=self.prompt_max_chars)
        if len(guarded.cleaned) > self.prompt_max_chars:
            # Send-time rewrites overflowed — fall back to the stored text (still audited).
            raw_prompt = stored_prompt
            guarded = apply_vidu_prompt_guardrails(raw_prompt, max_chars=self.prompt_max_chars)
        prompt = guarded.cleaned
        self._last_raw_prompt = raw_prompt
        self._last_guarded_prompt = prompt
        if guarded.changed:
            logger.info(
                "Vidu prompt guardrails · scene=%s · categories=%s · hits=%d",
                scene_id,
                guarded.categories,
                len(guarded.hits),
            )
        rel_output = output_filename.replace("\\", "/").lstrip("/")
        resume_task_id = options.get("resume_task_id")
        on_task_created = options.get("on_task_created")
        created: Dict[str, Any] = {}
        task_id: Optional[str] = None

        try:
            if resume_task_id:
                task_id = str(resume_task_id)
                logger.info(
                    "Vidu resuming task · scene=%s · task_id=%s",
                    scene_id,
                    task_id,
                )
                created = {
                    "_model": self.reference_model,
                    "_mode": "reference2video",
                    "task_id": task_id,
                }
            else:
                created = self._create_task(
                    prompt, duration, images=images, sounds=sounds or None
                )
                task_id = created.get("task_id") or created.get("id")
                if not task_id:
                    raise RuntimeError(f"Vidu create response missing task_id: {created}")
                task_id = str(task_id)
                # Persist task id immediately so a crash mid-poll can resume.
                if callable(on_task_created):
                    try:
                        on_task_created(task_id)
                    except Exception:
                        logger.exception("on_task_created callback failed · task_id=%s", task_id)

            result = self._poll_task(str(task_id))
            creations = result.get("creations") or []
            if not creations or not creations[0].get("url"):
                raise ResumableViduError(
                    f"Vidu task {task_id} succeeded but returned no video URL yet",
                    task_id=str(task_id),
                    credits=self._credits_from_vidu_response(result, created),
                )

            remote_url = creations[0]["url"]
            logger.info("Vidu downloading · scene=%s · task_id=%s", scene_id, task_id)
            try:
                local_path = self._download_video(
                    remote_url,
                    rel_output,
                    expected_duration_sec=duration,
                )
            except Exception as dl_exc:
                raise ResumableViduError(
                    f"Vidu download interrupted for task {task_id}: {dl_exc}",
                    task_id=str(task_id),
                    credits=self._credits_from_vidu_response(result, created),
                ) from dl_exc

            latency = round(time.time() - start, 2)
            # Always prefer the live credit charge Vidu returns on create/poll.
            credits_used = self._credits_from_vidu_response(result, created)
            if credits_used is None:
                logger.warning(
                    "Vidu response missing credits field · scene=%s · task_id=%s",
                    scene_id,
                    task_id,
                )
                credits_used = 0.0
            logger.info(
                "Vidu scene complete · scene=%s · latency=%.1fs · credits=%s · sounds=%s",
                scene_id,
                latency,
                credits_used,
                sound_cast,
            )

            return VideoJobResult(
                engine=self.name,
                job_id=str(task_id),
                status="completed",
                video_url=public_url(rel_output),
                local_path=local_path,
                latency_sec=latency,
                metadata={
                    "model": created.get("_model") or self.reference_model,
                    "mode": created.get("_mode") or "reference2video",
                    "native_audio": True,
                    "duration_sec": max(3, min(duration, 16)),
                    "resolution": self.resolution,
                    "credits": credits_used,
                    "credits_used": credits_used,
                    "credits_source": "vidu_response",
                    "remote_url": remote_url,
                    "cover_url": creations[0].get("cover_url"),
                    "reference_image_count": len(images),
                    "reference_sound_count": len(sounds),
                    "reference_sound_cast": sound_cast,
                    "prompt_chars": len(prompt),
                    "prompt_max_chars": self.prompt_max_chars,
                    # Full prompt for debug — never a truncated preview slice.
                    "prompt_full": prompt,
                    "cast": characters_in_scene(scene_data),
                    "speakers": speakers_in_scene(scene_data),
                    "resumed": bool(resume_task_id),
                },
            )
        except ResumableViduError as exc:
            logger.warning(
                "Vidu scene resumable · scene=%s · task_id=%s · error=%s",
                scene_id,
                getattr(exc, "task_id", task_id),
                exc,
            )
            return VideoJobResult(
                engine=self.name,
                job_id=str(getattr(exc, "task_id", None) or task_id or f"failed_{int(time.time())}"),
                status="failed",
                latency_sec=round(time.time() - start, 2),
                error=str(exc),
                metadata={
                    "model": self.reference_model,
                    "native_audio": True,
                    "duration_sec": duration,
                    "resolution": self.resolution,
                    "reference_image_count": len(images),
                    "reference_sound_count": len(sounds),
                    "prompt_chars": len(prompt),
                    "prompt_max_chars": self.prompt_max_chars,
                    "vidu_task_id": getattr(exc, "task_id", task_id),
                    "resumable": True,
                    "credits": getattr(exc, "credits", None),
                    "credits_used": getattr(exc, "credits", None),
                    "credits_source": "vidu_response" if getattr(exc, "credits", None) is not None else None,
                },
            )
        except Exception as exc:
            transient = is_transient_vidu_network_error(exc)
            err_text = (
                format_vidu_network_error(exc, where=f"Vidu scene {scene_id}")
                if transient
                else str(exc)
            )
            logger.exception(
                "Vidu scene failed · scene=%s · task_id=%s · transient_network=%s · error=%s",
                scene_id,
                task_id,
                transient,
                err_text,
            )
            # Only mid-flight failures are resumable — never permanent Vidu rejects.
            err_l = err_text.lower()
            hard_fail = any(
                token in err_l
                for token in (
                    "auditsubmitillegal",
                    "audioformatinvalid",
                    "imageformatinvalid",
                    "taskpromptpolicyviolation",
                    "content audit",
                )
            )
            # SSL/create blips have no task_id yet — still mark retryable so worker re-queues.
            resumable = (bool(task_id) or transient) and not hard_fail
            return VideoJobResult(
                engine=self.name,
                job_id=str(task_id) if task_id else f"failed_{int(time.time())}",
                status="failed",
                latency_sec=round(time.time() - start, 2),
                error=err_text,
                metadata={
                    "model": self.reference_model,
                    "native_audio": True,
                    "duration_sec": duration,
                    "resolution": self.resolution,
                    "transient_network": transient,
                    "reference_image_count": len(images),
                    "reference_sound_count": len(sounds),
                    "prompt_chars": len(prompt),
                    "prompt_max_chars": self.prompt_max_chars,
                    "vidu_task_id": task_id,
                    "resumable": resumable,
                },
            )

    def get_specs(self) -> Dict[str, Any]:
        return {
            "platform": "Vidu AI",
            "series": "Vidu Q4 Preview (Video)",
            "api_base": self.base_url,
            "model": self.model,
            "reference_model": self.reference_model,
            "prompt_max_chars": self.prompt_max_chars,
            "episode_layout": f"{config.total_scenes} x {SCENE_DURATION_SEC}s -> {config.total_duration_seconds}s",
            "max_sounds_per_request": MAX_VIDU_SOUNDS,
            "endpoints": {
                "reference2video": "POST /ent/v2/reference2video",
                "poll": "GET /ent/v2/tasks/{id}/creations",
                "credits": "GET /ent/v2/credits",
            },
            "aspect_ratio": self.aspect_ratio,
            "resolution": self.resolution,
            "native_audio_enabled": True,
            "characters": list(CHARACTERS.keys()),
            "api_key_configured": bool(self.api_key),
        }

    def get_account_credits(self, *, show_detail: bool = True) -> Dict[str, Any]:
        """
        Query Vidu account balance via GET /ent/v2/credits.

        Docs: https://platform.vidu.com/docs/api-reference/task-management/account-balance
        Response uses ``remains`` (and sometimes ``remaining_credits``) with
        per-package ``credit_remain`` totals.
        """
        if not self.api_key:
            return {
                "ok": False,
                "remaining": None,
                "remains": [],
                "packages": [],
                "error": "VIDU_API_KEY is missing.",
            }
        try:
            # Sidebar poll: short timeout, 2 attempts max; DNS fails on attempt 1.
            res = _request_with_retries(
                "GET",
                f"{self.base_url}/ent/v2/credits",
                headers=self._get_headers(),
                params={"show_detail": "true" if show_detail else "false"},
                timeout=8,
                retries=2,
                label="Vidu credits",
            )
            if res.status_code in (401, 403):
                return {
                    "ok": False,
                    "remaining": None,
                    "remains": [],
                    "packages": [],
                    "status_code": res.status_code,
                    "error": "Vidu authentication failed.",
                }
            if res.status_code >= 400:
                return {
                    "ok": False,
                    "remaining": None,
                    "remains": [],
                    "packages": [],
                    "status_code": res.status_code,
                    "error": f"Vidu credits API HTTP {res.status_code}: {(res.text or '')[:240]}",
                }
            data = res.json() if res.content else {}
            remains = data.get("remains") or data.get("remaining_credits") or []
            if not isinstance(remains, list):
                remains = []
            packages = data.get("packages") or []
            if not isinstance(packages, list):
                packages = []
            remaining = 0
            for row in remains:
                try:
                    remaining += int((row or {}).get("credit_remain") or 0)
                except (TypeError, ValueError):
                    continue
            # Fallback: sum package remains when type buckets are empty.
            if remaining <= 0 and packages:
                for pkg in packages:
                    try:
                        remaining += int((pkg or {}).get("credit_remain") or 0)
                    except (TypeError, ValueError):
                        continue
            return {
                "ok": True,
                "remaining": int(remaining),
                "remains": remains,
                "packages": packages,
                "raw": data,
                "status_code": res.status_code,
            }
        except Exception as exc:
            return {
                "ok": False,
                "remaining": None,
                "remains": [],
                "packages": [],
                "error": format_vidu_network_error(exc, where="Vidu credits"),
            }
