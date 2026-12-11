"""Genera bloques tables: del martin.yaml."""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

from amigo.martin.allowlist import load_extra_table_properties
from amigo.martin.constants import (
    CORE_SOURCE_PHYSICAL,
    CORE_TABLE_OVERRIDES,
    GRO_TABLE_OVERRIDES,
    INV_TILE_RESOURCES,
)
from amigo.martin.instances import (
    list_federated_martin_targets,
    martin_connection_string_for_database,
    martin_yaml_connection,
)
from amigo.martin.mvt_properties import mvt_properties_for_table
from amigo.martin.settings import catalog_mode, martin_reload_interval, mbtiles_container_path, publication_mode, publication_schema


def _reload_interval_for_mode(mode: str) -> str:
    env = (os.getenv("MARTIN_RELOAD_INTERVAL") or "").strip()
    if env:
        return env
    if mode == "manifest":
        return "0s"
    return "30s"


def _inv_catalog_properties(source_id: str) -> dict[str, str]:
    """Properties INV desde config/inv/catalog.json (point/polygon habilitados)."""
    sid = (source_id or "").strip().lower()
    if sid not in INV_TILE_RESOURCES:
        return {}
    try:
        from amigo.martin.inv_tile_publication import inv_mvt_properties

        return dict(inv_mvt_properties(sid) or {})
    except Exception:
        return {}


def merge_mvt_properties(table: str, explicit: dict | None = None) -> dict[str, str]:
    """Columnas MVT físicas en PG — misma fuente que validate/reconcile (effective + filtro)."""
    from amigo.martin.attribute_validator import filter_properties_to_available

    props: dict[str, str] = {}
    try:
        from amigo.martin.attribute_contract import effective_mvt_properties_for_table

        props = dict(effective_mvt_properties_for_table(table) or {})
    except Exception:
        props = {}

    if not props:
        props = dict(mvt_properties_for_table(table) or {})

    if explicit:
        props.update(explicit)

    extra = load_extra_table_properties().get(table)
    if isinstance(extra, dict) and extra.get("properties"):
        props.update(dict(extra["properties"]))

    # INV: catálogo Studio manda sobre semilla hardcodeada / extras / contrato visor.
    inv_props = _inv_catalog_properties(table)
    if inv_props:
        props.update(inv_props)

    filtered = filter_properties_to_available(table, props)
    return filtered if filtered else props


def _default_gro_block(source_id: str, physical: Optional[str] = None) -> Dict[str, Any]:
    table = physical or source_id
    base: Dict[str, Any] = {
        "schema": "geo",
        "table": table,
        "geometry_column": "the_geom",
        "srid": 3857,
        "id_column": "gid",
        "minzoom": 8,
        "maxzoom": 18,
        "clip_geom": True,
        "buffer": 64,
    }
    extra = load_extra_table_properties().get(source_id) or load_extra_table_properties().get(table)
    if isinstance(extra, dict):
        for k in ("minzoom", "maxzoom", "buffer", "max_feature_count", "clip_geom"):
            if k in extra:
                base[k] = extra[k]
    explicit = None
    if isinstance(extra, dict) and extra.get("properties"):
        explicit = dict(extra["properties"])
    props = merge_mvt_properties(table, explicit)
    if props:
        base["properties"] = props
    return base


def _default_core_block(source_id: str) -> Dict[str, Any]:
    physical = CORE_SOURCE_PHYSICAL.get(source_id, source_id)
    ov = CORE_TABLE_OVERRIDES.get(source_id) or CORE_TABLE_OVERRIDES.get(physical)
    base: Dict[str, Any] = {
        "schema": "geo",
        "table": physical,
        "geometry_column": "the_geom",
        "srid": 3857,
        "id_column": "gid",
        "minzoom": 0,
        "maxzoom": 16,
        "clip_geom": True,
        "buffer": 64,
    }
    if ov:
        merged = dict(base)
        merged.update({k: v for k, v in ov.items() if k != "properties"})
        if ov.get("properties"):
            merged["properties"] = dict(ov["properties"])
        return merged
    return base


def build_gro_tables(source_ids: list[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for sid in sorted(set(source_ids)):
        ov = GRO_TABLE_OVERRIDES.get(sid)
        block = _default_gro_block(sid)
        if ov:
            block.update({k: v for k, v in ov.items() if k != "properties"})
            if ov.get("properties"):
                block["properties"] = merge_mvt_properties(sid, dict(ov["properties"]))
            elif block.get("properties"):
                block["properties"] = merge_mvt_properties(sid, dict(block["properties"]))
            else:
                props = merge_mvt_properties(sid)
                if props:
                    block["properties"] = props
        out[sid] = block
    return out


def build_core_tables(source_ids: list[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for sid in sorted(set(source_ids)):
        out[sid] = _default_core_block(sid)
    return out


def _mbtiles_config() -> Dict[str, Any]:
    """Contrato del YAML estático martin-basemap.yaml (reconcile no lo escribe)."""
    return {"sources": {"mexico": mbtiles_container_path()}}


_TILES_PERF_KEYS = ("minzoom", "maxzoom", "buffer", "clip_geom", "max_feature_count")


def _build_tiles_performance_overrides(
    source_ids: list[str],
    overrides: Dict[str, Dict[str, Any]],
    *,
    pub_schema: str,
    id_prefix: str = "",
) -> Dict[str, Any]:
    """Overrides de rendimiento sobre auto_publish + properties del contrato MVT.

    ``id_prefix`` (instancias federadas) debe coincidir con su ``source_id_format``.
    """
    out: Dict[str, Any] = {}
    for sid in sorted(set(source_ids)):
        ov = overrides.get(sid)
        if not ov:
            continue
        block: Dict[str, Any] = {
            "schema": pub_schema,
            "table": sid,
            "geometry_column": "the_geom",
            "srid": 3857,
            "id_column": "gid",
        }
        for key in _TILES_PERF_KEYS:
            if key in ov:
                block[key] = ov[key]
        if ov.get("properties"):
            block["properties"] = merge_mvt_properties(sid, dict(ov["properties"]))
        else:
            props = merge_mvt_properties(sid)
            if props:
                block["properties"] = props
        out[f"{id_prefix}_{sid}" if id_prefix else sid] = block
    return out


def _tiles_auto_publish(pub_schema: str, source_id_format: str | None = None) -> Dict[str, Any]:
    tables: Dict[str, Any] = {
        "from_schemas": [pub_schema],
        "id_columns": ["gid"],
    }
    if source_id_format:
        tables["source_id_format"] = source_id_format
    return {"tables": tables}


def _build_tiles_autopublish_config(gro_ids: list[str], core_ids: list[str]) -> Dict[str, Any]:
    """Martin: auto_publish tiles.* + overrides GRO (DENUE/RNC). CORE: solo auto_publish.

    Instancias federadas (no impl): conexión extra con source_id_format
    ``{connection_key}_{table}`` para no colisionar con GRO. Sin if cve_ent.
    """
    pub_schema = publication_schema()
    reload = martin_reload_interval()
    impl_conn = martin_yaml_connection("impl")
    core_conn = martin_yaml_connection("core")

    gro_entry: Dict[str, Any] = {
        "connection_string": impl_conn,
        "default_srid": 3857,
        "auto_bounds": "skip",
        "auto_publish": _tiles_auto_publish(pub_schema),
        "reload_interval": reload,
    }
    gro_overrides = _build_tiles_performance_overrides(
        gro_ids, GRO_TABLE_OVERRIDES, pub_schema=pub_schema
    )
    if gro_overrides:
        gro_entry["tables"] = gro_overrides

    core_entry: Dict[str, Any] = {
        "connection_string": core_conn,
        "default_srid": 3857,
        "auto_bounds": "skip",
        "auto_publish": _tiles_auto_publish(pub_schema),
        "reload_interval": reload,
    }
    # CORE (amigo_c_ent / amigo_c_mun): solo auto_publish. Bloques tables sin
    # properties completas rompían cve_mun/cve_ent en MVT → explorador no cliqueable.

    postgres: list[Dict[str, Any]] = [gro_entry, core_entry]
    federated = list_federated_martin_targets()
    extra_names: list[str] = []
    for target in federated:
        prefix = target["source_prefix"]
        db_name = target["database_name"]
        extra_names.append(db_name)
        fed_entry: Dict[str, Any] = {
            "connection_string": martin_connection_string_for_database(db_name),
            "default_srid": 3857,
            "auto_bounds": "skip",
            "auto_publish": _tiles_auto_publish(pub_schema, f"{prefix}_{{table}}"),
            "reload_interval": reload,
        }
        fed_overrides = _build_tiles_performance_overrides(
            gro_ids, GRO_TABLE_OVERRIDES, pub_schema=pub_schema, id_prefix=prefix
        )
        if fed_overrides:
            fed_entry["tables"] = fed_overrides
        postgres.append(fed_entry)

    extra_note = (
        f"# Instancias federadas: {', '.join(extra_names)} (source_id = connection_key_tabla).\n"
        if extra_names
        else "# Instancias federadas: ninguna (solo impl + CORE).\n"
    )
    header = (
        "# GENERADO por GroSIG Martin bootstrap — NO EDITAR A MANO.\n"
        f"# Plano: martin_thematic (PostGIS) · Modo: tiles auto_publish ({pub_schema}.*)\n"
        "# Regenerar: python -m amigo.martin.bootstrap reconcile\n"
        "# Postgres: impl (GRO) + CORE + AMIGO-NN federadas.\n"
        "# MBTiles: ver martin-basemap.yaml (martin_basemap).\n"
        "# tables: overrides GRO (rendimiento + properties MVT del contrato) — CORE sin bloques explícitos.\n"
        + extra_note
    )

    cfg: Dict[str, Any] = {
        "_header_comment": header,
        "on_invalid": "warn",
        "base_path": (os.getenv("MARTIN_BASE_PATH") or "/tiles").strip() or "/tiles",
        "postgres": postgres,
    }
    return cfg


def _build_legacy_manifest_config(gro_ids: list[str], core_ids: list[str]) -> Dict[str, Any]:
    mode = catalog_mode()
    impl_conn = martin_yaml_connection("impl")
    core_conn = martin_yaml_connection("core")

    gro_entry: Dict[str, Any] = {
        "connection_string": impl_conn,
        "default_srid": 3857,
        "auto_bounds": "skip",
    }
    core_entry: Dict[str, Any] = {
        "connection_string": core_conn,
        "default_srid": 3857,
        "auto_bounds": "skip",
        "auto_publish": False,
    }

    reload = _reload_interval_for_mode(mode)

    if mode == "discovery":
        gro_entry["reload_interval"] = reload
        gro_entry["auto_publish"] = {"tables": {"from_schemas": ["geo"]}}
        gro_entry["tables"] = build_gro_tables(
            [s for s in gro_ids if s in GRO_TABLE_OVERRIDES]
        )
    else:
        gro_entry["auto_publish"] = False
        gro_entry["reload_interval"] = reload
        gro_entry["tables"] = build_gro_tables(gro_ids)

    core_entry["reload_interval"] = reload
    core_entry["tables"] = build_core_tables(core_ids)

    header = (
        "# GENERADO por GroSIG Martin bootstrap — NO EDITAR A MANO.\n"
        f"# Plano: martin_thematic · Modo: {mode} · Regenerar: python -m amigo.martin.bootstrap\n"
        "# Postgres: AMIGO-12-GRO.geo (impl) + AMIGO-00-CORE (marco).\n"
        "# MBTiles: ver martin-basemap.yaml.\n"
    )

    cfg: Dict[str, Any] = {
        "_header_comment": header,
        "on_invalid": "warn",
        "base_path": (os.getenv("MARTIN_BASE_PATH") or "/tiles").strip() or "/tiles",
        "postgres": [gro_entry, core_entry],
    }
    return cfg


def build_martin_basemap_config() -> Dict[str, Any]:
    """Plantilla del YAML estático de martin_basemap. Reconcile/Studio no la persisten."""
    return {
        "_header_comment": (
            "# Estático: mapa base mexico.mbtiles. Bootstrap/reconcile NO lo regeneran.\n"
            "# Sustituir el .mbtiles (mismo nombre): docker compose restart martin_basemap.\n"
            "# Contenedor: --config /config/martin-basemap.yaml (host: ./martin-basemap.yaml).\n"
        ),
        "on_invalid": "warn",
        "base_path": (os.getenv("MARTIN_BASE_PATH") or "/tiles").strip() or "/tiles",
        "mbtiles": _mbtiles_config(),
    }


def build_martin_config(gro_ids: list[str], core_ids: list[str]) -> Dict[str, Any]:
    if publication_mode() == "tiles":
        return _build_tiles_autopublish_config(gro_ids, core_ids)
    return _build_legacy_manifest_config(gro_ids, core_ids)
