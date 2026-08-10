"""Admin branding Cartography Studio (tiras / logo / institución / advertencias / fechas)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from cartography_engine.branding import (
    branding_file_path,
    branding_updated_at_iso,
    clear_branding_cache,
    get_branding,
    resolve_logo_paths,
)
from cartography_engine.symbols.legal_texts import (
    ADVERTENCIA_TEXT,
    FECHA_ACTUALIZACION_DEFAULT,
    resolve_advertencia,
    resolve_fecha_actualizacion,
)
from cartography_engine.templates_loader import list_template_ids

_SAFE_LOGO = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,120}$")


def _logos_dir() -> Path:
    branding = get_branding()
    d = Path(branding["logos_dir"])
    d.mkdir(parents=True, exist_ok=True)
    return d


def branding_admin_snapshot() -> Dict[str, Any]:
    clear_branding_cache()
    b = get_branding()
    logos_found = [p.name for p in resolve_logo_paths()]
    return {
        "ok": True,
        "branding": {
            "brand_line": b.get("brand_line") or "",
            "engine_line": b.get("engine_line") or "",
            "logos": list(b.get("logos") or []),
            "fallback_labels": list(b.get("fallback_labels") or []),
            "advertencia": resolve_advertencia(),
            "fecha_actualizacion": resolve_fecha_actualizacion(),
        },
        "logos_on_disk": logos_found,
        "branding_path": str(branding_file_path()),
        "branding_updated_at": branding_updated_at_iso(),
        "templates_count": len(list_template_ids()),
        "defaults": {
            "advertencia": ADVERTENCIA_TEXT,
            "fecha_actualizacion": FECHA_ACTUALIZACION_DEFAULT,
        },
    }


def save_branding_admin(payload: Dict[str, Any]) -> Dict[str, Any]:
    path = branding_file_path()
    current: Dict[str, Any] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                current = raw
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            current = {}

    brand_line = str(payload.get("brand_line") or current.get("brand_line") or "").strip()
    engine_line = str(payload.get("engine_line") or current.get("engine_line") or "").strip()
    advertencia = str(payload.get("advertencia") or "").strip()
    fecha = str(payload.get("fecha_actualizacion") or "").strip()

    logos_in = payload.get("logos")
    if isinstance(logos_in, list) and logos_in:
        logos = [str(x).strip() for x in logos_in if str(x).strip()]
    else:
        logos = list(current.get("logos") or ["cesieg.png"])

    labels_in = payload.get("fallback_labels")
    if isinstance(labels_in, list) and labels_in:
        labels = [str(x).strip() for x in labels_in if str(x).strip()]
    else:
        labels = list(current.get("fallback_labels") or ["CESIEG"])

    if not brand_line:
        raise ValueError("brand_line requerido")
    if not advertencia:
        advertencia = ADVERTENCIA_TEXT
    if not fecha:
        fecha = FECHA_ACTUALIZACION_DEFAULT

    out = {
        "brand_line": brand_line,
        "engine_line": engine_line or "GroSIG Cartography Engine",
        "logos": logos,
        "fallback_labels": labels,
        "advertencia": advertencia,
        "fecha_actualizacion": fecha,
    }

    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_suffix(".json.bak")
    if path.is_file():
        backup.write_bytes(path.read_bytes())
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    clear_branding_cache()
    return {
        "ok": True,
        "branding": out,
        "branding_path": str(path),
        "backup": str(backup),
        "branding_updated_at": branding_updated_at_iso(),
    }


def save_logo_upload(filename: str, content: bytes) -> Dict[str, Any]:
    name = Path(filename or "").name.strip()
    if not name or not _SAFE_LOGO.match(name):
        raise ValueError("Nombre de archivo inválido")
    lower = name.lower()
    if not lower.endswith((".png", ".jpg", ".jpeg", ".webp")):
        raise ValueError("Solo PNG/JPG/WEBP")
    if not content or len(content) > 5 * 1024 * 1024:
        raise ValueError("Archivo vacío o demasiado grande (máx. 5 MB)")

    dest = _logos_dir() / name
    dest.write_bytes(content)

    snap = branding_admin_snapshot()
    branding = dict(snap["branding"])
    logos = list(branding.get("logos") or [])
    if name not in logos:
        logos.append(name)
        branding["logos"] = logos
        save_branding_admin(branding)

    clear_branding_cache()
    return {
        "ok": True,
        "file": name,
        "logos": get_branding().get("logos") or [],
        "logos_on_disk": [p.name for p in resolve_logo_paths()],
    }
