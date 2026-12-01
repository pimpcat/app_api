"""Catálogo de análisis espacial INV/ITER (config/visor/analysis_catalog.json)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from tables import T_C_INV, T_ITER, T_LOC_PUNTO


def _resolve_analysis_catalog_path(cve_ent: Optional[str] = None) -> Path:
    from catalog_session import resolve_catalog_path

    return resolve_catalog_path("visor_analysis", cve_ent=cve_ent)


_analysis_cache: Optional[tuple[tuple[str, int], Dict[str, Any]]] = None


def load_analysis_catalog_raw(cve_ent: Optional[str] = None) -> Dict[str, Any]:
    global _analysis_cache
    path = _resolve_analysis_catalog_path(cve_ent)
    cache_key = (str(path), cve_ent or "")
    mtime = path.stat().st_mtime_ns
    if _analysis_cache is not None and _analysis_cache[0] == (cache_key, mtime):
        return _analysis_cache[1]
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or "layers" not in data:
        raise ValueError(f"analysis_catalog inválido en {path}: falta 'layers'")
    _analysis_cache = ((cache_key, mtime), data)
    return data


def invalidate_analysis_catalog_cache() -> None:
    global _analysis_cache
    _analysis_cache = None


def analysis_catalog_path(cve_ent: Optional[str] = None) -> str:
    return str(_resolve_analysis_catalog_path(cve_ent))


def analysis_catalog_for_api(cve_ent: Optional[str] = None) -> Dict[str, Any]:
    raw = load_analysis_catalog_raw(cve_ent)
    return {
        "version": raw.get("version", 1),
        "catalog_path": analysis_catalog_path(cve_ent),
        "layers": raw.get("layers") or {},
    }


def _flat_fields_from_sections(sections: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not isinstance(sections, list):
        return out
    for section in sections:
        if not isinstance(section, dict):
            continue
        for field in section.get("campos") or []:
            if not isinstance(field, dict):
                continue
            col = str(field.get("columna") or "").strip().lower()
            if not col:
                continue
            out.append(
                {
                    "columna": col,
                    "etiqueta": str(field.get("etiqueta") or col),
                    "agregacion": str(field.get("agregacion") or "sum"),
                }
            )
    return out


SHARED_FAMILIES = ("denue", "clues")


def shared_analysis_config(family: str) -> Dict[str, Any]:
    """Config compartida por familia de capas (``shared.denue`` / ``shared.clues``).

    Claves: ``detail_columns``, ``conteo_campos``, ``breakdown``. Vacío = comportamiento legacy.
    """
    try:
        shared = load_analysis_catalog_raw().get("shared") or {}
    except (OSError, ValueError):
        return {}
    entry = shared.get((family or "").strip().lower())
    return entry if isinstance(entry, dict) else {}


ELEMENT_ID_PREFIX = "elem_"


def analysis_elements_raw() -> Dict[str, Dict[str, Any]]:
    """``analysis_catalog.json → elements`` (elementos de análisis definidos por reglas)."""
    try:
        elements = load_analysis_catalog_raw().get("elements") or {}
    except (OSError, ValueError):
        return {}
    return {str(k): v for k, v in elements.items() if isinstance(v, dict)}


def build_element_capas() -> Dict[str, Dict[str, Any]]:
    """Meta de análisis para cada elemento activo (solo análisis espacial, no mapa)."""
    from tables import T_CLUES, T_DENUE

    family_tables = {"denue": T_DENUE, "clues": T_CLUES}
    out: Dict[str, Dict[str, Any]] = {}
    for key, el in analysis_elements_raw().items():
        if el.get("enabled") is False:
            continue
        fam = str(el.get("familia") or "denue").strip().lower()
        filt = el.get("filter")
        if fam not in family_tables or not isinstance(filt, dict) or not filt.get("groups"):
            continue
        meta_id = f"{ELEMENT_ID_PREFIX}{key}"
        meta: Dict[str, Any] = {
            "id": meta_id,
            "tabla": family_tables[fam],
            "etiqueta": str(el.get("etiqueta") or key),
            "descripcion": str(el.get("descripcion") or ""),
            "geom_column": "the_geom",
            "modo": "conteo",
            "grupo": "denue" if fam == "denue" else "salud",
            "family": fam,
            "personalizado": True,
            "element_filter": filt,
            "mun_filter_cvegeo": False,
        }
        extras = shared_analysis_config(fam)
        if extras.get("detail_columns"):
            meta["detail_columns_custom"] = extras["detail_columns"]
        if isinstance(extras.get("conteo_campos"), list) and extras["conteo_campos"]:
            meta["conteo_campos"] = extras["conteo_campos"]
        if isinstance(extras.get("breakdown"), dict) and extras["breakdown"].get("columna"):
            meta["breakdown"] = extras["breakdown"]
        out[meta_id] = meta
    return out


def analysis_layer_entry(layer_id: str) -> Optional[Dict[str, Any]]:
    key = (layer_id or "").strip().lower()
    if not key:
        return None
    layers = load_analysis_catalog_raw().get("layers") or {}
    entry = layers.get(key)
    return entry if isinstance(entry, dict) else None


def inv_campos_analisis() -> List[Dict[str, str]]:
    entry = analysis_layer_entry("c_inv")
    if entry:
        return _flat_fields_from_sections(entry.get("sections"))
    return []


def iter_campos_analisis() -> List[Dict[str, str]]:
    entry = analysis_layer_entry("iter")
    if entry:
        return _flat_fields_from_sections(entry.get("sections"))
    return []


def build_censales_capas_from_analysis_catalog() -> Dict[str, Dict[str, Any]]:
    """Meta INV/ITER para spatial_analysis.CAPAS_ANALISIS."""
    out: Dict[str, Dict[str, Any]] = {}
    layers = load_analysis_catalog_raw().get("layers") or {}
    table_map = {"c_inv": T_C_INV, "iter": T_ITER}

    for layer_id, entry in layers.items():
        if not isinstance(entry, dict):
            continue
        key = str(layer_id).strip().lower()
        tabla = str(entry.get("tabla") or table_map.get(key) or key)
        meta: Dict[str, Any] = {
            "id": str(entry.get("id") or key),
            "tabla": tabla,
            "etiqueta": entry.get("etiqueta") or key,
            "descripcion": entry.get("descripcion", ""),
            "geom_column": entry.get("geom_column", "the_geom"),
            "grupo": entry.get("grupo", "censales"),
            "modo": entry.get("modo", "agregacion"),
        }
        if entry.get("srid_almacenamiento") is not None:
            meta["srid_almacenamiento"] = entry["srid_almacenamiento"]
        if entry.get("geom_tabla"):
            meta["geom_tabla"] = entry["geom_tabla"]
        if entry.get("join_column"):
            meta["join_column"] = entry["join_column"]
        if key == "iter" and not meta.get("geom_tabla"):
            meta["geom_tabla"] = T_LOC_PUNTO
            meta["join_column"] = meta.get("join_column") or "cvegeo"
        out[key] = meta
    return out
