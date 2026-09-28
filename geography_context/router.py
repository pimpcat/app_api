"""API REST de GroSIG Geography Context."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from auth.deps import require_admin_user
from config_json_errors import ConfigJsonSyntaxError
from geography_context.admin_service import (
    admin_meta,
    get_admin_catalog,
    list_table_columns,
    save_admin_catalog,
)
from geography_context.services import (
    get_contexto_all,
    get_contexto_row,
    health_payload,
    public_catalog_payload,
    resolve_contexto_ent,
)
from http_errors import http_500, http_error, http_write_failed
from tables import GEO_SCHEMA

router = APIRouter(tags=["geography-context"])


class CatalogBody(BaseModel):
    catalog: Dict[str, Any]


def _user_id(user: Dict[str, Any]) -> int:
    return int(user["id"])


@router.get("/geography-context/health")
@router.get("/api/geography-context/health")
def geography_health():
    return health_payload()


@router.get("/geography-context/catalog")
@router.get("/api/geography-context/catalog")
def geography_catalog_public(cve_ent: Optional[str] = Query(None)):
    try:
        return public_catalog_payload(cve_ent=cve_ent)
    except FileNotFoundError as exc:
        raise http_error(503, str(exc), error="CATALOG_MISSING") from exc
    except ConfigJsonSyntaxError as exc:
        raise http_error(503, str(exc), error="CONFIG_JSON_SYNTAX") from exc
    except Exception as exc:
        raise http_500(error="CATALOG_LOAD_FAILED", log_exc=exc) from exc


@router.get("/geography-context/contexto")
@router.get("/api/geography-context/contexto")
def geography_contexto(
    cve_mun: str = Query(...),
    cve_ent: Optional[str] = Query(None),
):
    ent = resolve_contexto_ent(cve_ent)
    row = get_contexto_row(cve_mun, cve_ent)
    return {"ok": True, "row": row, "cve_ent": ent}


@router.get("/geography-context/contexto/all")
@router.get("/api/geography-context/contexto/all")
def geography_contexto_all(cve_ent: Optional[str] = Query(None)):
    ent = resolve_contexto_ent(cve_ent)
    return {"ok": True, "rows": get_contexto_all(cve_ent), "cve_ent": ent}


@router.get("/api/geography-context/admin/meta")
def geography_admin_meta(_user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return admin_meta()
    except ConfigJsonSyntaxError as exc:
        raise http_error(503, str(exc), error="CONFIG_JSON_SYNTAX") from exc
    except Exception as exc:
        raise http_500(error="GEO_META_FAILED", log_exc=exc) from exc


@router.get("/api/geography-context/admin/catalog")
def geography_admin_catalog_get(_user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return get_admin_catalog()
    except Exception as exc:
        raise http_500(error="GEO_LOAD_FAILED", log_exc=exc) from exc


@router.put("/api/geography-context/admin/catalog")
def geography_admin_catalog_put(
    body: CatalogBody, user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        return save_admin_catalog(body.catalog, user_id=_user_id(user))
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except OSError as exc:
        raise http_write_failed(exc) from exc


@router.get("/api/geography-context/admin/tables/{table_name}/columns")
def geography_admin_table_columns(
    table_name: str, _user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        cols = list_table_columns(table_name)
        return {"ok": True, "table": table_name, "schema": GEO_SCHEMA, "columns": cols}
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except Exception as exc:
        raise http_500(error="GEO_COLUMNS_FAILED", log_exc=exc) from exc
