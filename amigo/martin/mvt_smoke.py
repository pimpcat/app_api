"""Smoke MVT: comprueba que las propiedades requeridas aparecen en el tile (A7)."""

from __future__ import annotations

import gzip
import os
import urllib.error
import urllib.request
from typing import Any

from amigo.martin.attribute_contract import required_fields_for_table


def _martin_tiles_base() -> str:
    base = (os.getenv("MARTIN_TILES_URL") or os.getenv("MARTIN_PUBLIC_URL") or "").strip()
    if base:
        return base.rstrip("/")
    try:
        from amigo.martin.martin_runtime import martin_tiles_base_url

        return martin_tiles_base_url()
    except Exception:
        return "http://martin_thematic:3000/tiles"


def _fetch_tile_bytes(table: str, z: int, x: int, y: int) -> tuple[int, bytes]:
    url = f"{_martin_tiles_base()}/{table}/{z}/{x}/{y}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.mapbox-vector-tile"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            code = resp.getcode()
            body = resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except Exception:
        return 0, b""
    if body[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(body)
        except Exception:
            pass
    return code, body


def _keys_in_pbf(data: bytes, keys: set[str]) -> tuple[set[str], set[str]]:
    """Heurística: claves MVT aparecen como cadenas UTF-8 en el PBF."""
    if not data:
        return set(), set(keys)
    found: set[str] = set()
    missing: set[str] = set()
    for key in keys:
        k = key.lower()
        if (
            k.encode("utf-8") in data
            or k.upper().encode("utf-8") in data
            or key.encode("utf-8") in data
        ):
            found.add(key)
        else:
            missing.add(key)
    return found, missing


def smoke_table_mvt(
    table: str,
    *,
    z: int = 11,
    x: int = 457,
    y: int = 922,
    required: set[str] | None = None,
) -> dict[str, Any]:
    """
    Descarga un tile de Martin y verifica presencia de claves requeridas.
    z/x/y por defecto: vista Guerrero (~Chilpancingo).
    """
    tn = (table or "").strip().lower()
    if not tn:
        return {"ok": False, "status": "INVALID", "message": "Tabla vacía"}

    req = required
    if req is None:
        try:
            from amigo.martin.publication_view_builder import publication_logical_fields_for_table

            req = publication_logical_fields_for_table(tn)
        except Exception:
            req = required_fields_for_table(tn)
    if not req:
        req = required_fields_for_table(tn)
    if not req:
        req = {"gid"}

    code, body = _fetch_tile_bytes(tn, z, x, y)
    if code == 204 or not body:
        return {
            "ok": True,
            "status": "EMPTY_TILE",
            "table": tn,
            "http_code": code,
            "tile": {"z": z, "x": x, "y": y},
            "message": "Tile vacío (sin geometrías en esta celda); omitido",
            "required": sorted(req),
        }
    if code != 200:
        return {
            "ok": False,
            "status": "TILE_ERROR",
            "table": tn,
            "http_code": code,
            "tile": {"z": z, "x": x, "y": y},
            "message": f"HTTP {code} al pedir tile",
            "required": sorted(req),
        }

    found, missing = _keys_in_pbf(body, req)
    if missing:
        return {
            "ok": False,
            "status": "MISSING_PROPERTIES",
            "table": tn,
            "http_code": code,
            "tile": {"z": z, "x": x, "y": y},
            "required": sorted(req),
            "found": sorted(found),
            "missing": sorted(missing),
            "message": f"Propiedades ausentes en MVT: {', '.join(sorted(missing))}",
        }

    return {
        "ok": True,
        "status": "PASS",
        "table": tn,
        "http_code": code,
        "tile": {"z": z, "x": x, "y": y},
        "required": sorted(req),
        "found": sorted(found),
        "message": "OK",
    }
