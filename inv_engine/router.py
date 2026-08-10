"""API REST de GroSIG INV Engine."""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from auth.deps import require_admin_user
from config_json_errors import ConfigJsonSyntaxError
from inv_engine.admin_service import (
    admin_meta,
    get_admin_catalog,
    list_c_inv_columns,
    save_admin_catalog,
)
from inv_engine.services import (
    health_payload,
    public_catalog_payload,
    query_inv_bbox,
)
from tables import SCHEMA

router = APIRouter(tags=["inv-engine"])


class CatalogBody(BaseModel):
    catalog: Dict[str, Any]


def _user_id(user: Dict[str, Any]) -> int:
    return int(user["id"])


@router.get("/inv/health")
@router.get("/api/inv/health")
def inv_health():
    return health_payload()


@router.get("/inv/catalog")
@router.get("/api/inv/catalog")
def inv_catalog_public():
    try:
        return public_catalog_payload()
    except FileNotFoundError as exc:
        raise HTTPException(
            503,
            detail={
                "ok": False,
                "error": "CATALOG_MISSING",
                "message": str(exc),
            },
        ) from exc
    except ConfigJsonSyntaxError as exc:
        raise HTTPException(
            503,
            detail={
                "ok": False,
                "error": "CONFIG_JSON_SYNTAX",
                "message": str(exc),
            },
        ) from exc
    except Exception as exc:
        raise HTTPException(
            500,
            detail={
                "ok": False,
                "error": "CATALOG_LOAD_FAILED",
                "message": str(exc),
            },
        ) from exc


@router.get("/inv/bbox")
@router.get("/api/inv/bbox")
@router.get("/api/inv_bbox.php")
def inv_bbox(
    cve_mun: str = Query(...),
    field: str = Query(...),
    xmin: float = Query(...),
    ymin: float = Query(...),
    xmax: float = Query(...),
    ymax: float = Query(...),
    mode: str = Query("point"),
):
    try:
        return query_inv_bbox(
            cve_mun=cve_mun,
            field=field,
            xmin=xmin,
            ymin=ymin,
            xmax=xmax,
            ymax=ymax,
            mode=mode,
        )
    except ValueError as exc:
        code = str(exc)
        if code == "FIELD_NOT_ALLOWED":
            raise HTTPException(
                400, detail={"ok": False, "error": "FIELD_NOT_ALLOWED"}
            ) from exc
        raise HTTPException(
            400, detail={"ok": False, "error": code, "message": code}
        ) from exc
    except Exception as exc:
        raise HTTPException(
            500,
            detail={
                "ok": False,
                "error": "INV_BBOX_FAILED",
                "message": str(exc),
            },
        ) from exc


@router.get("/api/inv/admin/meta")
def inv_admin_meta(_user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return admin_meta()
    except ConfigJsonSyntaxError as exc:
        raise HTTPException(
            503,
            detail={
                "ok": False,
                "error": "CONFIG_JSON_SYNTAX",
                "message": str(exc),
            },
        ) from exc
    except Exception as exc:
        raise HTTPException(
            500, detail={"ok": False, "message": str(exc)}
        ) from exc


@router.get("/api/inv/admin/catalog")
def inv_admin_catalog_get(_user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return get_admin_catalog()
    except Exception as exc:
        raise HTTPException(
            500, detail={"ok": False, "message": str(exc)}
        ) from exc


@router.put("/api/inv/admin/catalog")
def inv_admin_catalog_put(
    body: CatalogBody, user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        return save_admin_catalog(body.catalog, user_id=_user_id(user))
    except ValueError as exc:
        raise HTTPException(
            400, detail={"ok": False, "message": str(exc)}
        ) from exc
    except OSError as exc:
        raise HTTPException(
            500,
            detail={
                "ok": False,
                "error": "CATALOG_WRITE_FAILED",
                "message": f"No se pudo escribir catalog.json (¿volumen rw?): {exc}",
            },
        ) from exc


@router.get("/api/inv/admin/columns")
def inv_admin_columns(_user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        cols = list_c_inv_columns()
        return {
            "ok": True,
            "table": "c_inv",
            "schema": SCHEMA,
            "columns": cols,
        }
    except Exception as exc:
        raise HTTPException(
            500, detail={"ok": False, "message": str(exc)}
        ) from exc
