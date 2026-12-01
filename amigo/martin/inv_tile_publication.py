"""Publicación MVT del Inventario de Viviendas (INV).

Genera dos vistas en ``tiles``:
- ``c_inv_point`` — ST_PointOnSurface + indicadores puntuales
- ``c_inv_polygon`` — polígono + códigos de entorno

Se invocan desde ``tile_publication.reconcile_all`` (IMPL + federadas) y
desde el gancho post-publish de INV Studio (instancia de sesión).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from psycopg import sql

from amigo.martin.publication_view_builder import (
    PUBLICATION_SCHEMA,
    _grant_select_on_view,
    drop_publication_view,
    ensure_publication_schema,
    psycopg_connect,
)
from amigo.martin.settings import admin_connect_kwargs

logger = logging.getLogger("amigo.martin.inv_tile_publication")

INV_POINT_RESOURCE = "c_inv_point"
INV_POLYGON_RESOURCE = "c_inv_polygon"
INV_SOURCE_TABLE = "c_inv"

INV_IDENTITY_FIELDS: Tuple[str, ...] = (
    "gid",
    "cvegeo",
    "cve_ent",
    "cve_mun",
    "ambito",
    "cve_mza",
)


def _inv_catalog_path(cve_ent: Optional[str] = None) -> Path:
    """Catálogo INV del paquete (cve_ent / sesión) con fallback global."""
    try:
        from catalog_session import resolve_catalog_path

        return Path(resolve_catalog_path("inv", cve_ent=cve_ent))
    except Exception:
        root = Path(__file__).resolve().parents[3]
        return root / "config" / "inv" / "catalog.json"


def load_inv_indicator_fields(
    *, cve_ent: Optional[str] = None
) -> Tuple[List[str], List[str]]:
    """Campos point / polygon habilitados desde el catálogo INV de la instancia."""
    path = _inv_catalog_path(cve_ent)
    point: List[str] = []
    poly: List[str] = []
    seen_p: Set[str] = set()
    seen_g: Set[str] = set()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("INV catalog no legible (%s): %s", path, exc)
        return point, poly
    for ind in raw.get("indicators") or []:
        if not isinstance(ind, dict) or ind.get("enabled") is False:
            continue
        field = str(ind.get("field") or ind.get("id") or "").strip().lower()
        if not field:
            continue
        render = str(ind.get("render") or "point").strip().lower()
        if render == "polygon":
            if field not in seen_g:
                seen_g.add(field)
                poly.append(field)
        else:
            if field not in seen_p:
                seen_p.add(field)
                point.append(field)
    return point, poly


def inv_published_resource_ids() -> Set[str]:
    return {INV_POINT_RESOURCE, INV_POLYGON_RESOURCE}


def inv_mvt_properties(
    resource_id: str, *, cve_ent: Optional[str] = None
) -> Dict[str, str]:
    point_fields, poly_fields = load_inv_indicator_fields(cve_ent=cve_ent)
    props: Dict[str, str] = {"gid": "int8"}
    for name in INV_IDENTITY_FIELDS:
        if name == "gid":
            continue
        props[name] = "string"
    if resource_id == INV_POINT_RESOURCE:
        for f in point_fields:
            props[f] = "string"
    elif resource_id == INV_POLYGON_RESOURCE:
        for f in poly_fields:
            props[f] = "string"
    return props


def _existing_columns(conn, schema: str, table: str) -> Set[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT lower(column_name) AS c
              FROM information_schema.columns
             WHERE table_schema = %s AND table_name = %s
            """,
            (schema, table),
        )
        return {(row[0] or "").lower() for row in cur.fetchall() if row and row[0]}


def _relation_exists(conn, schema: str, table: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT 1
              FROM information_schema.tables
             WHERE table_schema = %s AND table_name = %s
             LIMIT 1
            """,
            (schema, table),
        )
        return cur.fetchone() is not None


def _build_select_cols(
    existing: Set[str], fields: List[str]
) -> Tuple[List[sql.Composed], List[str]]:
    """Solo columnas que existen en geo.c_inv."""
    selects: List[sql.Composed] = []
    used: List[str] = []
    for name in fields:
        if name not in existing:
            continue
        selects.append(sql.SQL("{}").format(sql.Identifier(name)))
        used.append(name)
    return selects, used


def _create_inv_view(
    conn,
    *,
    resource_id: str,
    attr_fields: List[str],
    point_on_surface: bool,
) -> Dict[str, Any]:
    existing = _existing_columns(conn, "geo", INV_SOURCE_TABLE)
    if "the_geom" not in existing:
        return {
            "ok": False,
            "resource_id": resource_id,
            "errors": ["geo.c_inv sin the_geom"],
        }
    if "gid" not in existing:
        return {
            "ok": False,
            "resource_id": resource_id,
            "errors": ["geo.c_inv sin gid (requerido por auto_publish Martin)"],
        }

    identity = [f for f in INV_IDENTITY_FIELDS if f in existing]
    selects, used_attrs = _build_select_cols(existing, identity + attr_fields)
    if point_on_surface:
        selects.append(
            sql.SQL("ST_PointOnSurface({}) AS {}").format(
                sql.Identifier("the_geom"),
                sql.Identifier("the_geom"),
            )
        )
    else:
        selects.append(sql.SQL("{}").format(sql.Identifier("the_geom")))

    ensure_publication_schema(conn)
    drop_publication_view(conn, resource_id)
    query = sql.SQL(
        "CREATE VIEW {pub}.{res} AS SELECT {cols} FROM geo.{src} "
        "WHERE {geom} IS NOT NULL"
    ).format(
        pub=sql.Identifier(PUBLICATION_SCHEMA),
        res=sql.Identifier(resource_id),
        cols=sql.SQL(", ").join(selects),
        src=sql.Identifier(INV_SOURCE_TABLE),
        geom=sql.Identifier("the_geom"),
    )
    with conn.cursor() as cur:
        cur.execute(query)
    _grant_select_on_view(conn, resource_id)
    return {
        "ok": True,
        "resource_id": resource_id,
        "fields": used_attrs,
        "geometry": "point_on_surface" if point_on_surface else "polygon",
    }


def rebuild_inv_publication_views(
    *,
    connect_kwargs: Dict[str, Any] | None = None,
    cve_ent: Optional[str] = None,
) -> Dict[str, Any]:
    """Crea/recrea tiles.c_inv_point y tiles.c_inv_polygon.

    Si la BD no tiene ``geo.c_inv``, omite sin error (multi-instancia sin capa).
    """
    point_fields, poly_fields = load_inv_indicator_fields(cve_ent=cve_ent)
    kw = connect_kwargs or admin_connect_kwargs("impl")
    out: Dict[str, Any] = {
        "ok": True,
        "point_fields": point_fields,
        "polygon_fields": poly_fields,
        "views": [],
        "cve_ent": cve_ent,
    }
    try:
        with psycopg_connect(**kw) as conn:
            if not _relation_exists(conn, "geo", INV_SOURCE_TABLE):
                out["skipped"] = True
                out["reason"] = "no_c_inv"
                return out
            r_point = _create_inv_view(
                conn,
                resource_id=INV_POINT_RESOURCE,
                attr_fields=point_fields,
                point_on_surface=True,
            )
            r_poly = _create_inv_view(
                conn,
                resource_id=INV_POLYGON_RESOURCE,
                attr_fields=poly_fields,
                point_on_surface=False,
            )
            out["views"] = [r_point, r_poly]
            out["ok"] = bool(r_point.get("ok") and r_poly.get("ok"))
            if not out["ok"]:
                errs = []
                for r in out["views"]:
                    errs.extend(r.get("errors") or [])
                out["errors"] = errs
            conn.commit()
    except Exception as exc:
        logger.exception("rebuild INV publication views")
        return {
            "ok": False,
            "error": str(exc),
            "cve_ent": cve_ent,
            "point_fields": point_fields,
            "polygon_fields": poly_fields,
        }
    return out


def rebuild_inv_publication_views_all() -> Dict[str, Any]:
    """Rebuild INV en IMPL + cada instancia federada Martin (skip sin geo.c_inv)."""
    from amigo.martin.instances import (
        admin_connect_kwargs_for_instance_key,
        list_federated_martin_targets,
    )

    impl = rebuild_inv_publication_views()
    federated: List[Dict[str, Any]] = []
    for target in list_federated_martin_targets():
        ent = target.get("cve_ent") or ""
        key = target.get("connection_key") or ""
        meta = {
            k: target.get(k)
            for k in ("cve_ent", "connection_key", "database_name", "source_prefix")
        }
        try:
            fed_kw = admin_connect_kwargs_for_instance_key(key)
            if not fed_kw:
                federated.append(
                    {
                        **meta,
                        "ok": False,
                        "skipped": True,
                        "reason": "sin connect kwargs (¿misma BD que impl?)",
                    }
                )
                continue
            result = rebuild_inv_publication_views(
                connect_kwargs=fed_kw, cve_ent=ent
            )
            federated.append({**meta, **result})
        except Exception as exc:
            logger.warning("rebuild INV federated %s: %s", ent, exc)
            federated.append({**meta, "ok": False, "error": str(exc)[:300]})

    fed_fail = [
        f
        for f in federated
        if isinstance(f, dict) and f.get("ok") is False and not f.get("skipped")
    ]
    return {
        "ok": bool(impl.get("ok")) and not fed_fail,
        "impl": impl,
        "federated": federated,
        "federated_ok": sum(
            1 for f in federated if isinstance(f, dict) and f.get("ok") and not f.get("skipped")
        ),
        "federated_skipped": sum(
            1 for f in federated if isinstance(f, dict) and f.get("skipped")
        ),
        "federated_failed": len(fed_fail),
    }


def _session_inv_rebuild_kwargs() -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[str]]:
    """kwargs PG + cve_ent + connection_key de la sesión Studio (JWT)."""
    try:
        from amigo.martin.instances import admin_connect_kwargs_for_instance_key
        from amigo.session_instance import ent_from_connection_key, get_instance_key

        key = (get_instance_key() or "").strip()
    except Exception:
        return None, None, None
    if not key:
        return None, None, None
    try:
        kw = admin_connect_kwargs_for_instance_key(key)
        ent = ent_from_connection_key(key) or None
        return kw, ent, key
    except Exception:
        return None, None, key


def publish_inv_martin_after_catalog_save() -> Dict[str, Any]:
    """Gancho acotado post-publish INV Studio (no reconcile_all).

    Rebuild de la instancia de sesión (JWT) o IMPL; luego regen YAML temático.
    """
    from amigo.martin.control import apply_structural_restart, auto_restart_enabled
    from amigo.martin.publisher import regenerate_martin_config
    from amigo.martin.settings import publication_mode

    fed_kw, ent, conn_key = _session_inv_rebuild_kwargs()
    views = rebuild_inv_publication_views(
        connect_kwargs=fed_kw, cve_ent=ent
    )
    views["connection_key"] = conn_key
    if views.get("skipped"):
        # Catálogo guardado; instancia sin capa espacial INV.
        return {
            "ok": True,
            "status": "INV_SKIPPED_NO_LAYER",
            "views": views,
            "needs_martin_reload": False,
            "needs_martin_thematic_restart": False,
            "message": "Catálogo OK; geo.c_inv ausente en esta instancia (sin vistas MVT).",
        }
    if not views.get("ok"):
        return {
            "ok": False,
            "status": "INV_VIEWS_FAILED",
            "views": views,
            "error": (
                views.get("error")
                or "; ".join(views.get("errors") or [])
                or "rebuild views"
            )[:300],
            "needs_martin_reload": False,
            "needs_martin_thematic_restart": False,
        }

    try:
        meta = regenerate_martin_config(apply_grants=True)
    except Exception as exc:
        logger.exception("INV publish: regenerate_martin_config")
        return {
            "ok": False,
            "status": "MARTIN_CONFIG_ERROR",
            "views": views,
            "error": str(exc)[:300],
            "needs_martin_reload": False,
            "needs_martin_thematic_restart": False,
        }

    restart_info = None
    needs_restart = bool(meta.get("needs_martin_thematic_restart"))
    if needs_restart and auto_restart_enabled():
        restart_info = apply_structural_restart(meta)

    status = "ALREADY_RECONCILED" if meta.get("noop") else "RECONCILED"
    if needs_restart:
        thematic = ((restart_info or {}).get("thematic") or {})
        health = ((restart_info or {}).get("health") or {})
        if restart_info is None:
            status = "RESTART_REQUIRED"
        elif not thematic.get("ok"):
            status = "RESTART_REQUIRED"
        elif health and not health.get("ok"):
            status = "MARTIN_UNHEALTHY"

    needs_reload = (not needs_restart) and (
        publication_mode() == "tiles" or bool(meta.get("needs_martin_reload"))
    )

    return {
        "ok": True,
        "status": status,
        "views": views,
        "publication_mode": publication_mode(),
        "needs_martin_thematic_restart": needs_restart,
        "needs_martin_reload": needs_reload,
        "restart": restart_info,
        "bootstrap": {
            "status": meta.get("status"),
            "noop": meta.get("noop"),
            "needs_martin_reload": meta.get("needs_martin_reload"),
            "needs_martin_thematic_restart": needs_restart,
        },
    }
