"""API admin del catálogo de temas (Theme Studio)."""

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, File, Form, UploadFile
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
from theme_portal_assets import (
    delete_asset,
    list_assets,
    load_portal_branding,
    save_asset_upload,
    save_portal_branding,
    slots_meta,
)

from theme_profiles import (
    apply_theme_profile,
    delete_theme_profile,
    list_theme_profiles,
    save_theme_profile,
)

router = APIRouter(prefix="/api/theme/admin", tags=["theme-admin"])


class CatalogBody(BaseModel):
    catalog: Dict[str, Any]


class ProfileBody(BaseModel):
    name: str
    overwrite: bool = False


def _user_label(user: Any) -> Optional[str]:
    for attr in ("username", "email", "sub", "id"):
        val = getattr(user, attr, None) or (user.get(attr) if isinstance(user, dict) else None)
        if val:
            return str(val)
    return None


@router.get("/health")
def theme_admin_health(_user=Depends(require_admin_user)):
    """Revisión técnica: fallback vs defaults, variables sin definir, colores fijos por tema."""
    from theme_css_audit import theme_health

    try:
        return theme_health(load_theme_schema_raw(), load_theme_defaults_raw())
    except Exception as exc:
        raise http_500(error="THEME_HEALTH_FAILED", log_exc=exc) from exc


@router.get("/profiles")
def theme_admin_profiles(_user=Depends(require_admin_user)):
    return list_theme_profiles()


@router.post("/profiles")
def theme_admin_profile_save(body: ProfileBody, user=Depends(require_admin_user)):
    try:
        return save_theme_profile(body.name, user=_user_label(user), overwrite=body.overwrite)
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except OSError as exc:
        raise http_write_failed(exc) from exc


@router.post("/profiles/{slug}/apply")
def theme_admin_profile_apply(slug: str, user=Depends(require_admin_user)):
    try:
        out = apply_theme_profile(slug, user=_user_label(user))
        return {**out, "catalog": load_theme_catalog_raw()}
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except OSError as exc:
        raise http_write_failed(exc) from exc


@router.delete("/profiles/{slug}")
def theme_admin_profile_delete(slug: str, _user=Depends(require_admin_user)):
    try:
        return delete_theme_profile(slug)
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc


class BrandingBody(BaseModel):
    branding: Dict[str, Any]


def _assets_snapshot() -> Dict[str, Any]:
    return {**list_assets(), "slots": slots_meta(), "branding": load_portal_branding()}


@router.get("/assets")
def theme_admin_assets(_user=Depends(require_admin_user)):
    try:
        return _assets_snapshot()
    except ConfigJsonSyntaxError as exc:
        raise http_error(503, str(exc), error="CONFIG_JSON_SYNTAX") from exc
    except Exception as exc:
        raise http_500(error="THEME_ASSETS_FAILED", log_exc=exc) from exc


@router.post("/assets")
async def theme_admin_asset_upload(
    file: UploadFile = File(...),
    overwrite: bool = Form(False),
    _user=Depends(require_admin_user),
):
    content = await file.read()
    try:
        save_asset_upload(file.filename or "imagen.png", content, overwrite=overwrite)
        return {**_assets_snapshot(), "uploaded": file.filename}
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except OSError as exc:
        raise http_write_failed(exc) from exc


@router.delete("/assets/{name}")
def theme_admin_asset_delete(name: str, _user=Depends(require_admin_user)):
    try:
        delete_asset(name)
        return _assets_snapshot()
    except FileNotFoundError as exc:
        raise http_error(404, f"Imagen no encontrada: {exc}", error="NOT_FOUND") from exc
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except OSError as exc:
        raise http_write_failed(exc) from exc


@router.put("/branding")
def theme_admin_branding_put(body: BrandingBody, _user=Depends(require_admin_user)):
    try:
        save_portal_branding(body.branding)
        return _assets_snapshot()
    except FileNotFoundError as exc:
        raise http_error(400, f"Imagen no encontrada: {exc}", error="VALIDATION") from exc
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except OSError as exc:
        raise http_write_failed(exc) from exc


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
