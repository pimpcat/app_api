"""Carga y validación del catálogo INV (config/inv/catalog.json)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from config_json_errors import load_json_object

INV_CATALOG_ENV = "INV_CATALOG_PATH"
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ALLOWED_KINDS = {"count", "percent", "grade", "entorno"}
_ALLOWED_RENDERS = {"point", "polygon"}

_cache: Dict[str, Any] = {"path": None, "mtime": None, "data": None}


def _catalog_search_paths() -> List[Path]:
    env = os.getenv(INV_CATALOG_ENV, "").strip()
    paths: List[Path] = []
    if env:
        paths.append(Path(env))
    here = Path(__file__).resolve().parent
    paths.extend(
        [
            here.parent.parent / "config" / "inv" / "catalog.json",
            Path("/config/inv/catalog.json"),
            here.parent / "config" / "inv" / "catalog.json",
        ]
    )
    return paths


def inv_catalog_path() -> Path:
    for path in _catalog_search_paths():
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    tried = ", ".join(str(p) for p in _catalog_search_paths())
    raise FileNotFoundError(
        f"No se encontró catalog.json de INV. Rutas: {tried}"
    )


def invalidate_inv_catalog_cache() -> None:
    _cache["path"] = None
    _cache["mtime"] = None
    _cache["data"] = None


def assert_sql_ident(name: str, *, label: str = "identificador") -> str:
    value = (name or "").strip()
    if not value or not _IDENT_RE.match(value):
        raise ValueError(f"{label} inválido: {name!r}")
    return value


def _normalize_group(raw: Dict[str, Any], index: int) -> Dict[str, Any]:
    gid = str(raw.get("id") or "").strip()
    if not gid or not _IDENT_RE.match(gid):
        raise ValueError(f"groups[{index}]: id inválido")
    label = str(raw.get("label") or gid).strip() or gid
    try:
        order = int(raw.get("order", (index + 1) * 10))
    except (TypeError, ValueError):
        order = (index + 1) * 10
    return {"id": gid, "label": label, "order": order}


def _normalize_indicator(
    raw: Dict[str, Any], index: int, group_ids: Set[str]
) -> Dict[str, Any]:
    iid = str(raw.get("id") or raw.get("field") or "").strip()
    if not iid or not _IDENT_RE.match(iid):
        raise ValueError(f"indicators[{index}]: id inválido")
    field = assert_sql_ident(
        str(raw.get("field") or iid).strip(), label=f"indicators[{iid}].field"
    )
    label = str(raw.get("label") or field).strip() or field
    group_id = str(raw.get("group_id") or "").strip()
    if not group_id or group_id not in group_ids:
        raise ValueError(
            f"indicators[{iid}]: group_id desconocido '{group_id}'"
        )
    kind = str(raw.get("kind") or "count").strip().lower()
    if kind not in _ALLOWED_KINDS:
        raise ValueError(
            f"indicators[{iid}]: kind inválido '{kind}' "
            f"(permitidos: {sorted(_ALLOWED_KINDS)})"
        )
    render = str(raw.get("render") or "point").strip().lower()
    if render not in _ALLOWED_RENDERS:
        raise ValueError(f"indicators[{iid}]: render inválido '{render}'")
    if render == "polygon" and kind != "entorno":
        raise ValueError(
            f"indicators[{iid}]: render=polygon solo permitido con kind=entorno"
        )
    color = str(raw.get("color") or "#66bb6a").strip() or "#66bb6a"
    icon = str(raw.get("icon") or "person").strip() or "person"
    return {
        "id": iid,
        "field": field,
        "label": label,
        "group_id": group_id,
        "enabled": raw.get("enabled", True) is not False,
        "kind": kind,
        "render": render,
        "color": color,
        "icon": icon,
        "hover": raw.get("hover", True) is not False,
    }


def validate_inv_catalog(data: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("El catálogo debe ser un objeto JSON")
    try:
        version = int(data.get("version", 1))
    except (TypeError, ValueError) as exc:
        raise ValueError("version inválida") from exc

    menu_in = data.get("menu") if isinstance(data.get("menu"), dict) else {}
    menu = {
        "id": str(menu_in.get("id") or "geo_inv_viv").strip() or "geo_inv_viv",
        "label": str(menu_in.get("label") or "Inventario de Viviendas").strip()
        or "Inventario de Viviendas",
        "subtitle": str(
            menu_in.get("subtitle") or "INV 2020 · Manzanas"
        ).strip(),
        "enabled": menu_in.get("enabled", True) is not False,
    }

    groups_in = data.get("groups")
    if not isinstance(groups_in, list) or not groups_in:
        raise ValueError("Se requiere al menos un grupo en groups")

    groups: List[Dict[str, Any]] = []
    seen_g: Set[str] = set()
    for i, raw in enumerate(groups_in):
        if not isinstance(raw, dict):
            raise ValueError(f"groups[{i}] debe ser objeto")
        g = _normalize_group(raw, i)
        if g["id"] in seen_g:
            raise ValueError(f"id de grupo duplicado: {g['id']}")
        seen_g.add(g["id"])
        groups.append(g)
    groups.sort(key=lambda g: (g.get("order", 0), g.get("label") or ""))

    inds_in = data.get("indicators")
    if not isinstance(inds_in, list) or not inds_in:
        raise ValueError("Se requiere al menos un indicador en indicators")

    indicators: List[Dict[str, Any]] = []
    seen_i: Set[str] = set()
    seen_f: Set[str] = set()
    for i, raw in enumerate(inds_in):
        if not isinstance(raw, dict):
            raise ValueError(f"indicators[{i}] debe ser objeto")
        ind = _normalize_indicator(raw, i, seen_g)
        if ind["id"] in seen_i:
            raise ValueError(f"id de indicador duplicado: {ind['id']}")
        if ind["field"] in seen_f:
            raise ValueError(f"field de indicador duplicado: {ind['field']}")
        seen_i.add(ind["id"])
        seen_f.add(ind["field"])
        indicators.append(ind)

    hover_raw = data.get("hover_defaults") or ["cvegeo", "ambito"]
    if not isinstance(hover_raw, list):
        raise ValueError("hover_defaults debe ser lista")
    hover_defaults: List[str] = []
    for h in hover_raw:
        name = str(h or "").strip().lower()
        if name:
            hover_defaults.append(name)

    out: Dict[str, Any] = {
        "version": version,
        "menu": menu,
        "groups": groups,
        "indicators": indicators,
        "hover_defaults": hover_defaults or ["cvegeo", "ambito"],
    }
    if data.get("description"):
        out["description"] = str(data["description"])
    return out


def load_inv_catalog_raw() -> Dict[str, Any]:
    path = inv_catalog_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = None
    if (
        _cache["data"] is not None
        and _cache["path"] == str(path)
        and _cache["mtime"] == mtime
    ):
        return _cache["data"]
    data = load_json_object(path)
    validated = validate_inv_catalog(data)
    _cache["path"] = str(path)
    _cache["mtime"] = mtime
    _cache["data"] = validated
    return validated


def enabled_indicators(
    catalog: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    cat = catalog or load_inv_catalog_raw()
    return [
        i
        for i in (cat.get("indicators") or [])
        if i.get("enabled", True) is not False
    ]


def find_indicator_by_field(
    field: str, catalog: Optional[Dict[str, Any]] = None
) -> Optional[Dict[str, Any]]:
    f = (field or "").strip().lower()
    for ind in enabled_indicators(catalog):
        if str(ind.get("field") or "").lower() == f:
            return ind
        if str(ind.get("id") or "").lower() == f:
            return ind
    return None


def whitelist_fields(
    catalog: Optional[Dict[str, Any]] = None,
) -> Tuple[Set[str], Set[str]]:
    """Devuelve (allowed_point, allowed_polygon) desde indicadores enabled."""
    point: Set[str] = set()
    poly: Set[str] = set()
    for ind in enabled_indicators(catalog):
        f = str(ind.get("field") or "").lower()
        if not f:
            continue
        if ind.get("render") == "polygon":
            poly.add(f)
        else:
            point.add(f)
    return point, poly


def hover_property_fields(
    field: str, catalog: Optional[Dict[str, Any]] = None
) -> List[str]:
    """
    Columnas extra para hover: indicadores hover:true de la sección activa
    (más el seleccionado). Defaults cvegeo/ambito se manejan aparte.
    """
    cat = catalog or load_inv_catalog_raw()
    ind = find_indicator_by_field(field, cat)
    if not ind:
        return []
    group_id = ind.get("group_id")
    selected = str(ind.get("field") or "").lower()
    out: List[str] = []
    seen: Set[str] = set()
    for other in enabled_indicators(cat):
        if other.get("group_id") != group_id:
            continue
        f = str(other.get("field") or "").lower()
        if not f:
            continue
        is_selected = f == selected
        if not is_selected and other.get("hover", True) is False:
            continue
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


def catalog_status() -> Dict[str, Any]:
    try:
        path = inv_catalog_path()
        cat = load_inv_catalog_raw()
        inds = enabled_indicators(cat)
        return {
            "ok": True,
            "path": str(path),
            "indicators_count": len(inds),
            "indicators_total": len(cat.get("indicators") or []),
            "groups_count": len(cat.get("groups") or []),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
