"""Validación de entradas de capa para el asistente admin (Fase 1)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

PHASE1_PRESETS: Dict[str, Dict[str, Any]] = {
    "point_default": {"geometry": "point", "type": "circle"},
    "point_symbol": {"geometry": "point", "type": "symbol", "needs_icon": True},
    "line_simple": {"geometry": "line", "type": "line"},
    "line_outline": {"geometry": "line", "type": "line", "line_stack": True},
    "polygon_outline": {"geometry": "polygon", "type": "line"},
    "polygon_outline_detail": {"geometry": "polygon", "type": "line", "line_stack": True},
    "polygon_fill": {"geometry": "polygon", "type": "fill"},
}

PRESET_LABELS = {
    "point_default": "Punto (círculo)",
    "point_symbol": "Punto con icono",
    "line_simple": "Línea simple",
    "line_outline": "Línea con contorno",
    "polygon_outline": "Polígono contorno",
    "polygon_outline_detail": "Polígono doble línea",
    "polygon_fill": "Polígono relleno",
    "point_by_attribute": "Punto por atributo",
    "line_by_attribute": "Línea por atributo",
    "polygon_by_attribute": "Polígono por atributo",
}

CLUSTER_PRESET_IDS = frozenset({"standard", "compact", "wide", "sparse"})


def collect_label_field_columns(labels: Any) -> List[str]:
    """Columnas referenciadas por labels.parts / field / fields / join."""
    if not isinstance(labels, dict) or labels.get("enabled") is False:
        return []
    cols: List[str] = []

    def add(col: Any) -> None:
        if col is None:
            return
        name = str(col).strip()
        if name and name not in cols:
            cols.append(name)

    for p in labels.get("parts") or []:
        if not isinstance(p, dict):
            continue
        if str(p.get("type") or "").lower() == "field":
            add(p.get("column") or p.get("field"))
    add(labels.get("field"))
    for item in labels.get("fields") or []:
        if isinstance(item, str):
            add(item)
        elif isinstance(item, dict):
            add(item.get("column") or item.get("field"))
    join = labels.get("join") or {}
    if isinstance(join, dict):
        for side in ("left", "right"):
            for item in join.get(side) or []:
                add(item)
    return cols


# Presets compuestos — no se ofrecen al crear capa nueva en Visor Studio.
# Siguen siendo válidos al editar/guardar capas del kit (p. ej. RNC).
ADMIN_PRESET_EXCLUDE = frozenset(
    {
        "rnc_tiered",
        "point_symbol_by_attribute",
    }
)

# Capas legacy / compartidas: paint fijo en mapa (LAYER_PAINT). Válidos al guardar sin style Studio.
MAP_BUILTIN_PRESETS: Dict[str, Dict[str, Any]] = {
    "hidro_corrientes": {"geometry": "line", "type": "line", "map_builtin": True},
    "hidro_cuerpos": {"geometry": "polygon", "type": "fill", "map_builtin": True},
    "curvas_nivel": {"geometry": "line", "type": "line", "map_builtin": True},
    "uso_suelo": {"geometry": "polygon", "type": "fill", "map_builtin": True},
    "clima": {"geometry": "polygon", "type": "fill", "map_builtin": True},
}

PRESET_LABELS_BUILTIN = {
    "hidro_corrientes": "Hidrografía — corrientes (mapa)",
    "hidro_cuerpos": "Hidrografía — cuerpos (mapa)",
    "curvas_nivel": "Curvas de nivel (mapa)",
    "uso_suelo": "Uso de suelo (mapa)",
    "clima": "Clima (mapa)",
}


def _presets_dir() -> Path:
    here = Path(__file__).resolve().parent.parent
    for candidate in (
        Path("/config/visor/presets"),
        here / "config" / "visor" / "presets",
    ):
        if candidate.is_dir():
            return candidate
    return here / "config" / "visor" / "presets"


def _read_preset_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def preset_meta_index() -> Dict[str, Dict[str, Any]]:
    """Índice id → metadatos de presets disponibles en Visor Studio."""
    index: Dict[str, Dict[str, Any]] = {}
    preset_dir = _presets_dir()
    paths = sorted(preset_dir.glob("*.json")) if preset_dir.is_dir() else []
    for path in paths:
        data = _read_preset_json(path)
        if not data:
            continue
        pid = str(data.get("id") or path.stem).strip()
        if not pid or pid in ADMIN_PRESET_EXCLUDE or pid in index:
            continue
        phase1 = PHASE1_PRESETS.get(pid, {})
        geom = data.get("geometry") or phase1.get("geometry")
        is_attr = bool((data.get("attribute") or {}).get("paint"))
        is_symbol = data.get("type") == "symbol"
        index[pid] = {
            "id": pid,
            "label": data.get("label") or PRESET_LABELS.get(pid, pid),
            "geometry": geom,
            "by_attribute": is_attr,
            "needs_icon": bool(phase1.get("needs_icon") or (is_symbol and not is_attr)),
            "type": data.get("type") or phase1.get("type"),
        }
    for pid, phase1 in PHASE1_PRESETS.items():
        if pid in index or pid in ADMIN_PRESET_EXCLUDE:
            continue
        path = preset_dir / f"{pid}.json"
        data = _read_preset_json(path) or {}
        index[pid] = {
            "id": pid,
            "label": data.get("label") or PRESET_LABELS.get(pid, pid),
            "geometry": data.get("geometry") or phase1.get("geometry"),
            "by_attribute": bool((data.get("attribute") or {}).get("paint")),
            "needs_icon": bool(phase1.get("needs_icon")),
            "type": data.get("type") or phase1.get("type"),
        }
    return index


def load_preset_meta() -> List[Dict[str, Any]]:
    index = preset_meta_index()
    order = [
        "point_default",
        "point_symbol",
        "point_by_attribute",
        "line_simple",
        "line_outline",
        "line_by_attribute",
        "polygon_outline",
        "polygon_outline_detail",
        "polygon_fill",
        "polygon_by_attribute",
    ]
    out: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for pid in order:
        if pid in index:
            out.append(index[pid])
            seen.add(pid)
    for pid in sorted(index.keys()):
        if pid not in seen:
            out.append(index[pid])
    return out


def _preset_meta_from_disk(preset_id: str) -> Optional[Dict[str, Any]]:
    """Metadatos de un preset aunque esté excluido del selector de Studio."""
    pid = (preset_id or "").strip()
    if not pid:
        return None
    phase1 = PHASE1_PRESETS.get(pid, {})
    data = _read_preset_json(_presets_dir() / f"{pid}.json") or {}
    if not phase1 and not data:
        return None
    is_attr = bool((data.get("attribute") or {}).get("paint"))
    is_symbol = data.get("type") == "symbol"
    return {
        "id": pid,
        "label": data.get("label") or PRESET_LABELS.get(pid, pid),
        "geometry": data.get("geometry") or phase1.get("geometry"),
        "by_attribute": is_attr,
        "needs_icon": bool(phase1.get("needs_icon") or (is_symbol and not is_attr)),
        "type": data.get("type") or phase1.get("type"),
    }


def preset_meta(preset_id: str) -> Optional[Dict[str, Any]]:
    pid = (preset_id or "").strip()
    if not pid:
        return None
    got = preset_meta_index().get(pid) or _preset_meta_from_disk(pid)
    if got:
        return got
    builtin = MAP_BUILTIN_PRESETS.get(pid)
    if not builtin:
        return None
    return {
        "id": pid,
        "label": PRESET_LABELS_BUILTIN.get(pid, pid),
        "geometry": builtin.get("geometry"),
        "by_attribute": False,
        "needs_icon": False,
        "type": builtin.get("type"),
        "map_builtin": True,
    }


def load_icons_meta() -> List[Dict[str, str]]:
    for base in (Path("/config/visor"), Path(__file__).resolve().parent.parent / "config" / "visor"):
        path = base / "icons.json"
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return []
            icons = data.get("icons") or {}
            return [
                {
                    "key": key,
                    "label": (val.get("label") or key),
                    "version": val.get("version", 1),
                    "file": val.get("file") or "",
                    "format": val.get("format") or "",
                }
                for key, val in icons.items()
                if isinstance(val, dict)
            ]
    return []


def slug_layer_id(value: str) -> str:
    return _slug(value)


def validate_layer_payload(payload: Dict[str, Any], icon_keys: Optional[Sequence[str]] = None) -> List[str]:
    warnings: List[str] = []
    layer_id = slug_layer_id(payload.get("layer_id") or "")
    if not layer_id:
        warnings.append("layer_id requerido (solo letras, números y _)")
    label = (payload.get("label") or "").strip()
    if not label:
        warnings.append("label requerido")
    group_id = (payload.get("group_id") or "").strip()
    if not group_id:
        warnings.append("group_id requerido")
    geometry = (payload.get("geometry") or "").strip().lower()
    preset = (payload.get("style_preset") or "").strip()
    meta = preset_meta(preset)
    if not meta:
        warnings.append(f"style_preset '{preset}' no disponible en Visor Studio")
    elif geometry and meta.get("geometry") and meta.get("geometry") != geometry:
        warnings.append(f"geometry '{geometry}' no coincide con preset '{preset}'")
    table = ((payload.get("data") or {}).get("table") or payload.get("table") or "").strip()
    if not table:
        warnings.append("data.table requerido")
    style = payload.get("style") or {}
    if meta and meta.get("needs_icon"):
        icon_key = (style.get("icon_key") or "").strip()
        if not icon_key:
            warnings.append("style.icon_key requerido para point_symbol")
        elif icon_keys is not None and icon_key not in icon_keys:
            warnings.append(f"icon_key '{icon_key}' no está en icons.json")
    if meta and meta.get("by_attribute"):
        field = (style.get("field") or "").strip()
        classes = style.get("classes")
        if not field:
            warnings.append("style.field requerido para preset por atributo")
        if not isinstance(classes, list) or not classes:
            warnings.append("style.classes requiere al menos una clase valor/color")
    minz = style.get("minzoom")
    if minz is not None:
        try:
            mz = float(minz)
            if mz < 0 or mz > 22:
                warnings.append("style.minzoom debe estar entre 0 y 22")
        except (TypeError, ValueError):
            warnings.append("style.minzoom debe ser numérico")
    data = payload.get("data") or {}
    denue = payload.get("denue") or {}
    if str(table).lower() == "c_denue":
        codigos = denue.get("codigo_act") or (data.get("filter") or {}).get("codigo_act")
        if not codigos:
            warnings.append("denue.codigo_act requerido para tabla c_denue (códigos SCIAN)")
    caps = payload.get("capabilities") or {}
    export = caps.get("export")
    if export is not None and not isinstance(export, list):
        warnings.append("capabilities.export debe ser array")
    identify = payload.get("identify") or {}
    if isinstance(identify, dict):
        fields = identify.get("fields")
        if fields is not None and not isinstance(fields, list):
            warnings.append("identify.fields debe ser array")
    export_cols = data.get("export_columns")
    if export_cols is not None and not isinstance(export_cols, list):
        warnings.append("data.export_columns debe ser array")
    filt = data.get("filter")
    if isinstance(filt, dict) and filt.get("field") and not filt.get("codigo_act"):
        values = filt.get("values")
        if not isinstance(values, list) or not values:
            warnings.append("data.filter.values requiere al menos un valor cuando hay filter.field")
    labels = payload.get("labels")
    if isinstance(labels, dict) and (
        labels.get("field") or labels.get("parts") or labels.get("fields") or labels.get("join")
    ):
        minz = labels.get("minzoom")
        if minz is not None:
            try:
                float(minz)
            except (TypeError, ValueError):
                warnings.append("labels.minzoom debe ser numérico")
        parts = labels.get("parts")
        if parts is not None and not isinstance(parts, list):
            warnings.append("labels.parts debe ser array")
    hover = payload.get("hover")
    if isinstance(hover, dict):
        hfields = hover.get("fields")
        if hfields is not None and not isinstance(hfields, list):
            warnings.append("hover.fields debe ser array")
    search = payload.get("search")
    if isinstance(search, dict) and search.get("enabled"):
        name_col = str(search.get("name_column") or "").strip()
        if not name_col:
            warnings.append("search.name_column requerido cuando la búsqueda está activa")
        id_col = str(search.get("id_column") or "").strip()
        if not id_col:
            warnings.append("search.id_column requerido cuando la búsqueda está activa")
        search_cols = search.get("search_columns")
        if search_cols is not None and not isinstance(search_cols, list):
            warnings.append("search.search_columns debe ser array")
    caps = payload.get("capabilities") or {}
    if caps.get("spatial_analysis"):
        spatial = payload.get("spatial_analysis")
        if not isinstance(spatial, dict):
            warnings.append("spatial_analysis debe ser un objeto cuando la capability está activa")
        else:
            modo = str(spatial.get("modo") or "").strip().lower()
            if modo and modo not in ("agregacion", "conteo"):
                warnings.append("spatial_analysis.modo debe ser 'agregacion' o 'conteo'")
            if modo == "agregacion" or (not modo and geometry not in ("point",)):
                sections = spatial.get("sections")
                if sections is not None and not isinstance(sections, list):
                    warnings.append("spatial_analysis.sections debe ser array")
                elif modo == "agregacion":
                    has_fields = False
                    if isinstance(sections, list):
                        for section in sections:
                            if isinstance(section, dict) and section.get("campos"):
                                has_fields = True
                                break
                    if not has_fields:
                        warnings.append(
                            "spatial_analysis: seleccione al menos un indicador para modo agregación"
                        )
            detail_cols = spatial.get("detail_columns")
            if spatial.get("detail_table"):
                if detail_cols is not None and not isinstance(detail_cols, list):
                    warnings.append("spatial_analysis.detail_columns debe ser array")
                elif not detail_cols:
                    warnings.append(
                        "spatial_analysis.detail_columns requiere al menos una columna con tabla detalle activa"
                    )
            elif detail_cols is not None and not isinstance(detail_cols, list):
                warnings.append("spatial_analysis.detail_columns debe ser array")
    if caps.get("tabular"):
        tabular = payload.get("tabular")
        if not isinstance(tabular, dict):
            warnings.append("tabular debe ser un objeto cuando la capability está activa")
        else:
            columns = tabular.get("columns")
            if columns is not None and not isinstance(columns, list):
                warnings.append("tabular.columns debe ser array")
            elif not columns:
                warnings.append("tabular: seleccione al menos una columna para la consulta tabular")
    geometry = str(payload.get("geometry") or "").strip().lower()
    style = payload.get("style") or {}
    cluster = style.get("cluster") if isinstance(style, dict) else None
    if isinstance(cluster, dict) and cluster.get("enabled"):
        if geometry != "point":
            warnings.append("style.cluster solo aplica a capas de geometría point")
        preset = str(cluster.get("preset") or "standard").strip().lower()
        if preset not in CLUSTER_PRESET_IDS:
            warnings.append(
                f"style.cluster.preset debe ser uno de: {', '.join(CLUSTER_PRESET_IDS)}"
            )
    return warnings


def validate_layer_update_payload(payload: Dict[str, Any], layer_id: str, icons: Optional[Sequence[str]] = None) -> List[str]:
    warnings = validate_layer_payload(payload, icons)
    lid = slug_layer_id(layer_id)
    if payload.get("layer_id") and slug_layer_id(payload.get("layer_id")) != lid:
        warnings.append("No se puede cambiar el id de capa al editar")
    return warnings


def _default_spatial_modo(geometry: str) -> str:
    return "conteo" if (geometry or "").strip().lower() == "point" else "agregacion"


def _normalize_spatial_field(field: Any) -> Optional[Dict[str, str]]:
    if isinstance(field, dict):
        col = field.get("columna") or field.get("column") or field.get("field")
        if not col or not str(col).strip():
            return None
        col_s = str(col).strip().lower()
        label = str(field.get("etiqueta") or field.get("label") or col_s).strip() or col_s
        agg = str(field.get("agregacion") or "sum").strip().lower()
        if agg not in ("sum", "avg"):
            agg = "sum"
        return {"columna": col_s, "etiqueta": label, "agregacion": agg}
    return None


def _normalize_spatial_detail_column(field: Any) -> Optional[Dict[str, str]]:
    if isinstance(field, dict):
        col = field.get("columna") or field.get("column") or field.get("field")
        if not col or not str(col).strip():
            return None
        col_s = str(col).strip().lower()
        label = str(field.get("etiqueta") or field.get("label") or col_s).strip() or col_s
        return {"columna": col_s, "etiqueta": label}
    return None


def _normalize_spatial_analysis_block(
    spatial: Dict[str, Any],
    *,
    geometry: str,
) -> Dict[str, Any]:
    modo = str(spatial.get("modo") or _default_spatial_modo(geometry)).strip().lower()
    if modo not in ("agregacion", "conteo"):
        modo = _default_spatial_modo(geometry)

    block: Dict[str, Any] = {
        "modo": modo,
        "geom_column": str(spatial.get("geom_column") or "the_geom").strip() or "the_geom",
    }
    grupo = str(spatial.get("grupo") or "").strip()
    if grupo:
        block["grupo"] = grupo

    if spatial.get("detail_table"):
        block["detail_table"] = True

    detail_cols: List[Dict[str, str]] = []
    for item in spatial.get("detail_columns") or []:
        norm = _normalize_spatial_detail_column(item)
        if norm:
            detail_cols.append(norm)
    if detail_cols:
        block["detail_columns"] = detail_cols

    if modo == "agregacion":
        sections_in = spatial.get("sections")
        campos: List[Dict[str, str]] = []
        if isinstance(sections_in, list):
            for section in sections_in:
                if not isinstance(section, dict):
                    continue
                for field in section.get("campos") or []:
                    norm = _normalize_spatial_field(field)
                    if norm:
                        campos.append(norm)
        elif isinstance(spatial.get("campos"), list):
            for field in spatial["campos"]:
                norm = _normalize_spatial_field(field)
                if norm:
                    campos.append(norm)
        if campos:
            titulo = "Indicadores"
            if isinstance(sections_in, list) and sections_in:
                first = sections_in[0]
                if isinstance(first, dict) and str(first.get("titulo") or "").strip():
                    titulo = str(first["titulo"]).strip()
            block["sections"] = [{"titulo": titulo, "campos": campos}]

    ui_in = spatial.get("ui") if isinstance(spatial.get("ui"), dict) else {}
    ui: Dict[str, str] = {}
    unidad = str(ui_in.get("unidad_registro") or spatial.get("unidad_registro") or "").strip()
    empty_msg = str(ui_in.get("empty_msg") or spatial.get("empty_msg") or "").strip()
    if unidad:
        ui["unidad_registro"] = unidad
    if empty_msg:
        ui["empty_msg"] = empty_msg
    if ui:
        block["ui"] = ui

    if spatial.get("geom_tabla"):
        block["geom_tabla"] = str(spatial["geom_tabla"]).strip()
    if spatial.get("join_column"):
        block["join_column"] = str(spatial["join_column"]).strip()

    return block


def _normalize_tabular_column(field: Any) -> Optional[Dict[str, Any]]:
    if isinstance(field, dict):
        col = field.get("field") or field.get("columna") or field.get("column")
        if not col or not str(col).strip():
            return None
        col_s = str(col).strip().lower()
        label = str(field.get("label") or field.get("etiqueta") or col_s).strip() or col_s
        out: Dict[str, Any] = {"field": col_s, "label": label}
        candidates = field.get("candidates")
        if isinstance(candidates, list) and candidates:
            out["candidates"] = [str(c).strip() for c in candidates if str(c).strip()]
        return out
    return None


def _normalize_tabular_block(tabular: Dict[str, Any]) -> Dict[str, Any]:
    columns: List[Dict[str, Any]] = []
    for item in tabular.get("columns") or []:
        norm = _normalize_tabular_column(item)
        if norm:
            columns.append(norm)
    block: Dict[str, Any] = {"columns": columns}
    preset = str(tabular.get("preset") or "").strip().lower()
    if preset:
        block["preset"] = preset
    return block


def _normalize_cluster_style(style: Dict[str, Any], *, geometry: str) -> Dict[str, Any]:
    out = dict(style)
    cluster = out.get("cluster")
    if not isinstance(cluster, dict) or not cluster.get("enabled"):
        out.pop("cluster", None)
        return out
    if (geometry or "").strip().lower() != "point":
        out.pop("cluster", None)
        return out
    preset = str(cluster.get("preset") or "standard").strip().lower()
    if preset not in CLUSTER_PRESET_IDS:
        preset = "standard"
    out["cluster"] = {"enabled": True, "preset": preset}
    return out


def _normalize_outline_detail_style(
    style: Dict[str, Any], *, style_preset: str
) -> Dict[str, Any]:
    """Si solo viene color, completa halo/fill_hit (parity con GRO / legacy)."""
    out = dict(style)
    preset = (style_preset or "").strip()
    color = str(
        out.get("color") or out.get("halo_color") or out.get("fill_hit_color") or ""
    ).strip()
    if not color:
        return out
    out.setdefault("color", color)
    phase1 = PHASE1_PRESETS.get(preset) or {}
    if preset in ("polygon_outline_detail", "polygon_outline", "line_outline") or phase1.get(
        "line_stack"
    ):
        out.setdefault("halo_color", color)
    if preset == "polygon_outline_detail":
        out.setdefault("fill_hit_color", color)
    return out


def build_layer_entry(payload: Dict[str, Any]) -> Dict[str, Any]:
    layer_id = slug_layer_id(payload.get("layer_id") or "")
    preset = payload.get("style_preset")
    pmeta = preset_meta(str(preset or "")) or PHASE1_PRESETS.get(preset) or {}
    geometry = payload.get("geometry") or pmeta.get("geometry") or "point"
    style = _normalize_cluster_style(dict(payload.get("style") or {}), geometry=str(geometry))
    style = _normalize_outline_detail_style(style, style_preset=str(preset or ""))
    data = dict(payload.get("data") or {})
    payload_mun = payload.get("mun_filter")
    data_mun = data.get("mun_filter")
    if payload_mun is False or data_mun is False:
        data["mun_filter"] = False
    else:
        data.setdefault("mun_filter", data_mun or payload_mun or "cve_mun")

    export_columns = data.pop("export_columns", None)
    export_in = data.pop("export", None)
    export_out: Dict[str, Any] = dict(export_in) if isinstance(export_in, dict) else {}
    if export_columns:
        export_out["mode"] = "columns"
        export_out["columns"] = list(export_columns)
    kml_nf = str(export_out.get("kml_name_field") or "").strip()
    if kml_nf:
        export_out["kml_name_field"] = kml_nf
    else:
        export_out.pop("kml_name_field", None)
    if export_out:
        export_out.setdefault("mode", "all")
        data["export"] = export_out

    denue = payload.get("denue") or {}
    table_lower = str(data.get("table") or "").strip().lower()
    codigos = denue.get("codigo_act") or (data.get("filter") or {}).get("codigo_act")
    payload_filter = dict(data.get("filter") or {})
    if table_lower == "c_denue" and codigos:
        data["filter"] = {"codigo_act": [int(c) for c in codigos]}
        data.setdefault("gid_table", "c_denue")
    elif payload_filter.get("field") and payload_filter.get("values"):
        values = [str(v).strip() for v in payload_filter["values"] if str(v).strip()]
        if values:
            data["filter"] = {
                "field": str(payload_filter["field"]).strip(),
                "values": values,
            }
        else:
            data.pop("filter", None)
    elif "filter" in data and not payload_filter.get("codigo_act"):
        data.pop("filter", None)

    caps = dict(payload.get("capabilities") or {})
    caps.setdefault("export", [])
    caps.setdefault("tabular", False)
    caps.setdefault("spatial_analysis", False)

    entry: Dict[str, Any] = {
        "label": payload.get("label"),
        "geometry": geometry,
        "renderer": "overlay",
        "style_preset": preset,
        "data": data,
        "capabilities": caps,
    }
    if style:
        entry["style"] = style
    identify = payload.get("identify")
    if table_lower == "c_denue" and denue.get("use_template", True):
        entry["identify"] = {
            "template": "denue",
            "title": (identify or {}).get("title") or payload.get("label") or layer_id,
        }
    elif identify:
        fields = identify.get("fields")
        if isinstance(fields, list):
            norm_fields: List[Any] = []
            for f in fields:
                if isinstance(f, str) and f.strip():
                    col = f.strip()
                    norm_fields.append({"column": col, "label": col})
                elif isinstance(f, dict):
                    col = f.get("column") or f.get("field") or f.get("name")
                    if col and str(col).strip():
                        col_s = str(col).strip()
                        label = f.get("label")
                        norm_fields.append(
                            {
                                "column": col_s,
                                "label": str(label).strip() if label else col_s,
                            }
                        )
            title = identify.get("title")
            if title and str(title).strip():
                identify = {**identify, "title": str(title).strip(), "fields": norm_fields}
            else:
                identify = {**identify, "fields": norm_fields}
            entry["identify"] = identify
    labels = payload.get("labels")
    if isinstance(labels, dict) and (
        labels.get("field") or (isinstance(labels.get("parts"), list) and labels.get("parts"))
    ):
        parts_raw = labels.get("parts") if isinstance(labels.get("parts"), list) else []
        parts_norm: List[Dict[str, Any]] = []
        for p in parts_raw:
            if not isinstance(p, dict):
                continue
            ptype = str(p.get("type") or "").lower()
            if ptype in ("newline", "nl"):
                parts_norm.append({"type": "newline", "value": "\n"})
            elif ptype == "text":
                parts_norm.append({"type": "text", "value": str(p.get("value") or "")})
            elif ptype == "field":
                col = str(p.get("column") or p.get("field") or "").strip()
                if col:
                    parts_norm.append({"type": "field", "column": col})
        field = str(labels.get("field") or "").strip()
        if not field:
            for pp in parts_norm:
                if pp.get("type") == "field" and pp.get("column"):
                    field = str(pp["column"])
                    break
        if field or parts_norm:
            geom = entry.get("geometry") or geometry
            default_minz = 16.0 if geom == "line" else 14.0
            try:
                minz = (
                    float(labels["minzoom"])
                    if labels.get("minzoom") is not None
                    else default_minz
                )
            except (TypeError, ValueError):
                minz = default_minz
            label_block: Dict[str, Any] = {"enabled": True, "minzoom": minz}
            if field:
                label_block["field"] = field
            if parts_norm:
                label_block["parts"] = parts_norm
            if geom == "point" and labels.get("above_icon") is not False:
                label_block["above_icon"] = True
            color = labels.get("color")
            if color and str(color).strip():
                label_block["color"] = str(color).strip()
            color_claro = labels.get("color_claro")
            if color_claro and str(color_claro).strip():
                label_block["color_claro"] = str(color_claro).strip()
            off = labels.get("offset")
            if isinstance(off, (list, tuple)) and len(off) >= 2:
                try:
                    label_block["offset"] = [float(off[0]), float(off[1])]
                except (TypeError, ValueError):
                    pass
            if geom == "polygon":
                label_block["source"] = str(labels.get("source") or "centroid")
            elif labels.get("source"):
                label_block["source"] = str(labels.get("source")).strip()
            entry["labels"] = label_block
    hover = payload.get("hover")
    if isinstance(hover, dict) and hover.get("fields"):
        hfields: List[Any] = []
        for f in hover.get("fields") or []:
            if isinstance(f, str) and f.strip():
                col = f.strip()
                hfields.append({"column": col, "label": col})
            elif isinstance(f, dict):
                col = f.get("column") or f.get("field") or f.get("name")
                if col and str(col).strip():
                    col_s = str(col).strip()
                    label = f.get("label")
                    hfields.append(
                        {
                            "column": col_s,
                            "label": str(label).strip() if label else col_s,
                        }
                    )
        if hfields:
            hover_out: Dict[str, Any] = {"fields": hfields}
            if hover.get("title") and str(hover.get("title")).strip():
                hover_out["title"] = str(hover.get("title")).strip()
            entry["hover"] = hover_out
    legend = payload.get("legend")
    if legend:
        entry["legend"] = legend
    if payload.get("overlay_key"):
        entry["overlay_key"] = payload["overlay_key"]
    if payload.get("checkbox_id"):
        entry["checkbox_id"] = payload["checkbox_id"]
    search = payload.get("search")
    if isinstance(search, dict) and search.get("enabled"):
        name_col = str(search.get("name_column") or "").strip()
        if name_col:
            id_col = str(search.get("id_column") or "cvegeo").strip() or "cvegeo"
            search_columns = search.get("search_columns")
            if not isinstance(search_columns, list) or not search_columns:
                search_columns = [name_col]
            else:
                search_columns = [str(c).strip() for c in search_columns if str(c).strip()]
                if name_col not in search_columns:
                    search_columns.insert(0, name_col)
            mun_f = data.get("mun_filter")
            scope = str(search.get("scope") or "").strip().lower()
            if scope not in ("both", "municipio", "estatal"):
                scope = "estatal" if mun_f is False else "both"
            geom_mode = str(search.get("geom_mode") or "").strip().lower()
            if geom_mode not in ("point", "centroid", "polygon"):
                geom_mode = "point" if geometry == "point" else ("polygon" if geometry == "polygon" else "centroid")
            search_block: Dict[str, Any] = {
                "enabled": True,
                "tipo": str(search.get("tipo") or payload.get("label") or layer_id),
                "name_column": name_col,
                "id_column": id_col,
                "search_columns": search_columns,
                "geom_mode": geom_mode,
                "scope": scope,
            }
            if search.get("highlight") is False:
                search_block["highlight"] = False
            entry["search"] = search_block
    spatial = payload.get("spatial_analysis")
    if caps.get("spatial_analysis") and isinstance(spatial, dict):
        entry["spatial_analysis"] = _normalize_spatial_analysis_block(
            spatial,
            geometry=str(entry.get("geometry") or geometry),
        )
    tabular = payload.get("tabular")
    if caps.get("tabular") and isinstance(tabular, dict):
        entry["tabular"] = _normalize_tabular_block(tabular)
    spatial_block = entry.get("spatial_analysis") or {}
    if (
        caps.get("spatial_analysis")
        and spatial_block.get("detail_table")
        and not spatial_block.get("detail_columns")
        and isinstance(entry.get("tabular"), dict)
    ):
        detail_from_tab: List[Dict[str, str]] = []
        for col in entry["tabular"].get("columns") or []:
            if not isinstance(col, dict):
                continue
            field = str(col.get("field") or "").strip().lower()
            if not field:
                continue
            label = str(col.get("label") or field).strip() or field
            detail_from_tab.append({"columna": field, "etiqueta": label})
        if detail_from_tab:
            spatial_block = {**spatial_block, "detail_columns": detail_from_tab}
            entry["spatial_analysis"] = spatial_block
    origin = str(payload.get("origin") or "").strip().lower()
    if origin in ("seed", "studio", "marco"):
        entry["origin"] = origin

    # Tile Publication Strategy (Fase A): shared | filtered. Default shared = retrocompatible.
    from amigo.martin.tile_filter_compiler import normalize_tile_strategy

    pub_in = payload.get("publication") if isinstance(payload.get("publication"), dict) else {}
    strategy = normalize_tile_strategy(pub_in.get("tile_strategy"))
    published_id = str(pub_in.get("published_id") or "").strip().lower()
    if strategy == "filtered":
        published_id = published_id or layer_id
        filt = data.get("filter") if isinstance(data.get("filter"), dict) else None
        if not filt or (
            filt.get("codigo_act") is None
            and not (filt.get("field") and (filt.get("values") or filt.get("value") is not None))
        ):
            # Sin filtro usable → no forzar filtered (evitar vistas vacías/rotas)
            strategy = "shared"
            published_id = table_lower or published_id
    else:
        published_id = published_id or table_lower
    if table_lower:
        entry["publication"] = {
            "tile_strategy": strategy,
            "published_id": published_id or table_lower,
        }
    return entry


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (value or "").strip().lower()).strip("_")
