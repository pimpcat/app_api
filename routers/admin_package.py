"""Admin: paquete P4 de la instancia (seed / clear kit GRO)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from amigo.login_instancias import resolve_login_instance
from amigo.nodo_provision import ProvisionError
from amigo.package_seed_gro import (
    SEED_DOMAINS,
    clear_gro_kit,
    package_kit_status,
    seed_package_from_gro,
)
from auth.deps import require_admin_user
from fastapi.responses import Response

router = APIRouter(prefix="/api/admin/package", tags=["admin-package"])


class GroKitDomainsBody(BaseModel):
    domains: Optional[List[str]] = Field(
        default=None,
        description="Dominios a sembrar o restaurar; omitir = todos",
    )


def _ident_from_user(user: Dict[str, Any]) -> dict[str, str]:
    cve_ent = str(user.get("cve_ent") or "").strip()
    if not cve_ent:
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": "NO_ENT",
                "message": "Sesión sin cve_ent; vuelva a iniciar sesión eligiendo entidad.",
            },
        )
    try:
        inst = resolve_login_instance(cve_ent)
    except ProvisionError as exc:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc
    if inst["connection_key"] in ("amigo_12_gro", ""):
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": "IS_GRO",
                "message": "Guerrero ya usa los catálogos globales del nodo; no requiere kit.",
            },
        )
    return {
        "connection_key": inst["connection_key"],
        "cve_ent": inst["cve_ent"],
        "clave": inst.get("instancia_clave") or inst.get("clave") or "",
        "instancia_clave": inst.get("instancia_clave") or "",
    }


def _validate_domains(domains: Optional[List[str]]) -> None:
    if domains is None:
        return
    bad = [d for d in domains if str(d).strip().lower() not in SEED_DOMAINS]
    if bad:
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": "INVALID_DOMAINS",
                "message": f"Dominios no válidos: {', '.join(bad)}",
                "allowed": list(SEED_DOMAINS),
            },
        )


@router.get("/kit-status")
def admin_package_kit_status(
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Estado del kit GRO por catálogo (para UI de selección)."""
    from amigo.kit_upload_guide import upload_guide_status

    ident = _ident_from_user(user)
    return {
        "ok": True,
        **package_kit_status(ident),
        "upload_guide": upload_guide_status(ident),
    }


@router.get("/kit-upload-guide")
def admin_download_kit_upload_guide(
    user: Dict[str, Any] = Depends(require_admin_user),
):
    """Excel: capas del kit visor, geometría del shape y nombre de tabla para Visor Studio."""
    from amigo.kit_upload_guide import build_visor_upload_guide_xlsx

    ident = _ident_from_user(user)
    try:
        filename, body = build_visor_upload_guide_xlsx(ident)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "ok": False,
                "error": "NO_VISOR_CATALOG",
                "message": "No hay catálogo visor en el paquete de la instancia.",
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "GUIDE_FAILED", "message": str(exc)},
        ) from exc
    return Response(
        content=body,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/seed-from-gro")
def admin_seed_package_from_gro(
    body: GroKitDomainsBody = GroKitDomainsBody(),
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Copia catálogos globales (kit GRO) al paquete de la instancia de la sesión."""
    _validate_domains(body.domains)
    ident = _ident_from_user(user)
    out = seed_package_from_gro(ident, domains=body.domains, overwrite=True)
    if not out.get("written_domains"):
        raise HTTPException(
            status_code=500,
            detail={
                "ok": False,
                "error": "SEED_FAILED",
                "message": "No se pudo copiar ningún catálogo",
                "errors": out.get("errors"),
            },
        )
    return {"ok": True, **out}


@router.post("/clear-gro-kit")
def admin_clear_gro_kit(
    body: GroKitDomainsBody = GroKitDomainsBody(),
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Restaura plantillas vacías (quita kit GRO) en los catálogos seleccionados."""
    _validate_domains(body.domains)
    ident = _ident_from_user(user)
    out = clear_gro_kit(ident, domains=body.domains)
    if not out.get("cleared_domains"):
        raise HTTPException(
            status_code=500,
            detail={
                "ok": False,
                "error": "CLEAR_FAILED",
                "message": "No se pudo restaurar ningún catálogo",
                "errors": out.get("errors"),
            },
        )
    return {"ok": True, **out}
