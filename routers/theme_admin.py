"""API admin del catálogo de temas (Theme Studio)."""

from typing import Any, Dict

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from auth.deps import require_admin_user
from config_json_errors import ConfigJsonSyntaxError
from http_errors import http_500, http_error, http_write_failed
from theme_catalog_loader import (
    load_theme_catalog_raw,
    load_theme_defaults_raw,
    load_theme_schema_raw,
    theme_catalog_path,
)
from theme_catalog_writer import save_theme_catalog

router = APIRouter(prefix="/api/theme/admin", tags=["theme-admin"])


class CatalogBody(BaseModel):
    catalog: Dict[str, Any]


@router.get("/meta")
def theme_admin_meta(_user=Depends(require_admin_user)):
    try:
        path = theme_catalog_path()
        defaults = None
        try:
            defaults = load_theme_defaults_raw()
        except FileNotFoundError:
            defaults = None
        return {
            "ok": True,
            "path": str(path),
            "schema": load_theme_schema_raw(),
            "defaults": defaults,
        }
    except FileNotFoundError as exc:
        raise http_error(
            404, str(exc), error="THEME_MISSING"
        ) from exc
    except ConfigJsonSyntaxError as exc:
        raise http_error(
            503, str(exc), error="CONFIG_JSON_SYNTAX"
        ) from exc


@router.get("/catalog")
def theme_admin_catalog_get(_user=Depends(require_admin_user)):
    try:
        return {"ok": True, "catalog": load_theme_catalog_raw()}
    except Exception as exc:
        raise http_500(error="THEME_LOAD_FAILED", log_exc=exc) from exc


@router.put("/catalog")
def theme_admin_catalog_put(
    body: CatalogBody, _user=Depends(require_admin_user)
):
    try:
        path = save_theme_catalog(body.catalog)
        return {
            "ok": True,
            "path": str(path),
            "catalog": load_theme_catalog_raw(),
        }
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except OSError as exc:
        raise http_write_failed(exc) from exc
    except Exception as exc:
        raise http_500(error="THEME_SAVE_FAILED", log_exc=exc) from exc
