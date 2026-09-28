"""Lectura acotada de uploads (tope antes de cargar todo a memoria)."""

from __future__ import annotations

import os
from typing import Optional

from fastapi import HTTPException, Request, UploadFile


def env_max_upload_bytes(name: str, default_mb: int) -> int:
    raw = (os.getenv(name) or "").strip()
    mb = default_mb
    if raw:
        try:
            mb = int(raw)
        except ValueError:
            mb = default_mb
    return max(1, mb) * 1024 * 1024


def visor_shp_max_bytes() -> int:
    return env_max_upload_bytes("VISOR_SHP_MAX_UPLOAD_MB", 80)


def visor_shp_max_batch_files() -> int:
    raw = (os.getenv("VISOR_SHP_MAX_BATCH_FILES") or "").strip()
    try:
        n = int(raw) if raw else 20
    except ValueError:
        n = 20
    return max(1, min(n, 50))


def indicators_upload_max_bytes() -> int:
    return env_max_upload_bytes("INDICATORS_UPLOAD_MAX_MB", 20)


def _content_length(request: Optional[Request]) -> Optional[int]:
    if request is None:
        return None
    raw = (request.headers.get("content-length") or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _too_large(max_bytes: int, label: str) -> HTTPException:
    mb = max(1, max_bytes // (1024 * 1024))
    return HTTPException(
        status_code=413,
        detail={
            "ok": False,
            "error": "FILE_TOO_LARGE",
            "message": f"Máx. {mb} MB ({label})",
        },
    )


async def read_upload_limited(
    file: UploadFile,
    *,
    max_bytes: int,
    label: str = "archivo",
    request: Optional[Request] = None,
    chunk_size: int = 1024 * 1024,
) -> bytes:
    """
    Rechaza por Content-Length si viene; si no, lee por chunks y corta al superar el tope.
    """
    cl = _content_length(request)
    if cl is not None and cl > max_bytes:
        raise _too_large(max_bytes, label)

    chunks: list[bytes] = []
    total = 0
    while True:
        piece = await file.read(chunk_size)
        if not piece:
            break
        total += len(piece)
        if total > max_bytes:
            raise _too_large(max_bytes, label)
        chunks.append(piece)
    return b"".join(chunks)
