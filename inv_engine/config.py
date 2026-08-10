"""Configuración GroSIG INV (flag + ruta de catálogo)."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


DEFAULT_CATALOG = Path("/config/inv/catalog.json")


@lru_cache
def get_inv_settings() -> dict:
    catalog_raw = os.getenv("INV_CATALOG_PATH", "").strip()
    return {
        "enabled": _env_bool("INV_ENGINE_ENABLED", True),
        "catalog_path": Path(catalog_raw).resolve() if catalog_raw else None,
    }


def is_inv_engine_enabled() -> bool:
    return bool(get_inv_settings()["enabled"])


def clear_inv_settings_cache() -> None:
    get_inv_settings.cache_clear()
