"""Escritura atómica del catálogo INV."""

from __future__ import annotations

from typing import Any, Dict, Optional

from config_io import save_json_atomic
from inv_engine.catalog_loader import (
    invalidate_inv_catalog_cache,
    inv_catalog_path,
    load_inv_catalog_raw,
    validate_inv_catalog,
)
from visor_catalog_admin_service import record_audit


def _audit_snapshot(catalog: Dict[str, Any]) -> Dict[str, Any]:
    inds = catalog.get("indicators") or []
    groups = catalog.get("groups") or []
    return {
        "groups_count": len(groups),
        "indicators_count": len(inds),
        "indicator_ids": [i.get("id") for i in inds if isinstance(i, dict)],
        "menu": catalog.get("menu") or {},
    }


def save_inv_catalog(
    data: Dict[str, Any], *, user_id: Optional[int] = None
) -> Dict[str, Any]:
    before = load_inv_catalog_raw()
    validated = validate_inv_catalog(data)
    path = inv_catalog_path()
    io_result = save_json_atomic(path, validated)
    invalidate_inv_catalog_cache()
    if user_id is not None:
        record_audit(
            int(user_id),
            "replace_inv_catalog",
            "inv_engine",
            _audit_snapshot(before),
            _audit_snapshot(validated),
        )
    return {
        "ok": True,
        "path": io_result["path"],
        "indicators_count": len(validated.get("indicators") or []),
        "groups_count": len(validated.get("groups") or []),
        "backup": io_result.get("backup") or io_result.get("rolling_backup"),
        "catalog": validated,
    }
