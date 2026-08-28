"""Carga el catálogo data-driven de temas UI (Theme Studio).

Rutas (en orden):
  1. ``$THEME_CATALOG_PATH``
  2. ``<repo>/config/theme/catalog.json``
  3. ``/config/theme/catalog.json`` (Docker)
  4. ``<app_api>/config/theme/catalog.json``
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from config_io import (
    JsonFileCache,
    catalog_candidate_paths,
    load_json,
    resolve_config_path,
)

THEME_CATALOG_ENV = "THEME_CATALOG_PATH"

_cache = JsonFileCache(lambda: theme_catalog_path())


def _catalog_search_paths() -> list[Path]:
    return catalog_candidate_paths(
        THEME_CATALOG_ENV,
        "theme",
        module_file=__file__,
        levels_to_repo=1,
    )


def theme_catalog_path() -> Path:
    return resolve_config_path(
        _catalog_search_paths(),
        label="catalog.json de temas",
    )


def theme_schema_path() -> Path:
    cat = theme_catalog_path()
    sibling = cat.parent / "schema.json"
    if sibling.is_file():
        return sibling
    here = Path(__file__).resolve().parent
    for path in (
        here.parent / "config" / "theme" / "schema.json",
        Path("/config/theme/schema.json"),
    ):
        if path.is_file():
            return path
    raise FileNotFoundError("No se encontró schema.json de temas.")


def theme_defaults_path() -> Path:
    cat = theme_catalog_path()
    sibling = cat.parent / "catalog.defaults.json"
    if sibling.is_file():
        return sibling
    here = Path(__file__).resolve().parent
    for path in (
        here.parent / "config" / "theme" / "catalog.defaults.json",
        Path("/config/theme/catalog.defaults.json"),
    ):
        if path.is_file():
            return path
    raise FileNotFoundError("No se encontró catalog.defaults.json de temas.")


def load_theme_defaults_raw() -> Dict[str, Any]:
    return load_json(theme_defaults_path())


def invalidate_theme_catalog_cache() -> None:
    _cache.invalidate()


def load_theme_catalog_raw() -> Dict[str, Any]:
    return _cache.load()


def load_theme_schema_raw() -> Dict[str, Any]:
    return load_json(theme_schema_path())


def allowed_token_keys(schema: Optional[Dict[str, Any]] = None) -> set[str]:
    raw = schema or load_theme_schema_raw()
    keys: set[str] = set()
    for group in raw.get("token_groups") or []:
        if not isinstance(group, dict):
            continue
        for tok in group.get("tokens") or []:
            if isinstance(tok, dict) and tok.get("key"):
                keys.add(str(tok["key"]))
    return keys


def public_theme_payload() -> Dict[str, Any]:
    """Respuesta pública para el portal (sin rutas internas)."""
    data = load_theme_catalog_raw()
    return {
        "ok": True,
        "version": data.get("version"),
        "product": data.get("product"),
        "default_theme": data.get("default_theme") or "claro",
        "themes": data.get("themes") or {},
    }
