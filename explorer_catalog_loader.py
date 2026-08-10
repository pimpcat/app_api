"""Carga el catálogo Explorer Studio (estilos del Explorador Municipal)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from config_json_errors import load_json_object
from explorer_catalog_validate import (
    DEFAULT_EXPLORER_CATALOG,
    validate_explorer_catalog,
)

EXPLORER_CATALOG_ENV = "EXPLORER_CATALOG_PATH"

_cache: Optional[Dict[str, Any]] = None
_cache_mtime: Optional[float] = None
_cache_path: Optional[Path] = None


def _catalog_search_paths() -> List[Path]:
    env = os.getenv(EXPLORER_CATALOG_ENV, "").strip()
    paths: List[Path] = []
    if env:
        paths.append(Path(env))
    here = Path(__file__).resolve().parent
    paths.extend(
        [
            here.parent / "config" / "explorer" / "catalog.json",
            Path("/config/explorer/catalog.json"),
            here / "config" / "explorer" / "catalog.json",
        ]
    )
    return paths


def explorer_catalog_path() -> Path:
    for path in _catalog_search_paths():
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    tried = ", ".join(str(p) for p in _catalog_search_paths())
    raise FileNotFoundError(
        f"No se encontró catalog.json de Explorer. Rutas: {tried}"
    )


def invalidate_explorer_catalog_cache() -> None:
    global _cache, _cache_mtime, _cache_path
    _cache = None
    _cache_mtime = None
    _cache_path = None


def load_explorer_catalog_raw() -> Dict[str, Any]:
    global _cache, _cache_mtime, _cache_path
    path = explorer_catalog_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = None
    if (
        _cache is not None
        and _cache_path == path
        and _cache_mtime == mtime
    ):
        return _cache
    data = load_json_object(path)
    validated = validate_explorer_catalog(data)
    _cache = validated
    _cache_mtime = mtime
    _cache_path = path
    return validated


def public_explorer_payload() -> Dict[str, Any]:
    return {
        "ok": True,
        "catalog": load_explorer_catalog_raw(),
        "defaults": DEFAULT_EXPLORER_CATALOG,
        "path": str(explorer_catalog_path()),
    }
