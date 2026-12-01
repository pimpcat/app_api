"""API admin — bandeja de actualización AMIGO (observabilidad + apply + auto)."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field

from auth.deps import require_admin_user
from amigo_inbox.apply import (
    APPLY_AVAILABLE,
    apply_package,
    package_job_status,
    prepare_package,
    run_prepare_pipeline,
)
from amigo_inbox.client import (
    config_status,
    fetch_packages,
    fetch_settings,
    patch_settings,
    supabase_remote_active,
)
from amigo_inbox.health import inbox_health_payload
from amigo_inbox.targets import list_spatial_targets
from amigo_inbox.worker import run_worker_once, worker_status
from http_errors import http_500, http_error

router = APIRouter(prefix="/api/admin/amigo-inbox", tags=["amigo-inbox"])


class PrepareBody(BaseModel):
    amigo_key: Optional[str] = Field(
        default=None, description="Ítem del manifest (default: primer espacial)"
    )


class ApplyBody(BaseModel):
    confirm: bool = Field(
        default=False, description="Debe ser true para escribir en AMIGO operativo"
    )
    job_id: Optional[str] = None
    amigo_key: Optional[str] = None


class SettingsBody(BaseModel):
    auto_mode: Optional[str] = Field(
        default=None, description="off | prepare | apply"
    )
    poll_seconds: Optional[int] = Field(default=None, ge=15, le=3600)
    drop_prefix: Optional[str] = None


def _http_from_value_error(exc: ValueError):
    msg = str(exc)
    code = 400
    if "PACKAGE_FETCH_FAILED" in msg or "package_not_found" in msg or "JOB_NOT_FOUND" in msg:
        code = 404
    return http_error(code, msg, error=msg.split(":", 1)[0] if msg else "INBOX_ERROR")


@router.get("/status")
def amigo_inbox_status(_user: Dict[str, Any] = Depends(require_admin_user)) -> Dict[str, Any]:
    """Config + health de la bandeja (sin secretos)."""
    cfg = config_status()
    remote = bool(cfg.get("supabase_active"))
    # Modo local: no llamar PostgREST (evita demora al abrir Studio).
    health = (
        inbox_health_payload()
        if remote
        else {
            "enabled": False,
            "skipped": True,
            "ok": True,
            "hint": (
                "Modo local: sin sondeo Supabase. "
                "Marco → Vigilancia INEGI (empaquetar + aplicar completo)."
            ),
        }
    )
    settings, _ = fetch_settings()
    targets = list_spatial_targets()
    hint = (
        "Drop ZIP remoto (Supabase) activo. Manual: Prepare → Apply → Reconcile."
        if remote
        else (
            "Bandeja local: el flujo Marco es Vigilancia INEGI → Empaquetar → "
            "Aplicar a AMIGO (completo). Supabase opcional "
            "(AMIGO_INBOX_SUPABASE_ACTIVE=true)."
        )
    )
    return {
        "ok": True,
        "config": cfg,
        "health": health,
        "settings": settings,
        "worker": worker_status() if remote else {"started": False, "skipped": True},
        "spatial_targets": targets,
        "apply_available": APPLY_AVAILABLE,
        "hint": hint,
    }


@router.get("/targets")
def amigo_inbox_targets(
    _user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Lista blanca de capas espaciales auto-actualizables (ZIP = amigo_key.zip)."""
    targets = list_spatial_targets()
    return {
        "ok": True,
        "targets": targets,
        "total": len(targets),
        "drop_hint": "inbox/drop/<amigo_key>.zip",
    }


@router.get("/settings")
def amigo_inbox_get_settings(
    _user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    settings, err = fetch_settings()
    return {
        "ok": err is None or settings.get("source") in ("env", "supabase"),
        "settings": settings,
        "worker": worker_status(),
        "error": (err or {}).get("error") if err else None,
        "detail": (err or {}).get("detail") if err else None,
    }


@router.patch("/settings")
def amigo_inbox_patch_settings(
    body: SettingsBody,
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    if not supabase_remote_active():
        raise http_error(
            400,
            "supabase_inactive: active AMIGO_INBOX_SUPABASE_ACTIVE=true para editar settings remotos",
            error="supabase_inactive",
        )
    fields = body.model_dump(exclude_none=True)
    if not fields:
        raise http_error(400, "empty_patch", error="empty_patch")
    who = str(user.get("username") or user.get("email") or user.get("id") or "admin")
    row, err = patch_settings(fields, updated_by=who)
    if err or not row:
        raise http_error(
            400,
            (err or {}).get("detail") or (err or {}).get("error") or "settings_patch_failed",
            error=(err or {}).get("error") or "settings_patch_failed",
        )
    return {"ok": True, "settings": row, "worker": worker_status()}


@router.post("/worker/tick")
def amigo_inbox_worker_tick(
    _user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Ejecuta un ciclo del worker (útil sin esperar el poll)."""
    try:
        return run_worker_once()
    except Exception as exc:
        raise http_500(error="INBOX_WORKER_TICK_FAILED", log_exc=exc) from exc


@router.get("/packages")
def amigo_inbox_packages(
    limit: int = 50,
    _user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Lista paquetes registrados en amigo_inbox_packages."""
    cfg = config_status()
    if not supabase_remote_active():
        return {
            "ok": True,
            "packages": [],
            "total": 0,
            "config": cfg,
            "mode": "local",
            "apply_available": APPLY_AVAILABLE,
            "hint": (
                "Sin listado remoto. Use Vigilancia INEGI → Empaquetar bandeja → "
                "Aplicar a AMIGO (completo)."
            ),
        }
    if not cfg["configured"]:
        return {
            "ok": False,
            "error": "missing_config",
            "packages": [],
            "config": cfg,
            "hint": "Configure AMIGO_INBOX_SUPABASE_URL y la service key en .env.",
            "apply_available": APPLY_AVAILABLE,
        }
    rows, err = fetch_packages(limit=limit)
    if err:
        return {**err, "packages": [], "config": cfg, "apply_available": APPLY_AVAILABLE}
    return {
        "ok": True,
        "packages": rows or [],
        "total": len(rows or []),
        "config": cfg,
        "mode": "supabase",
        "apply_available": APPLY_AVAILABLE,
    }


@router.get("/packages/{package_id}/job")
def amigo_inbox_package_job(
    package_id: str,
    job_id: Optional[str] = None,
    _user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Polling del job Data Refresh ligado al paquete."""
    return package_job_status(package_id, job_id=job_id)


@router.post("/packages/{package_id}/prepare")
def amigo_inbox_prepare(
    package_id: str,
    background_tasks: BackgroundTasks,
    body: PrepareBody = PrepareBody(),
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Descarga Storage → encola comparación (dry-run). No escribe en geo.*."""
    if not supabase_remote_active():
        raise http_error(
            400,
            "supabase_inactive: flujo Marco vía Vigilancia INEGI /deliver",
            error="supabase_inactive",
        )
    cfg = config_status()
    if not cfg["configured"]:
        raise http_error(
            400,
            "missing_config: configure AMIGO_INBOX_SUPABASE_URL y service key",
            error="missing_config",
        )
    try:
        result = prepare_package(
            package_id,
            user=user,
            amigo_key=body.amigo_key,
        )
        job = result.get("job") or {}
        background_tasks.add_task(
            run_prepare_pipeline,
            package_id,
            str(result["job_id"]),
            dict(job.get("report") or {}),
        )
        return result
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    except Exception as exc:
        raise http_500(error="INBOX_PREPARE_FAILED", log_exc=exc) from exc


@router.post("/packages/{package_id}/apply")
def amigo_inbox_apply(
    package_id: str,
    body: ApplyBody = ApplyBody(),
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Confirma apply: swap staging→producción vía Data Refresh + marca applied."""
    if not supabase_remote_active():
        raise http_error(
            400,
            "supabase_inactive: flujo Marco vía Vigilancia INEGI /deliver",
            error="supabase_inactive",
        )
    cfg = config_status()
    if not cfg["configured"]:
        raise http_error(
            400,
            "missing_config: configure AMIGO_INBOX_SUPABASE_URL y service key",
            error="missing_config",
        )
    try:
        return apply_package(
            package_id,
            user=user,
            job_id=body.job_id,
            confirm=bool(body.confirm),
            amigo_key=body.amigo_key,
        )
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    except Exception as exc:
        raise http_500(error="INBOX_APPLY_FAILED", log_exc=exc) from exc
