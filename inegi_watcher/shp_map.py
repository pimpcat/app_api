"""Mapeo SHP INEGI → capas del visor (amigo_key), por fuente (source_id)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from inegi_watcher.context import get_source_id
from inegi_watcher.sources import layer_map as registry_layer_map

# Compat: mapa MGN por defecto (tests / imports antiguos)
from inegi_watcher.sources.marco_geoestadistico import SHP_LAYER_MAP  # noqa: F401


def _active_map(source_id: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    return registry_layer_map(source_id or get_source_id())


def _norm_ent(cve_ent: Optional[str]) -> str:
    raw = (cve_ent or "").strip()
    if not raw:
        return ""
    return raw.zfill(2)[-2:]


def strip_entity_prefix(stem: str, cve_ent: str) -> Optional[str]:
    """Quita cve_ent del stem (`12a` → `a`; `12as` → `as`). También acepta `ee*`."""
    s = (stem or "").strip().lower()
    ent = _norm_ent(cve_ent)
    if ent and s.startswith(ent):
        return s[len(ent) :]
    if s.startswith("ee"):
        return s[2:]
    return None


def resolve_shp_stem(
    stem: str,
    cve_ent: str,
    *,
    source_id: Optional[str] = None,
    layer_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Resuelve un stem de archivo (sin extensión) al dict de mapeo.
    `cve_ent` es obligatorio (del perfil / TerritoryResolver).
    """
    ent = _norm_ent(cve_ent)
    if not ent:
        return None
    mapping = layer_map or _active_map(source_id)
    suffixes = sorted(mapping.keys(), key=len, reverse=True)
    suffix = strip_entity_prefix(stem, ent)
    if suffix is None:
        suffix = (stem or "").strip().lower()
    for key in suffixes:
        if suffix == key:
            out = dict(mapping[key])
            out["suffix"] = key
            out["stem"] = stem
            out["cve_ent"] = ent
            out["include_in_bandeja"] = out.get("target") == "visor"
            return out
    # p.ej. DENUE: stem denue_inegi_12_ → match_contains "denue"
    stem_l = (stem or "").strip().lower()
    for key, meta in mapping.items():
        needle = str(meta.get("match_contains") or "").strip().lower()
        if needle and needle in stem_l:
            out = dict(meta)
            out["suffix"] = key
            out["stem"] = stem
            out["cve_ent"] = ent
            out["include_in_bandeja"] = out.get("target") == "visor"
            return out
    return None


def visor_layers(
    cve_ent: str,
    *,
    source_id: Optional[str] = None,
    layer_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Capas del visor a empaquetar hacia bandeja (según fuente activa)."""
    ent = _norm_ent(cve_ent) or "ee"
    mapping = layer_map or _active_map(source_id)
    out: List[Dict[str, Any]] = []
    for suffix, meta in mapping.items():
        if meta.get("target") != "visor":
            continue
        row = dict(meta)
        row["suffix"] = suffix
        row["cve_ent"] = _norm_ent(cve_ent) or None
        row["example_shp"] = f"{ent}{suffix}.shp"
        row["include_in_bandeja"] = True
        out.append(row)
    return out


def bandeja_layers(cve_ent: str, **kwargs: Any) -> List[Dict[str, Any]]:
    return visor_layers(cve_ent, **kwargs)
