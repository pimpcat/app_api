"""Escritura atómica de config/explorer/catalog.json."""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from config_json_errors import verify_json_roundtrip
from explorer_catalog_loader import (
    explorer_catalog_path,
    invalidate_explorer_catalog_cache,
    load_explorer_catalog_raw,
)
from explorer_catalog_validate import validate_explorer_catalog


def _write_backup(path: Path) -> None:
    if not path.is_file():
        return
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = path.with_name(f"catalog.json.bak.{stamp}")
    shutil.copy2(path, backup)
    rolling = path.with_name("catalog.json.bak")
    shutil.copy2(path, rolling)


def save_explorer_catalog(data: Dict[str, Any]) -> Path:
    validated = validate_explorer_catalog(data)
    path = explorer_catalog_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    _write_backup(path)
    verify_json_roundtrip(validated)
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(validated, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)
    invalidate_explorer_catalog_cache()
    return path


def load_catalog_mutable() -> Dict[str, Any]:
    return json.loads(json.dumps(load_explorer_catalog_raw()))
