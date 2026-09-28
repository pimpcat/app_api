"""Ciclo de vida de capas geo (Fase B + C): estados en atlas_admin.geo_layer_lifecycle.

Estados internos (BD/código) vs etiquetas Studio (español).
No sustituye a catalog.json ni a layer_publications: las complementa.
Si la tabla no existe aún, las escrituras fallan en silencio para no romper import/publish.

Fase C: discovery de geo.c_* externas (QGIS / ogr2ogr) → DETECTED o INVALID.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional

from auth.users import ADMIN_SCHEMA
from config import get_settings
from database import get_db, get_geo_db

STATES = (
    "INGESTED",
    "DETECTED",
    "CONFIGURING",
    "READY",
    "PUBLISHING",
    "PUBLISHED",
    "INVALID",
    "PUBLISH_ERROR",
    "DISABLED",
    "UNPUBLISHED",
)

UI_LABELS = {
    "INGESTED": "Importada",
    "DETECTED": "Detectada",
    "CONFIGURING": "En configuración",
    "READY": "Lista para publicar",
    "PUBLISHING": "Publicando…",
    "PUBLISHED": "Publicada",
    "INVALID": "Inválida",
    "PUBLISH_ERROR": "Error al publicar",
    "DISABLED": "Desactivada",
    "UNPUBLISHED": "Despublicada",
}

UI_GROUPS = {
    "INGESTED": "pendientes",
    "DETECTED": "pendientes",
    "CONFIGURING": "en_trabajo",
    "PUBLISHING": "en_trabajo",
    "READY": "listas",
    "PUBLISHED": "activas",
    "INVALID": "problemas",
    "PUBLISH_ERROR": "problemas",
    "DISABLED": "inactivas",
    "UNPUBLISHED": "inactivas",
}

# from_state None = alta. Mismo estado siempre permitido (refresh de metadatos).
_ALLOWED: Dict[Optional[str], frozenset[str]] = {
    None: frozenset(
        {"INGESTED", "DETECTED", "READY", "INVALID", "PUBLISHED", "UNPUBLISHED"}
    ),
    "INGESTED": frozenset({"DETECTED", "INVALID", "READY", "CONFIGURING"}),
    "DETECTED": frozenset({"CONFIGURING", "READY", "INVALID", "INGESTED"}),
    "CONFIGURING": frozenset({"READY", "INVALID", "DETECTED", "PUBLISHING", "PUBLISHED"}),
    "READY": frozenset({"CONFIGURING", "PUBLISHING", "INVALID", "PUBLISHED", "DETECTED"}),
    "PUBLISHING": frozenset({"PUBLISHED", "PUBLISH_ERROR", "READY", "CONFIGURING"}),
    "PUBLISHED": frozenset(
        {"UNPUBLISHED", "DISABLED", "PUBLISHING", "CONFIGURING", "PUBLISH_ERROR"}
    ),
    "INVALID": frozenset({"DETECTED", "CONFIGURING", "READY", "INGESTED"}),
    "PUBLISH_ERROR": frozenset(
        {"PUBLISHING", "READY", "CONFIGURING", "UNPUBLISHED", "INVALID"}
    ),
    "DISABLED": frozenset({"PUBLISHED", "UNPUBLISHED", "CONFIGURING"}),
    "UNPUBLISHED": frozenset(
        {"CONFIGURING", "READY", "PUBLISHING", "DETECTED", "PUBLISHED"}
    ),
}

_CLEAR_ERROR_STATES = frozenset(
    {"DETECTED", "READY", "CONFIGURING", "PUBLISHING", "PUBLISHED"}
)


def normalize_table(name: str) -> str:
    return (name or "").strip().lower()


def is_valid_state(state: str) -> bool:
    return (state or "").strip().upper() in STATES


def can_transition(from_state: Optional[str], to_state: str) -> bool:
    dest = (to_state or "").strip().upper()
    if dest not in STATES:
        return False
    src = (from_state or "").strip().upper() or None
    if src == dest:
        return True
    allowed = _ALLOWED.get(src)
    if allowed is None:
        return False
    return dest in allowed


def ui_label(state: str) -> str:
    key = (state or "").strip().upper()
    return UI_LABELS.get(key, key or "")


def ui_group(state: str) -> str:
    key = (state or "").strip().upper()
    return UI_GROUPS.get(key, "")


def shp_advance_states(geometry: str) -> List[str]:
    """Estados a aplicar tras ogr2ogr OK (Fase B, sin discovery externo)."""
    if (geometry or "").strip():
        return ["INGESTED", "DETECTED", "READY"]
    return ["INGESTED", "INVALID"]


def _geometry_family(type_name: Optional[str]) -> Optional[str]:
    raw = (type_name or "").upper().replace(" ", "")
    if not raw:
        return None
    if "LINE" in raw:
        return "line"
    if "POLYGON" in raw:
        return "polygon"
    if "POINT" in raw:
        return "point"
    return "point"


def evaluate_discovery(probe: Dict[str, Any]) -> tuple[str, Optional[str]]:
    """Decide DETECTED vs INVALID a partir de un probe de geo.* (Fase C)."""
    if not probe.get("has_geometry"):
        return "INVALID", "Sin geometría válida"
    if not probe.get("has_gid"):
        return "INVALID", "Falta columna gid"
    try:
        srid = int(probe.get("srid") or 0)
    except (TypeError, ValueError):
        srid = 0
    if srid <= 0:
        return "INVALID", "SRID desconocido o no resuelto"
    return "DETECTED", None


def probe_geo_tables(table_names: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """Lee geometry_columns + presencia de gid. No hace COUNT (GET /tables debe ser ligero)."""
    names = [normalize_table(t) for t in table_names if normalize_table(t)]
    if not names:
        return {}
    schema = (get_settings().get("geo_schema") or "geo").strip() or "geo"
    out: Dict[str, Dict[str, Any]] = {
        n: {
            "table": n,
            "has_geometry": False,
            "has_gid": False,
            "geom_column": None,
            "geometry_type": None,
            "srid": None,
        }
        for n in names
    }
    try:
        with get_geo_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT f_table_name AS table_name,
                           f_geometry_column AS geom_column,
                           type,
                           srid
                      FROM geometry_columns
                     WHERE f_table_schema = %s
                       AND lower(f_table_name) = ANY(%s)
                    """,
                    (schema, names),
                )
                for row in cur.fetchall() or []:
                    t = str(row.get("table_name") or "").strip().lower()
                    if t not in out:
                        continue
                    srid_raw = row.get("srid")
                    try:
                        srid = int(srid_raw) if srid_raw is not None else 0
                    except (TypeError, ValueError):
                        srid = 0
                    out[t].update(
                        {
                            "has_geometry": True,
                            "geom_column": str(row.get("geom_column") or "") or None,
                            "geometry_type": _geometry_family(str(row.get("type") or "")),
                            "srid": srid if srid > 0 else None,
                        }
                    )

                missing_geom = [n for n, p in out.items() if not p["has_geometry"]]
                if missing_geom:
                    cur.execute(
                        """
                        SELECT table_name, column_name
                          FROM information_schema.columns
                         WHERE table_schema = %s
                           AND lower(table_name) = ANY(%s)
                           AND lower(column_name) IN ('the_geom', 'geom', 'wkb_geometry')
                        """,
                        (schema, missing_geom),
                    )
                    for row in cur.fetchall() or []:
                        t = str(row.get("table_name") or "").strip().lower()
                        if t not in out:
                            continue
                        col = str(row.get("column_name") or "")
                        out[t]["has_geometry"] = True
                        out[t]["geom_column"] = col or out[t].get("geom_column")
                        if not out[t].get("srid") and col:
                            try:
                                cur.execute(
                                    "SELECT Find_SRID(%s, %s, %s) AS srid",
                                    (schema, t, col),
                                )
                                found = cur.fetchone() or {}
                                srid = int(found.get("srid") or 0)
                                if srid > 0:
                                    out[t]["srid"] = srid
                            except Exception:
                                try:
                                    conn.rollback()
                                except Exception:
                                    pass

                cur.execute(
                    """
                    SELECT table_name
                      FROM information_schema.columns
                     WHERE table_schema = %s
                       AND lower(table_name) = ANY(%s)
                       AND lower(column_name) = 'gid'
                    """,
                    (schema, names),
                )
                for row in cur.fetchall() or []:
                    t = str(row.get("table_name") or "").strip().lower()
                    if t in out:
                        out[t]["has_gid"] = True
    except Exception:
        return out
    return out


def record_discovered(
    table: str,
    *,
    probe: Optional[Dict[str, Any]] = None,
    user_id: Optional[int] = None,
    source: str = "discovery",
) -> Optional[Dict[str, Any]]:
    """INGESTED → DETECTED (o INVALID). No avanza a READY: eso lo hace el wizard o el import SHP."""
    name = normalize_table(table)
    if not name:
        return None
    info = probe or {}
    state, err = evaluate_discovery(info)
    geom = str(info.get("geometry_type") or "").strip() or None
    common = dict(
        user_id=user_id,
        source=source,
        geometry_type=geom,
    )
    meta = {
        "event": "discovery",
        "srid": info.get("srid"),
        "geom_column": info.get("geom_column"),
    }
    set_state(name, "INGESTED", metadata_update=meta, **common)
    extra: Dict[str, Any] = {}
    if state == "INVALID":
        extra["error_message"] = err
    return set_state(name, state, metadata_update=meta, **common, **extra)


def discover_external_tables(
    table_names: Iterable[str],
    *,
    user_id: Optional[int] = None,
    source: str = "discovery",
    skip: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Registra tablas geo.* sin fila de lifecycle. No pisa estados de Studio/SHP."""
    skip_set = {normalize_table(s) for s in (skip or []) if normalize_table(s)}
    names = [
        normalize_table(t)
        for t in table_names
        if normalize_table(t) and normalize_table(t) not in skip_set
    ]
    unique = list(dict.fromkeys(names))
    if not unique:
        return {"created": 0, "skipped": 0, "invalid": 0, "results": []}
    existing = get_lifecycle_map(unique)
    pending = [n for n in unique if n not in existing]
    skipped = len(unique) - len(pending)
    if not pending:
        return {"created": 0, "skipped": skipped, "invalid": 0, "results": []}
    probes = probe_geo_tables(pending)
    results: List[Dict[str, Any]] = []
    invalid = 0
    for name in pending:
        row = record_discovered(
            name,
            probe=probes.get(name) or {},
            user_id=user_id,
            source=source,
        )
        state = str((row or {}).get("state") or "")
        if state == "INVALID":
            invalid += 1
        results.append(
            {
                "table": name,
                "state": state,
                "lifecycle": public_payload(row),
            }
        )
    return {
        "created": len(results),
        "skipped": skipped,
        "invalid": invalid,
        "results": results,
    }


def public_payload(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    state = str(row.get("state") or "").upper()
    return {
        "state": state,
        "label": ui_label(state),
        "group": ui_group(state),
        "layer_id": row.get("layer_id"),
        "source": row.get("source"),
        "filename": row.get("filename"),
        "feature_count": row.get("feature_count"),
        "geometry_type": row.get("geometry_type"),
        "error_message": row.get("error_message"),
        "previous_state": row.get("previous_state"),
        "updated_at": _ts(row.get("updated_at")),
        "created_at": _ts(row.get("created_at")),
    }


def _ts(value: Any) -> Optional[str]:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _safe_user_id(user_id: Optional[int]) -> Optional[int]:
    try:
        uid = int(user_id) if user_id is not None else None
    except (TypeError, ValueError):
        return None
    if uid is None or uid <= 0:
        return None
    return uid


def _fetch_row(cur: Any, table: str) -> Optional[Dict[str, Any]]:
    cur.execute(
        f"""
        SELECT table_name, state, layer_id, source, filename, feature_count,
               geometry_type, error_message, metadata, previous_state,
               created_at, updated_at, updated_by
          FROM {ADMIN_SCHEMA}.geo_layer_lifecycle
         WHERE table_name = %s
        """,
        (table,),
    )
    return cur.fetchone()


def get_lifecycle(table: str) -> Optional[Dict[str, Any]]:
    name = normalize_table(table)
    if not name:
        return None
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                return _fetch_row(cur, name)
    except Exception:
        return None


def get_lifecycle_map(tables: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    names = [normalize_table(t) for t in tables if normalize_table(t)]
    if not names:
        return {}
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT table_name, state, layer_id, source, filename, feature_count,
                           geometry_type, error_message, metadata, previous_state,
                           created_at, updated_at, updated_by
                      FROM {ADMIN_SCHEMA}.geo_layer_lifecycle
                     WHERE table_name = ANY(%s)
                    """,
                    (names,),
                )
                rows = cur.fetchall() or []
    except Exception:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        key = str(row.get("table_name") or "").lower()
        if key:
            out[key] = row
    return out


def set_state(
    table: str,
    state: str,
    *,
    user_id: Optional[int] = None,
    layer_id: Optional[str] = None,
    source: Optional[str] = None,
    filename: Optional[str] = None,
    feature_count: Optional[int] = None,
    geometry_type: Optional[str] = None,
    error_message: Optional[str] = None,
    metadata_update: Optional[Dict[str, Any]] = None,
    force: bool = False,
) -> Optional[Dict[str, Any]]:
    name = normalize_table(table)
    dest = (state or "").strip().upper()
    if not name or dest not in STATES:
        return None
    uid = _safe_user_id(user_id)
    meta_json = json.dumps(metadata_update or {})
    clear_error = dest in _CLEAR_ERROR_STATES and error_message is None

    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                current = _fetch_row(cur, name)
                from_state = str(current.get("state") or "").upper() if current else None
                if not force and not can_transition(from_state, dest):
                    return current
                err_val = None if clear_error else error_message
                try:
                    _upsert(
                        cur,
                        name,
                        dest,
                        uid=uid,
                        layer_id=layer_id,
                        source=source,
                        filename=filename,
                        feature_count=feature_count,
                        geometry_type=geometry_type,
                        error_message=err_val,
                        clear_error=clear_error,
                        meta_json=meta_json,
                    )
                except Exception:
                    conn.rollback()
                    _upsert(
                        cur,
                        name,
                        dest,
                        uid=None,
                        layer_id=layer_id,
                        source=source,
                        filename=filename,
                        feature_count=feature_count,
                        geometry_type=geometry_type,
                        error_message=err_val,
                        clear_error=clear_error,
                        meta_json=meta_json,
                    )
                return _fetch_row(cur, name)
    except Exception:
        return None


def _upsert(
    cur: Any,
    name: str,
    dest: str,
    *,
    uid: Optional[int],
    layer_id: Optional[str],
    source: Optional[str],
    filename: Optional[str],
    feature_count: Optional[int],
    geometry_type: Optional[str],
    error_message: Optional[str],
    clear_error: bool,
    meta_json: str,
) -> None:
    cur.execute(
        f"""
        INSERT INTO {ADMIN_SCHEMA}.geo_layer_lifecycle (
            table_name, state, layer_id, source, filename, feature_count,
            geometry_type, error_message, metadata, previous_state, updated_by
        ) VALUES (
            %s, %s, %s, %s, %s, %s,
            %s, %s, %s::jsonb, NULL, %s
        )
        ON CONFLICT (table_name) DO UPDATE SET
            previous_state = {ADMIN_SCHEMA}.geo_layer_lifecycle.state,
            state = EXCLUDED.state,
            layer_id = COALESCE(EXCLUDED.layer_id, {ADMIN_SCHEMA}.geo_layer_lifecycle.layer_id),
            source = COALESCE(EXCLUDED.source, {ADMIN_SCHEMA}.geo_layer_lifecycle.source),
            filename = COALESCE(EXCLUDED.filename, {ADMIN_SCHEMA}.geo_layer_lifecycle.filename),
            feature_count = COALESCE(EXCLUDED.feature_count, {ADMIN_SCHEMA}.geo_layer_lifecycle.feature_count),
            geometry_type = COALESCE(EXCLUDED.geometry_type, {ADMIN_SCHEMA}.geo_layer_lifecycle.geometry_type),
            error_message = CASE
                WHEN %s THEN NULL
                ELSE COALESCE(EXCLUDED.error_message, {ADMIN_SCHEMA}.geo_layer_lifecycle.error_message)
            END,
            metadata = COALESCE({ADMIN_SCHEMA}.geo_layer_lifecycle.metadata, '{{}}'::jsonb)
                       || COALESCE(EXCLUDED.metadata, '{{}}'::jsonb),
            updated_at = NOW(),
            updated_by = COALESCE(EXCLUDED.updated_by, {ADMIN_SCHEMA}.geo_layer_lifecycle.updated_by)
        """,
        (
            name,
            dest,
            layer_id,
            source,
            filename,
            feature_count,
            geometry_type,
            error_message,
            meta_json,
            uid,
            clear_error,
        ),
    )


def delete_lifecycle(table: str) -> None:
    name = normalize_table(table)
    if not name:
        return
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM {ADMIN_SCHEMA}.geo_layer_lifecycle WHERE table_name = %s",
                    (name,),
                )
    except Exception:
        return


def record_after_shp_import(
    table: str,
    *,
    user_id: Optional[int] = None,
    filename: str = "",
    feature_count: Optional[int] = None,
    geometry: str = "",
    source: str = "studio_shp",
) -> Optional[Dict[str, Any]]:
    """INGESTED → DETECTED → READY (o INVALID si no hay geometría)."""
    name = normalize_table(table)
    if not name:
        return None
    geom = (geometry or "").strip()
    common = dict(
        user_id=user_id,
        source=source,
        filename=(filename or "")[:500] or None,
        feature_count=feature_count,
        geometry_type=geom or None,
    )
    row = set_state(name, "INGESTED", metadata_update={"event": "shp_import"}, **common)
    for nxt in shp_advance_states(geom)[1:]:
        extra: Dict[str, Any] = {}
        if nxt == "INVALID":
            extra["error_message"] = "Sin geometría válida"
        row = set_state(name, nxt, metadata_update={"event": "shp_import"}, **common, **extra)
    return row


def record_configuring(
    table: str,
    *,
    user_id: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Wizard abrió la tabla (solo si aún no está publicada)."""
    current = get_lifecycle(table)
    state = str((current or {}).get("state") or "").upper()
    if state in ("PUBLISHED", "DISABLED", "PUBLISHING"):
        return current
    if state and not can_transition(state, "CONFIGURING"):
        return current
    return set_state(table, "CONFIGURING", user_id=user_id, metadata_update={"event": "wizard"})


def record_catalog_publishing(
    table: str,
    *,
    user_id: Optional[int] = None,
    layer_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    return set_state(
        table,
        "PUBLISHING",
        user_id=user_id,
        layer_id=layer_id,
        metadata_update={"event": "catalog_publish"},
    )


def record_catalog_published(
    table: str,
    *,
    user_id: Optional[int] = None,
    layer_id: Optional[str] = None,
    martin: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    meta: Dict[str, Any] = {"event": "catalog_published"}
    if martin:
        meta["in_martin"] = bool(martin.get("in_martin"))
        meta["pending_martin"] = bool(martin.get("pending_martin"))
    return set_state(
        table,
        "PUBLISHED",
        user_id=user_id,
        layer_id=layer_id,
        metadata_update=meta,
        force=True,
    )


def record_catalog_unpublished(
    table: str,
    *,
    user_id: Optional[int] = None,
    layer_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    return set_state(
        table,
        "UNPUBLISHED",
        user_id=user_id,
        layer_id=layer_id,
        metadata_update={"event": "catalog_unpublish"},
        force=True,
    )


def record_publish_error(
    table: str,
    *,
    user_id: Optional[int] = None,
    message: str = "",
) -> Optional[Dict[str, Any]]:
    return set_state(
        table,
        "PUBLISH_ERROR",
        user_id=user_id,
        error_message=(message or "")[:500] or None,
        metadata_update={"event": "publish_error"},
    )


def record_table_dropped(table: str) -> None:
    delete_lifecycle(table)


def attach_lifecycle(rows: List[Dict[str, Any]], *, table_key: str = "table") -> None:
    """Añade `lifecycle` a cada dict (mutación in-place)."""
    names = [str(r.get(table_key) or "") for r in rows]
    mapping = get_lifecycle_map(names)
    for row in rows:
        key = normalize_table(str(row.get(table_key) or ""))
        payload = public_payload(mapping.get(key))
        row["lifecycle"] = payload
