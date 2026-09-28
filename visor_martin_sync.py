"""Sincroniza columnas MVT en martin.yaml para capas publicadas desde Visor Studio."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore


def martin_config_path() -> Path:
    env = (os.getenv("MARTIN_CONFIG_PATH") or "").strip()
    candidates = [Path(env)] if env else []
    candidates.extend(
        [
            Path(os.getenv("MARTIN_YAML_PATH") or ""),
            Path(os.getenv("MARTIN_THEMATIC_YAML_PATH") or ""),
            Path("/config/martin-thematic.yaml"),
            Path("/martin.yaml"),
            Path(__file__).resolve().parent.parent / "martin-thematic.yaml",
            Path(__file__).resolve().parent.parent / "martin.yaml",
        ]
    )
    for path in candidates:
        if path.is_file():
            return path
    return candidates[-1]


def _field_name(item: Any) -> Optional[str]:
    if isinstance(item, str) and item.strip():
        return item.strip()
    if isinstance(item, dict):
        col = item.get("column") or item.get("field") or item.get("name")
        if col and str(col).strip():
            return str(col).strip()
    return None


def collect_mvt_columns(payload: Dict[str, Any]) -> List[str]:
    """Columnas MVT (mapa: filtro, estilo, etiquetas, hover/identify). No tabular/export."""
    try:
        from amigo.martin.attribute_contract import resolve_buckets_from_layer_entry

        return sorted(resolve_buckets_from_layer_entry(payload).required)
    except Exception:
        pass
    cols: Set[str] = {"gid"}
    data = payload.get("data") or {}
    table = str(data.get("table") or "").strip()
    if not table:
        return sorted(cols)

    mun = data.get("mun_filter")
    if mun and mun is not False:
        cols.add(str(mun).strip())

    identify = payload.get("identify") or {}
    for item in identify.get("fields") or []:
        name = _field_name(item)
        if name:
            cols.add(name)
    tmpl = str(identify.get("template") or "").strip().lower()
    if tmpl:
        try:
            from amigo.martin.attribute_contract import IDENTIFY_TEMPLATE_FIELDS

            cols.update(IDENTIFY_TEMPLATE_FIELDS.get(tmpl, ()))
        except Exception:
            pass

    labels = payload.get("labels") or {}
    try:
        from visor_catalog_validate import collect_label_field_columns

        for name in collect_label_field_columns(labels):
            cols.add(name)
    except Exception:
        if labels.get("field"):
            cols.add(str(labels["field"]).strip())

    hover = payload.get("hover") or {}
    for item in hover.get("fields") or []:
        name = _field_name(item)
        if name:
            cols.add(name)

    style = payload.get("style") or {}
    if style.get("field"):
        cols.add(str(style["field"]).strip())

    return sorted(c for c in cols if c)


def _martin_property_type(column: str) -> str:
    if column.lower() in ("gid", "ogc_fid"):
        return "int8"
    return "string"


def _geo_schema() -> str:
    try:
        from config import get_settings

        return (get_settings().get("geo_schema") or "geo").strip() or "geo"
    except Exception:
        return "geo"


def _thematic_postgres_entry(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Entrada Martin de capas temáticas (GRO.geo).
    Soporta postgres como lista (Martin 1.x multi-DB) o dict legacy.
    """
    postgres = data.get("postgres")
    if isinstance(postgres, list):
        for entry in postgres:
            if not isinstance(entry, dict):
                continue
            auto = entry.get("auto_publish") or {}
            tables_cfg = auto.get("tables") if isinstance(auto, dict) else {}
            from_schemas = []
            if isinstance(tables_cfg, dict):
                from_schemas = list(tables_cfg.get("from_schemas") or [])
            if "geo" in from_schemas or "atlas" in from_schemas or "tiles" in from_schemas:
                return entry
            # Fallback: primera entrada con bloque tables
            if isinstance(entry.get("tables"), dict):
                return entry
        return postgres[0] if postgres and isinstance(postgres[0], dict) else None
    if isinstance(postgres, dict):
        return postgres
    return None


def sync_martin_table_properties(table: str, columns: List[str]) -> bool:
    """
    Publicación orquestada: modo tiles (VIEW + auto_publish) o manifest YAML.
    Retorna True si la publicación tuvo éxito (Martin recargará o hay que restart).
    """
    if not table or not columns:
        return False
    tiles_mode = False
    try:
        from amigo.martin.settings import is_manifest_mode, uses_tiles_hot_reload
        from amigo.martin.tile_publication import publish_resource

        tiles_mode = uses_tiles_hot_reload()
        if tiles_mode or is_manifest_mode():
            # GRANT ya se aplica a la VIEW en create_publication_view.
            # apply_grants=True regenera privilegios de TODAS las tablas y puede
            # colgar el PUT del wizard (504 → «No se pudo actualizar la capa»).
            extra = {str(c).strip().lower() for c in columns if str(c).strip()}
            result = publish_resource(
                table,
                validate_pg=True,
                smoke=False,
                apply_grants=False,
                extra_fields=extra,
            )
            return result.get("status") == "PUBLISHED"
    except Exception:
        if tiles_mode:
            return False
    return _sync_martin_table_properties_legacy(table, columns)


def _sync_martin_table_properties_legacy(table: str, columns: List[str]) -> bool:
    if not yaml or not table or not columns:
        return False

    path = martin_config_path()
    if not path.is_file():
        return False

    raw_text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw_text) or {}
    entry = _thematic_postgres_entry(data)
    if entry is None:
        return False
    tables = entry.setdefault("tables", {})
    if not isinstance(tables, dict):
        return False

    schema = _geo_schema()
    props = {col: _martin_property_type(col) for col in columns}
    existing = tables.get(table)
    if isinstance(existing, dict) and existing.get("properties") == props:
        return False

    base = {
        "schema": schema,
        "table": table,
        "geometry_column": "the_geom",
        "srid": 3857,
        "id_column": "gid",
        "minzoom": 8,
        "maxzoom": 18,
        "clip_geom": True,
        "buffer": 64,
        "max_feature_count": 2500,
        "properties": props,
    }
    if isinstance(existing, dict):
        merged = dict(existing)
        merged["properties"] = props
        merged["schema"] = schema
        tables[table] = merged
    else:
        tables[table] = base

    path.write_text(
        yaml.dump(data, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )
    return True


def sync_martin_properties_from_payload(payload: Dict[str, Any]) -> bool:
    data = payload.get("data") or {}
    table = str(data.get("table") or "").strip()
    if not table:
        return False
    columns = collect_mvt_columns(payload)
    return sync_martin_table_properties(table, columns)
