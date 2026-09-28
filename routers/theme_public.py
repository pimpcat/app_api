"""API pública del catálogo de temas UI (portal)."""

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from config_json_errors import ConfigJsonSyntaxError
from theme_catalog_loader import load_theme_schema_raw, public_theme_payload
from theme_portal_assets import asset_file, public_branding_payload

router = APIRouter(tags=["theme"])


@router.get("/theme/branding")
@router.get("/api/theme/branding")
def theme_branding_public():
    """Imágenes del portal configuradas en Theme Studio (vacío = originales)."""
    try:
        return public_branding_payload()
    except ConfigJsonSyntaxError as exc:
        raise HTTPException(
            503,
            detail={"ok": False, "error": "CONFIG_JSON_SYNTAX", "message": str(exc)},
        ) from exc
    except Exception:
        return {"ok": True, "slots": {}}


@router.get("/theme/assets/{name}")
@router.get("/api/theme/assets/{name}")
def theme_asset_public(name: str):
    try:
        path, media = asset_file(name)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(404, detail={"ok": False, "error": "NOT_FOUND"}) from exc
    return FileResponse(
        path,
        media_type=media,
        headers={"Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/theme/catalog")
@router.get("/api/theme/catalog")
def theme_catalog_public():
    try:
        return public_theme_payload()
    except FileNotFoundError as exc:
        raise HTTPException(
            404,
            detail={"ok": False, "error": "THEME_CATALOG_MISSING", "message": str(exc)},
        ) from exc
    except ConfigJsonSyntaxError as exc:
        raise HTTPException(
            503,
            detail={"ok": False, "error": "CONFIG_JSON_SYNTAX", "message": str(exc)},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            500, detail={"ok": False, "message": str(exc)}
        ) from exc


@router.get("/theme/schema")
@router.get("/api/theme/schema")
def theme_schema_public():
    """Schema (whitelist) también público: Theme Studio y docs lo usan."""
    try:
        return {"ok": True, "schema": load_theme_schema_raw()}
    except FileNotFoundError as exc:
        raise HTTPException(
            404,
            detail={"ok": False, "error": "THEME_SCHEMA_MISSING", "message": str(exc)},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            500, detail={"ok": False, "message": str(exc)}
        ) from exc
