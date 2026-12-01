"""Proxy WMTS INEGI con caché memoria+disco y singleflight.

Objetivo: calidad (z≤17) sin congelar el portal. Las teselas van al mismo origen
que /api/*; si cada request espera a gaiamapas, las ~6 conexiones del navegador
se saturan. Caché + singleflight hacen que el 2º zoom sea local/rápido.
"""

from __future__ import annotations

import base64
import logging
import os
import threading
import urllib.error
import urllib.request
from collections import OrderedDict
from pathlib import Path
from typing import Dict, OrderedDict as OrderedDictType
from typing import Tuple

logger = logging.getLogger(__name__)

INEGI_WMTS_LAYER = "MapaBaseTopograficov61_sinsombreado_gris"
INEGI_WMTS_MAX_Z = 17
INEGI_WMTS_TIMEOUT_SEC = 4.0
INEGI_WMTS_CONCURRENCY = 6
INEGI_WMTS_MEM_CACHE_SIZE = 2048
INEGI_WMTS_ACQUIRE_TIMEOUT_SEC = 0.15
INEGI_WMTS_WAIT_PEER_SEC = 4.0
INEGI_WMTS_DISK_DIR = Path(
    os.environ.get("INEGI_WMTS_CACHE_DIR", "/data/inegi_wmts_cache")
)
INEGI_WMTS_UPSTREAM = (
    "https://gaiamapas.inegi.org.mx/mdmCache/service/wmts"
    "?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0"
    f"&LAYER={INEGI_WMTS_LAYER}"
    "&STYLE=default&FORMAT=image/jpeg&TILEMATRIXSET=EPSG:3857"
)

_CACHE_CONTROL_HIT = "public, max-age=86400"
_CACHE_CONTROL_MISS = "public, max-age=86400"
_CACHE_CONTROL_PLACEHOLDER = "no-store"

_PLACEHOLDER_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
    "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIy"
    "MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAABAAEDASIA"
    "AhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAv/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEB"
    "AQAAAAAAAAAAAAAAAAAAAAX/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIQAxAAAAGcP//Z"
)

_cache: "OrderedDictType[Tuple[int, int, int], bytes]" = OrderedDict()
_cache_lock = threading.Lock()
_upstream_sem = threading.Semaphore(INEGI_WMTS_CONCURRENCY)
_inflight: Dict[Tuple[int, int, int], threading.Event] = {}
_inflight_lock = threading.Lock()
_disk_ready = False
_disk_lock = threading.Lock()


def _ensure_disk() -> bool:
    global _disk_ready
    if _disk_ready:
        return True
    with _disk_lock:
        if _disk_ready:
            return True
        try:
            INEGI_WMTS_DISK_DIR.mkdir(parents=True, exist_ok=True)
            _disk_ready = True
            return True
        except OSError as exc:
            logger.warning("inegi wmts: sin disco de caché (%s): %s", INEGI_WMTS_DISK_DIR, exc)
            return False


def _disk_path(z: int, x: int, y: int) -> Path:
    # levels=1:2 estilo: menos archivos por carpeta
    return INEGI_WMTS_DISK_DIR / str(z) / f"{x % 16}" / f"{y % 16}" / f"{x}_{y}.jpg"


def _disk_get(z: int, x: int, y: int) -> bytes | None:
    if not _ensure_disk():
        return None
    path = _disk_path(z, x, y)
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if not data or data[:2] != b"\xff\xd8":
        return None
    return data


def _disk_put(z: int, x: int, y: int, data: bytes) -> None:
    if not _ensure_disk() or not data or data[:2] != b"\xff\xd8":
        return
    path = _disk_path(z, x, y)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
    except OSError as exc:
        logger.debug("inegi wmts disk put fail: %s", exc)


def _mem_get(key: Tuple[int, int, int]) -> bytes | None:
    with _cache_lock:
        data = _cache.get(key)
        if data is None:
            return None
        _cache.move_to_end(key)
        return data


def _mem_put(key: Tuple[int, int, int], data: bytes) -> None:
    with _cache_lock:
        _cache[key] = data
        _cache.move_to_end(key)
        while len(_cache) > INEGI_WMTS_MEM_CACHE_SIZE:
            _cache.popitem(last=False)


def _fetch_upstream(z: int, x: int, y: int) -> bytes:
    url = (
        f"{INEGI_WMTS_UPSTREAM}"
        f"&TILEMATRIX=EPSG:900913:{z}&TILEROW={y}&TILECOL={x}"
    )
    req = urllib.request.Request(
        url, headers={"User-Agent": "AtlasGro/2.0 (tile-proxy)"}
    )
    with urllib.request.urlopen(req, timeout=INEGI_WMTS_TIMEOUT_SEC) as resp:
        data = resp.read()
    if not data or data[:2] != b"\xff\xd8":
        raise ValueError("INEGI_INVALID_TILE")
    return data


def _store(key: Tuple[int, int, int], data: bytes) -> None:
    _mem_put(key, data)
    _disk_put(key[0], key[1], key[2], data)


def get_inegi_wmts_tile(z: int, x: int, y: int) -> Tuple[bytes, str]:
    """Devuelve (jpeg_bytes, Cache-Control). Placeholders: no-store (Nginx no los cachea)."""
    z = int(z)
    x = int(x)
    y = int(y)
    if z < 0 or z > INEGI_WMTS_MAX_Z:
        return _PLACEHOLDER_JPEG, _CACHE_CONTROL_PLACEHOLDER

    key = (z, x, y)
    cached = _mem_get(key)
    if cached is not None:
        return cached, _CACHE_CONTROL_HIT

    disk = _disk_get(z, x, y)
    if disk is not None:
        _mem_put(key, disk)
        return disk, _CACHE_CONTROL_HIT

    # Singleflight: una sola descarga por tesela; el resto espera el resultado.
    leader = False
    with _inflight_lock:
        ev = _inflight.get(key)
        if ev is None:
            ev = threading.Event()
            _inflight[key] = ev
            leader = True

    if not leader:
        ev.wait(timeout=INEGI_WMTS_WAIT_PEER_SEC)
        cached = _mem_get(key)
        if cached is not None:
            return cached, _CACHE_CONTROL_HIT
        disk = _disk_get(z, x, y)
        if disk is not None:
            _mem_put(key, disk)
            return disk, _CACHE_CONTROL_HIT
        return _PLACEHOLDER_JPEG, _CACHE_CONTROL_PLACEHOLDER

    acquired = _upstream_sem.acquire(timeout=INEGI_WMTS_ACQUIRE_TIMEOUT_SEC)
    try:
        if not acquired:
            return _PLACEHOLDER_JPEG, _CACHE_CONTROL_PLACEHOLDER
        cached = _mem_get(key)
        if cached is not None:
            return cached, _CACHE_CONTROL_HIT
        disk = _disk_get(z, x, y)
        if disk is not None:
            _mem_put(key, disk)
            return disk, _CACHE_CONTROL_HIT
        try:
            data = _fetch_upstream(z, x, y)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError) as exc:
            logger.info("inegi wmts miss/fail z=%s x=%s y=%s: %s", z, x, y, exc)
            return _PLACEHOLDER_JPEG, _CACHE_CONTROL_PLACEHOLDER
        except Exception as exc:  # noqa: BLE001
            logger.warning("inegi wmts error z=%s x=%s y=%s: %s", z, x, y, exc)
            return _PLACEHOLDER_JPEG, _CACHE_CONTROL_PLACEHOLDER
        _store(key, data)
        return data, _CACHE_CONTROL_MISS
    finally:
        if acquired:
            _upstream_sem.release()
        ev.set()
        with _inflight_lock:
            _inflight.pop(key, None)
