"""API admin del catálogo Explorer (Explorer Studio)."""

import re
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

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


class HomeViewComputeBody(BaseModel):
    scope: str = Field(..., pattern="^(entidad|pais)$")
    cve_ent: Optional[str] = Field(None, max_length=2)


def _session_cve_ent(explicit: Optional[str]) -> str:
    """Entidad para «Calcular del estado»: la indicada, la de la instancia del Studio o la del despliegue."""
    raw = re.sub(r"\D", "", explicit or "")
    if not raw:
        from catalog_session import package_meta_for_request

        meta = package_meta_for_request() or {}
        raw = re.sub(r"\D", "", str(meta.get("cve_ent") or ""))
    if not raw:
        from amigo.settings import get_amigo_settings

        raw = re.sub(r"\D", "", str(get_amigo_settings().get("default_ent") or ""))
    return raw.zfill(2)[-2:] if raw else ""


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


@router.post("/home-view/compute")
def explorer_admin_home_view_compute(
    body: HomeViewComputeBody, _user=Depends(require_admin_user)
):
    from amigo.core_repository import CoreRepository

    try:
        repo = CoreRepository()
        if body.scope == "pais":
            bbox, ent = repo.country_bbox(), ""
        else:
            ent = _session_cve_ent(body.cve_ent)
            if not ent:
                raise http_error(400, "No se pudo determinar la entidad de esta instancia", error="NO_ENTITY")
            bbox = repo.entity_bbox(ent)
    except HTTPException:
        raise
    except Exception as exc:
        raise http_500(error="HOME_VIEW_COMPUTE_FAILED", log_exc=exc) from exc
    if not bbox:
        raise http_error(404, "Sin geometría para calcular el recuadro", error="NOT_FOUND")
    bounds = [round(float(bbox[k]), 6) for k in ("west", "south", "east", "north")]
    return {"ok": True, "scope": body.scope, "cve_ent": ent, "bounds": bounds}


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
