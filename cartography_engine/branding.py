"""Identidad institucional configurable (logos + textos).

Los nombres de archivo y la línea de marca salen de ``assets/branding.json``
(o ``CARTOGRAPHY_BRANDING_FILE``), no de literales en el código del plugin.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from cartography_engine.config import get_cartography_settings

_DEFAULT_BRANDING: dict[str, Any] = {
    "brand_line": "CESIEG Guerrero",
    "engine_line": "GroSIG Cartography Engine",
    "logos": ["cesieg.png"],
    "fallback_labels": ["CESIEG"],
    "advertencia": "",
    "fecha_actualizacion": "DICIEMBRE DEL 2024",
}


def branding_file_path() -> Path:
    """Ruta efectiva de branding.json (override env o assets)."""
    settings = get_cartography_settings()
    assets = Path(settings["assets_dir"])
    override = settings.get("branding_file")
    if override:
        return Path(override).resolve()
    return (assets / "branding.json").resolve()


# Cache por mtime (no @lru_cache): con WEB_CONCURRENCY>1 cada worker
# debe ver cambios de Cartography Studio sin reiniciar el proceso.
_branding_cache: Optional[tuple[float, dict[str, Any]]] = None


def get_branding() -> dict[str, Any]:
    """Carga branding desde JSON; si falta o es inválido, usa defaults del plugin."""
    global _branding_cache
    settings = get_cartography_settings()
    assets = Path(settings["assets_dir"])
    path = branding_file_path()

    try:
        mtime = path.stat().st_mtime if path.is_file() else -1.0
    except OSError:
        mtime = -1.0

    if _branding_cache is not None and _branding_cache[0] == mtime:
        return _branding_cache[1]

    data: dict[str, Any] = dict(_DEFAULT_BRANDING)
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if isinstance(raw.get("brand_line"), str) and raw["brand_line"].strip():
                    data["brand_line"] = raw["brand_line"].strip()
                if isinstance(raw.get("engine_line"), str) and raw["engine_line"].strip():
                    data["engine_line"] = raw["engine_line"].strip()
                logos = raw.get("logos")
                if isinstance(logos, list) and logos:
                    data["logos"] = [str(x).strip() for x in logos if str(x).strip()]
                labels = raw.get("fallback_labels")
                if isinstance(labels, list) and labels:
                    data["fallback_labels"] = [
                        str(x).strip() for x in labels if str(x).strip()
                    ]
                if isinstance(raw.get("advertencia"), str) and raw["advertencia"].strip():
                    data["advertencia"] = raw["advertencia"].strip()
                if (
                    isinstance(raw.get("fecha_actualizacion"), str)
                    and raw["fecha_actualizacion"].strip()
                ):
                    data["fecha_actualizacion"] = raw["fecha_actualizacion"].strip()
                if isinstance(raw.get("primary_logo"), str) and raw["primary_logo"].strip():
                    data["primary_logo"] = raw["primary_logo"].strip()
                if raw.get("logo_bg_mode") in ("umbral", "bordes"):
                    data["logo_bg_mode"] = raw["logo_bg_mode"]
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass

    data["logos_dir"] = assets / "logos"
    _branding_cache = (mtime, data)
    return data


def branding_updated_at_iso() -> Optional[str]:
    """ISO-8601 mtime de branding.json, o None si no existe."""
    path = branding_file_path()
    if not path.is_file():
        return None
    try:
        from datetime import datetime, timezone

        ts = path.stat().st_mtime
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        return None


def resolve_logo_paths() -> list[Path]:
    """Rutas de logos existentes, en el orden declarado en branding."""
    branding = get_branding()
    logos_dir: Path = branding["logos_dir"]
    search_dirs = [logos_dir]
    # Catálogos alternos (host / montajes Docker)
    settings = get_cartography_settings()
    assets = Path(settings["assets_dir"])
    for extra in (
        assets / "logos",
        Path(__file__).resolve().parent / "assets" / "logos",
        Path("/app/cartography_engine/assets/logos"),
        Path("/app/app_api/cartography_engine/assets/logos"),
    ):
        if extra not in search_dirs:
            search_dirs.append(extra)

    found: list[Path] = []
    for name in branding.get("logos") or []:
        stem = Path(name).stem
        for folder in search_dirs:
            if not folder.is_dir():
                continue
            path = folder / name
            if path.is_file():
                found.append(path)
                break
            for ext in (".png", ".jpg", ".jpeg", ".webp"):
                alt = folder / f"{stem}{ext}"
                if alt.is_file():
                    found.append(alt)
                    break
            else:
                continue
            break
    return found


def clear_branding_cache() -> None:
    global _branding_cache
    _branding_cache = None
