"""Escritura atómica de config/theme/catalog.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from config_io import save_json_atomic
from theme_catalog_loader import (
    invalidate_theme_catalog_cache,
    load_theme_catalog_raw,
    theme_catalog_path,
)
from theme_catalog_validate import validate_theme_catalog


def load_catalog_mutable() -> Dict[str, Any]:
    data = load_theme_catalog_raw()
    return json.loads(json.dumps(data))


def save_theme_catalog(data: Dict[str, Any]) -> Path:
    validated = validate_theme_catalog(data)
    path = theme_catalog_path()
    save_json_atomic(path, validated)
    invalidate_theme_catalog_cache()
    return path
