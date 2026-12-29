"""Merch images in S3. Local disk is used only when S3 is not configured."""
from __future__ import annotations

import logging
import os
import re
import secrets
from typing import Optional

from app.infra import storage
from app.paths import MERCH_MEDIA_DIR, MERCH_MEDIA_PREFIX, abspath_from_public, public_url

logger = logging.getLogger("app.merch.media")

_URL_PREFIX = f"/outputs/{MERCH_MEDIA_PREFIX}/"
_REL_RE = re.compile(rf"^{MERCH_MEDIA_PREFIX}/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+\.(png|webp|jpg)$")
_TYPES = {"png": "image/png", "webp": "image/webp", "jpg": "image/jpeg"}


class MediaError(RuntimeError):
    pass


def _rel(path_or_url: str) -> Optional[str]:
    text = str(path_or_url or "").split("?", 1)[0]
    if text.startswith(_URL_PREFIX):
        text = text[len("/outputs/"):]
    return text if _REL_RE.match(text) else None


def is_media_url(url: str) -> bool:
    return str(url or "").startswith(_URL_PREFIX) and _rel(url) is not None


def is_media_path(file_path: str) -> bool:
    return _rel(file_path) is not None


def _key(rel: str) -> str:
    return f"{storage.S3_OUTPUT_PREFIX}{rel}"


def _local(rel: str) -> str:
    return os.path.join(MERCH_MEDIA_DIR, *rel.split("/")[1:])


def save(drop_id: str, name: str, data: bytes, ext: str = "png") -> str:
    """Store one image and return its stable /outputs/merch/... URL."""
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-") or "image"
    rel = f"{MERCH_MEDIA_PREFIX}/{drop_id}/{safe}-{secrets.token_hex(6)}.{ext}"
    if not _REL_RE.match(rel):
        raise MediaError("Invalid merch image name.")
    if storage.s3_enabled():
        service = storage.s3_service
        try:
            service._s3_client.put_object(
                Bucket=service.bucket_name,
                Key=_key(rel),
                Body=data,
                ContentType=_TYPES[ext],
                CacheControl="public, max-age=31536000, immutable",
            )
        except Exception as exc:
            logger.error("Merch upload to S3 failed: %s", exc)
            raise MediaError(f"Could not save the image to S3: {exc}") from exc
    else:
        path = _local(rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
    return public_url(rel)


def signed_url(path_or_url: str, *, expires_in: int = 3600, download_name: str = "", head: bool = False) -> Optional[str]:
    rel = _rel(path_or_url)
    if not rel or not storage.s3_enabled():
        return None
    service = storage.s3_service
    params = {"Bucket": service.bucket_name, "Key": _key(rel)}
    if download_name:
        params["ResponseContentDisposition"] = f'attachment; filename="{os.path.basename(download_name)}"'
    try:
        method = "head_object" if head else "get_object"
        return service._s3_client.generate_presigned_url(method, Params=params, ExpiresIn=expires_in)
    except Exception as exc:
        logger.error("Could not sign merch image %s: %s", rel, exc)
        return None


def read(url: str) -> bytes:
    rel = _rel(url)
    if rel is None:
        # Designs made before merch images moved to S3.
        path = abspath_from_public(url) if str(url or "").startswith("/outputs/") else ""
        if path and os.path.isfile(path):
            with open(path, "rb") as fh:
                return fh.read()
        raise MediaError("Merch image is missing.")
    local = _local(rel)
    if os.path.isfile(local):
        with open(local, "rb") as fh:
            return fh.read()
    if not storage.s3_enabled():
        raise MediaError("Merch image is missing.")
    service = storage.s3_service
    try:
        return service._s3_client.get_object(Bucket=service.bucket_name, Key=_key(rel))["Body"].read()
    except Exception as exc:
        raise MediaError(f"Could not read the merch image from S3: {exc}") from exc


def delete(url: str) -> None:
    """Remove a replaced image. Failures are only logged."""
    rel = _rel(url) if is_media_url(url) else None
    if not rel:
        return
    try:
        local = _local(rel)
        if os.path.isfile(local):
            os.remove(local)
        elif storage.s3_enabled():
            service = storage.s3_service
            service._s3_client.delete_object(Bucket=service.bucket_name, Key=_key(rel))
    except Exception:
        logger.warning("Could not delete merch image %s", rel, exc_info=True)


def file_name(url: str) -> str:
    return os.path.basename(str(url or "").split("?", 1)[0]) or "design.png"
