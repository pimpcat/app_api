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
    repair_instance_privileges,
    save_seed_status,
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
    # Opcional: si se omiten, se derivan de (cve_ent, clave). Si se envían, deben coincidir.
    database_name: str = ""
    connection_key: str = ""
    modo: str = "FEDERADA"
    # Solo para claves históricas distintas a la oficial de la entidad; queda en nodo_audit.
    allow_custom_clave: bool = False
    admin_username: str
    admin_password: str
    admin_display_name: str = ""
    seed_watchers: bool = True
    seed_kit_base: bool = True
    # true = un fallo de siembra aborta el alta (queda last_error visible); false = se reporta.
    strict_seed: bool = False


class EstadoBody(BaseModel):
    estado: str


class DecommissionBody(BaseModel):
    # Nombre exacto de la BD (p. ej. AMIGO-15-MEX): doble confirmación.
    confirm: str
    force: bool = False
    # Respaldo pg_dump antes del DROP (default sí).
    backup: bool = True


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
            "is_impl": _is_impl_instance(r),
            "provision_status": r.get("provision_status"),
            "last_error": r.get("last_error"),
            "provisioned_at": str(r.get("provisioned_at") or ""),
            "watchers_seeded_at": str(r.get("watchers_seeded_at") or ""),
            "watchers_seeded_count": r.get("watchers_seeded_count"),
            "watchers_seed_error": r.get("watchers_seed_error"),
            "kit_base_seeded_at": str(r.get("kit_base_seeded_at") or ""),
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


@router.post("/api/amigo/nodo/instancias/{cve_ent}/repair")
def nodo_repair(
    cve_ent: str,
    _user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    """Reaplica schema tiles + GRANT grosig_martin, regen YAML federado y restart temático. No DROP."""
    try:
        return repair_instance_privileges(cve_ent)
    except ProvisionError as exc:
        raise _http_provision(exc) from exc


@router.get("/api/amigo/nodo/instancias/{cve_ent}/decommission")
def nodo_decommission_inventory(
    cve_ent: str,
    _user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    """Inventario previo a la baja: BD, paquete, staging, historial y bloqueos. No borra."""
    from amigo.nodo_decommission import inventory

    try:
        return {"ok": True, "inventory": inventory(cve_ent)}
    except ProvisionError as exc:
        raise _http_provision(exc) from exc


@router.post("/api/amigo/nodo/instancias/{cve_ent}/decommission")
def nodo_decommission(
    cve_ent: str,
    body: DecommissionBody,
    user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    """Baja completa: respaldo, DROP de la BD, fila CORE, paquete, staging e historial."""
    from amigo.nodo_decommission import decommission_instance

    try:
        return decommission_instance(
            cve_ent,
            confirm=body.confirm,
            force=body.force,
            backup_database=body.backup,
            admin_id=int(user["id"]),
        )
    except ProvisionError as exc:
        raise _http_provision(exc) from exc


def _is_impl_instance(inst: dict[str, Any]) -> bool:
    """La impl (BD de AMIGO_IMPL_*) es la dueña de los catálogos globales."""
    from amigo.martin.instances import impl_database_name

    impl_db = impl_database_name()
    db = str(inst.get("database_name") or "")
    if impl_db and db:
        return db == impl_db
    try:
        from amigo.territory_resolver import normalize_cve_ent

        return str(inst.get("cve_ent") or "") == str(normalize_cve_ent(None) or "").zfill(2)
    except Exception:
        return False


def _nodo_ident_for_ent(cve_ent: str, *, allow_impl: bool = False) -> dict[str, str]:
    """Identidad de una instancia existente. ``allow_impl`` admite también la principal (GRO)."""
    from amigo.login_instancias import resolve_login_instance

    ent = str(cve_ent or "").strip().zfill(2)[-2:]
    try:
        inst = resolve_login_instance(ent)
    except ProvisionError as exc:
        raise _http_provision(exc) from exc
    if not inst["connection_key"] or (_is_impl_instance(inst) and not allow_impl):
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": "IS_GRO",
                "message": "La instancia principal del nodo ya usa los catálogos globales.",
            },
        )
    return {
        "connection_key": inst["connection_key"],
        "cve_ent": inst["cve_ent"],
        "clave": inst.get("instancia_clave") or "",
        "instancia_clave": inst.get("instancia_clave") or "",
    }


class GroKitDomainsBody(BaseModel):
    domains: list[str] | None = Field(
        default=None,
        description="Dominios a sembrar o restaurar; omitir = todos",
    )


@router.get("/api/amigo/nodo/instancias/{cve_ent}/package/kit-status")
def nodo_package_kit_status(
    cve_ent: str,
    _user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    from amigo.kit_upload_guide import upload_guide_status
    from amigo.package_seed_gro import package_kit_status

    ident = _nodo_ident_for_ent(cve_ent)
    return {
        "ok": True,
        **package_kit_status(ident),
        "upload_guide": upload_guide_status(ident),
    }


@router.post("/api/amigo/nodo/instancias/{cve_ent}/watchers/seed")
def nodo_seed_watchers(
    cve_ent: str,
    _user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    """Siembra la vigilancia INEGI de la instancia (no pisa fuentes ya sembradas)."""
    from amigo.core_repository import CoreRepository
    from inegi_watcher.profile_store import seed_instance

    ident = _nodo_ident_for_ent(cve_ent, allow_impl=True)
    nombre = str((CoreRepository().get_entity(ident["cve_ent"]) or {}).get("nomgeo") or "")
    try:
        res = seed_instance(ident["connection_key"], ident["cve_ent"], nombre)
    except Exception as exc:  # noqa: BLE001
        save_seed_status(
            ident["cve_ent"], watchers={"ok": False, "error": str(exc)[:300]}
        )
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "WATCHER_SEED_FAILED", "message": str(exc)[:300]},
        ) from exc
    save_seed_status(
        ident["cve_ent"],
        watchers={
            "ok": True,
            "count": len(res["seeded"]) + len(res["kept"]),
        },
    )
    return res


@router.post("/api/amigo/nodo/instancias/{cve_ent}/watchers/repair")
def nodo_repair_watchers(
    cve_ent: str,
    _user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    """
    Rellena la entidad vacía en los perfiles de watchers de la instancia (también la principal).
    Solo escribe cve_ent/slug vacíos; no toca last_*, schedule_* ni enabled. Idempotente.
    """
    from amigo.core_repository import CoreRepository
    from inegi_watcher.profile_store import repair_instance_entity

    ident = _nodo_ident_for_ent(cve_ent, allow_impl=True)
    nombre = str((CoreRepository().get_entity(ident["cve_ent"]) or {}).get("nomgeo") or "")
    try:
        res = repair_instance_entity(ident["connection_key"], ident["cve_ent"], nombre)
    except Exception as exc:  # noqa: BLE001
        save_seed_status(
            ident["cve_ent"], watchers={"ok": False, "error": str(exc)[:300]}
        )
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "WATCHER_REPAIR_FAILED", "message": str(exc)[:300]},
        ) from exc
    problem = []
    if res["conflict"]:
        problem.append(f"{len(res['conflict'])} conflicto(s) de entidad")
    if res["missing"]:
        problem.append(f"{len(res['missing'])} fuente(s) sin fila (correr seed)")
    save_seed_status(
        ident["cve_ent"],
        watchers={
            "ok": not problem,
            "count": len(res["repaired"]) + len(res["kept"]),
            "error": "; ".join(problem) or None,
        },
    )
    return res


@router.post("/api/amigo/nodo/instancias/{cve_ent}/package/seed-gro")
def nodo_seed_package_gro(
    cve_ent: str,
    body: GroKitDomainsBody = GroKitDomainsBody(),
    _user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    """SuperAdmin: copia catálogos globales (kit GRO) al paquete P4 de la instancia."""
    from amigo.package_seed_gro import SEED_DOMAINS, seed_package_from_gro

    if body.domains:
        bad = [d for d in body.domains if str(d).strip().lower() not in SEED_DOMAINS]
        if bad:
            raise HTTPException(
                status_code=400,
                detail={
                    "ok": False,
                    "error": "INVALID_DOMAINS",
                    "message": f"Dominios no válidos: {', '.join(bad)}",
                },
            )
    ident = _nodo_ident_for_ent(cve_ent)
    out = seed_package_from_gro(ident, domains=body.domains, overwrite=True)
    if not out.get("written_domains"):
        raise HTTPException(
            status_code=500,
            detail={
                "ok": False,
                "error": "SEED_FAILED",
                "message": "No se pudo copiar catálogos",
                "errors": out.get("errors"),
            },
        )
    return {"ok": True, **out}


@router.post("/api/amigo/nodo/instancias/{cve_ent}/package/clear-gro-kit")
def nodo_clear_gro_kit(
    cve_ent: str,
    body: GroKitDomainsBody = GroKitDomainsBody(),
    _user: dict[str, Any] = Depends(require_superadmin),
) -> dict[str, Any]:
    from amigo.package_seed_gro import SEED_DOMAINS, clear_gro_kit

    if body.domains:
        bad = [d for d in body.domains if str(d).strip().lower() not in SEED_DOMAINS]
        if bad:
            raise HTTPException(
                status_code=400,
                detail={
                    "ok": False,
                    "error": "INVALID_DOMAINS",
                    "message": f"Dominios no válidos: {', '.join(bad)}",
                },
            )
    ident = _nodo_ident_for_ent(cve_ent)
    out = clear_gro_kit(ident, domains=body.domains)
    if not out.get("cleared_domains"):
        raise HTTPException(
            status_code=500,
            detail={
                "ok": False,
                "error": "CLEAR_FAILED",
                "message": "No se pudo restaurar catálogos",
                "errors": out.get("errors"),
            },
        )
    return {"ok": True, **out}


@router.get("/api/amigo/nodo/instancias/{cve_ent}/package/kit-upload-guide")
def nodo_download_kit_upload_guide(
    cve_ent: str,
    _user: dict[str, Any] = Depends(require_superadmin),
) -> Response:
    """Excel: capas del kit visor, geometría del shape y nombre de tabla para Visor Studio."""
    from amigo.kit_upload_guide import build_visor_upload_guide_xlsx

    ident = _nodo_ident_for_ent(cve_ent)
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
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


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
