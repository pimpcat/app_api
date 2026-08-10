"""Escritura atómica del catálogo INV."""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from config_json_errors import verify_json_roundtrip
from inv_engine.catalog_loader import (
    invalidate_inv_catalog_cache,
    inv_catalog_path,
    load_inv_catalog_raw,
    validate_inv_catalog,
)
from visor_catalog_admin_service import record_audit


def _write_backup(path: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = path.with_name(f"catalog.json.bak.{stamp}")
    if path.is_file():
        shutil.copy2(path, backup)
        rolling = path.with_name("catalog.json.bak")
        shutil.copy2(path, rolling)
    return backup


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
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = _write_backup(path)
    verify_json_roundtrip(validated)
    tmp = path.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(validated, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)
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
        "path": str(path),
        "indicators_count": len(validated.get("indicators") or []),
        "groups_count": len(validated.get("groups") or []),
        "backup": str(backup) if backup.exists() else None,
        "catalog": validated,
    }
