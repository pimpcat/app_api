"""Servicios públicos INV: health, catálogo, bbox manzana."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Set

from database import get_geo_db
from inv_engine import ENGINE_NAME, __version__
from inv_engine.catalog_loader import (
    assert_sql_ident,
    catalog_status,
    find_indicator_by_field,
    hover_property_fields,
    load_inv_catalog_raw,
    whitelist_fields,
)
from tables import GEO_SCHEMA
from utils import mun_where_sql as mws
from utils import norm_cve_mun, quote_ident


def health_payload() -> Dict[str, Any]:
    cat = catalog_status()
    columns_count: Optional[int] = None
    db_ok = False
    try:
        with get_geo_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) AS n
                      FROM information_schema.columns
                     WHERE table_schema = %s AND table_name = 'c_inv'
                    """,
                    (GEO_SCHEMA,),
                )
                row = cur.fetchone()
                columns_count = int((row or {}).get("n") or 0)
                db_ok = columns_count > 0
    except Exception:
        db_ok = False

    return {
        "engine": ENGINE_NAME,
        "version": __version__,
        "enabled": True,
        "capabilities": [
            "catalog",
            "bbox",
            "panel_groups",
            "hover_by_section",
            "admin_publish",
        ],
        "catalog_ok": bool(cat.get("ok")),
        "catalog": cat,
        "columns_count": columns_count,
        "c_inv_ok": db_ok,
    }


def public_catalog_payload() -> Dict[str, Any]:
    cat = load_inv_catalog_raw()
    return {
        "ok": True,
        "catalog": cat,
        "path": catalog_status().get("path"),
    }


def _existing_c_inv_columns() -> Set[str]:
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name
                  FROM information_schema.columns
                 WHERE table_schema = %s AND table_name = 'c_inv'
                """,
                (GEO_SCHEMA,),
            )
            rows = cur.fetchall()
    return {
        str(r["column_name"]).lower()
        for r in rows
        if r.get("column_name")
    }


def _clamp_inv_bbox_limit(mode_l: str, limit: Optional[int]) -> int:
    """Tope de features por request; el front envía un límite según zoom."""
    hard_max = 8000 if mode_l == "polygon" else 12000
    default = 2500 if mode_l == "polygon" else 4000
    try:
        n = int(limit) if limit is not None else default
    except (TypeError, ValueError):
        n = default
    return max(100, min(n, hard_max))


def query_inv_bbox(
    *,
    cve_mun: str,
    field: str,
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
    mode: str = "point",
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    catalog = load_inv_catalog_raw()
    allowed_point, allowed_poly = whitelist_fields(catalog)
    mode_l = (mode or "point").lower()
    field_l = (field or "").strip().lower()
    allowed = allowed_poly if mode_l == "polygon" else allowed_point
    if field_l not in allowed:
        raise ValueError("FIELD_NOT_ALLOWED")

    ind = find_indicator_by_field(field_l, catalog)
    if ind and ind.get("render") == "polygon" and mode_l != "polygon":
        raise ValueError("FIELD_NOT_ALLOWED")
    if ind and ind.get("render") != "polygon" and mode_l == "polygon":
        raise ValueError("FIELD_NOT_ALLOWED")

    assert_sql_ident(field_l, label="field")
    cve = norm_cve_mun(cve_mun)
    qf = quote_ident(field_l)
    where = mws("")
    row_limit = _clamp_inv_bbox_limit(mode_l, limit)

    hover_cols = hover_property_fields(field_l, catalog)
    # No duplicar el campo principal (ya va como val)
    extra = [c for c in hover_cols if c != field_l]
    # Validar que existan en BD (omitir desconocidas)
    try:
        existing = _existing_c_inv_columns()
    except Exception:
        existing = set()
    extra = [c for c in extra if c in existing or not existing]
    for c in extra:
        assert_sql_ident(c, label="hover_field")

    extra_sql = ""
    if extra:
        extra_sql = ", " + ", ".join(quote_ident(c) for c in extra)

    features: List[Dict[str, Any]] = []
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            # row_limit ya está clampado a int [100, hard_max]; se interpola a propósito
            # (algunos drivers no aceptan LIMIT parametrizado).
            if mode_l == "polygon":
                sql = f"""
                  SELECT ST_AsGeoJSON(ST_Transform(the_geom, 4326), 6) AS geom_json,
                         cvegeo, cve_mza, ambito, pobtot, pobfem, pobmas,
                         {qf} AS val{extra_sql}
                    FROM {GEO_SCHEMA}.c_inv
                   WHERE the_geom IS NOT NULL
                     AND the_geom && ST_MakeEnvelope(%(xmin)s, %(ymin)s, %(xmax)s, %(ymax)s, 900913)
                     AND {where}
                   LIMIT {row_limit}
                """
            else:
                sql = f"""
                  SELECT ST_X(ST_Transform(ST_PointOnSurface(the_geom), 4326)) AS lon,
                         ST_Y(ST_Transform(ST_PointOnSurface(the_geom), 4326)) AS lat,
                         cvegeo, cve_mza, ambito, pobtot, pobfem, pobmas,
                         {qf} AS val{extra_sql}
                    FROM {GEO_SCHEMA}.c_inv
                   WHERE the_geom IS NOT NULL
                     AND the_geom && ST_MakeEnvelope(%(xmin)s, %(ymin)s, %(xmax)s, %(ymax)s, 900913)
                     AND {where}
                   LIMIT {row_limit}
                """
            cur.execute(
                sql,
                {
                    "xmin": xmin,
                    "ymin": ymin,
                    "xmax": xmax,
                    "ymax": ymax,
                    "cve": cve,
                },
            )
            for row in cur.fetchall():
                props: Dict[str, Any] = {
                    "cvegeo": (row.get("cvegeo") or "").strip()
                    if isinstance(row.get("cvegeo"), str)
                    else (row.get("cvegeo") or ""),
                    "cve_mza": (row.get("cve_mza") or "").strip()
                    if isinstance(row.get("cve_mza"), str)
                    else (row.get("cve_mza") or ""),
                    "ambito": (row.get("ambito") or "").strip()
                    if isinstance(row.get("ambito"), str)
                    else (row.get("ambito") or ""),
                    "pobtot": row.get("pobtot"),
                    "pobfem": row.get("pobfem"),
                    "pobmas": row.get("pobmas"),
                    "value": row.get("val"),
                }
                for c in extra:
                    props[c] = row.get(c)
                if mode_l == "polygon":
                    gj = (row.get("geom_json") or "").strip()
                    if not gj:
                        continue
                    geom = json.loads(gj)
                    features.append(
                        {
                            "type": "Feature",
                            "geometry": geom,
                            "properties": props,
                        }
                    )
                else:
                    lon, lat = row.get("lon"), row.get("lat")
                    if lon is None or lat is None:
                        continue
                    features.append(
                        {
                            "type": "Feature",
                            "geometry": {
                                "type": "Point",
                                "coordinates": [float(lon), float(lat)],
                            },
                            "properties": props,
                        }
                    )

    return {
        "ok": True,
        "mode": mode_l,
        "field": field_l,
        "cve_mun": cve,
        "count": len(features),
        "limit": row_limit,
        "hover_fields": hover_cols,
        "featureCollection": {
            "type": "FeatureCollection",
            "features": features,
        },
    }
