"""Aplicador piloto: bandeja Supabase → Data Refresh → AMIGO operativo."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from amigo_inbox.client import (
    download_storage_object,
    fetch_package,
    notes_with_job_id,
    patch_package,
)
from amigo_inbox.targets import (
    pick_item,
    resolve_spatial_target,
    temporality_from_item,
)
from data_refresh.jobs_store import get_job, update_job
from data_refresh.service import apply_job, enqueue_job_from_upload, run_job_pipeline
from data_refresh.session_ent import stamp_refresh_home

logger = logging.getLogger(__name__)

APPLY_AVAILABLE = True


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _package_manifest(row: Dict[str, Any]) -> Dict[str, Any]:
    man = row.get("manifest")
    if isinstance(man, dict):
        return man
    if isinstance(man, str) and man.strip():
        try:
            parsed = json.loads(man)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {}


def _load_manifest_from_storage(storage_prefix: str) -> Dict[str, Any]:
    prefix = (storage_prefix or "").strip().rstrip("/")
    data, err = download_storage_object(f"{prefix}/manifest.json", timeout=60)
    if err or not data:
        raise ValueError(
            f"MANIFEST_DOWNLOAD_FAILED:{err.get('error') if err else 'empty'}"
        )
    try:
        parsed = json.loads(data.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"MANIFEST_INVALID_JSON:{exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("MANIFEST_NOT_OBJECT")
    return parsed


def prepare_package(
    package_id: str,
    *,
    user: Optional[Dict[str, Any]] = None,
    amigo_key: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Descarga ZIP desde Storage, encola Data Refresh (comparación / dry-run).
    No escribe aún en geo.* (eso es apply).
    """
    pid = (package_id or "").strip()
    if not pid:
        raise ValueError("MISSING_PACKAGE_ID")

    row, err = fetch_package(pid)
    if err or not row:
        raise ValueError(
            f"PACKAGE_FETCH_FAILED:{(err or {}).get('error') or 'not_found'}"
        )

    status = str(row.get("status") or "").lower()
    if status in ("applied", "rejected"):
        raise ValueError(f"PACKAGE_STATUS_BLOCKED:{status}")
    # validated / pending_apply / error / received — error permite re-prepare tras staging perdido
    if status not in ("validated", "pending_apply", "error", "received"):
        raise ValueError(f"PACKAGE_STATUS_UNEXPECTED:{status}")

    manifest = _package_manifest(row)
    if not manifest.get("items"):
        manifest = _load_manifest_from_storage(str(row.get("storage_prefix") or ""))

    item = pick_item(manifest, amigo_key=amigo_key)
    key = str(item.get("amigo_key") or "").strip().lower()
    target_meta = resolve_spatial_target(key)
    if not target_meta:
        raise ValueError(f"AMIGO_KEY_UNSUPPORTED:{key}")
    target_table = target_meta["target_table"]
    file_name = str(item.get("file") or "").strip()
    prefix = str(row.get("storage_prefix") or "").strip().rstrip("/")
    object_path = f"{prefix}/{file_name}"

    content, dl_err = download_storage_object(object_path, timeout=600)
    if dl_err or content is None:
        detail = (dl_err or {}).get("detail") or (dl_err or {}).get("error") or "fail"
        patch_package(
            pid,
            {
                "status": "error",
                "error_message": f"download_failed:{detail}"[:800],
            },
        )
        raise ValueError(f"STORAGE_DOWNLOAD_FAILED:{detail}")

    user_id = None
    if user and user.get("id") is not None:
        try:
            uid = int(user["id"])
            # 0 / negativos: worker auto sin fila en users (FK data_refresh_jobs)
            if uid > 0:
                user_id = uid
        except (TypeError, ValueError):
            user_id = None

    job = enqueue_job_from_upload(
        content=content,
        filename=file_name,
        target_table=target_table,
        user_id=user_id,
    )
    job_id = str(job.get("id") or "")
    report = dict(job.get("report") or {})
    stamp_refresh_home(report, user=user)
    report["amigo_inbox"] = {
        "package_id": pid,
        "amigo_key": key,
        "storage_path": object_path,
        "temporality": temporality_from_item(item),
    }
    update_job(job_id, report=report)
    job = get_job(job_id) or job

    notes = notes_with_job_id(row.get("notes"), job_id)
    patch_fields: Dict[str, Any] = {
        "status": "pending_apply",
        "notes": notes,
        "error_message": None,
    }
    if not row.get("manifest") and manifest:
        patch_fields["manifest"] = manifest
    patched, patch_err = patch_package(pid, patch_fields)
    if patch_err:
        logger.warning("No se pudo marcar pending_apply %s: %s", pid, patch_err)

    return {
        "ok": True,
        "phase": "prepare",
        "package_id": pid,
        "amigo_key": key,
        "target_table": target_table,
        "job_id": job_id,
        "job": job,
        "package": patched or {**row, "status": "pending_apply", "last_job_id": job_id},
        "async": True,
        "hint": (
            "Comparación en curso (Data Refresh). Cuando el job esté en ready, "
            "confirme apply para escribir en AMIGO operativo."
        ),
    }


def run_prepare_pipeline(
    package_id: str,
    job_id: str,
    preserve_report: Optional[Dict[str, Any]] = None,
) -> None:
    """Background: ogr2ogr + diff; actualiza bandeja si falla."""
    pid = (package_id or "").strip()
    jid = (job_id or "").strip()
    # Snapshot de metadatos inbox / home (el pipeline reescribe report).
    before = get_job(jid) or {}
    keep = dict(preserve_report or before.get("report") or {})
    inbox_meta = keep.get("amigo_inbox")
    home_ck = keep.get("connection_key")
    home_ent = keep.get("cve_ent")
    try:
        run_job_pipeline(jid)
    except Exception as exc:  # noqa: BLE001
        logger.exception("inbox prepare pipeline crash package=%s job=%s", pid, jid)
        patch_package(
            pid,
            {"status": "error", "error_message": f"pipeline_crash:{exc}"[:800]},
        )
        return
    job = get_job(jid)
    if not job:
        patch_package(
            pid,
            {"status": "error", "error_message": "job_lost_after_pipeline"},
        )
        return
    if job.get("status") == "failed":
        patch_package(
            pid,
            {
                "status": "error",
                "error_message": (job.get("error_message") or "job_failed")[:800],
            },
        )
        return
    # Reinyectar metadatos de bandeja / entidad tras el diff.
    report = dict(job.get("report") or {})
    changed = False
    if inbox_meta and not report.get("amigo_inbox"):
        report["amigo_inbox"] = inbox_meta
        changed = True
    if home_ck and not report.get("connection_key"):
        report["connection_key"] = home_ck
        changed = True
    if home_ent and not report.get("cve_ent"):
        report["cve_ent"] = home_ent
        changed = True
    if changed:
        update_job(jid, report=report)


def apply_package(
    package_id: str,
    *,
    user: Optional[Dict[str, Any]] = None,
    job_id: Optional[str] = None,
    confirm: bool = False,
    amigo_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Aplica job ready a AMIGO (swap) y marca el paquete applied."""
    if not confirm:
        raise ValueError("CONFIRM_REQUIRED: pase confirm=true para escribir en AMIGO")

    pid = (package_id or "").strip()
    if not pid:
        raise ValueError("MISSING_PACKAGE_ID")

    row, err = fetch_package(pid)
    if err or not row:
        raise ValueError(
            f"PACKAGE_FETCH_FAILED:{(err or {}).get('error') or 'not_found'}"
        )

    status = str(row.get("status") or "").lower()
    if status == "applied":
        raise ValueError("PACKAGE_ALREADY_APPLIED")
    if status == "rejected":
        raise ValueError("PACKAGE_STATUS_BLOCKED:rejected")

    jid = (job_id or "").strip() or str(row.get("last_job_id") or "").strip()
    if not jid:
        raise ValueError("MISSING_JOB_ID: ejecute prepare primero")

    job = get_job(jid)
    if not job:
        raise ValueError("JOB_NOT_FOUND")
    if job.get("status") != "ready":
        raise ValueError(f"JOB_NOT_READY:{job.get('status')}")

    inbox_meta = ((job.get("report") or {}).get("amigo_inbox") or {})
    if inbox_meta.get("package_id") and str(inbox_meta["package_id"]) != pid:
        raise ValueError("JOB_PACKAGE_MISMATCH")

    temporality = dict(inbox_meta.get("temporality") or {})
    if not temporality:
        manifest = _package_manifest(row)
        try:
            item = pick_item(manifest, amigo_key=amigo_key or inbox_meta.get("amigo_key"))
            temporality = temporality_from_item(item)
        except ValueError:
            temporality = {}

    user_id = None
    if user and user.get("id") is not None:
        try:
            uid = int(user["id"])
            if uid > 0:
                user_id = uid
        except (TypeError, ValueError):
            user_id = None

    try:
        applied = apply_job(
            jid,
            user_id=user_id,
            user=user,
            temporality=temporality or None,
        )
    except Exception as exc:
        patch_package(
            pid,
            {"status": "error", "error_message": f"apply_failed:{exc}"[:800]},
        )
        raise

    notes = notes_with_job_id(row.get("notes"), jid)
    patched, patch_err = patch_package(
        pid,
        {
            "status": "applied",
            "applied_at": _utc_now_iso(),
            "error_message": None,
            "notes": notes,
        },
    )
    if patch_err:
        logger.warning("Apply OK pero no se marcó applied en bandeja %s: %s", pid, patch_err)

    return {
        "ok": True,
        "phase": "apply",
        "package_id": pid,
        "job_id": jid,
        "job": applied,
        "package": patched
        or {
            **row,
            "status": "applied",
            "applied_at": _utc_now_iso(),
            "last_job_id": jid,
        },
        "temporality": temporality or None,
    }


def package_job_status(package_id: str, *, job_id: Optional[str] = None) -> Dict[str, Any]:
    """Estado del job ligado al paquete (para polling en Studio)."""
    pid = (package_id or "").strip()
    row, err = fetch_package(pid)
    if err or not row:
        return {
            "ok": False,
            "error": (err or {}).get("error") or "package_not_found",
            "detail": (err or {}).get("detail"),
            "package_id": pid,
        }
    jid = (job_id or "").strip() or str(row.get("last_job_id") or "").strip()
    job = get_job(jid) if jid else None
    return {
        "ok": True,
        "package_id": pid,
        "package": row,
        "job_id": jid or None,
        "job": job,
        "ready_to_apply": bool(job and job.get("status") == "ready"),
    }
