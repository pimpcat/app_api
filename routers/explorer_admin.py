"""API admin del catálogo Explorer (Explorer Studio)."""

from typing import Any, Dict

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from auth.deps import require_admin_user
from config_json_errors import ConfigJsonSyntaxError
from explorer_catalog_loader import (
    explorer_catalog_path,
    load_explorer_catalog_raw,
)
from explorer_catalog_validate import DEFAULT_EXPLORER_CATALOG
from explorer_catalog_writer import save_explorer_catalog
from http_errors import http_500, http_error, http_write_failed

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
        raise http_error(
            404, str(exc), error="EXPLORER_MISSING"
        ) from exc
    except ConfigJsonSyntaxError as exc:
        raise http_error(
            503, str(exc), error="CONFIG_JSON_SYNTAX"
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
        raise http_500(error="EXPLORER_LOAD_FAILED", log_exc=exc) from exc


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
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except OSError as exc:
        raise http_write_failed(exc) from exc
    except Exception as exc:
        raise http_500(error="EXPLORER_SAVE_FAILED", log_exc=exc) from exc
