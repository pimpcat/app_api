"""Escritura atómica de config/explorer/catalog.json."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from config_io import save_json_atomic
from explorer_catalog_loader import (
    explorer_catalog_path,
    invalidate_explorer_catalog_cache,
    load_explorer_catalog_raw,
)
from explorer_catalog_validate import validate_explorer_catalog


def save_explorer_catalog(data: Dict[str, Any]) -> Path:
    validated = validate_explorer_catalog(data)
    path = explorer_catalog_path()
    save_json_atomic(path, validated)
    invalidate_explorer_catalog_cache()
    return path


def load_catalog_mutable() -> Dict[str, Any]:
    return json.loads(json.dumps(load_explorer_catalog_raw()))
