"""
Instance overrides (P5) — ajustes por cve_ent sin tocar el allow-list de código.

Archivo JSON (default: cartography_engine/store/instance_overrides.json):

{
  "version": 1,
  "instances": {
    "12": {
      "label": "Guerrero",
      "disabled_sources": [],
      "table_aliases": {}
    }
  }
}

- disabled_sources: source_id que no puede usarse en esa instancia
- table_aliases: { "c_denue": "c_denue" } remap de tabla (destino debe seguir allow-listed)
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from cartography_engine.config import get_cartography_settings
from cartography_engine.models import CartographyError

_SAFE_ENT = re.compile(r"^\d{1,2}$")
_OVERRIDES_CACHE: Optional[dict[str, Any]] = None
_OVERRIDES_MTIME: float = 0.0


def _default_path() -> Path:
    settings = get_cartography_settings()
    raw = settings.get("instance_overrides_file")
    if raw:
        return Path(raw)
    return Path(settings["product_store_dir"]).parent / "instance_overrides.json"


def _empty_doc() -> dict[str, Any]:
    return {"version": 1, "instances": {}}


def _norm_ent(cve_ent: Optional[str]) -> Optional[str]:
    if cve_ent is None:
        return None
    digits = "".join(ch for ch in str(cve_ent) if ch.isdigit())
    if not digits:
        return None
    return digits[-2:].zfill(2)


def clear_overrides_cache() -> None:
    global _OVERRIDES_CACHE, _OVERRIDES_MTIME
    _OVERRIDES_CACHE = None
    _OVERRIDES_MTIME = 0.0


def load_overrides_doc(*, force: bool = False) -> dict[str, Any]:
    global _OVERRIDES_CACHE, _OVERRIDES_MTIME
    path = _default_path()
    if not path.is_file():
        return _empty_doc()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return _empty_doc()
    if not force and _OVERRIDES_CACHE is not None and mtime == _OVERRIDES_MTIME:
        return _OVERRIDES_CACHE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_doc()
    if not isinstance(data, dict):
        return _empty_doc()
    data.setdefault("version", 1)
    if not isinstance(data.get("instances"), dict):
        data["instances"] = {}
    _OVERRIDES_CACHE = data
    _OVERRIDES_MTIME = mtime
    return data


def save_overrides_doc(doc: dict[str, Any]) -> dict[str, Any]:
    path = _default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": int(doc.get("version") or 1),
        "instances": dict(doc.get("instances") or {}),
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)
    clear_overrides_cache()
    return load_overrides_doc(force=True)


def get_instance_override(cve_ent: Optional[str]) -> dict[str, Any]:
    ent = _norm_ent(cve_ent)
    if not ent:
        return {}
    doc = load_overrides_doc()
    raw = (doc.get("instances") or {}).get(ent)
    if not isinstance(raw, dict):
        return {}
    return {
        "cve_ent": ent,
        "label": str(raw.get("label") or ""),
        "disabled_sources": [
            str(x).strip() for x in (raw.get("disabled_sources") or []) if str(x).strip()
        ],
        "table_aliases": {
            str(k).strip(): str(v).strip()
            for k, v in dict(raw.get("table_aliases") or {}).items()
            if str(k).strip() and str(v).strip()
        },
    }


def put_instance_override(cve_ent: str, payload: dict[str, Any]) -> dict[str, Any]:
    ent = _norm_ent(cve_ent)
    if not ent or not _SAFE_ENT.match(ent):
        raise CartographyError("INVALID_CVE_ENT", f"cve_ent inválido: {cve_ent}")
    disabled = [
        str(x).strip()
        for x in (payload.get("disabled_sources") or [])
        if str(x).strip()
    ]
    aliases_in = payload.get("table_aliases") or {}
    if not isinstance(aliases_in, dict):
        raise CartographyError("INVALID_ALIASES", "table_aliases debe ser objeto")
    aliases = {
        str(k).strip(): str(v).strip()
        for k, v in aliases_in.items()
        if str(k).strip() and str(v).strip()
    }
    # Origen/destino deben existir en allow-list efectivo (builtin∪managed)
    from cartography_engine.layers import ALLOWED_LAYER_TABLES
    from cartography_engine.managed_datasources import is_in_effective_allowlist

    for src, dst in aliases.items():
        if not is_in_effective_allowlist(src):
            raise CartographyError(
                "ALIAS_SRC_FORBIDDEN",
                f"Alias origen no allow-listed: {src}",
            )
        if not is_in_effective_allowlist(dst):
            raise CartographyError(
                "ALIAS_DST_FORBIDDEN",
                f"Alias destino no allow-listed: {dst}",
            )
    for sid in disabled:
        if not is_in_effective_allowlist(sid) and sid not in ALLOWED_LAYER_TABLES:
            raise CartographyError(
                "DISABLE_UNKNOWN",
                f"disabled_sources incluye tabla no allow-listed: {sid}",
            )

    doc = load_overrides_doc(force=True)
    instances = dict(doc.get("instances") or {})
    instances[ent] = {
        "label": str(payload.get("label") or "").strip()[:120],
        "disabled_sources": disabled,
        "table_aliases": aliases,
    }
    doc["instances"] = instances
    save_overrides_doc(doc)
    return get_instance_override(ent)


def delete_instance_override(cve_ent: str) -> dict[str, Any]:
    ent = _norm_ent(cve_ent)
    if not ent:
        raise CartographyError("INVALID_CVE_ENT", f"cve_ent inválido: {cve_ent}")
    doc = load_overrides_doc(force=True)
    instances = dict(doc.get("instances") or {})
    instances.pop(ent, None)
    doc["instances"] = instances
    save_overrides_doc(doc)
    return {"ok": True, "cve_ent": ent, "deleted": True}


def resolve_table_alias(table_id: str, cve_ent: Optional[str]) -> str:
    tid = str(table_id or "").strip()
    ov = get_instance_override(cve_ent)
    aliases = ov.get("table_aliases") or {}
    return str(aliases.get(tid) or tid)


def is_source_disabled_for_instance(table_id: str, cve_ent: Optional[str]) -> bool:
    tid = str(table_id or "").strip()
    ov = get_instance_override(cve_ent)
    disabled = set(ov.get("disabled_sources") or [])
    return tid in disabled


def overrides_public_summary() -> dict[str, Any]:
    doc = load_overrides_doc()
    instances = doc.get("instances") or {}
    return {
        "path": str(_default_path()),
        "instances_count": len(instances),
        "instances": sorted(str(k).zfill(2) for k in instances.keys()),
    }
