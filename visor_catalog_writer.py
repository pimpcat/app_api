"""Lectura / escritura atómica de config/visor/catalog.json."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config_io import save_json_atomic
from visor_catalog_loader import catalog_path, load_visor_catalog_raw, invalidate_visor_catalog_cache as clear_catalog_cache


def _catalog_file() -> Path:
    return Path(catalog_path())


def load_catalog_mutable() -> Dict[str, Any]:
    data = load_visor_catalog_raw()
    return json.loads(json.dumps(data))


def invalidate_visor_catalog_cache() -> None:
    clear_catalog_cache()
    try:
        from amigo.martin.attribute_contract import invalidate_attribute_contract_cache

        invalidate_attribute_contract_cache()
    except Exception:
        pass
    try:
        from spatial_analysis import refresh_capas_analisis

        refresh_capas_analisis()
    except Exception:
        # No tumbar el Guardar del wizard por un fallo al refrescar CAPAS_ANALISIS.
        pass


def save_catalog(data: Dict[str, Any]) -> Path:
    path = _catalog_file()
    save_json_atomic(path, data)
    invalidate_visor_catalog_cache()
    try:
        from visor_search_loader import clear_search_catalog_cache

        clear_search_catalog_cache()
    except Exception:
        pass
    return path


def catalog_table_names(catalog: Optional[Dict[str, Any]] = None) -> set[str]:
    raw = catalog or load_visor_catalog_raw()
    layers = raw.get("layers") or {}
    out: set[str] = set()
    if not isinstance(layers, dict):
        return out
    for entry in layers.values():
        if not isinstance(entry, dict):
            continue
        data = entry.get("data") or {}
        for key in ("table", "export_table", "gid_table"):
            val = data.get(key)
            if val:
                out.add(str(val).strip().lower())
    return out


def catalog_layer_ids(catalog: Optional[Dict[str, Any]] = None) -> set[str]:
    raw = catalog or load_visor_catalog_raw()
    layers = raw.get("layers") or {}
    if not isinstance(layers, dict):
        return set()
    return {str(k).strip().lower() for k in layers.keys()}


def _slug_layer_id(value: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (value or "").strip().lower()).strip("_")
    return s[:64] or "capa"


def slug_group_id(value: str) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", (value or "").strip().lower()).strip("_")
    return s[:64] or "grupo"


def catalog_group_ids(catalog: Optional[Dict[str, Any]] = None) -> set[str]:
    raw = catalog or load_visor_catalog_raw()
    groups = raw.get("groups") or []
    if not isinstance(groups, list):
        return set()
    return {str(g.get("id")).strip() for g in groups if isinstance(g, dict) and g.get("id")}


def create_group_entry(
    catalog: Dict[str, Any],
    group_id: str,
    label: str,
) -> Tuple[Dict[str, Any], str]:
    gid = slug_group_id(group_id)
    if len(gid) < 2:
        raise ValueError("INVALID_GROUP_ID")
    if gid in catalog_group_ids(catalog):
        raise ValueError(f"GROUP_EXISTS:{gid}")
    groups = catalog.setdefault("groups", [])
    if not isinstance(groups, list):
        raise ValueError("INVALID_CATALOG: groups debe ser array")
    clean_label = (label or "").strip()
    if len(clean_label) < 2:
        raise ValueError("INVALID_GROUP_LABEL")
    entry: Dict[str, Any] = {
        "id": gid,
        "label": clean_label,
        "layers": [],
    }
    groups.append(entry)
    return catalog, gid


def delete_group_entry(
    catalog: Dict[str, Any],
    group_id: str,
) -> Tuple[Dict[str, Any], str, Optional[Dict[str, Any]]]:
    gid = slug_group_id(group_id)
    groups = catalog.get("groups") or []
    if not isinstance(groups, list):
        raise ValueError("INVALID_CATALOG: groups debe ser array")
    target: Optional[Dict[str, Any]] = None
    for grp in groups:
        if isinstance(grp, dict) and grp.get("id") == gid:
            target = grp
            break
    if target is None:
        raise ValueError(f"GROUP_NOT_FOUND:{gid}")
    layers = target.get("layers") or []
    if layers:
        raise ValueError(f"GROUP_NOT_EMPTY:{gid}:{len(layers)}")
    catalog["groups"] = [g for g in groups if not (isinstance(g, dict) and g.get("id") == gid)]
    return catalog, gid, target


def update_group_label_entry(
    catalog: Dict[str, Any],
    group_id: str,
    label: str,
) -> Tuple[Dict[str, Any], str, Dict[str, Any]]:
    gid = slug_group_id(group_id)
    clean_label = (label or "").strip()
    if len(clean_label) < 2:
        raise ValueError("INVALID_GROUP_LABEL")
    groups = catalog.get("groups") or []
    if not isinstance(groups, list):
        raise ValueError("INVALID_CATALOG: groups debe ser array")
    target: Optional[Dict[str, Any]] = None
    for grp in groups:
        if isinstance(grp, dict) and grp.get("id") == gid:
            target = grp
            break
    if target is None:
        raise ValueError(f"GROUP_NOT_FOUND:{gid}")
    before = dict(target)
    target["label"] = clean_label
    return catalog, gid, before


def _overlay_key_from_layer_id(layer_id: str) -> str:
    parts = layer_id.split("_")
    return parts[0] + "".join(p[:1].upper() + p[1:] for p in parts[1:] if p)


def _checkbox_id_from_layer_id(layer_id: str) -> str:
    ok = _overlay_key_from_layer_id(layer_id)
    return "visor" + ok[:1].upper() + ok[1:]


def append_layer_to_group(catalog: Dict[str, Any], group_id: str, layer_id: str) -> None:
    groups = catalog.setdefault("groups", [])
    if not isinstance(groups, list):
        raise ValueError("INVALID_CATALOG: groups debe ser array")
    target = None
    for grp in groups:
        if isinstance(grp, dict) and grp.get("id") == group_id:
            target = grp
            break
    if target is None:
        raise ValueError(f"UNKNOWN_GROUP:{group_id}")
    layers = target.setdefault("layers", [])
    if layer_id not in layers:
        layers.append(layer_id)


def find_layer_group_id(catalog: Dict[str, Any], layer_id: str) -> Optional[str]:
    groups = catalog.get("groups") or []
    if not isinstance(groups, list):
        return None
    for grp in groups:
        if not isinstance(grp, dict):
            continue
        layers = grp.get("layers") or []
        if layer_id in layers:
            return str(grp.get("id") or "")
    return None


def remove_layer_from_groups(catalog: Dict[str, Any], layer_id: str) -> None:
    groups = catalog.get("groups") or []
    if not isinstance(groups, list):
        return
    for grp in groups:
        if not isinstance(grp, dict):
            continue
        layers = grp.get("layers")
        if not isinstance(layers, list):
            continue
        grp["layers"] = [lid for lid in layers if lid != layer_id]


def replace_layer_entry(
    catalog: Dict[str, Any],
    layer_id: str,
    entry: Dict[str, Any],
    group_id: str,
) -> Tuple[Dict[str, Any], str, Optional[Dict[str, Any]]]:
    lid = _slug_layer_id(layer_id)
    layers = catalog.setdefault("layers", {})
    if not isinstance(layers, dict):
        raise ValueError("INVALID_CATALOG: layers debe ser objeto")
    before = layers.get(lid)
    if before is None:
        raise ValueError(f"LAYER_NOT_FOUND:{lid}")

    entry = dict(entry)
    entry.setdefault("overlay_key", before.get("overlay_key") or _overlay_key_from_layer_id(lid))
    entry.setdefault("checkbox_id", before.get("checkbox_id") or _checkbox_id_from_layer_id(lid))
    if before.get("origin") and not entry.get("origin"):
        entry["origin"] = before.get("origin")
    # Capas compartidas / legacy: no degradar renderer a "overlay" al editar desde Studio.
    before_renderer = str(before.get("renderer") or "").strip()
    if before_renderer.startswith("visor_shared"):
        entry["renderer"] = before_renderer
    if "identify_visor_only" in before:
        entry["identify_visor_only"] = before.get("identify_visor_only")
    layers[lid] = entry

    current_group = find_layer_group_id(catalog, lid)
    if current_group != group_id:
        remove_layer_from_groups(catalog, lid)
        append_layer_to_group(catalog, group_id, lid)

    return catalog, lid, before


def delete_layer_entry(catalog: Dict[str, Any], layer_id: str) -> Tuple[Dict[str, Any], str, Optional[Dict[str, Any]]]:
    lid = _slug_layer_id(layer_id)
    layers = catalog.get("layers") or {}
    if not isinstance(layers, dict) or lid not in layers:
        raise ValueError(f"LAYER_NOT_FOUND:{lid}")
    before = layers.pop(lid)
    remove_layer_from_groups(catalog, lid)
    return catalog, lid, before


def merge_layer_entry(
    catalog: Dict[str, Any],
    layer_id: str,
    entry: Dict[str, Any],
    group_id: str,
) -> Tuple[Dict[str, Any], str, Optional[Dict[str, Any]]]:
    lid = _slug_layer_id(layer_id)
    layers = catalog.setdefault("layers", {})
    if not isinstance(layers, dict):
        raise ValueError("INVALID_CATALOG: layers debe ser objeto")
    before = layers.get(lid)
    if before is not None:
        raise ValueError(f"LAYER_EXISTS:{lid}")

    entry = dict(entry)
    entry.setdefault("overlay_key", _overlay_key_from_layer_id(lid))
    entry.setdefault("checkbox_id", _checkbox_id_from_layer_id(lid))
    layers[lid] = entry
    append_layer_to_group(catalog, group_id, lid)
    return catalog, lid, before
