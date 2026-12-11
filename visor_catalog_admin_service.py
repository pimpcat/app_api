"""Servicios del asistente admin: tablas Martin, columnas PostGIS, alta de capas."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from config import get_settings
from database import get_db, get_geo_db
from visor_catalog_loader import load_visor_catalog_raw
from visor_catalog_validate import (
    build_layer_entry,
    load_icons_meta,
    load_preset_meta,
    slug_layer_id,
    validate_layer_payload,
    validate_layer_update_payload,
)
from visor_catalog_writer import (
    catalog_layer_ids,
    catalog_table_names,
    create_group_entry,
    delete_group_entry,
    delete_layer_entry,
    find_layer_group_id,
    load_catalog_mutable,
    merge_layer_entry,
    replace_layer_entry,
    save_catalog,
    slug_group_id,
    update_group_label_entry,
)
from visor_martin_ready import (
    fetch_martin_table_ids,
    martin_has_table,
    martin_table_id_set,
    wait_for_martin_table,
)
from visor_seed import (
    can_drop_table,
    can_edit_in_studio,
    infer_origin,
    origin_payload,
)

from auth.users import ADMIN_SCHEMA
from visor_layer_lifecycle import (
    attach_lifecycle,
    discover_external_tables,
    get_lifecycle,
    public_payload as lifecycle_public_payload,
    record_catalog_published,
    record_catalog_publishing,
    record_catalog_unpublished,
    record_table_dropped,
    set_state as set_lifecycle_state,
)

logger = logging.getLogger("visor.catalog_admin")


def _after_catalog_save(
    *,
    action: str,
    user_id: int,
    layer_id: str,
    table_name: str,
    before: Optional[Dict[str, Any]],
    entry: Dict[str, Any],
) -> Dict[str, Any]:
    """Auditoría / publicación / Martin: no deben tumbar un catálogo ya escrito."""
    try:
        record_audit(user_id, action, layer_id, before, entry)
    except Exception:
        logger.exception("Auditoría %s falló (layer=%s)", action, layer_id)
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                _upsert_layer_publication(cur, layer_id, table_name, user_id, entry)
    except Exception:
        logger.exception("layer_publications upsert falló (layer=%s)", layer_id)

    view_info: Dict[str, Any] = {}
    try:
        view_info = _rebuild_tiles_view_now({**entry, "layer_id": layer_id})
        if view_info and not view_info.get("ok"):
            logger.warning(
                "Vista tiles no actualizada (%s): %s",
                table_name,
                view_info.get("error") or view_info.get("errors") or view_info,
            )
    except Exception as exc:
        logger.exception("Rebuild tiles.* falló (tabla=%s)", table_name or "?")
        view_info = {"ok": False, "resource_id": table_name, "error": str(exc)}

    martin = _martin_publish_after_layer_save(entry)
    martin["tiles_view"] = view_info
    if table_name:
        try:
            record_catalog_published(
                table_name, user_id=user_id, layer_id=layer_id, martin=martin
            )
        except Exception:
            logger.exception("lifecycle PUBLISHED falló (table=%s)", table_name)
    return martin


def fetch_postgis_vector_table_ids() -> List[str]:
    """
    Tablas/vistas c_* / v_c_* del esquema geo **con geometría** (publicables en el visor).
    Fuente principal: geometry_columns; refuerzo: columnas the_geom/geom/wkb_geometry.
    """
    settings = get_settings()
    schema = settings.get("geo_schema") or "geo"
    found: set[str] = set()
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            # 1) PostGIS: solo relaciones registradas con geometría
            try:
                cur.execute(
                    """
                    SELECT DISTINCT f_table_name AS table_name
                      FROM geometry_columns
                     WHERE f_table_schema = %s
                       AND (
                            f_table_name LIKE 'c\\_%%' ESCAPE '\\'
                         OR f_table_name LIKE 'v\\_c\\_%%' ESCAPE '\\'
                       )
                       AND f_table_name NOT LIKE '%%\\_\\_dr\\_%%' ESCAPE '\\'
                    """,
                    (schema,),
                )
                for r in cur.fetchall() or []:
                    if r.get("table_name"):
                        found.add(str(r["table_name"]).strip().lower())
            except Exception as exc:
                print(f"[visor-admin] geometry_columns: {exc}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # 2) geography / columnas geom típicas no siempre en geometry_columns
            try:
                cur.execute(
                    """
                    SELECT DISTINCT c.table_name
                      FROM information_schema.columns c
                     WHERE c.table_schema = %s
                       AND (
                            c.table_name LIKE 'c\\_%%' ESCAPE '\\'
                         OR c.table_name LIKE 'v\\_c\\_%%' ESCAPE '\\'
                       )
                       AND lower(c.column_name) IN ('the_geom', 'geom', 'wkb_geometry')
                       AND (
                            c.udt_name IN ('geometry', 'geography')
                         OR c.data_type IN ('USER-DEFINED')
                       )
                    """,
                    (schema,),
                )
                for r in cur.fetchall() or []:
                    if r.get("table_name"):
                        found.add(str(r["table_name"]).strip().lower())
            except Exception as exc:
                print(f"[visor-admin] info_schema geom cols: {exc}")
                try:
                    conn.rollback()
                except Exception:
                    pass
    return sorted(found)


def postgis_relation_exists(table: str) -> bool:
    """True si geo.<table> existe (tabla/vista/matview)."""
    name = (table or "").strip().lower()
    if not name or not name.replace("_", "").isalnum():
        return False
    return bool(geo_relations_exist([name]).get(name))


def geo_relations_exist(tables: List[str]) -> Dict[str, bool]:
    """Comprueba existencia de varias relaciones geo.* en una sola consulta."""
    wanted = sorted(
        {
            (t or "").strip().lower()
            for t in tables
            if (t or "").strip() and str(t).replace("_", "").isalnum()
        }
    )
    if not wanted:
        return {}
    settings = get_settings()
    schema = settings.get("geo_schema") or "geo"
    found: Dict[str, bool] = {t: False for t in wanted}
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.relname AS name
                  FROM pg_class c
                  JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname = %s
                   AND c.relkind IN ('r', 'v', 'm', 'p', 'f')
                   AND c.relname = ANY(%s)
                """,
                (schema, wanted),
            )
            for row in cur.fetchall() or []:
                name = str(row.get("name") or "").strip().lower()
                if name in found:
                    found[name] = True
    return found

def _register_discovered_publishables(table_names: List[str]) -> Dict[str, Any]:
    """Fase C: tablas geo.c_* sin lifecycle → DETECTED/INVALID. No pisa Studio/SHP."""
    try:
        from visor_table_drop import PROTECTED_TABLES

        return discover_external_tables(table_names, skip=PROTECTED_TABLES)
    except Exception as exc:
        print(f"[visor-admin] discover_external_tables: {exc}")
        return {"created": 0, "skipped": 0, "invalid": 0, "results": []}


def run_geo_table_discovery(*, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Escaneo explícito (POST /tables/discover): publicables no catalogadas."""
    try:
        postgis_ids = set(fetch_postgis_vector_table_ids())
    except Exception:
        postgis_ids = set()
    used = catalog_table_names()
    candidates = [t for t in sorted(postgis_ids) if t not in used]
    try:
        from visor_table_drop import PROTECTED_TABLES

        return discover_external_tables(
            candidates, user_id=user_id, skip=PROTECTED_TABLES
        )
    except Exception as exc:
        print(f"[visor-admin] run_geo_table_discovery: {exc}")
        return {"created": 0, "skipped": 0, "invalid": 0, "results": []}


def list_publishable_tables() -> List[Dict[str, Any]]:
    """
    Candidatas a publicar:
    - Existen en PostGIS (c_*/v_c_*) **con geometría**, o Martin + confirmación to_regclass.
    - No referenciadas en catalog.json (data.table).
    - Sin fantasmas solo-Martin ni tablas sin geometría.
    """
    martin_ok = True
    try:
        martin_ids = {t.lower() for t in fetch_martin_table_ids()}
    except RuntimeError:
        martin_ok = False
        martin_ids = set()
    try:
        postgis_ids = {t.lower() for t in fetch_postgis_vector_table_ids()}
    except Exception as exc:
        print(f"[visor-admin] fetch_postgis_vector_table_ids: {exc}")
        postgis_ids = set()

    for mid in list(martin_ids):
        if mid in postgis_ids:
            continue
        try:
            if postgis_relation_exists(mid):
                postgis_ids.add(mid)
        except Exception:
            pass

    used = catalog_table_names()
    out: List[Dict[str, Any]] = []
    candidates = [table for table in sorted(postgis_ids) if table not in used]
    _register_discovered_publishables(candidates)
    for table in candidates:
        row = table_publish_status(table, include_lifecycle=False)
        row["label"] = table
        row["in_postgis"] = True
        out.append(row)
    attach_lifecycle(out, table_key="table")
    return out


def list_publishable_tables_with_meta() -> Dict[str, Any]:
    """Listado + contadores para el wizard."""
    martin_ok = True
    try:
        martin_ids = {t.lower() for t in fetch_martin_table_ids()}
    except RuntimeError:
        martin_ok = False
        martin_ids = set()
    try:
        postgis_ids = set(fetch_postgis_vector_table_ids())
    except Exception:
        postgis_ids = set()
    for mid in list(martin_ids):
        if mid not in postgis_ids:
            try:
                if postgis_relation_exists(mid):
                    postgis_ids.add(mid)
            except Exception:
                pass
    used = catalog_table_names()
    ghosts = sorted(m for m in martin_ids if m not in postgis_ids)
    blocked = sorted(postgis_ids & used)
    candidates = [table for table in sorted(postgis_ids) if table not in used]
    discovery = _register_discovered_publishables(candidates)
    tables = []
    for table in candidates:
        row = table_publish_status(table, include_lifecycle=False)
        row["label"] = table
        row["in_postgis"] = True
        tables.append(row)
    attach_lifecycle(tables, table_key="table")
    return {
        "tables": tables,
        "meta": {
            "martin_ok": martin_ok,
            "postgis_c_star": len(postgis_ids),
            "martin_c_star": len(martin_ids),
            "in_catalog": len(blocked),
            "available": len(tables),
            "martin_ghosts": len(ghosts),
            "sample_blocked": blocked[:15],
            "sample_ghosts": ghosts[:15],
            "discovery_created": int(discovery.get("created") or 0),
            "discovery_invalid": int(discovery.get("invalid") or 0),
        },
    }


def list_table_columns(table: str) -> List[Dict[str, str]]:
    name = (table or "").strip()
    if not name or not name.replace("_", "").isalnum():
        raise ValueError("INVALID_TABLE")
    settings = get_settings()
    schema = settings.get("geo_schema") or "geo"
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name, data_type, udt_name
                  FROM information_schema.columns
                 WHERE table_schema = %s AND table_name = %s
                 ORDER BY ordinal_position
                """,
                (schema, name),
            )
            rows = cur.fetchall()
    if not rows:
        raise ValueError("TABLE_NOT_FOUND")
    skip = {"the_geom", "geom", "wkb_geometry"}
    return [
        {
            "name": r["column_name"],
            "type": r["data_type"],
            "udt": r["udt_name"],
        }
        for r in rows
        if (r["column_name"] or "").lower() not in skip
        and r["udt_name"] not in ("geometry", "geography")
    ]


def list_column_distinct_values(table: str, column: str, limit: int = 32) -> Dict[str, Any]:
    """Valores distintos de una columna (para autoclasificar simbología por atributo)."""
    name = (table or "").strip()
    col = (column or "").strip()
    if not name or not name.replace("_", "").isalnum():
        raise ValueError("INVALID_TABLE")
    if not col or not col.replace("_", "").isalnum():
        raise ValueError("INVALID_COLUMN")
    lim = max(1, min(int(limit or 32), 64))

    columns = list_table_columns(name)
    match = next((c for c in columns if (c.get("name") or "").lower() == col.lower()), None)
    if not match:
        raise ValueError("COLUMN_NOT_FOUND")

    actual_col = match["name"]
    settings = get_settings()
    schema = settings.get("geo_schema") or "geo"

    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f'SELECT COUNT(DISTINCT "{actual_col}") AS n FROM "{schema}"."{name}" '
                f'WHERE "{actual_col}" IS NOT NULL'
            )
            total_row = cur.fetchone()
            total = int(total_row["n"]) if total_row and total_row.get("n") is not None else 0
            cur.execute(
                f'SELECT DISTINCT "{actual_col}"::text AS val FROM "{schema}"."{name}" '
                f'WHERE "{actual_col}" IS NOT NULL ORDER BY 1 LIMIT %s',
                (lim,),
            )
            rows = cur.fetchall()

    values: List[str] = []
    for r in rows:
        raw = r.get("val")
        if raw is None:
            continue
        text = str(raw).strip()
        if text:
            values.append(text)

    return {
        "table": name,
        "column": actual_col,
        "values": values,
        "total_distinct": total,
        "truncated": total > len(values),
        "limit": lim,
    }


def admin_meta() -> Dict[str, Any]:
    raw = load_visor_catalog_raw()
    settings = get_settings()
    group_list = [
        {
            "id": g.get("id"),
            "label": g.get("label") or g.get("id"),
            "layer_count": len(g.get("layers") or []),
        }
        for g in (raw.get("groups") or [])
        if isinstance(g, dict) and g.get("id")
    ]
    return {
        "presets": load_preset_meta(),
        "icons": load_icons_meta(),
        "groups": group_list,
        "cluster_presets": [
            {"id": "standard", "label": "Equilibrado", "hint": "Agrupación media; se desglosa cerca de zoom 14"},
            {"id": "compact", "label": "Compacto", "hint": "Clusters más pequeños; puntos sueltos antes (zoom 15)"},
            {"id": "wide", "label": "Amplio", "hint": "Menos grupos; útil con muchos puntos dispersos"},
            {"id": "sparse", "label": "Discreto", "hint": "Solo agrupa con 3+ puntos; mapa más limpio"},
        ],
        "phase": 3,
        "db_schema": settings.get("geo_schema") or "geo",
    }


def list_catalog_groups() -> List[Dict[str, Any]]:
    raw = load_visor_catalog_raw()
    out: List[Dict[str, Any]] = []
    for grp in raw.get("groups") or []:
        if not isinstance(grp, dict):
            continue
        gid = grp.get("id")
        if not gid:
            continue
        layers = grp.get("layers") or []
        out.append(
            {
                "id": str(gid),
                "label": str(grp.get("label") or gid),
                "layer_count": len(layers) if isinstance(layers, list) else 0,
                "collapsible": grp.get("collapsible", True),
                "collapsed": grp.get("collapsed", False),
            }
        )
    return out


def create_group_from_payload(payload: Dict[str, Any], user_id: int) -> Dict[str, Any]:
    label = (payload.get("label") or "").strip()
    if len(label) < 2:
        raise ValueError("VALIDATION:Etiqueta del grupo requerida (mín. 2 caracteres)")
    raw_id = (payload.get("group_id") or "").strip()
    group_id = raw_id or slug_group_id(label)
    if len(group_id) < 2:
        raise ValueError("VALIDATION:Identificador de grupo inválido")

    catalog = load_catalog_mutable()
    catalog, gid = create_group_entry(catalog, group_id, label)
    save_catalog(catalog)

    entry = next(
        (g for g in (catalog.get("groups") or []) if isinstance(g, dict) and g.get("id") == gid),
        {"id": gid, "label": label, "layers": []},
    )
    record_audit(user_id, "create_group", gid, None, dict(entry))
    return {"group_id": gid, "label": label, "layer_count": 0}


def delete_catalog_group(group_id: str, user_id: int) -> Dict[str, Any]:
    gid = slug_group_id(group_id)
    catalog = load_catalog_mutable()
    catalog, saved_id, before = delete_group_entry(catalog, gid)
    save_catalog(catalog)
    record_audit(user_id, "delete_group", saved_id, before, {"label": (before or {}).get("label") or saved_id})
    return {"group_id": saved_id, "deleted": True}


def update_catalog_group_label(group_id: str, label: str, user_id: int) -> Dict[str, Any]:
    clean = (label or "").strip()
    if len(clean) < 2:
        raise ValueError("VALIDATION:Etiqueta del grupo requerida (mín. 2 caracteres)")
    catalog = load_catalog_mutable()
    catalog, saved_id, before = update_group_label_entry(catalog, group_id, clean)
    save_catalog(catalog)
    after = next(
        (g for g in (catalog.get("groups") or []) if isinstance(g, dict) and g.get("id") == saved_id),
        None,
    )
    record_audit(user_id, "update_group", saved_id, before, after)
    return {"group_id": saved_id, "label": clean}


def table_publish_status(table: str, *, include_lifecycle: bool = True) -> Dict[str, Any]:
    name = (table or "").strip()
    if not name:
        raise ValueError("INVALID_TABLE")
    from visor_martin_status import martin_status_from_wait

    martin_ok = True
    try:
        martin_ids = {t.lower() for t in fetch_martin_table_ids()}
    except RuntimeError:
        martin_ok = False
        martin_ids = set()
    in_martin = name.lower() in martin_ids
    in_catalog = name.lower() in catalog_table_names()
    wait = {
        "table": name,
        "in_martin": in_martin,
        "martin_available": martin_ok,
        "timed_out": False,
        "waited_ms": 0,
        "attempts": 1,
    }
    status = martin_status_from_wait(wait)
    status["in_catalog"] = in_catalog
    status["is_denue_table"] = name.lower() == "c_denue"
    if include_lifecycle:
        status["lifecycle"] = lifecycle_public_payload(get_lifecycle(name))
    return status


def wait_table_in_martin(table: str, timeout_s: Optional[float] = None) -> Dict[str, Any]:
    """Espera a que Martin liste la tabla (reload_interval en modo tiles)."""
    name = (table or "").strip()
    if not name:
        raise ValueError("INVALID_TABLE")
    from visor_martin_status import martin_publication_flags, martin_status_from_wait

    flags = martin_publication_flags()
    if flags.get("uses_hot_reload"):
        result = wait_for_martin_table(name, timeout_s=timeout_s)
        return martin_status_from_wait(result)

    # legacy_yaml: comprobación puntual; sin tabla → restart Martin
    try:
        in_martin = martin_has_table(name)
        martin_ok = True
        try:
            martin_table_id_set()
        except RuntimeError:
            martin_ok = False
            in_martin = False
    except Exception:
        in_martin = False
        martin_ok = False
    wait = {
        "table": name,
        "in_martin": in_martin,
        "martin_available": martin_ok,
        "timed_out": False,
        "waited_ms": 0,
        "attempts": 1,
    }
    return martin_status_from_wait(wait)


def _managed_layer_ids() -> set[str]:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT layer_id FROM {ADMIN_SCHEMA}.layer_publications")
            rows = cur.fetchall()
    return {str(r["layer_id"]).strip().lower() for r in rows if r.get("layer_id")}


def _studio_created_layer_ids() -> set[str]:
    """Capas que alguna vez se dieron de alta con Visor Studio (action create_layer)."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT DISTINCT LOWER(layer_id) AS layer_id
                  FROM {ADMIN_SCHEMA}.catalog_audit
                 WHERE layer_id IS NOT NULL
                   AND action = 'create_layer'
                """
            )
            rows = cur.fetchall()
    return {str(r["layer_id"]).strip().lower() for r in rows if r.get("layer_id")}


def _studio_layer_ids_from_audit() -> set[str]:
    """Capas cuya última acción de auditoría es alta o edición (no despublicación)."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT DISTINCT ON (LOWER(layer_id))
                       LOWER(layer_id) AS layer_id,
                       action
                  FROM {ADMIN_SCHEMA}.catalog_audit
                 WHERE layer_id IS NOT NULL
                   AND action IN ('create_layer', 'update_layer', 'delete_layer')
                 ORDER BY LOWER(layer_id), created_at DESC, id DESC
                """
            )
            rows = cur.fetchall()
    out: set[str] = set()
    for row in rows:
        action = str(row.get("action") or "").strip().lower()
        lid = str(row.get("layer_id") or "").strip().lower()
        if lid and action in ("create_layer", "update_layer"):
            out.add(lid)
    return out


def _upsert_layer_publication(
    cur: Any,
    layer_id: str,
    table_name: str,
    user_id: int,
    entry: Dict[str, Any],
) -> None:
    cur.execute(
        f"""
        INSERT INTO {ADMIN_SCHEMA}.layer_publications
            (layer_id, table_name, published_by, catalog_snapshot)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (layer_id) DO UPDATE
           SET table_name = EXCLUDED.table_name,
               published_by = EXCLUDED.published_by,
               published_at = NOW(),
               catalog_snapshot = EXCLUDED.catalog_snapshot
        """,
        (layer_id, table_name, user_id, json.dumps(entry)),
    )


def _repair_orphan_publications() -> None:
    """Re-enlaza capas gestionables que faltan en layer_publications."""
    editable = _studio_layer_ids_from_audit()
    missing = editable - _managed_layer_ids()
    if not missing:
        return
    raw = load_visor_catalog_raw()
    layers = raw.get("layers") or {}
    with get_db() as conn:
        with conn.cursor() as cur:
            for lid in sorted(missing):
                entry = layers.get(lid)
                catalog_key = lid
                if not isinstance(entry, dict):
                    for key, val in layers.items():
                        if str(key).lower() == lid:
                            entry = val
                            catalog_key = str(key)
                            break
                if not isinstance(entry, dict):
                    continue
                table_name = (entry.get("data") or {}).get("table") or ""
                _upsert_layer_publication(cur, catalog_key, table_name, 0, entry)


def _studio_created_cached() -> set[str]:
    try:
        return _studio_created_layer_ids()
    except Exception:
        return set()


def _layer_origin(layer_id: str, entry: Optional[Dict[str, Any]] = None) -> str:
    return infer_origin(layer_id, entry, studio_created_ids=_studio_created_cached())


def _editable_studio_layer_ids() -> set[str]:
    """Semilla de instancia + capas Studio. El marco CORE no se edita aquí."""
    _repair_orphan_publications()
    raw = load_visor_catalog_raw()
    layers = raw.get("layers") or {}
    created = _studio_created_cached()
    out: set[str] = set()
    if isinstance(layers, dict):
        for layer_id, entry in layers.items():
            if not isinstance(entry, dict):
                continue
            if can_edit_in_studio(str(layer_id), entry, studio_created_ids=created):
                out.add(str(layer_id).strip().lower())
    return out | _managed_layer_ids() | _studio_layer_ids_from_audit()


def list_managed_layers() -> List[Dict[str, Any]]:
    raw = load_visor_catalog_raw()
    layers = raw.get("layers") or {}
    created = _studio_created_cached()
    out: List[Dict[str, Any]] = []
    if not isinstance(layers, dict):
        return out
    for layer_id, entry in layers.items():
        if not isinstance(entry, dict):
            continue
        origin = infer_origin(str(layer_id), entry, studio_created_ids=created)
        if origin == "marco":
            continue
        data = entry.get("data") or {}
        meta = origin_payload(origin)
        out.append(
            {
                "layer_id": layer_id,
                "label": entry.get("label") or layer_id,
                "table": data.get("table") or "",
                "group_id": find_layer_group_id(raw, layer_id) or "",
                "geometry": entry.get("geometry") or "",
                "style_preset": entry.get("style_preset") or "",
                "mun_filter": data.get("mun_filter"),
                **meta,
                "can_drop": can_drop_table(
                    str(layer_id),
                    entry,
                    table=str(data.get("table") or ""),
                    studio_created_ids=created,
                ),
            }
        )
    attach_lifecycle(out, table_key="table")
    out.sort(key=lambda x: ((not x.get("seed")), (x.get("label") or "").lower()))
    return out


def _normalize_identify_fields(fields: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    for item in fields or ["gid"]:
        if isinstance(item, str) and item.strip():
            col = item.strip()
            out.append({"column": col, "label": col})
        elif isinstance(item, dict):
            col = item.get("column") or item.get("field") or item.get("name")
            if col and str(col).strip():
                col_s = str(col).strip()
                label = item.get("label")
                out.append(
                    {
                        "column": col_s,
                        "label": str(label).strip() if label else col_s,
                    }
                )
    return out or [{"column": "gid", "label": "gid"}]


def _normalize_labels_for_admin(entry: Dict[str, Any]) -> Dict[str, Any]:
    labels = entry.get("labels") or {}
    geometry = entry.get("geometry") or "point"
    default_minz = 16 if geometry == "line" else 14
    parts = labels.get("parts") if isinstance(labels.get("parts"), list) else []
    has_field = bool(str(labels.get("field") or "").strip())
    has_parts = bool(parts)
    if not labels or labels.get("enabled") is False or (not has_field and not has_parts):
        return {
            "enabled": False,
            "field": "",
            "parts": [],
            "minzoom": default_minz,
            "above_icon": True,
            "color": "#2c3e50",
            "color_claro": "",
            "offset": [0, 0],
            "source": "centroid" if geometry == "polygon" else "",
        }
    off = labels.get("offset")
    offset = [0, 0]
    if isinstance(off, (list, tuple)) and len(off) >= 2:
        try:
            offset = [float(off[0]), float(off[1])]
        except (TypeError, ValueError):
            offset = [0, 0]
    parts_norm: List[Dict[str, Any]] = []
    for p in parts:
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
    return {
        "enabled": True,
        "field": field,
        "parts": parts_norm,
        "minzoom": labels.get("minzoom", default_minz),
        "above_icon": labels.get("above_icon", True),
        "color": labels.get("color") or "#2c3e50",
        "color_claro": str(labels.get("color_claro") or "").strip(),
        "offset": offset,
        "source": str(labels.get("source") or ("centroid" if geometry == "polygon" else "")),
    }


def get_layer_admin_detail(layer_id: str) -> Dict[str, Any]:
    lid = slug_layer_id(layer_id)
    raw = load_visor_catalog_raw()
    layers = raw.get("layers") or {}
    entry = layers.get(lid)
    if not entry:
        raise ValueError("LAYER_NOT_FOUND")
    origin = _layer_origin(lid, entry)
    if origin == "marco":
        raise ValueError("MARCO_LOCKED")
    if not can_edit_in_studio(lid, entry, studio_created_ids=_studio_created_cached()):
        raise ValueError("LAYER_NOT_MANAGED")
    data = entry.get("data") or {}
    identify = entry.get("identify") or {}
    hover = entry.get("hover") or {}
    export_cfg = data.get("export") or {}
    export_columns = data.get("export_columns") or export_cfg.get("columns") or []
    return {
        "layer_id": lid,
        "label": entry.get("label") or lid,
        "group_id": find_layer_group_id(raw, lid) or "",
        "geometry": entry.get("geometry") or "polygon",
        "style_preset": entry.get("style_preset") or "",
        "style": entry.get("style") or {},
        "renderer": entry.get("renderer") or "",
        "data": {
            "table": data.get("table") or "",
            "mun_filter": data.get("mun_filter", "cve_mun"),
            "export_columns": list(export_columns) if export_columns else [],
            "export_kml_name_field": str(export_cfg.get("kml_name_field") or "").strip(),
            "filter": dict(data.get("filter") or {}) if data.get("filter") else {},
        },
        "capabilities": entry.get("capabilities") or {},
        "identify": {
            "title": identify.get("title") or entry.get("label") or lid,
            "fields": _normalize_identify_fields(identify.get("fields")),
        },
        "hover": {
            "title": hover.get("title") or "",
            "fields": _normalize_identify_fields(hover.get("fields")),
        }
        if isinstance(hover, dict) and hover.get("fields")
        else {"title": "", "fields": []},
        "labels": _normalize_labels_for_admin(entry),
        "denue": {
            "codigo_act": list((data.get("filter") or {}).get("codigo_act") or []),
            "use_template": (identify.get("template") == "denue"),
        }
        if str(data.get("table") or "").lower() == "c_denue"
        else None,
        "overlay_key": entry.get("overlay_key"),
        "checkbox_id": entry.get("checkbox_id"),
        "publication": dict(entry.get("publication") or {})
        if isinstance(entry.get("publication"), dict)
        else {"tile_strategy": "shared"},
        "search": _normalize_search_for_admin(entry),
        "spatial_analysis": _normalize_spatial_for_admin(entry),
        "tabular": _normalize_tabular_for_admin(entry),
        "lifecycle": lifecycle_public_payload(get_lifecycle(str(data.get("table") or ""))),
        "vigencia_source_key": _layer_vigencia_source_key(
            lid, str(data.get("table") or "")
        ),
        **origin_payload(origin),
    }


def _layer_vigencia_source_key(layer_id: str, table_name: str) -> str:
    try:
        from vigencia import store as vigencia_store

        found = vigencia_store.find_source_for_consumer("layer", layer_id)
        if not found and table_name:
            found = vigencia_store.find_source_for_consumer("table", table_name)
        return str((found or {}).get("source_key") or "")
    except Exception:  # noqa: BLE001
        return ""


def _normalize_tabular_for_admin(entry: Dict[str, Any]) -> Dict[str, Any]:
    caps = entry.get("capabilities") or {}
    tabular = entry.get("tabular") or {}
    if not caps.get("tabular"):
        return {"enabled": False, "columns": []}
    if not isinstance(tabular, dict):
        tabular = {}
    columns: List[Dict[str, str]] = []
    for item in tabular.get("columns") or []:
        if not isinstance(item, dict):
            continue
        field = item.get("field") or item.get("column")
        if not field:
            continue
        columns.append(
            {
                "field": str(field),
                "label": str(item.get("label") or item.get("etiqueta") or field),
            }
        )
    return {
        "enabled": True,
        "preset": str(tabular.get("preset") or ""),
        "columns": columns,
    }


def _normalize_spatial_for_admin(entry: Dict[str, Any]) -> Dict[str, Any]:
    caps = entry.get("capabilities") or {}
    spatial = entry.get("spatial_analysis") or {}
    geometry = str(entry.get("geometry") or "polygon")
    if not caps.get("spatial_analysis"):
        return {
            "enabled": False,
            "modo": _default_spatial_modo_admin(geometry),
            "detail_table": False,
            "fields": [],
            "detail_columns": [],
            "ui": {},
        }
    if not isinstance(spatial, dict):
        spatial = {}
    modo = str(spatial.get("modo") or _default_spatial_modo_admin(geometry))
    fields: List[Dict[str, str]] = []
    for section in spatial.get("sections") or []:
        if not isinstance(section, dict):
            continue
        for field in section.get("campos") or []:
            if not isinstance(field, dict):
                continue
            col = field.get("columna") or field.get("column")
            if not col:
                continue
            fields.append(
                {
                    "columna": str(col),
                    "etiqueta": str(field.get("etiqueta") or field.get("label") or col),
                    "agregacion": str(field.get("agregacion") or "sum"),
                }
            )
    detail_cols: List[Dict[str, str]] = []
    for field in spatial.get("detail_columns") or []:
        if not isinstance(field, dict):
            continue
        col = field.get("columna") or field.get("column")
        if not col:
            continue
        detail_cols.append(
            {
                "columna": str(col),
                "etiqueta": str(field.get("etiqueta") or field.get("label") or col),
            }
        )
    ui = spatial.get("ui") if isinstance(spatial.get("ui"), dict) else {}
    return {
        "enabled": True,
        "modo": modo,
        "detail_table": bool(spatial.get("detail_table")),
        "fields": fields,
        "detail_columns": detail_cols,
        "ui": {
            "unidad_registro": str(ui.get("unidad_registro") or ""),
            "empty_msg": str(ui.get("empty_msg") or ""),
        },
    }


def _default_spatial_modo_admin(geometry: str) -> str:
    return "conteo" if (geometry or "").strip().lower() == "point" else "agregacion"


def _normalize_search_for_admin(entry: Dict[str, Any]) -> Dict[str, Any]:
    search = entry.get("search") or {}
    label = entry.get("label") or ""
    if not isinstance(search, dict) or not search.get("enabled"):
        return {
            "enabled": False,
            "tipo": label,
            "name_column": "",
            "id_column": "cvegeo",
            "search_columns": [],
            "scope": "",
            "geom_mode": "",
        }
    name_col = str(search.get("name_column") or "").strip()
    return {
        "enabled": True,
        "tipo": str(search.get("tipo") or label),
        "name_column": name_col,
        "id_column": str(search.get("id_column") or "cvegeo"),
        "search_columns": list(search.get("search_columns") or ([name_col] if name_col else [])),
        "scope": str(search.get("scope") or ""),
        "geom_mode": str(search.get("geom_mode") or ""),
    }


def validate_new_layer(payload: Dict[str, Any]) -> Dict[str, Any]:
    icons = [i["key"] for i in load_icons_meta()]
    warnings = validate_layer_payload(payload, icons)
    layer_id = slug_layer_id(payload.get("layer_id") or "")
    if layer_id and layer_id in catalog_layer_ids():
        warnings.append(f"layer_id '{layer_id}' ya existe en el catálogo")
    table = ((payload.get("data") or {}).get("table") or "").strip().lower()
    if table and table in catalog_table_names():
        warnings.append(f"La tabla '{table}' ya está registrada en otra capa del catálogo")
    search = payload.get("search") or {}
    if isinstance(search, dict) and search.get("enabled") and table:
        if not postgis_relation_exists(table):
            warnings.append(
                f"Buscador: geo.{table} no existe en esta instancia "
                f"(code=relation_missing). Cargue la tabla o desactive search."
            )
        else:
            # Aviso suave si faltan gin_trgm (reparable en panel Índices).
            try:
                plan = __import__(
                    "visor_table_indexes", fromlist=["build_index_plan"]
                ).build_index_plan(table, payload)
                missing_trgm = [
                    s
                    for s in (plan.get("suggestions") or [])
                    if s.get("method") == "gin_trgm" and not s.get("exists")
                ]
                if missing_trgm:
                    cols = ", ".join(s.get("column") for s in missing_trgm)
                    warnings.append(
                        f"Buscador: faltan índices gin_trgm en {cols} "
                        f"(code=trgm_index_missing). Créelos en el panel Índices."
                    )
            except Exception:
                pass
    return {"ok": not warnings, "warnings": warnings}


def _rebuild_tiles_view_now(entry: Dict[str, Any]) -> Dict[str, Any]:
    """DROP + CREATE VIEW tiles.* en la BD de la sesión (mismo hilo que Guardar)."""
    table_name = str((entry.get("data") or {}).get("table") or "").strip().lower()
    if not table_name:
        return {"ok": True, "skipped": True}
    try:
        from amigo.martin.settings import uses_tiles_hot_reload

        if not uses_tiles_hot_reload():
            return {"ok": True, "skipped": True}
    except Exception:
        pass

    from amigo.session_instance import get_instance_key

    instance_key = (get_instance_key() or "").strip()
    if not instance_key:
        return {
            "ok": False,
            "resource_id": table_name,
            "error": "Sin connection_key en la sesión JWT; no se modificó tiles.*",
        }

    from visor_martin_sync import collect_mvt_columns

    extra = {
        str(c).strip().lower()
        for c in collect_mvt_columns(
            {
                "data": entry.get("data") or {},
                "identify": entry.get("identify") or {},
                "hover": entry.get("hover") or {},
                "labels": entry.get("labels") or {},
                "style": entry.get("style") or {},
                "search": entry.get("search") or {},
            }
        )
        if str(c).strip()
    }

    from amigo.martin.publication_view_builder import (
        PUBLICATION_SCHEMA,
        build_spec_for_catalog_layer,
        create_publication_view,
        ensure_publication_schema,
    )

    layer_id = str(entry.get("layer_id") or entry.get("id") or "").strip().lower()
    # entry guardado en catálogo no siempre trae layer_id; el caller lo inyecta.
    if not layer_id:
        pub = entry.get("publication") if isinstance(entry.get("publication"), dict) else {}
        layer_id = str(pub.get("published_id") or table_name).strip().lower()

    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database() AS db")
            row = cur.fetchone()
        db_name = ""
        if isinstance(row, dict):
            db_name = str(row.get("db") or "")
        elif row:
            db_name = str(row[0] or "")
        ensure_publication_schema(conn)
        try:
            spec = build_spec_for_catalog_layer(
                conn, layer_id, entry, extra_fields=extra
            )
        except ValueError as exc:
            return {
                "ok": False,
                "resource_id": layer_id or table_name,
                "error": str(exc),
                "database": db_name,
            }
        if spec.errors and spec.tile_strategy == "filtered":
            return {
                "ok": False,
                "resource_id": spec.resource_id,
                "error": "; ".join(spec.errors),
                "database": db_name,
                "tile_strategy": spec.tile_strategy,
            }
        create_publication_view(conn, spec)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name
                  FROM information_schema.columns
                 WHERE table_schema = %s AND table_name = %s
                 ORDER BY ordinal_position
                """,
                (PUBLICATION_SCHEMA, spec.resource_id),
            )
            cols = [r["column_name"] if isinstance(r, dict) else r[0] for r in cur.fetchall()]
        conn.commit()
    return {
        "ok": True,
        "resource_id": spec.resource_id,
        "source_table": spec.source_table,
        "tile_strategy": spec.tile_strategy,
        "database": db_name,
        "columns": cols,
        "schema": PUBLICATION_SCHEMA,
        "where_sql": spec.where_sql,
        "filter_mode": spec.filter_mode,
        "warnings": spec.warnings,
    }


def _martin_publish_sync(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Republica VIEW tiles.* (bloqueante). Preferir _martin_publish_after_layer_save."""
    martin_synced = False
    martin_wait: Dict[str, Any] = {}
    table_name = str((entry.get("data") or {}).get("table") or "").strip()
    sync_payload = {
        "data": entry.get("data") or {},
        "identify": entry.get("identify") or {},
        "hover": entry.get("hover") or {},
        "labels": entry.get("labels") or {},
        "style": entry.get("style") or {},
        "search": entry.get("search") or {},
    }
    try:
        from visor_martin_sync import sync_martin_properties_from_payload

        martin_synced = sync_martin_properties_from_payload(sync_payload)
    except Exception:
        martin_synced = False
    if table_name:
        try:
            martin_wait = table_publish_status(table_name)
        except Exception:
            martin_wait = {}
        if martin_synced and not martin_wait.get("in_martin"):
            martin_wait["needs_martin_reload"] = True
            martin_wait["pending_martin"] = True
            martin_wait["message"] = (
                "Catálogo actualizado. El mapa incorporará la capa en ~10 s."
            )

    return {
        "martin_regenerated": martin_synced,
        "needs_martin_restart": bool(martin_wait.get("needs_martin_restart")),
        "needs_martin_reload": bool(martin_wait.get("needs_martin_reload")),
        "pending_martin": bool(martin_wait.get("pending_martin")),
        "in_martin": bool(martin_wait.get("in_martin")),
        "martin_message": martin_wait.get("message"),
    }


def _martin_publish_after_layer_save(entry: Dict[str, Any]) -> Dict[str, Any]:
    """
    Lanza la republicación Martin en segundo plano para no bloquear el PUT del wizard.

    El catálogo ya quedó guardado; el mapa olfatea la VIEW en ~10 s.
    Propaga connection_key al hilo (ContextVar no se hereda).
    """
    import threading

    from amigo.session_instance import get_instance_key, instance_scope

    table_name = str((entry.get("data") or {}).get("table") or "").strip()
    instance_key = get_instance_key()
    try:
        entry_copy = json.loads(json.dumps(entry))
    except (TypeError, ValueError):
        logger.exception("No se pudo clonar la capa para Martin (tabla=%s)", table_name or "?")
        entry_copy = {
            "data": entry.get("data") or {},
            "identify": entry.get("identify") or {},
            "hover": entry.get("hover") or {},
            "labels": entry.get("labels") or {},
            "style": entry.get("style") or {},
            "search": entry.get("search") or {},
        }

    def _worker() -> None:
        try:
            with instance_scope(instance_key):
                _martin_publish_sync(entry_copy)
        except Exception:
            logger.exception(
                "Martin publish en background falló (tabla=%s)", table_name or "?"
            )

    threading.Thread(
        target=_worker,
        name=f"visor-martin-{table_name or 'layer'}",
        daemon=True,
    ).start()

    return {
        "martin_regenerated": False,
        "needs_martin_restart": False,
        "needs_martin_reload": True,
        "pending_martin": True,
        "in_martin": False,
        "martin_message": (
            "Catálogo actualizado. El mapa incorporará la capa en ~10 s."
        ),
    }


def create_layer_from_payload(payload: Dict[str, Any], user_id: int) -> Dict[str, Any]:
    icons = [i["key"] for i in load_icons_meta()]
    warnings = validate_layer_payload(payload, icons)
    if warnings:
        raise ValueError("VALIDATION:" + "|".join(warnings))

    layer_id = payload.get("layer_id") or ""
    group_id = payload.get("group_id") or ""
    entry = build_layer_entry({**payload, "origin": "studio"})
    table_name = str((entry.get("data") or {}).get("table") or "").strip()
    if table_name:
        try:
            record_catalog_publishing(table_name, user_id=user_id)
        except Exception:
            logger.exception("lifecycle PUBLISHING falló (table=%s)", table_name)

    try:
        catalog = load_catalog_mutable()
        catalog, lid, before = merge_layer_entry(catalog, layer_id, entry, group_id)
        save_catalog(catalog)
    except Exception:
        if table_name:
            set_lifecycle_state(table_name, "READY", user_id=user_id, force=True)
        raise

    martin = _after_catalog_save(
        action="create_layer",
        user_id=user_id,
        layer_id=lid,
        table_name=table_name,
        before=before,
        entry=entry,
    )

    try:
        lifecycle = lifecycle_public_payload(get_lifecycle(table_name))
    except Exception:
        lifecycle = None

    vigencia_key = None
    try:
        from vigencia.service import sync_layer_consumers

        vigencia_key = sync_layer_consumers(
            layer_id=lid,
            table_name=table_name,
            source_key=str(payload.get("vigencia_source_key") or "").strip() or None,
        )
    except Exception as vig_exc:  # noqa: BLE001
        logger.warning("SVTI sync capa (create) omitido: %s", vig_exc)

    return {
        "layer_id": lid,
        "warnings": warnings,
        "entry": entry,
        "lifecycle": lifecycle,
        "vigencia_source_key": vigencia_key,
        **martin,
    }


def update_layer_from_payload(layer_id: str, payload: Dict[str, Any], user_id: int) -> Dict[str, Any]:
    lid = slug_layer_id(layer_id)
    raw = load_visor_catalog_raw()
    existing = (raw.get("layers") or {}).get(lid)
    if not isinstance(existing, dict):
        raise ValueError("LAYER_NOT_FOUND")
    origin = _layer_origin(lid, existing)
    if origin == "marco":
        raise ValueError("MARCO_LOCKED")
    if not can_edit_in_studio(lid, existing, studio_created_ids=_studio_created_cached()):
        raise ValueError("LAYER_NOT_MANAGED")
    icons = [i["key"] for i in load_icons_meta()]
    warnings = validate_layer_update_payload(payload, lid, icons)
    if warnings:
        raise ValueError("VALIDATION:" + "|".join(warnings))

    group_id = payload.get("group_id") or ""
    entry = build_layer_entry({**payload, "layer_id": lid, "origin": origin})

    catalog = load_catalog_mutable()
    catalog, saved_id, before = replace_layer_entry(catalog, lid, entry, group_id)
    save_catalog(catalog)

    table_name = str((entry.get("data") or {}).get("table") or "").strip()
    martin = _after_catalog_save(
        action="update_layer",
        user_id=user_id,
        layer_id=saved_id,
        table_name=table_name,
        before=before,
        entry=entry,
    )

    try:
        lifecycle = lifecycle_public_payload(get_lifecycle(table_name))
    except Exception:
        lifecycle = None

    vigencia_key = None
    try:
        from vigencia.service import sync_layer_consumers

        vigencia_key = sync_layer_consumers(
            layer_id=saved_id,
            table_name=table_name,
            source_key=str(payload.get("vigencia_source_key") or "").strip() or None,
        )
    except Exception as vig_exc:  # noqa: BLE001
        logger.warning("SVTI sync capa (update) omitido: %s", vig_exc)

    return {
        "layer_id": saved_id,
        "warnings": warnings,
        "entry": entry,
        "lifecycle": lifecycle,
        "vigencia_source_key": vigencia_key,
        **martin,
    }


def delete_managed_layer(
    layer_id: str,
    user_id: int,
    *,
    drop_table: bool = False,
    wait_martin: bool = False,
) -> Dict[str, Any]:
    """
    Despublica la capa del catálogo.
    Con drop_table=True también elimina la tabla PostGIS.
    Por defecto no espera a Martin (el mapa deja de listarla solo en ~30 s);
    así la UI del portal responde al instante. wait_martin=True hace un sondeo corto.
    """
    lid = slug_layer_id(layer_id)

    catalog = load_catalog_mutable()
    layers_map = catalog.get("layers") or {}
    table_name = ""
    entry_pre: Optional[Dict[str, Any]] = None
    if isinstance(layers_map, dict):
        got = layers_map.get(lid) or layers_map.get(layer_id)
        if isinstance(got, dict):
            entry_pre = got
            table_name = str((got.get("data") or {}).get("table") or "").strip()
    origin = _layer_origin(lid, entry_pre)
    if origin == "marco":
        raise ValueError("MARCO_LOCKED")
    if not can_edit_in_studio(lid, entry_pre, studio_created_ids=_studio_created_cached()):
        raise ValueError("LAYER_NOT_MANAGED")
    if drop_table and not can_drop_table(
        lid, entry_pre, table=table_name, studio_created_ids=_studio_created_cached()
    ):
        raise ValueError("SEED_DROP_FORBIDDEN")

    catalog, saved_id, before = delete_layer_entry(catalog, lid)
    save_catalog(catalog)

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM {ADMIN_SCHEMA}.layer_publications WHERE layer_id = %s",
                (saved_id,),
            )

    # Auditoría inmediata (antes de DROP/wait) para listados concurrentes.
    record_audit(user_id, "delete_layer", saved_id, before, None)
    if table_name:
        record_catalog_unpublished(table_name, user_id=user_id, layer_id=saved_id)

    drop_info: Optional[Dict[str, Any]] = None
    martin_gone: Optional[Dict[str, Any]] = None
    if drop_table:
        from visor_table_drop import drop_postgis_table, wait_for_martin_table_gone

        target = table_name or str((before or {}).get("data", {}).get("table") or "")
        drop_info = drop_postgis_table(target)
        record_table_dropped(drop_info.get("table") or target)
        if wait_martin:
            # Sondeo corto: no bloquear la respuesta HTTP del portal.
            martin_gone = wait_for_martin_table_gone(drop_info["table"], timeout_s=8)
        record_audit(
            user_id,
            "drop_table",
            saved_id,
            before,
            {
                "table": drop_info.get("table"),
                "dropped": True,
                "martin_gone": (martin_gone or {}).get("gone_from_martin"),
            },
        )

    return {
        "layer_id": saved_id,
        "deleted": True,
        "table": table_name or (drop_info or {}).get("table"),
        "drop_table": bool(drop_table),
        "drop": drop_info,
        "martin": martin_gone,
    }


def drop_orphan_postgis_table(
    table: str,
    user_id: int,
    *,
    wait_martin: bool = False,
) -> Dict[str, Any]:
    """
    Elimina una tabla PostGIS que no está (o ya no está) en el catálogo del visor.
    Útil tras despublicar o para limpiar imports fallidos.
    """
    from visor_table_drop import drop_postgis_table, wait_for_martin_table_gone

    name = (table or "").strip().lower()
    if name in catalog_table_names():
        raise ValueError(
            "TABLE_IN_CATALOG:Despublique la capa del catálogo antes de borrar la tabla, "
            "o use Despublicar y borrar tabla"
        )
    drop_info = drop_postgis_table(name)
    record_table_dropped(drop_info.get("table") or name)
    martin_gone = None
    if wait_martin:
        martin_gone = wait_for_martin_table_gone(drop_info["table"], timeout_s=8)
    record_audit(
        user_id,
        "drop_table",
        drop_info["table"],
        None,
        {
            "table": drop_info.get("table"),
            "dropped": True,
            "orphan": True,
            "martin_gone": (martin_gone or {}).get("gone_from_martin"),
        },
    )
    return {"ok": True, "drop": drop_info, "martin": martin_gone}


def record_audit(
    user_id: int,
    action: str,
    layer_id: Optional[str],
    before_json: Optional[Dict[str, Any]],
    after_json: Optional[Dict[str, Any]],
) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.catalog_audit
                    (user_id, action, layer_id, before_json, after_json)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    user_id,
                    action,
                    layer_id,
                    json.dumps(before_json) if before_json else None,
                    json.dumps(after_json) if after_json else None,
                ),
            )


AUDIT_ACTION_LABELS: Dict[str, str] = {
    "create_layer": "Publicó capa",
    "update_layer": "Editó capa",
    "delete_layer": "Despublicó capa",
    "drop_table": "Eliminó tabla PostGIS",
    "create_group": "Creó grupo de capas",
    "update_group": "Renombró grupo de capas",
    "delete_group": "Eliminó grupo de capas",
    "import_shp": "Importó shapefile",
    "create_indexes": "Creó índices PostgreSQL",
    "upload_icon": "Registró icono SVG",
    "create_admin_user": "Creó usuario admin",
    "update_admin_user": "Actualizó usuario admin",
    "change_password": "Cambió su contraseña",
    "reset_password": "Restableció contraseña de usuario",
    "update_basemaps": "Actualizó mapas base",
}


def _audit_summary(action: str, layer_id: Optional[str], after_json: Optional[Dict[str, Any]]) -> str:
    after = after_json if isinstance(after_json, dict) else {}
    if action == "drop_table":
        table = after.get("table") or layer_id or "—"
        gone = after.get("martin_gone")
        suffix = " · mapa actualizado" if gone else " · saldrá del mapa en ~30 s"
        return f"Tabla {table} eliminada{suffix}"
    if action == "import_shp":
        table = after.get("table") or layer_id or "—"
        n = after.get("feature_count")
        fname = after.get("filename") or ""
        extra = f" ({n} features)" if n is not None else ""
        return f"Tabla {table}{extra}" + (f" · {fname}" if fname else "")
    if action == "create_indexes":
        table = after.get("table") or layer_id or "—"
        created = after.get("created") or []
        skipped = after.get("skipped") or []
        parts = [f"Tabla {table}"]
        if created:
            cols = ", ".join(f"{c.get('column')}" for c in created[:4])
            suffix = "…" if len(created) > 4 else ""
            parts.append(f"creados: {cols}{suffix}")
        if skipped and not created:
            parts.append(f"{len(skipped)} ya existían")
        return " · ".join(parts)
    if action in ("create_layer", "update_layer", "delete_layer"):
        label = after.get("label") or layer_id or "—"
        table = (after.get("data") or {}).get("table")
        if table:
            return f"{label} ({table})"
        return str(label)
    if action in ("create_group", "update_group", "delete_group"):
        return str(after.get("label") or layer_id or "—")
    if action == "update_basemaps":
        return str(after.get("summary") or "Mapas base")
    if layer_id:
        return str(layer_id)
    return AUDIT_ACTION_LABELS.get(action, action)


def record_shp_import_audit(
    user_id: int,
    *,
    table: str,
    filename: str,
    feature_count: int,
    geometry: str,
) -> None:
    record_audit(
        user_id,
        "import_shp",
        table,
        None,
        {
            "table": table,
            "filename": filename,
            "feature_count": feature_count,
            "geometry": geometry,
        },
    )


def record_indexes_audit(user_id: int, table: str, result: Dict[str, Any]) -> None:
    record_audit(
        user_id,
        "create_indexes",
        table,
        None,
        {
            "table": table,
            "created": result.get("created") or [],
            "skipped": result.get("skipped") or [],
            "errors": result.get("errors") or [],
        },
    )


# Acciones de Indicators Studio (no se listan en el registro del Visor).
_INDICATOR_AUDIT_ACTIONS = (
    "create_indicator",
    "update_indicator",
    "update_metadata",
    "delete_indicator",
    "replace_catalog",
    "restore_catalog",
)


def list_catalog_audit(
    *,
    limit: int = 50,
    offset: int = 0,
    action: Optional[str] = None,
    layer_id: Optional[str] = None,
    table: Optional[str] = None,
) -> Dict[str, Any]:
    lim = max(1, min(int(limit or 50), 200))
    off = max(0, int(offset or 0))
    clauses = ["a.action <> ALL(%s)"]
    params: List[Any] = [list(_INDICATOR_AUDIT_ACTIONS)]
    if action:
        clauses.append("a.action = %s")
        params.append(action.strip())
    if layer_id:
        clauses.append("LOWER(COALESCE(a.layer_id, '')) = LOWER(%s)")
        params.append(layer_id.strip())
    if table:
        t = table.strip().lower()
        clauses.append(
            "(LOWER(COALESCE(a.layer_id, '')) = %s OR LOWER(COALESCE(a.after_json->>'table', '')) = %s)"
        )
        params.extend([t, t])
    where_sql = " AND ".join(clauses)
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT COUNT(*)::int AS n
                  FROM {ADMIN_SCHEMA}.catalog_audit a
                 WHERE {where_sql}
                """,
                params,
            )
            total = int((cur.fetchone() or {}).get("n") or 0)
            cur.execute(
                f"""
                SELECT a.id,
                       a.user_id,
                       a.action,
                       a.layer_id,
                       a.before_json,
                       a.after_json,
                       a.created_at,
                       u.username,
                       u.display_name
                  FROM {ADMIN_SCHEMA}.catalog_audit a
                  LEFT JOIN {ADMIN_SCHEMA}.users u ON u.id = a.user_id
                 WHERE {where_sql}
                 ORDER BY a.created_at DESC, a.id DESC
                 LIMIT %s OFFSET %s
                """,
                [*params, lim, off],
            )
            rows = cur.fetchall()
    entries: List[Dict[str, Any]] = []
    for row in rows:
        act = str(row.get("action") or "")
        after = row.get("after_json")
        if isinstance(after, str):
            try:
                after = json.loads(after)
            except json.JSONDecodeError:
                after = None
        lid = row.get("layer_id")
        entries.append(
            {
                "id": row.get("id"),
                "action": act,
                "action_label": AUDIT_ACTION_LABELS.get(act, act),
                "layer_id": lid,
                "summary": _audit_summary(act, lid, after if isinstance(after, dict) else None),
                "user_id": row.get("user_id"),
                "username": row.get("username"),
                "display_name": row.get("display_name"),
                "created_at": row.get("created_at").isoformat() if row.get("created_at") else None,
                "after": after if isinstance(after, dict) else None,
            }
        )
    return {"total": total, "limit": lim, "offset": off, "entries": entries}
