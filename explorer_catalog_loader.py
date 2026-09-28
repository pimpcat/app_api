"""Carga el catálogo Explorer Studio (estilos del Explorador Municipal)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from config_io import JsonFileCache, catalog_candidate_paths, resolve_config_path
from explorer_catalog_validate import (
    DEFAULT_EXPLORER_CATALOG,
    validate_explorer_catalog,
)

EXPLORER_CATALOG_ENV = "EXPLORER_CATALOG_PATH"


def _catalog_search_paths() -> list[Path]:
    return catalog_candidate_paths(
        EXPLORER_CATALOG_ENV,
        "explorer",
        module_file=__file__,
        levels_to_repo=1,
    )


def explorer_catalog_path(cve_ent: Optional[str] = None) -> Path:
    from catalog_session import resolve_catalog_path

    return resolve_catalog_path("explorer", cve_ent=cve_ent)


def _transform_explorer(raw: Dict[str, Any], _path: Path) -> Dict[str, Any]:
    return validate_explorer_catalog(raw)


_cache = JsonFileCache(explorer_catalog_path, transform=_transform_explorer)


def invalidate_explorer_catalog_cache() -> None:
    _cache.invalidate()


def load_explorer_catalog_raw() -> Dict[str, Any]:
    return _cache.load()


def public_explorer_payload() -> Dict[str, Any]:
    return {
        "ok": True,
        "catalog": load_explorer_catalog_raw(),
        "defaults": DEFAULT_EXPLORER_CATALOG,
        "path": str(explorer_catalog_path()),
    }
