"""
AWS S3 client and storage framework for Crash Out assets and video outputs.

Supports:
- Direct S3 upload/download with boto3
- Local filesystem fallback when AWS credentials or buckets are not configured
- Generating pre-signed URLs for public video sharing
- Syncing episode outputs to S3
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from app.config import config
from app.paths import OUTPUT_DIR

logger = logging.getLogger("app.storage")


class S3StorageService:
    def __init__(self):
        self.bucket_name = (os.getenv("AWS_S3_BUCKET") or "").strip()
        self.region_name = (os.getenv("AWS_REGION") or "us-east-1").strip()
        self.access_key = (os.getenv("AWS_ACCESS_KEY_ID") or "").strip()
        self.secret_key = (os.getenv("AWS_SECRET_ACCESS_KEY") or "").strip()
        self.endpoint_url = (os.getenv("AWS_ENDPOINT_URL") or "").strip() or None
        self._s3_client = None

        if self.is_configured:
            try:
                import boto3

                client_kwargs: Dict[str, Any] = {"region_name": self.region_name}
                if self.access_key and self.secret_key:
                    client_kwargs["aws_access_key_id"] = self.access_key
                    client_kwargs["aws_secret_access_key"] = self.secret_key
                if self.endpoint_url:
                    client_kwargs["endpoint_url"] = self.endpoint_url

                self._s3_client = boto3.client("s3", **client_kwargs)
                logger.info("AWS S3 client initialized for bucket: %s (%s)", self.bucket_name, self.region_name)
            except Exception as exc:
                logger.warning("Failed to initialize boto3 S3 client: %s. Falling back to local storage.", exc)
                self._s3_client = None

    @property
    def is_configured(self) -> bool:
        return bool(self.bucket_name)

    def upload_file(self, local_path: str, s3_key: str, content_type: Optional[str] = None) -> Optional[str]:
        """Uploads a local file to S3. Returns the S3 URI or None."""
        if not self._s3_client:
            logger.debug("S3 not configured. Local file preserved at: %s", local_path)
            return None

        if not os.path.isfile(local_path):
            logger.error("Local file does not exist: %s", local_path)
            return None

        extra_args = {}
        if content_type:
            extra_args["ContentType"] = content_type
        elif local_path.endswith(".mp4"):
            extra_args["ContentType"] = "video/mp4"
        elif local_path.endswith(".webm"):
            extra_args["ContentType"] = "video/webm"
        elif local_path.endswith(".wav"):
            extra_args["ContentType"] = "audio/wav"
        elif local_path.endswith(".mp3"):
            extra_args["ContentType"] = "audio/mpeg"
        elif local_path.endswith(".json"):
            extra_args["ContentType"] = "application/json"
        elif local_path.endswith(".png"):
            extra_args["ContentType"] = "image/png"

        try:
            self._s3_client.upload_file(
                Filename=local_path,
                Bucket=self.bucket_name,
                Key=s3_key,
                ExtraArgs=extra_args or None,
            )
            s3_uri = f"s3://{self.bucket_name}/{s3_key}"
            logger.info("Uploaded %s -> %s", local_path, s3_uri)
            return s3_uri
        except Exception as exc:
            logger.error("Failed uploading %s to s3://%s/%s: %s", local_path, self.bucket_name, s3_key, exc)
            return None

    def download_file(self, s3_key: str, local_path: str) -> bool:
        """Downloads an object from S3 to a local destination."""
        if not self._s3_client:
            return False

        os.makedirs(os.path.dirname(local_path) or ".", exist_ok=True)
        try:
            self._s3_client.download_file(self.bucket_name, s3_key, local_path)
            logger.info("Downloaded s3://%s/%s -> %s", self.bucket_name, s3_key, local_path)
            return True
        except Exception as exc:
            logger.error("Failed downloading s3://%s/%s: %s", self.bucket_name, s3_key, exc)
            return False

    def generate_presigned_url(self, s3_key: str, expires_in: int = 3600) -> Optional[str]:
        """Generate a pre-signed URL to share an S3 object."""
        if not self._s3_client:
            return None

        try:
            url = self._s3_client.generate_presigned_url(
                ClientMethod="get_object",
                Params={"Bucket": self.bucket_name, "Key": s3_key},
                ExpiresIn=expires_in,
            )
            return url
        except Exception as exc:
            logger.error("Failed generating presigned URL for %s: %s", s3_key, exc)
            return None

    def sync_episode_folder(self, episode_id: str, episode_folder: str) -> List[str]:
        """Upload all video and json outputs from an episode folder to S3."""
        if not self._s3_client or not os.path.isdir(episode_folder):
            return []

        uploaded_uris = []
        for root, _, files in os.walk(episode_folder):
            for file in files:
                local_path = os.path.join(root, file)
                rel_path = os.path.relpath(local_path, episode_folder).replace("\\", "/")
                s3_key = f"episodes/{episode_id}/{rel_path}"
                uri = self.upload_file(local_path, s3_key)
                if uri:
                    uploaded_uris.append(uri)
        return uploaded_uris

    def get_media_url(self, episode_id: str, rel_path: str, fallback_local_url: str = "") -> str:
        """
        Returns an S3 presigned or direct URL if S3 is configured;
        otherwise returns fallback_local_url.
        """
        if not self._s3_client:
            return fallback_local_url
        clean_rel = rel_path.replace("\\", "/").lstrip("/")
        s3_key = f"episodes/{episode_id}/{clean_rel}"
        url = self.generate_presigned_url(s3_key, expires_in=86400)
        return url or fallback_local_url


s3_service = S3StorageService()
s3_storage = s3_service


def get_s3_service() -> S3StorageService:
    return s3_service


# ---------------------------------------------------------------------------
# Episode videos live in S3. Local files under outputs/ are only working copies
# while FFmpeg, captions, or a platform upload is using them.
# ---------------------------------------------------------------------------

S3_OUTPUT_PREFIX = "outputs/"
_VIDEO_SUFFIXES = (".mp4", ".webm", ".mov")
_LIST_TTL_SEC = 20.0
_PRESIGN_TTL_SEC = 6 * 3600
_OFFLOAD_MIN_AGE_SEC = 90.0

_cache_lock = threading.RLock()
_object_cache: Dict[str, Dict[str, Any]] = {}
_object_cache_at = 0.0
_listing_in_background = False
_leases: Dict[str, int] = {}
_offload_thread: Optional[threading.Thread] = None
_offload_stop = threading.Event()


def s3_enabled() -> bool:
    return bool(s3_service._s3_client and s3_service.bucket_name)


def is_video_name(path: str) -> bool:
    name = os.path.basename(str(path or "")).lower()
    if name.endswith(_VIDEO_SUFFIXES):
        return True
    # Caption and browser-normalization backups of MP4 files.
    return name.endswith(".bak") and ".mp4" in name


def is_temporary_video_name(path: str) -> bool:
    name = os.path.basename(str(path or "")).lower()
    return (
        ".partial." in name
        or name.startswith("browser_tmp_")
        or name.startswith("captioned_tmp_")
        or name.endswith(".tmp")
    )


@lru_cache(maxsize=16384)  # pure string work, asked for thousands of times per page
def _relative_output_path(path_or_url: str) -> Optional[str]:
    text = unquote(str(path_or_url or "").split("?", 1)[0]).replace("\\", "/")
    if not text:
        return None
    if text.startswith(("http://", "https://", "s3://")):
        return None
    if text.startswith("/outputs/"):
        text = text[len("/outputs/") :]
    elif text.startswith("outputs/"):
        text = text[len("outputs/") :]
    else:
        absolute = os.path.abspath(text)
        root = os.path.abspath(OUTPUT_DIR)
        inside_outputs = False
        try:
            inside_outputs = os.path.commonpath([absolute, root]) == root
        except ValueError:
            inside_outputs = False
        if inside_outputs:
            text = os.path.relpath(absolute, root).replace("\\", "/")
        elif os.path.isabs(text):
            return None
        # A relative path from an /outputs URL is already relative to OUTPUT_DIR.
    text = text.lstrip("/")
    if not text or text.startswith("../") or "/../" in f"/{text}/":
        return None
    return text


def local_path_for_output(path_or_url: str) -> Optional[str]:
    rel = _relative_output_path(path_or_url)
    if rel is None:
        return None
    return os.path.join(OUTPUT_DIR, rel.replace("/", os.sep))


def canonical_s3_key(path_or_url: str) -> Optional[str]:
    rel = _relative_output_path(path_or_url)
    if rel is None:
        return None
    return f"{S3_OUTPUT_PREFIX}{rel}"


def legacy_s3_keys(path_or_url: str) -> List[str]:
    """Keys written by the earlier episode sync: episodes/<episode_id>/<file>."""
    rel = _relative_output_path(path_or_url)
    if rel is None:
        return []
    parts = [part for part in rel.split("/") if part]
    folder_index = None
    episode_id = None
    for index, part in enumerate(parts):
        match = re.match(r"^(ep_\d+)", part)
        if match:
            folder_index = index
            episode_id = match.group(1)
            break
    if folder_index is None or not episode_id:
        return []
    rest = [part for part in parts[folder_index + 1 :] if part != "video"]
    if not rest:
        return []
    return [f"episodes/{episode_id}/{'/'.join(rest)}"]


def _refresh_object_cache(force: bool = False) -> Dict[str, Dict[str, Any]]:
    global _object_cache, _object_cache_at, _listing_in_background
    with _cache_lock:
        if not force and _object_cache_at:
            # A page never waits for S3: serve what we have and refresh behind it.
            stale = time.time() - _object_cache_at >= _LIST_TTL_SEC
            if stale and not _listing_in_background and s3_enabled():
                _listing_in_background = True
                threading.Thread(target=_refresh_in_background, daemon=True, name="s3-list").start()
            return _object_cache
    if not s3_enabled():
        return {}
    found: Dict[str, Dict[str, Any]] = {}
    try:
        paginator = s3_service._s3_client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=s3_service.bucket_name):
            for obj in page.get("Contents", []) or []:
                modified = obj.get("LastModified")
                found[obj["Key"]] = {
                    "size": int(obj.get("Size") or 0),
                    "modified": modified.timestamp() if modified else 0.0,
                }
    except Exception as exc:
        logger.warning("Could not list S3 video objects: %s", exc)
        with _cache_lock:
            return _object_cache
    with _cache_lock:
        _object_cache = found  # swapped whole, so readers never see it half filled
        _object_cache_at = time.time()
        return _object_cache


def _refresh_in_background() -> None:
    global _listing_in_background
    try:
        _refresh_object_cache(force=True)
    finally:
        _listing_in_background = False


def _remember_object(key: str, size: int) -> None:
    with _cache_lock:
        _object_cache[key] = {"size": int(size), "modified": time.time()}


def _forget_object(key: str) -> None:
    with _cache_lock:
        _object_cache.pop(key, None)


def candidate_s3_keys(path_or_url: str) -> List[str]:
    keys: List[str] = []
    canonical = canonical_s3_key(path_or_url)
    if canonical:
        keys.append(canonical)
    for key in legacy_s3_keys(path_or_url):
        if key not in keys:
            keys.append(key)
    return keys


def resolve_s3_key(path_or_url: str) -> Optional[str]:
    """Return the S3 key that holds this output video, preferring the canonical key."""
    if not s3_enabled():
        return None
    if not is_video_name(path_or_url) and not str(path_or_url).lower().split("?", 1)[0].endswith(".zip"):
        return None
    objects = _refresh_object_cache()
    for key in candidate_s3_keys(path_or_url):
        info = objects.get(key)
        if info and int(info.get("size") or 0) > 0:
            return key
    return None


def s3_object_info(path_or_url: str) -> Optional[Dict[str, Any]]:
    key = resolve_s3_key(path_or_url)
    if not key:
        return None
    info = dict(_refresh_object_cache().get(key) or {})
    info["key"] = key
    return info


def video_exists(path_or_url: Optional[str], *, min_bytes: int = 1000) -> bool:
    if not path_or_url:
        return False
    local = local_path_for_output(str(path_or_url))
    if local and os.path.isfile(local):
        try:
            if os.path.getsize(local) > min_bytes:
                return True
        except OSError:
            pass
    info = s3_object_info(str(path_or_url))
    return bool(info and int(info.get("size") or 0) > min_bytes)


def video_mtime(path_or_url: str) -> float:
    local = local_path_for_output(path_or_url)
    if local and os.path.isfile(local):
        try:
            return os.path.getmtime(local)
        except OSError:
            pass
    info = s3_object_info(path_or_url)
    if not info:
        return 0.0
    try:
        head = s3_service._s3_client.head_object(
            Bucket=s3_service.bucket_name, Key=info["key"]
        )
        stored_mtime = (head.get("Metadata") or {}).get("source-mtime")
        if stored_mtime is not None:
            return float(stored_mtime)
    except Exception:
        pass
    return float(info.get("modified") or 0.0)


def presigned_video_url(path_or_url: str, *, download_name: Optional[str] = None) -> Optional[str]:
    key = resolve_s3_key(path_or_url)
    if not key:
        return None
    params: Dict[str, Any] = {"Bucket": s3_service.bucket_name, "Key": key}
    if download_name:
        safe_name = os.path.basename(download_name).replace('"', "")
        params["ResponseContentDisposition"] = f'attachment; filename="{safe_name}"'
    if key.lower().endswith(".mp4") or ".mp4." in key.lower():
        params["ResponseContentType"] = "video/mp4"
    try:
        return s3_service._s3_client.generate_presigned_url(
            ClientMethod="get_object",
            Params=params,
            ExpiresIn=_PRESIGN_TTL_SEC,
        )
    except Exception as exc:
        logger.error("Failed generating playback URL for s3://%s/%s: %s", s3_service.bucket_name, key, exc)
        return None


def upload_video(local_path: str, *, key: Optional[str] = None) -> Optional[str]:
    """Upload a local video and confirm the stored object has the same size."""
    if not s3_enabled() or not os.path.isfile(local_path):
        return None
    target = key or canonical_s3_key(local_path)
    if not target:
        return None
    try:
        before = os.stat(local_path)
    except OSError:
        return None
    content_type = "video/mp4"
    if local_path.lower().endswith(".webm"):
        content_type = "video/webm"
    elif local_path.lower().endswith(".zip"):
        content_type = "application/zip"
    try:
        # Read the bytes first. upload_file can fail on retry with
        # "Need to rewind the stream ... stream is not seekable".
        with open(local_path, "rb") as fh:
            body = fh.read()
        s3_service._s3_client.put_object(
            Bucket=s3_service.bucket_name,
            Key=target,
            Body=body,
            ContentType=content_type,
            Metadata={
                "source-size": str(before.st_size),
                "source-mtime": str(int(before.st_mtime)),
            },
        )
        head = s3_service._s3_client.head_object(Bucket=s3_service.bucket_name, Key=target)
    except Exception as exc:
        logger.error("Failed uploading video %s to s3://%s/%s: %s", local_path, s3_service.bucket_name, target, exc)
        return None
    if int(head.get("ContentLength") or -1) != before.st_size:
        logger.error("S3 upload size mismatch for %s", target)
        return None
    _remember_object(target, before.st_size)
    logger.info("Stored video s3://%s/%s (%s bytes)", s3_service.bucket_name, target, before.st_size)
    return target


def download_video(path_or_url: str) -> Optional[str]:
    """Download an S3 video to its output path so FFmpeg or an uploader can read it."""
    local = local_path_for_output(path_or_url)
    if not local:
        return None
    if os.path.isfile(local) and os.path.getsize(local) > 0:
        return local
    key = resolve_s3_key(path_or_url)
    if not key:
        return None
    os.makedirs(os.path.dirname(local), exist_ok=True)
    partial = f"{local}.s3download"
    try:
        s3_service._s3_client.download_file(s3_service.bucket_name, key, partial)
        os.replace(partial, local)
    except Exception as exc:
        logger.error("Failed downloading s3://%s/%s: %s", s3_service.bucket_name, key, exc)
        try:
            if os.path.isfile(partial):
                os.remove(partial)
        except OSError:
            pass
        return None
    return local


def materialize_video(path_or_url: Optional[str]) -> Optional[str]:
    """Return a local path containing the video, downloading it from S3 when needed."""
    if not path_or_url:
        return None
    local = local_path_for_output(str(path_or_url))
    if local and os.path.isfile(local) and os.path.getsize(local) > 0:
        return local
    return download_video(str(path_or_url))


def _lease_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def acquire_video(path_or_url: str) -> Optional[str]:
    local = materialize_video(path_or_url)
    if not local:
        return None
    with _cache_lock:
        key = _lease_key(local)
        _leases[key] = _leases.get(key, 0) + 1
    return local


def release_video(path_or_url: str, *, upload: bool = True) -> None:
    local = local_path_for_output(path_or_url) or str(path_or_url)
    with _cache_lock:
        key = _lease_key(local)
        remaining = _leases.get(key, 0) - 1
        if remaining > 0:
            _leases[key] = remaining
            return
        _leases.pop(key, None)
    if upload:
        offload_video(local)


def is_leased(path: str) -> bool:
    with _cache_lock:
        return _leases.get(_lease_key(path), 0) > 0


def delete_s3_video(path_or_url: str) -> None:
    if not s3_enabled():
        return
    for key in candidate_s3_keys(path_or_url):
        try:
            s3_service._s3_client.delete_object(Bucket=s3_service.bucket_name, Key=key)
            _forget_object(key)
        except Exception as exc:
            logger.warning("Could not delete s3://%s/%s: %s", s3_service.bucket_name, key, exc)


def copy_s3_video(source: str, destination: str) -> bool:
    source_key = resolve_s3_key(source)
    dest_key = canonical_s3_key(destination)
    if not source_key or not dest_key or not s3_enabled():
        return False
    try:
        s3_service._s3_client.copy_object(
            Bucket=s3_service.bucket_name,
            Key=dest_key,
            CopySource={"Bucket": s3_service.bucket_name, "Key": source_key},
            MetadataDirective="COPY",
        )
        head = s3_service._s3_client.head_object(Bucket=s3_service.bucket_name, Key=dest_key)
        _remember_object(dest_key, int(head.get("ContentLength") or 0))
        return True
    except Exception as exc:
        logger.error("Could not copy S3 video %s to %s: %s", source_key, dest_key, exc)
        return False


def _remote_matches_local(local_path: str, key: str) -> bool:
    try:
        head = s3_service._s3_client.head_object(Bucket=s3_service.bucket_name, Key=key)
        stat = os.stat(local_path)
    except Exception:
        return False
    if int(head.get("ContentLength") or -1) != stat.st_size:
        return False
    metadata = head.get("Metadata") or {}
    stored_mtime = metadata.get("source-mtime")
    if stored_mtime is None:
        # Objects uploaded before source metadata was recorded match by size.
        return True
    try:
        return int(stored_mtime) == int(stat.st_mtime)
    except (TypeError, ValueError):
        return False


def offload_video(local_path: str, *, min_age_sec: float = 0.0) -> bool:
    """Upload a finished local video to S3 and remove the local copy after verification."""
    if not s3_enabled() or not local_path or not os.path.isfile(local_path):
        return False
    if not is_video_name(local_path) or is_temporary_video_name(local_path):
        return False
    if local_path.endswith(".s3download") or is_leased(local_path):
        return False
    if canonical_s3_key(local_path) is None:
        return False
    try:
        stat = os.stat(local_path)
    except OSError:
        return False
    if stat.st_size <= 0:
        return False
    if min_age_sec and time.time() - stat.st_mtime < min_age_sec:
        return False

    canonical = canonical_s3_key(local_path)
    existing = resolve_s3_key(local_path)
    uploaded_key = existing if existing and _remote_matches_local(local_path, existing) else None
    if not uploaded_key:
        uploaded_key = upload_video(local_path, key=canonical)
    if not uploaded_key:
        return False

    try:
        after = os.stat(local_path)
    except OSError:
        return True
    if after.st_size != stat.st_size or int(after.st_mtime) != int(stat.st_mtime):
        return False
    if is_leased(local_path):
        return False
    try:
        os.remove(local_path)
    except OSError as exc:
        logger.warning("Uploaded %s to S3 but could not remove the local copy: %s", local_path, exc)
        return False
    return True


def _generation_busy() -> bool:
    try:
        from app.state import state_manager

        for ep in list(state_manager.episodes.values()):
            if getattr(ep, "merging_in_progress", False):
                return True
            for job in getattr(ep, "generation_jobs", None) or []:
                if str(job.get("status") or "") in {"waiting", "processing"}:
                    return True
    except Exception:
        return True
    try:
        from app.studio import worker

        if worker._inflight or worker._merge_inflight:
            return True
    except Exception:
        pass
    return False


def offload_local_videos(*, min_age_sec: float = _OFFLOAD_MIN_AGE_SEC) -> Dict[str, int]:
    result = {"uploaded_and_removed": 0, "kept": 0}
    if not s3_enabled() or _generation_busy():
        return result
    _refresh_object_cache(force=True)
    for root, _, files in os.walk(OUTPUT_DIR):
        for name in files:
            path = os.path.join(root, name)
            if not is_video_name(path) or is_temporary_video_name(path):
                continue
            if offload_video(path, min_age_sec=min_age_sec):
                result["uploaded_and_removed"] += 1
            else:
                result["kept"] += 1
    return result


def start_video_offload() -> None:
    global _offload_thread
    if not s3_enabled():
        logger.info("S3 is not configured; generated videos remain in outputs/.")
        return
    if _offload_thread and _offload_thread.is_alive():
        return
    _offload_stop.clear()

    def _loop() -> None:
        while not _offload_stop.is_set():
            try:
                result = offload_local_videos()
                if result["uploaded_and_removed"]:
                    logger.info(
                        "Moved %s local video file(s) to S3 and removed the local copies.",
                        result["uploaded_and_removed"],
                    )
            except Exception:
                logger.exception("S3 video offload failed")
            _offload_stop.wait(30)

    _offload_thread = threading.Thread(target=_loop, daemon=True, name="s3-video-offload")
    _offload_thread.start()


def stop_video_offload() -> None:
    _offload_stop.set()


def episode_has_s3_video(episode_id: str, folder_name: Optional[str] = None) -> bool:
    if not s3_enabled() or not episode_id:
        return False
    objects = _refresh_object_cache()
    prefixes = [f"episodes/{episode_id}/"]
    if folder_name:
        prefixes.append(f"{S3_OUTPUT_PREFIX}episodes/{folder_name}/")
        prefixes.append(f"{S3_OUTPUT_PREFIX}{folder_name}/")
    prefixes.append(f"{S3_OUTPUT_PREFIX}episodes/{episode_id}")
    prefixes.append(f"{S3_OUTPUT_PREFIX}{episode_id}")
    for key, info in objects.items():
        if not is_video_name(key) or int(info.get("size") or 0) <= 0:
            continue
        if any(key.startswith(prefix) for prefix in prefixes):
            return True
    return False


def sync_episode_outputs(episode_id: str) -> List[str]:
    """Upload this episode's local videos to S3. Used by the Temporal sync activity."""
    uploaded: List[str] = []
    if not s3_enabled():
        return uploaded
    for parent in (os.path.join(OUTPUT_DIR, "episodes"), OUTPUT_DIR):
        if not os.path.isdir(parent):
            continue
        for name in os.listdir(parent):
            if name != episode_id and not name.startswith(f"{episode_id}_"):
                continue
            folder = os.path.join(parent, name)
            if not os.path.isdir(folder):
                continue
            for root, _, files in os.walk(folder):
                for file_name in files:
                    path = os.path.join(root, file_name)
                    if not is_video_name(path) or is_temporary_video_name(path):
                        continue
                    key = upload_video(path)
                    if key:
                        uploaded.append(f"s3://{s3_service.bucket_name}/{key}")
    return uploaded
