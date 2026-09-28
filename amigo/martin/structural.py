"""Firma estructural del YAML Martin (conexiones vs overrides de tablas)."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Optional, Tuple

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore


def _stable_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def structural_signature(config: Dict[str, Any]) -> str:
    """
    Cambios que requieren restart de martin_thematic:
    connection_string, auto_publish global, reload_interval, base_path.
    No incluye bloques tables (overrides de rendimiento/properties).
    """
    postgres = config.get("postgres") or []
    parts: list[Any] = []
    for entry in postgres:
        if not isinstance(entry, dict):
            continue
        parts.append(
            {
                "connection_string": entry.get("connection_string"),
                "reload_interval": entry.get("reload_interval"),
                "auto_publish": entry.get("auto_publish"),
                "auto_bounds": entry.get("auto_bounds"),
                "default_srid": entry.get("default_srid"),
            }
        )
    parts.sort(key=lambda x: _stable_json(x))
    envelope = {
        "on_invalid": config.get("on_invalid"),
        "base_path": config.get("base_path"),
        "postgres": parts,
    }
    digest = hashlib.sha256(_stable_json(envelope).encode("utf-8")).hexdigest()
    return digest[:16]


def basemap_signature(config: Dict[str, Any]) -> str:
    mbtiles = config.get("mbtiles") or {}
    envelope = {
        "on_invalid": config.get("on_invalid"),
        "base_path": config.get("base_path"),
        "mbtiles": mbtiles,
    }
    digest = hashlib.sha256(_stable_json(envelope).encode("utf-8")).hexdigest()
    return digest[:16]


def config_body_hash(config: Dict[str, Any]) -> str:
    """Hash del contenido lógico completo (incluye tables overrides)."""
    body = {k: v for k, v in config.items() if k != "_header_comment"}
    digest = hashlib.sha256(_stable_json(body).encode("utf-8")).hexdigest()
    return digest[:16]


def load_yaml_config(path: str) -> Optional[Dict[str, Any]]:
    if yaml is None:
        return None
    try:
        from pathlib import Path

        p = Path(path)
        if not p.is_file():
            return None
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def compare_thematic_config(
    previous: Optional[Dict[str, Any]],
    new: Dict[str, Any],
) -> Tuple[bool, bool, bool]:
    """
    Returns:
        content_changed, structural_changed, noop
    """
    new_hash = config_body_hash(new)
    if not previous:
        return True, True, False
    old_hash = config_body_hash(previous)
    if old_hash == new_hash:
        return False, False, True
    struct_old = structural_signature(previous)
    struct_new = structural_signature(new)
    return True, struct_old != struct_new, False


def compare_basemap_config(
    previous: Optional[Dict[str, Any]],
    new: Dict[str, Any],
) -> Tuple[bool, bool, bool]:
    if not previous:
        has_new = bool((new.get("mbtiles") or {}).get("sources"))
        return True, has_new, False
    has_new = bool((new.get("mbtiles") or {}).get("sources"))
    has_old = bool((previous.get("mbtiles") or {}).get("sources"))
    if not has_new and not has_old:
        if config_body_hash(previous) == config_body_hash(new):
            return False, False, True
        return True, False, False
    if not has_new or not has_old:
        return True, True, False
    new_sig = basemap_signature(new)
    old_sig = basemap_signature(previous)
    if old_sig == new_sig:
        return False, False, True
    return True, True, False
