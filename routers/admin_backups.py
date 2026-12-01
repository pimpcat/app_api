"""API Backup Studio (admin)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel

from auth.deps import require_admin_user
from data_refresh import backup_studio as bs
from http_errors import http_500, http_error

router = APIRouter(prefix="/api/admin/backups", tags=["admin-backups"])


def _user_id(user: Dict[str, Any]) -> int:
    return int(user["id"])


class BackupCreateBody(BaseModel):
    components: Optional[List[str]] = None
    include_atlas: bool = True
    include_cartography: bool = True
    include_config: bool = True
    include_mbtiles: bool = False


@router.get("/meta")
def backups_meta(_user: Dict[str, Any] = Depends(require_admin_user)):
    return bs.meta()


@router.get("/")
def backups_list(limit: int = 20, _user: Dict[str, Any] = Depends(require_admin_user)):
    return {"ok": True, "backups": bs.list_backups(limit)}


@router.post("/")
def backups_create(
    body: BackupCreateBody,
    background_tasks: BackgroundTasks,
    user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        job = bs.enqueue_backup(
            components=body.components,
            include_atlas=body.include_atlas,
            include_cartography=body.include_cartography,
            include_config=body.include_config,
            include_mbtiles=body.include_mbtiles,
            user_id=_user_id(user),
        )
        background_tasks.add_task(bs.run_backup_job, str(job["id"]))
        return {"ok": True, "backup": job, "async": True}
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except Exception as exc:
        raise http_500(error="BACKUP_CREATE_FAILED", log_exc=exc) from exc


@router.get("/{backup_id}")
def backups_get(backup_id: str, _user: Dict[str, Any] = Depends(require_admin_user)):
    job = bs.get_backup(backup_id)
    if not job:
        raise http_error(404, "BACKUP_NOT_FOUND", error="BACKUP_NOT_FOUND")
    return {"ok": True, "backup": job}


@router.delete("/{backup_id}")
def backups_delete(backup_id: str, _user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return bs.delete_backup(backup_id)
    except FileNotFoundError as exc:
        raise http_error(
            404, "BACKUP_NOT_FOUND", error="BACKUP_NOT_FOUND"
        ) from exc
    except ValueError as exc:
        msg = str(exc)
        raise http_error(400, msg, error=msg) from exc
    except Exception as exc:
        raise http_500(error="BACKUP_DELETE_FAILED", log_exc=exc) from exc


@router.get("/{backup_id}/download")
def backups_download(
    backup_id: str, _user: Dict[str, Any] = Depends(require_admin_user)
):
    path = bs.download_path(backup_id)
    if not path:
        job = bs.get_backup(backup_id)
        if not job:
            raise http_error(404, "BACKUP_NOT_FOUND", error="BACKUP_NOT_FOUND")
        raise http_error(
            400,
            f"BACKUP_NOT_READY:{job.get('status')}",
            error="BACKUP_NOT_READY",
        )
    return FileResponse(
        path,
        media_type="application/zip",
        filename=path.name,
    )
