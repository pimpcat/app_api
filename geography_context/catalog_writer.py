"""Escritura atómica del catálogo Geography Context."""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from config_io import save_json_atomic
from geography_context.catalog_loader import (
    geography_catalog_path,
    invalidate_geography_catalog_cache,
    load_geography_catalog_raw,
    validate_geography_catalog,
)
from visor_catalog_admin_service import record_audit


def _audit_snapshot(catalog: Dict[str, Any]) -> Dict[str, Any]:
    tabs = catalog.get("tabs") or []
    return {
        "tabs_count": len(tabs),
        "tab_ids": [t.get("id") for t in tabs if isinstance(t, dict)],
        "menu": catalog.get("menu") or {},
    }


def save_geography_catalog(
    data: Dict[str, Any], *, user_id: Optional[int] = None
) -> Dict[str, Any]:
    before = load_geography_catalog_raw()
    validated = validate_geography_catalog(data)
    path = geography_catalog_path()
    io_result = save_json_atomic(path, validated)
    invalidate_geography_catalog_cache()
    if user_id is not None:
        record_audit(
            int(user_id),
            "replace_geography_catalog",
            "geography_context",
            _audit_snapshot(before),
            _audit_snapshot(validated),
        )
    return {
        "ok": True,
        "path": io_result["path"],
        "tabs_count": len(validated.get("tabs") or []),
        "backup": io_result.get("backup") or io_result.get("rolling_backup"),
        "catalog": validated,
    }
