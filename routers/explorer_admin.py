"""API admin del catálogo Explorer (Explorer Studio)."""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth.deps import require_admin_user
from config_json_errors import ConfigJsonSyntaxError
from explorer_catalog_loader import (
    explorer_catalog_path,
    load_explorer_catalog_raw,
)
from explorer_catalog_validate import DEFAULT_EXPLORER_CATALOG
from explorer_catalog_writer import save_explorer_catalog

router = APIRouter(prefix="/api/explorer/admin", tags=["explorer-admin"])


class CatalogBody(BaseModel):
    catalog: Dict[str, Any]


@router.get("/meta")
def explorer_admin_meta(_user=Depends(require_admin_user)):
    try:
        path = explorer_catalog_path()
        return {
            "ok": True,
            "path": str(path),
            "defaults": DEFAULT_EXPLORER_CATALOG,
        }
    except FileNotFoundError as exc:
        raise HTTPException(
            404,
            detail={
                "ok": False,
                "error": "EXPLORER_MISSING",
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


@router.get("/catalog")
def explorer_admin_catalog_get(_user=Depends(require_admin_user)):
    try:
        return {
            "ok": True,
            "catalog": load_explorer_catalog_raw(),
            "defaults": DEFAULT_EXPLORER_CATALOG,
            "path": str(explorer_catalog_path()),
        }
    except Exception as exc:
        raise HTTPException(
            500, detail={"ok": False, "message": str(exc)}
        ) from exc


@router.put("/catalog")
def explorer_admin_catalog_put(
    body: CatalogBody, _user=Depends(require_admin_user)
):
    try:
        path = save_explorer_catalog(body.catalog)
        return {
            "ok": True,
            "path": str(path),
            "catalog": load_explorer_catalog_raw(),
        }
    except ValueError as exc:
        raise HTTPException(
            400,
            detail={"ok": False, "error": "VALIDATION", "message": str(exc)},
        ) from exc
    except OSError as exc:
        raise HTTPException(
            500,
            detail={
                "ok": False,
                "error": "WRITE_FAILED",
                "message": f"No se pudo escribir el catálogo: {exc}",
            },
        ) from exc
    except Exception as exc:
        raise HTTPException(
            500, detail={"ok": False, "message": str(exc)}
        ) from exc
