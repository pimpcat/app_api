"""Admin INV: columnas c_inv, GET/PUT catálogo."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Set

from database import get_geo_db
from inv_engine.catalog_loader import (
    assert_sql_ident,
    inv_catalog_path,
    load_inv_catalog_raw,
)
from inv_engine.catalog_writer import save_inv_catalog
from tables import GEO_SCHEMA

logger = logging.getLogger("inv_engine.admin_service")


def list_c_inv_columns() -> List[Dict[str, str]]:
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name, data_type
                  FROM information_schema.columns
                 WHERE table_schema = %s AND table_name = 'c_inv'
                 ORDER BY ordinal_position
                """,
                (GEO_SCHEMA,),
            )
            rows = cur.fetchall()
    return [
        {"name": r["column_name"], "data_type": r["data_type"]}
        for r in rows
        if r.get("column_name")
    ]


def admin_meta() -> Dict[str, Any]:
    cat = load_inv_catalog_raw()
    cols = list_c_inv_columns()
    return {
        "ok": True,
        "catalog_path": str(inv_catalog_path()),
        "table": "c_inv",
        "schema": GEO_SCHEMA,
        "columns": cols,
        "columns_count": len(cols),
        "groups_count": len(cat.get("groups") or []),
        "indicators_count": len(cat.get("indicators") or []),
        "menu": cat.get("menu") or {},
        "kinds": ["count", "percent", "grade", "entorno"],
        "renders": ["point", "polygon"],
    }


def get_admin_catalog() -> Dict[str, Any]:
    data = load_inv_catalog_raw()
    return {"ok": True, "catalog": data, "path": str(inv_catalog_path())}


def save_admin_catalog(
    catalog: Dict[str, Any], *, user_id: Optional[int] = None
) -> Dict[str, Any]:
    cols = list_c_inv_columns()
    names: Set[str] = {str(c["name"]).lower() for c in cols}
    if not names:
        raise ValueError(
            f"No se pudieron leer columnas de {GEO_SCHEMA}.c_inv; no se publica."
        )
    skip_geom = {"the_geom", "geom", "geometry", "gid", "ogc_fid"}
    for ind in catalog.get("indicators") or []:
        if not isinstance(ind, dict):
            continue
        field = str(ind.get("field") or "").strip().lower()
        if not field:
            raise ValueError("Indicador sin field")
        assert_sql_ident(field, label="field")
        if field in skip_geom:
            raise ValueError(f"Campo no usable como indicador: {field}")
        if field not in names:
            raise ValueError(
                f"Campo '{field}' no existe en {GEO_SCHEMA}.c_inv"
            )
        render = str(ind.get("render") or "point").lower()
        kind = str(ind.get("kind") or "count").lower()
        if render == "polygon" and kind != "entorno":
            raise ValueError(
                f"Indicador {ind.get('id')}: polygon solo con kind=entorno"
            )
    result = save_inv_catalog(catalog, user_id=user_id)
    # Catálogo ya persistido; Martin es best-effort (no reconcile_all).
    try:
        from amigo.martin.inv_tile_publication import (
            publish_inv_martin_after_catalog_save,
        )

        result["martin"] = publish_inv_martin_after_catalog_save()
    except Exception as exc:
        logger.exception("INV publish: gancho Martin")
        result["martin"] = {
            "ok": False,
            "status": "MARTIN_HOOK_FAILED",
            "error": str(exc)[:300],
            "needs_martin_reload": False,
            "needs_martin_thematic_restart": False,
        }
    return result
