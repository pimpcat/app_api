"""Recolecta tablas publicables desde catálogos GroSIG."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterable, Set, Tuple

from amigo.martin.constants import (
    CORE_MARTIN_SOURCE_IDS,
    CORE_PHYSICAL_TABLES,
    EXCLUDE_TABLES,
    GEOGRAPHY_LAYER_TO_TABLE,
    INV_TILE_RESOURCES,
    MARTIN_TABLES_BY_KEY,
)


def _norm_table(name: str) -> str:
    return (name or "").strip().lower()


def _load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _iter_tables_in_obj(obj, out: Set[str]) -> None:
    if isinstance(obj, dict):
        t = obj.get("table")
        if isinstance(t, str) and t.strip():
            out.add(_norm_table(t))
        for v in obj.values():
            _iter_tables_in_obj(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _iter_tables_in_obj(item, out)


def _visor_catalog_path() -> Path:
    env = (os.getenv("VISOR_CATALOG_PATH") or "").strip()
    if env:
        return Path(env)
    root = Path(__file__).resolve().parents[3]
    return root / "config" / "visor" / "catalog.json"


def _geography_catalog_path() -> Path:
    env = (os.getenv("GEOGRAPHY_CATALOG_PATH") or "").strip()
    if env:
        return Path(env)
    root = Path(__file__).resolve().parents[3]
    return root / "config" / "geography" / "catalog.json"


def _explorer_catalog_path() -> Path:
    env = (os.getenv("EXPLORER_CATALOG_PATH") or "").strip()
    if env:
        return Path(env)
    root = Path(__file__).resolve().parents[3]
    return root / "config" / "explorer" / "catalog.json"


def tables_from_visor_catalog() -> Set[str]:
    raw = _load_json(_visor_catalog_path())
    out: Set[str] = set()
    _iter_tables_in_obj(raw, out)
    return out


def tables_from_geography_catalog() -> Set[str]:
    raw = _load_json(_geography_catalog_path())
    out: Set[str] = set()
    for tab in raw.get("tabs") or []:
        if not isinstance(tab, dict):
            continue
        for layer_id in tab.get("layers") or []:
            lid = str(layer_id or "").strip()
            if not lid:
                continue
            mapped = GEOGRAPHY_LAYER_TO_TABLE.get(lid, lid)
            out.add(_norm_table(mapped))
    return out


def tables_from_martin_tables_constant() -> Set[str]:
    return {_norm_table(v) for v in MARTIN_TABLES_BY_KEY.values() if v}


def tables_from_explorer_catalog() -> Set[str]:
    raw = _load_json(_explorer_catalog_path())
    out: Set[str] = set()
    _iter_tables_in_obj(raw, out)
    return out


def load_extra_table_properties() -> dict:
    from amigo.martin.settings import table_properties_path

    path = Path(table_properties_path())
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def collect_allowlist() -> Tuple[Set[str], Set[str]]:
    """
    Retorna (gro_source_ids, core_source_ids).
    Claves = ID publicado en Martin (= source-layer en el mapa hoy).
    """
    gro: Set[str] = set()
    core: Set[str] = set()

    for t in tables_from_visor_catalog():
        if t in EXCLUDE_TABLES:
            continue
        if t in CORE_PHYSICAL_TABLES:
            continue
        gro.add(t)

    gro |= tables_from_geography_catalog()
    gro |= tables_from_explorer_catalog()
    # INV MVT: vistas derivadas (c_inv_point / c_inv_polygon), no geo.c_inv crudo.
    gro |= {_norm_table(x) for x in INV_TILE_RESOURCES}

    for t in tables_from_martin_tables_constant():
        if t in EXCLUDE_TABLES:
            continue
        if t in CORE_MARTIN_SOURCE_IDS or t.startswith("v_c_"):
            core.add(t)
        elif t in CORE_PHYSICAL_TABLES:
            core.add(t)
        else:
            gro.add(t)

    core |= {_norm_table(x) for x in CORE_MARTIN_SOURCE_IDS}

    # Propiedades extra pueden referir tablas Studio aún no en catálogo
    for t in load_extra_table_properties().keys():
        tn = _norm_table(t)
        if tn in EXCLUDE_TABLES or tn in CORE_PHYSICAL_TABLES:
            continue
        if tn in CORE_MARTIN_SOURCE_IDS:
            core.add(tn)
        else:
            gro.add(tn)

    gro -= EXCLUDE_TABLES
    gro -= CORE_MARTIN_SOURCE_IDS
    gro -= CORE_PHYSICAL_TABLES
    core -= EXCLUDE_TABLES

    return gro, core


def sorted_allowlist() -> Tuple[list[str], list[str]]:
    gro, core = collect_allowlist()
    return sorted(gro), sorted(core)
