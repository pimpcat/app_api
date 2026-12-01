"""API REST Data Refresh Studio."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response
from fastapi.exceptions import HTTPException
from pydantic import BaseModel, Field
from auth.deps import require_admin_user
from upload_limits import indicators_upload_max_bytes, read_upload_limited
from data_refresh.contexto_refresh import apply_contexto_upload, contexto_meta
from data_refresh.derived_refresh import (
    list_derived_targets,
    run_derived_refresh,
)
from data_refresh.jobs_store import get_job, list_history_jobs, list_recent_jobs
from data_refresh.names import assert_job_id
from data_refresh.indicator_refresh import (
    apply_indicator_job,
    build_synthetic_indicator_xlsx,
    build_template_mold_xlsx,
    cancel_indicator_job,
    create_indicator_job_from_csv,
    list_indicator_jobs,
    list_indicator_templates,
)
from data_refresh.service import (
    apply_job,
    cancel_job,
    enqueue_job_from_upload,
    list_targets,
    meta,
    normalize_job_geometry,
    run_job_pipeline,
)
from data_refresh.versions import get_version, list_versions, restore_version
from http_errors import http_500, http_error

router = APIRouter(prefix="/api/data-refresh", tags=["data-refresh"])


def _user_id(user: Dict[str, Any]) -> int:
    return int(user["id"])


def _http_exc(exc: Exception, default_code: int = 400) -> HTTPException:
    msg = str(exc)
    code = default_code
    error = msg.split(":", 1)[0] if msg else "VALIDATION"
    if (
        msg.startswith("JOB_NOT_FOUND")
        or msg.startswith("TARGET_NOT_FOUND")
        or msg.startswith("VERSION_NOT_FOUND")
        or msg.startswith("BACKUP_NOT_FOUND")
    ):
        code = 404
    return http_error(code, msg, error=error)


@router.get("/meta")
def data_refresh_meta(_user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return meta()
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.get("/targets")
def data_refresh_targets(_user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return {"ok": True, "targets": list_targets()}
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.get("/targets/{table}/dictionary")
def data_refresh_target_dictionary(
    table: str,
    format: str = "json",
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    from data_refresh.dictionary import build_target_dictionary, build_target_dictionary_xlsx

    try:
        if format == "xlsx":
            filename, blob = build_target_dictionary_xlsx(table)
            return Response(
                content=blob,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
        return build_target_dictionary(table)
    except ValueError as exc:
        raise _http_exc(exc) from exc
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.get("/jobs")
def data_refresh_jobs_list(
    limit: int = 20, _user: Dict[str, Any] = Depends(require_admin_user)
):
    return {"ok": True, "jobs": list_recent_jobs(limit)}


@router.get("/history")
def data_refresh_history(
    limit: int = 50,
    kind: Optional[str] = None,
    status: Optional[str] = None,
    target_table: Optional[str] = None,
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    return {
        "ok": True,
        "jobs": list_history_jobs(
            limit=limit, kind=kind, status=status, target_table=target_table
        ),
    }


@router.get("/derived")
def data_refresh_derived_list(_user: Dict[str, Any] = Depends(require_admin_user)):
    """Tablas derivadas recalculables (KPIs explorador)."""
    return {"ok": True, "targets": list_derived_targets()}


@router.post("/derived/{derived_id}/refresh")
def data_refresh_derived_refresh(
    derived_id: str, user: Dict[str, Any] = Depends(require_admin_user)
):
    """Ejecuta el recálculo de una tabla derivada y lo registra en el historial."""
    try:
        result = run_derived_refresh(
            derived_id=derived_id, user_id=_user_id(user), user=user
        )
        return result
    except ValueError as exc:
        raise _http_exc(exc) from exc
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.get("/versions")
def data_refresh_versions_list(
    table_name: Optional[str] = None,
    limit: int = 50,
    sync: bool = True,
    prune: bool = True,
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    from data_refresh.versions import sync_orphan_spatial_versions

    sync_meta = None
    if sync:
        try:
            sync_meta = sync_orphan_spatial_versions(prune=prune)
        except Exception as exc:  # noqa: BLE001
            sync_meta = {"ok": False, "error": str(exc)[:300]}
    return {
        "ok": True,
        "versions": list_versions(
            table_name=table_name, limit=limit, sync_orphans=False
        ),
        "sync": sync_meta,
    }


@router.post("/versions/sync")
def data_refresh_versions_sync(
    prune: bool = True,
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Rescata backups geo y aplica retención (máx. 3 por tabla)."""
    from data_refresh.versions import sync_orphan_spatial_versions

    try:
        meta = sync_orphan_spatial_versions(prune=prune)
        return {
            "ok": bool(meta.get("ok", True)),
            "sync": meta,
            "versions": list_versions(limit=50, sync_orphans=False),
        }
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.post("/versions/prune")
def data_refresh_versions_prune(_user: Dict[str, Any] = Depends(require_admin_user)):
    """Depura catálogo + geo: máx. 3 por tabla y DROP de __dr_ver_ no catalogados."""
    from data_refresh.versions import (
        prune_all_versions,
        prune_uncataloged_geo_backups,
    )

    try:
        pruned = prune_all_versions()
        uncat = prune_uncataloged_geo_backups()
        return {
            "ok": True,
            "prune": pruned,
            "prune_uncataloged": uncat,
            "versions": list_versions(limit=50, sync_orphans=False),
        }
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.get("/versions/{version_id}")
def data_refresh_version_get(
    version_id: int, _user: Dict[str, Any] = Depends(require_admin_user)
):
    ver = get_version(version_id)
    if not ver:
        raise http_error(404, "VERSION_NOT_FOUND", error="VERSION_NOT_FOUND")
    return {"ok": True, "version": ver}


@router.post("/versions/{version_id}/restore")
def data_refresh_version_restore(
    version_id: int, user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        result = restore_version(version_id, user_id=_user_id(user), user=user)
        return {"ok": True, **result}
    except ValueError as exc:
        raise _http_exc(exc) from exc
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.get("/jobs/{job_id}")
def data_refresh_job_get(
    job_id: str, _user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        jid = assert_job_id(job_id)
    except ValueError as exc:
        raise _http_exc(exc) from exc
    job = get_job(jid)
    if not job:
        raise http_error(404, "JOB_NOT_FOUND", error="JOB_NOT_FOUND")
    return {"ok": True, "job": job}


@router.post("/jobs")
async def data_refresh_job_create(
    background_tasks: BackgroundTasks,
    target_table: str = Form(...),
    file: UploadFile = File(...),
    dbf_encoding: Optional[str] = Form("auto"),
    user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        content = await file.read()
        job = enqueue_job_from_upload(
            content=content,
            filename=file.filename or "upload.zip",
            target_table=target_table,
            user_id=_user_id(user),
            dbf_encoding=dbf_encoding,
        )
        background_tasks.add_task(run_job_pipeline, str(job["id"]))
        return {"ok": True, "job": job, "async": True}
    except ValueError as exc:
        raise _http_exc(exc) from exc
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.post("/jobs/{job_id}/normalize-geometry")
def data_refresh_job_normalize_geometry(
    job_id: str,
    accept: bool = True,
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Convierte MULTIPOINT→POINT en staging (si es seguro) o registra declinación."""
    try:
        job = normalize_job_geometry(job_id, accept=accept)
        return {"ok": True, "job": job}
    except ValueError as exc:
        raise _http_exc(exc) from exc
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


class ApplyTemporalityBody(BaseModel):
    """Metadatos temporales exigidos cuando el destino tiene fuente SVTI."""

    edition_label: Optional[str] = None
    reference_period_label: Optional[str] = None
    publication_date: Optional[str] = None
    source_url: Optional[str] = None
    temporal_notes: Optional[str] = None
    reference_period_start: Optional[str] = None
    reference_period_end: Optional[str] = None
    periodo: Optional[str] = None
    edition: Optional[str] = None


@router.post("/jobs/{job_id}/apply")
def data_refresh_job_apply(
    job_id: str,
    body: ApplyTemporalityBody = ApplyTemporalityBody(),
    user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        temporality = body.model_dump(exclude_none=True) or None
        job = apply_job(
            job_id, user_id=_user_id(user), user=user, temporality=temporality
        )
        return {"ok": True, "job": job}
    except ValueError as exc:
        job = None
        try:
            job = get_job(assert_job_id(job_id))
        except Exception:
            pass
        raise http_error(400, str(exc), error="APPLY_FAILED", job=job) from exc
    except Exception as exc:
        job = None
        try:
            job = get_job(assert_job_id(job_id))
        except Exception:
            pass
        raise http_500(
            error="APPLY_FAILED", log_exc=exc, job=job
        ) from exc


@router.post("/jobs/{job_id}/cancel")
def data_refresh_job_cancel(
    job_id: str, _user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        # Detectar job de indicadores
        job = get_job(assert_job_id(job_id))
        if job and (job.get("report") or {}).get("kind") == "indicator":
            return {"ok": True, "job": cancel_indicator_job(job_id)}
        job = cancel_job(job_id)
        return {"ok": True, "job": job}
    except ValueError as exc:
        raise _http_exc(exc) from exc
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.get("/indicators/templates")
def indicator_templates(_user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return {"ok": True, "templates": list_indicator_templates()}
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.get("/indicators/templates/{template_id}/mold")
def indicator_template_mold(
    template_id: str, user: Dict[str, Any] = Depends(require_admin_user)
):
    """Descarga molde Excel (municipios + columnas vacías; cve_mun texto 3 dígitos)."""
    from data_refresh.session_ent import refresh_cve_ent

    try:
        filename, body = build_template_mold_xlsx(
            template_id, cve_ent=refresh_cve_ent(user)
        )
        return Response(
            content=body,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )
    except ValueError as exc:
        raise _http_exc(exc) from exc
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


class SyntheticIndicatorBody(BaseModel):
    template_id: str = Field(..., min_length=1)
    changes: int = Field(40, ge=1, le=5000)
    seed: int = Field(1234, ge=0, le=2_147_483_647)
    jitter_pct: float = Field(0.08, ge=0.01, le=0.5)


@router.post("/indicators/synthetic")
def indicator_synthetic_dataset(
    body: SyntheticIndicatorBody,
    user: Dict[str, Any] = Depends(require_admin_user),
):
    """Genera Excel de prueba reproducible (seed) a partir de valores actuales de BD.

    No escribe en producción. Pensado para validar el pipeline de Indicator Refresh.
    """
    from data_refresh.session_ent import refresh_cve_ent

    try:
        filename, xlsx, _meta = build_synthetic_indicator_xlsx(
            template_id=body.template_id,
            changes=body.changes,
            seed=body.seed,
            jitter_pct=body.jitter_pct,
            cve_ent=refresh_cve_ent(user),
        )
        return Response(
            content=xlsx,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-GroSIG-Seed": str(body.seed),
                "X-GroSIG-Changes": str(_meta.get("changes_applied", "")),
            },
        )
    except ValueError as exc:
        raise _http_exc(exc) from exc
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.get("/indicators/jobs")
def indicator_jobs_list(
    limit: int = 15, _user: Dict[str, Any] = Depends(require_admin_user)
):
    return {"ok": True, "jobs": list_indicator_jobs(limit)}


@router.post("/indicators/jobs")
async def indicator_job_create(
    request: Request,
    template_id: str = Form(...),
    file: UploadFile = File(...),
    user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        content = await read_upload_limited(
            file,
            max_bytes=indicators_upload_max_bytes(),
            label="indicadores CSV/XLSX",
            request=request,
        )
        from data_refresh.session_ent import refresh_cve_ent

        job = create_indicator_job_from_csv(
            content=content,
            filename=file.filename or "upload.csv",
            template_id=template_id,
            user_id=_user_id(user),
            cve_ent=refresh_cve_ent(user),
        )
        return {"ok": True, "job": job}
    except HTTPException:
        raise
    except ValueError as exc:
        raise _http_exc(exc) from exc
    except Exception as exc:
        raise http_500(error="DATA_REFRESH_FAILED", log_exc=exc) from exc


@router.get("/contexto/mold")
def data_refresh_contexto_mold(user: Dict[str, Any] = Depends(require_admin_user)):
    from data_refresh.contexto_refresh import build_contexto_mold_xlsx
    from data_refresh.session_ent import refresh_cve_ent

    try:
        filename, blob = build_contexto_mold_xlsx(cve_ent=refresh_cve_ent(user))
    except ValueError as exc:
        raise http_error(400, str(exc), error="CONTEXTO_MOLD_FAILED") from exc
    return Response(
        content=blob,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/contexto/meta")
def data_refresh_contexto_meta(user: Dict[str, Any] = Depends(require_admin_user)):
    from data_refresh.session_ent import refresh_cve_ent

    try:
        return contexto_meta(cve_ent=refresh_cve_ent(user))
    except Exception as exc:
        raise http_500(error="CONTEXTO_REFRESH_FAILED", log_exc=exc) from exc


@router.post("/contexto/upload")
async def data_refresh_contexto_upload(
    file: UploadFile = File(...),
    user: Dict[str, Any] = Depends(require_admin_user),
):
    from data_refresh.session_ent import refresh_cve_ent

    try:
        content = await read_upload_limited(file, max_bytes=indicators_upload_max_bytes())
        result = apply_contexto_upload(
            content=content,
            filename=file.filename or "upload.csv",
            cve_ent=refresh_cve_ent(user),
            user=user,
        )
        return result
    except ValueError as exc:
        raise http_error(400, str(exc), error="CONTEXTO_UPLOAD_FAILED") from exc
    except Exception as exc:
        raise http_500(error="CONTEXTO_UPLOAD_FAILED", log_exc=exc) from exc


@router.get("/resumen/mold")
def data_refresh_resumen_mold(user: Dict[str, Any] = Depends(require_admin_user)):
    from data_refresh.resumen_refresh import build_resumen_mold_xlsx
    from data_refresh.session_ent import refresh_cve_ent

    try:
        filename, blob = build_resumen_mold_xlsx(cve_ent=refresh_cve_ent(user))
    except ValueError as exc:
        raise http_error(400, str(exc), error="RESUMEN_MOLD_FAILED") from exc
    return Response(
        content=blob,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/resumen/meta")
def data_refresh_resumen_meta(user: Dict[str, Any] = Depends(require_admin_user)):
    from data_refresh.resumen_refresh import resumen_meta
    from data_refresh.session_ent import refresh_cve_ent

    try:
        return resumen_meta(cve_ent=refresh_cve_ent(user))
    except Exception as exc:
        raise http_500(error="RESUMEN_REFRESH_FAILED", log_exc=exc) from exc


@router.post("/resumen/upload")
async def data_refresh_resumen_upload(
    file: UploadFile = File(...),
    user: Dict[str, Any] = Depends(require_admin_user),
):
    from data_refresh.resumen_refresh import apply_resumen_upload
    from data_refresh.session_ent import refresh_cve_ent

    try:
        content = await read_upload_limited(file, max_bytes=indicators_upload_max_bytes())
        result = apply_resumen_upload(
            content=content,
            filename=file.filename or "upload.xlsx",
            cve_ent=refresh_cve_ent(user),
            user=user,
        )
        return result
    except ValueError as exc:
        raise http_error(400, str(exc), error="RESUMEN_UPLOAD_FAILED") from exc
    except Exception as exc:
        raise http_500(error="RESUMEN_UPLOAD_FAILED", log_exc=exc) from exc


@router.post("/indicators/jobs/{job_id}/apply")
def indicator_job_apply(
    job_id: str,
    body: ApplyTemporalityBody = ApplyTemporalityBody(),
    user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        temporality = body.model_dump(exclude_none=True) or None
        job = apply_indicator_job(
            job_id, user_id=_user_id(user), user=user, temporality=temporality
        )
        return {"ok": True, "job": job}
    except ValueError as exc:
        job = None
        try:
            job = get_job(assert_job_id(job_id))
        except Exception:
            pass
        raise http_error(400, str(exc), error="APPLY_FAILED", job=job) from exc
    except Exception as exc:
        job = None
        try:
            job = get_job(assert_job_id(job_id))
        except Exception:
            pass
        raise http_500(
            error="APPLY_FAILED", log_exc=exc, job=job
        ) from exc
