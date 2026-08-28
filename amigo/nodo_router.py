"""API SuperAdmin — federación de instancias (sin secretos al front)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from amigo.nodo_auth import require_superadmin, touch_nodo_last_login, verify_nodo_password
from amigo.nodo_provision import (
    ProvisionError,
    list_entidades_wizard,
    list_instancias,
    provision_instance,
    set_instancia_estado,
)
from auth.jwt_tokens import create_access_token
from auth.rate_limit import enforce_admin_login_rate_limit

router = APIRouter(tags=["amigo-nodo"])


class NodoLoginBody(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=4, max_length=128)


class ProvisionBody(BaseModel):
    cve_ent: str
    clave: str
    nombre: str = ""
    database_name: str
    connection_key: str
    modo: str = "FEDERADA"
    admin_username: str
    admin_password: str
    admin_display_name: str = ""


class EstadoBody(BaseModel):
    estado: str


def _http_provision(exc: ProvisionError) -> HTTPException:
    status = 409 if exc.code in ("DUPLICATE", "DB_EXISTS") else 400
    if exc.code == "NOT_FOUND":
        status = 404
    return HTTPException(
        status_code=status,
        detail={"ok": False, "error": exc.code, "message": exc.message},
    )


@router.post("/api/amigo/nodo/login")
def nodo_login(body: NodoLoginBody, request: Request) -> dict[str, Any]:
    enforce_admin_login_rate_limit(request)
    try:
        user = verify_nodo_password(body.username, body.password)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "error": "NODO_ADMIN_TABLE",
                "message": (
                    "No se pudo leer sistema.nodo_admin. "
                    "Ejecute sql/amigo/04_nodo_superadmin_core.sql en AMIGO-00-CORE. "
                    f"{exc}"
                )[:400],
            },
        ) from exc
    if not user:
        raise HTTPException(
            status_code=401,
            detail={"ok": False, "error": "INVALID_CREDENTIALS", "message": "Usuario o contraseña incorrectos"},
        )
    touch_nodo_last_login(int(user["id"]))
    token = create_access_token({"sub": int(user["id"]), "role": "superadmin", "scope": "nodo"})
    return {
        "ok": True,
        "token": token,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "display_name": user.get("display_name") or user["username"],
            "role": "superadmin",
        },
    }


@router.get("/api/amigo/nodo/me")
def nodo_me(user: dict[str, Any] = Depends(require_superadmin)) -> dict[str, Any]:
    return {
        "ok": True,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "display_name": user.get("display_name") or user["username"],
            "role": "superadmin",
        },
    }


@router.get("/api/amigo/nodo/entidades")
def nodo_entidades(_user: dict[str, Any] = Depends(require_superadmin)) -> dict[str, Any]:
    return {"ok": True, "entidades": list_entidades_wizard()}


@router.get("/api/amigo/nodo/instancias")
def nodo_instancias(_user: dict[str, Any] = Depends(require_superadmin)) -> dict[str, Any]:
    rows = list_instancias()
    public = [
        {
            "instancia_id": r.get("instancia_id"),
            "cve_ent": r.get("cve_ent"),
            "clave": r.get("clave"),
            "nombre": r.get("nombre"),
            "database_name": r.get("database_name"),
            "connection_key": r.get("connection_key"),
            "modo": r.get("modo"),
            "estado": r.get("estado"),
            "activa": r.get("activa"),
            "provision_status": r.get("provision_status"),
            "last_error": r.get("last_error"),
            "provisioned_at": str(r.get("provisioned_at") or ""),
        }
        for r in rows
    ]
    return {"ok": True, "instancias": public}


@router.post("/api/amigo/nodo/instancias")
def nodo_crear_instancia(
    body: ProvisionBody,
    user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    try:
        return provision_instance(body.model_dump(), admin_id=int(user["id"]))
    except ProvisionError as exc:
        raise _http_provision(exc) from exc


@router.patch("/api/amigo/nodo/instancias/{cve_ent}/estado")
def nodo_estado(
    cve_ent: str,
    body: EstadoBody,
    _user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    try:
        row = set_instancia_estado(cve_ent, body.estado)
    except ProvisionError as exc:
        raise _http_provision(exc) from exc
    return {"ok": True, "instancia": row}


@router.get("/api/amigo/nodo/instancias/{cve_ent}/kit-xlsx")
def nodo_kit_xlsx(
    cve_ent: str,
    _user: dict[str, Any] = Depends(require_superadmin),
) -> Response:
    """Libro de captura (marco CORE + contrato de indicadores). Sin valores de GRO."""
    from amigo.nodo_kit_xlsx import build_instance_kit_xlsx

    try:
        filename, blob = build_instance_kit_xlsx(cve_ent)
    except ProvisionError as exc:
        raise _http_provision(exc) from exc
    return Response(
        content=blob,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


def _parse_analytics_date(raw: str | None):
    from datetime import date

    s = (raw or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


@router.get("/api/amigo/nodo/analytics/summary")
def nodo_analytics_summary(
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    cve_ent: str = "",
    _user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    """KPIs de uso (telemetria en CORE). Solo SuperAdmin."""
    from amigo.telemetry_service import analytics_summary

    try:
        data = analytics_summary(
            date_from=_parse_analytics_date(from_date),
            date_to=_parse_analytics_date(to_date),
            cve_ent=cve_ent,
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
    return {"ok": True, **data}


@router.get("/api/amigo/nodo/analytics/export.xlsx")
def nodo_analytics_export_xlsx(
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    cve_ent: str = "",
    _user: dict[str, Any] = Depends(require_superadmin),
) -> Response:
    """Exportación detallada de telemetría (Resumen + Eventos + Tops)."""
    from amigo.telemetry_service import build_telemetry_xlsx

    try:
        filename, blob = build_telemetry_xlsx(
            date_from=_parse_analytics_date(from_date),
            date_to=_parse_analytics_date(to_date),
            cve_ent=cve_ent,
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


class AggregateBody(BaseModel):
    """Recalcular resumen_diario. Sin fechas → ayer UTC. Con from/to → rango inclusive."""

    date_from: str | None = Field(None, alias="from")
    date_to: str | None = Field(None, alias="to")

    model_config = {"populate_by_name": True}


@router.post("/api/amigo/nodo/analytics/aggregate")
def nodo_analytics_aggregate(
    body: AggregateBody = AggregateBody(),
    date_q: str | None = Query(None, alias="date"),
    _user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    """T5: recalcula telemetria.resumen_diario (idempotente). Solo SuperAdmin."""
    from datetime import date, datetime, timedelta, timezone

    from amigo.telemetry_aggregate import rebuild_resumen_diario, rebuild_resumen_rango

    d_from = _parse_analytics_date(body.date_from) or _parse_analytics_date(date_q)
    d_to = _parse_analytics_date(body.date_to) or d_from
    if d_from is None:
        d_from = datetime.now(timezone.utc).date() - timedelta(days=1)
        d_to = d_from
    assert isinstance(d_from, date)
    if d_to is None:
        d_to = d_from
    try:
        if d_from == d_to:
            return rebuild_resumen_diario(d_from)
        return rebuild_resumen_rango(d_from, d_to)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "error": "TELEMETRY_AGGREGATE",
                "message": (
                    "No se pudo agregar resumen_diario. "
                    "Ejecute sql/amigo/06_telemetria_resumen_diario.sql. "
                    f"{exc}"
                )[:400],
            },
        ) from exc


@router.post("/api/amigo/nodo/analytics/retention")
def nodo_analytics_retention(
    dry_run: bool = Query(
        True,
        description="true = solo cuenta; false = ejecuta purge (asegura resumen antes)",
    ),
    _user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    """T9: retención telemetría. Default dry_run=true (seguro). Solo SuperAdmin."""
    from amigo.telemetry_retention import run_retention

    try:
        return run_retention(dry_run=dry_run)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "error": "TELEMETRY_RETENTION",
                "message": f"No se pudo ejecutar retención: {exc}"[:400],
            },
        ) from exc
