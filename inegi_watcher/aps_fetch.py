"""APS: utilidades de staging / upload (scrape+download usan el tubo genérico UPC)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from inegi_watcher.aps_adapt import aps_staging_dir, latest_aps_zip_path
from inegi_watcher.context import get_source_id
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.territory import require_territory


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def save_uploaded_aps_zip(
    *,
    filename: str,
    data: bytes,
    profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fallback: operador sube el ZIP SHP de la ficha biblioteca APS."""
    profile = profile or load_profile()
    sid = get_source_id()
    terr = require_territory(profile)
    if not data:
        return {"ok": False, "status": "empty", "message": "Archivo vacío"}
    if not data[:2] == b"PK":
        return {
            "ok": False,
            "status": "not_zip",
            "message": "El archivo no parece un ZIP (magic PK).",
        }
    out_dir = aps_staging_dir(profile)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", filename or "aps_upload.zip")
    if not safe.lower().endswith(".zip"):
        safe += ".zip"
    dest = out_dir / safe
    dest.write_bytes(data)
    upc = f"aps-upload-{len(data)}"
    # Conservar edición del last_run si existe
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    edition = str(latest.get("edition") or "").strip() or None
    profile["last_download"] = {
        "status": "uploaded",
        "path": str(dest),
        "upc": upc,
        "edition": edition,
        "bytes": len(data),
        "url": None,
        "finished_at": _utc_now_iso(),
        "source_id": sid,
        "original_filename": filename,
        "cve_ent": terr["cve_ent"],
    }
    profile.setdefault("last_run", {})
    if isinstance(profile.get("last_run"), dict):
        profile["last_run"]["latest"] = {
            "upc": upc,
            "edition": edition,
            "title": f"APS upload {filename}",
            "state_zip_url": None,
        }
    save_profile(profile, source_id=sid)
    return {
        "ok": True,
        "status": "uploaded",
        "message": f"ZIP APS subido ({len(data)} bytes)",
        "artifact": {"path": str(dest), "bytes": len(data), "upc": upc},
        "ran_at": _utc_now_iso(),
    }


def aps_zip_status(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    profile = profile or load_profile()
    path = latest_aps_zip_path(profile)
    return {
        "ok": True,
        "path": str(path) if path else None,
        "exists": bool(path and path.is_file()),
        "bytes": path.stat().st_size if path and path.is_file() else None,
        "staging_dir": str(aps_staging_dir(profile)),
    }
