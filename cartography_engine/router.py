"""API REST del Cartography Engine (sin lógica de dibujo)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from auth.deps import require_admin_user
from cartography_engine.models import (
    CartographyError,
    GenerateMapRequest,
    HealthResponse,
    QgisSymbolRequest,
)

router = APIRouter(tags=["cartography"])


@router.get("/cartography/health", response_model=HealthResponse)
@router.get("/api/cartography/health", response_model=HealthResponse)
def cartography_health():
    from cartography_engine.services import health_payload

    return health_payload()


@router.post("/cartography/generate")
@router.post("/api/cartography/generate")
def cartography_generate(body: GenerateMapRequest):
    try:
        from cartography_engine.services import generate_map

        payload, filename, media_type = generate_map(body)
    except CartographyError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "GENERATE_FAILED", "message": str(exc)},
        ) from exc

    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-GroSIG-Engine": "grosig-cartography",
            "X-GroSIG-Format": body.format,
        },
    )


@router.post("/cartography/symbols/from-qgis")
@router.post("/api/cartography/symbols/from-qgis")
def cartography_symbol_from_qgis(body: QgisSymbolRequest):
    """Importa un símbolo QGIS XML y lo convierte a GroSIG Symbol JSON."""
    try:
        from cartography_engine.qgis_parser import qgis_symbol_to_grosig

        symbol = qgis_symbol_to_grosig(body.xml)
        return {"ok": True, "symbol": symbol}
    except CartographyError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "QGIS_PARSE_FAILED", "message": str(exc)},
        ) from exc


class BrandingBody(BaseModel):
    brand_line: Optional[str] = Field(None, max_length=200)
    engine_line: Optional[str] = Field(None, max_length=200)
    logos: Optional[List[str]] = None
    fallback_labels: Optional[List[str]] = None
    advertencia: Optional[str] = Field(None, max_length=4000)
    fecha_actualizacion: Optional[str] = Field(None, max_length=120)


@router.get("/api/cartography/admin/branding")
@router.get("/cartography/admin/branding")
def cartography_admin_branding_get(_user=Depends(require_admin_user)):
    from cartography_engine.branding_admin import branding_admin_snapshot

    return branding_admin_snapshot()


@router.put("/api/cartography/admin/branding")
@router.put("/cartography/admin/branding")
def cartography_admin_branding_put(
    body: BrandingBody, _user=Depends(require_admin_user)
):
    from cartography_engine.branding_admin import save_branding_admin

    try:
        payload: Dict[str, Any] = {
            k: v for k, v in body.model_dump().items() if v is not None
        }
        return save_branding_admin(payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "VALIDATION", "message": str(exc)},
        ) from exc


@router.post("/api/cartography/admin/logos")
@router.post("/cartography/admin/logos")
async def cartography_admin_logo_upload(
    file: UploadFile = File(...),
    _user=Depends(require_admin_user),
):
    from cartography_engine.branding_admin import save_logo_upload

    try:
        content = await file.read()
        return save_logo_upload(file.filename or "logo.png", content)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "VALIDATION", "message": str(exc)},
        ) from exc
