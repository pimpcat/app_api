"""Mapas base del portal: lista pública, proxy de teselas y administración (Visor Studio)."""

from __future__ import annotations

import urllib.error
from typing import Any, Dict

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import BaseModel, Field

import visor_basemaps as svc
from auth.deps import require_admin_user
from http_errors import http_500, http_error, http_write_failed

router = APIRouter(tags=["visor-basemaps"])


class CatalogBody(BaseModel):
    catalog: Dict[str, Any]


class PreviewBody(BaseModel):
    basemap: Dict[str, Any]


class CapabilitiesBody(BaseModel):
    service: str = Field(..., max_length=10)
    url: str = Field(..., max_length=svc.MAX_URL)


@router.get("/api/visor/basemaps")
def basemaps_public():
    try:
        return svc.public_catalog()
    except Exception as exc:
        raise http_500(error="BASEMAPS_LOAD_FAILED", log_exc=exc) from exc


@router.get("/api/visor/basemaps/{basemap_id}/tile/{z}/{x}/{y}")
def basemap_proxy_tile(
    basemap_id: str = Path(..., max_length=40),
    z: int = Path(..., ge=0, le=24),
    x: int = Path(..., ge=0),
    y: int = Path(..., ge=0),
):
    try:
        data, mime = svc.fetch_proxy_tile(basemap_id.lower(), z, x, y)
    except LookupError:
        raise http_error(404, "Mapa base sin proxy o tesela fuera de rango", error="NOT_FOUND")
    except urllib.error.HTTPError as exc:
        raise http_error(502, f"Origen respondió HTTP {exc.code}", error="UPSTREAM_HTTP")
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        raise http_error(502, str(exc)[:200] or "Origen no disponible", error="UPSTREAM_FAILED")
    return Response(content=data, media_type=mime, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/api/visor/admin/basemaps")
def basemaps_admin_state(_user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return svc.admin_state()
    except Exception as exc:
        raise http_500(error="BASEMAPS_LOAD_FAILED", log_exc=exc) from exc


@router.put("/api/visor/admin/basemaps")
def basemaps_admin_save(body: CatalogBody, user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return svc.save_catalog(body.catalog, user_id=int(user["id"]))
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except OSError as exc:
        raise http_write_failed(exc) from exc


@router.post("/api/visor/admin/basemaps/preview")
def basemaps_admin_preview(body: PreviewBody, _user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return svc.preview_source(body.basemap)
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc


@router.post("/api/visor/admin/basemaps/check")
def basemaps_admin_check(
    body: PreviewBody, request: Request, _user: Dict[str, Any] = Depends(require_admin_user)
):
    origin = (request.headers.get("origin") or str(request.base_url)).rstrip("/")
    try:
        return svc.check_source(body.basemap, origin=origin)
    except Exception as exc:
        raise http_500(error="BASEMAP_CHECK_FAILED", log_exc=exc) from exc


@router.post("/api/visor/admin/basemaps/capabilities")
def basemaps_admin_capabilities(
    body: CapabilitiesBody, _user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        return svc.read_capabilities(body.service, body.url)
    except ValueError as exc:
        raise http_error(400, str(exc), error="CAPABILITIES") from exc
    except Exception as exc:
        raise http_500(error="CAPABILITIES_FAILED", log_exc=exc) from exc


@router.post("/api/visor/admin/basemaps/restore-previous")
def basemaps_admin_restore(user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return svc.restore_previous(user_id=int(user["id"]))
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except OSError as exc:
        raise http_write_failed(exc) from exc
