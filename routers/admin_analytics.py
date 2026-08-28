"""Analítica de uso para admin estatal (visor_admin) — scope = JWT cve_ent."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from auth.deps import require_admin_user

router = APIRouter(prefix="/api/admin/analytics", tags=["admin-analytics"])


def _parse_date(raw: Optional[str]):
    from datetime import date

    s = (raw or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def _session_cve_ent(user: Dict[str, Any]) -> str:
    ent = str(user.get("cve_ent") or "").strip().zfill(2)[-2:]
    if not ent or not ent.isdigit():
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": "NO_ENTITY_SCOPE",
                "message": (
                    "La sesión admin no tiene cve_ent. "
                    "Cierre sesión y entre eligiendo la entidad en el login."
                ),
            },
        )
    return ent


@router.get("/summary")
def admin_analytics_summary(
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """KPIs de uso de la entidad de la sesión (no acepta otra cve_ent)."""
    from amigo.telemetry_service import analytics_summary

    ent = _session_cve_ent(user)
    try:
        data = analytics_summary(
            date_from=_parse_date(from_date),
            date_to=_parse_date(to_date),
            cve_ent=ent,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "error": "TELEMETRY_UNAVAILABLE",
                "message": (
                    "No se pudo leer telemetria.* en CORE. "
                    "Ejecute sql/amigo/05_telemetria_core.sql. "
                    f"{exc}"
                )[:400],
            },
        ) from exc
    data["scope"] = {
        "type": "ENTIDAD",
        "cve_ent": ent,
        "instancia_clave": user.get("instancia_clave"),
        "entidad": user.get("entidad"),
    }
    return {"ok": True, **data}


@router.get("/export.xlsx")
def admin_analytics_export_xlsx(
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Response:
    """Export XLSX solo de la entidad de la sesión."""
    from amigo.telemetry_service import build_telemetry_xlsx

    ent = _session_cve_ent(user)
    try:
        filename, blob = build_telemetry_xlsx(
            date_from=_parse_date(from_date),
            date_to=_parse_date(to_date),
            cve_ent=ent,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "error": "TELEMETRY_EXPORT",
                "message": f"No se pudo exportar telemetría: {exc}"[:400],
            },
        ) from exc
    return Response(
        content=blob,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
