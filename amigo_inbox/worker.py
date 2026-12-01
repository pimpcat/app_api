"""Worker bandeja: vigila inbox/drop/, arma paquete y prepare/apply según modo."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any, Dict, Optional, Set

from amigo_inbox.apply import apply_package, prepare_package, run_prepare_pipeline
from amigo_inbox.client import (
    auto_cve_ent,
    config_status,
    datetime_utc_iso,
    fetch_packages,
    fetch_settings,
    insert_package,
    job_id_from_notes,
    list_storage_prefix,
    move_storage_object,
    patch_package,
    upload_storage_object,
    worker_enabled,
)
from amigo_inbox.targets import SPATIAL_TARGETS
from data_refresh.jobs_store import get_job, update_job

logger = logging.getLogger("amigo_inbox.worker")

_worker_started = False
_worker_lock = threading.Lock()
_inflight_keys: Set[str] = set()
_last_tick: Dict[str, Any] = {
    "at": None,
    "ok": None,
    "message": "idle",
    "processed": None,
}


def worker_status() -> Dict[str, Any]:
    return {
        "started": _worker_started,
        "enabled": worker_enabled(),
        "inflight_keys": sorted(_inflight_keys),
        "last_tick": dict(_last_tick),
    }


def _set_tick(*, ok: Optional[bool], message: str, processed: Optional[str] = None) -> None:
    _last_tick["at"] = datetime_utc_iso()
    _last_tick["ok"] = ok
    _last_tick["message"] = (message or "")[:400]
    _last_tick["processed"] = processed


def _synthetic_user() -> Dict[str, Any]:
    """Usuario sintético para stamp de entidad. Sin id (FK users)."""
    ent = auto_cve_ent()
    user: Dict[str, Any] = {
        "cve_ent": ent or "",
        "connection_key": "",
    }
    if not ent:
        return user
    try:
        from amigo.territory_resolver import TerritoryResolver

        ctx = TerritoryResolver().resolve_strict(ent)
        user["connection_key"] = str(ctx.connection_key or "").strip()
        user["cve_ent"] = str(ctx.cve_ent or ent).strip()
    except Exception as exc:  # noqa: BLE001
        logger.warning("auto-drop TerritoryResolver: %s", exc)
    return user


def _key_busy(amigo_key: str) -> bool:
    if amigo_key in _inflight_keys:
        return True
    rows, err = fetch_packages(limit=40)
    if err or not rows:
        return False
    for row in rows:
        keys = row.get("amigo_keys") or []
        if isinstance(keys, str):
            keys = [keys]
        if amigo_key not in [str(k).strip().lower() for k in keys]:
            continue
        st = str(row.get("status") or "").lower()
        if st in ("pending_apply", "received", "validated"):
            # validated recién creado por auto aún no prepare → busy
            if st == "validated" and str(row.get("created_by") or "") == "auto-drop":
                return True
            if st in ("pending_apply", "received"):
                return True
    return False


def _build_manifest(package_id: str, amigo_key: str, file_name: str) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    period = now.strftime("%Y-%m")
    return {
        "package_id": package_id,
        "created_at": day,
        "publisher": "auto-drop",
        "notes": "Manifest sintético (drop ZIP sin JSON manual)",
        "items": [
            {
                "amigo_key": amigo_key,
                "file": file_name,
                "edition_label": f"Auto {day}",
                "reference_period": period,
            }
        ],
    }


def _claim_drop_zip(
    *,
    drop_path: str,
    amigo_key: str,
    file_name: str,
) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    package_id = f"auto-{now.strftime('%Y%m%d-%H%M%S')}-{amigo_key}"
    storage_prefix = f"inbox/{package_id}"
    dest_zip = f"{storage_prefix}/{file_name}"
    ok, move_err = move_storage_object(drop_path, dest_zip)
    if not ok:
        raise RuntimeError(
            f"move_failed:{(move_err or {}).get('error')}:{(move_err or {}).get('detail')}"
        )
    manifest = _build_manifest(package_id, amigo_key, file_name)
    man_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    up_ok, up_err = upload_storage_object(
        f"{storage_prefix}/manifest.json",
        man_bytes,
        content_type="application/json",
        upsert=True,
    )
    if not up_ok:
        logger.warning("No se pudo subir manifest sintético: %s", up_err)

    row, ins_err = insert_package(
        {
            "package_id": package_id,
            "storage_prefix": storage_prefix,
            "status": "validated",
            "amigo_keys": [amigo_key],
            "notes": f"auto-drop from {drop_path}",
            "created_by": "auto-drop",
            "manifest": manifest,
            "validated_at": datetime_utc_iso(),
            "error_message": None,
        }
    )
    if ins_err or not row:
        raise RuntimeError(
            f"insert_failed:{(ins_err or {}).get('error')}:{(ins_err or {}).get('detail')}"
        )
    return {
        "package_id": package_id,
        "storage_prefix": storage_prefix,
        "amigo_key": amigo_key,
        "manifest": manifest,
        "package": row,
        "move_warning": move_err,
    }


def _process_claimed(claimed: Dict[str, Any], *, auto_mode: str) -> None:
    package_id = claimed["package_id"]
    amigo_key = claimed["amigo_key"]
    user = _synthetic_user()
    prep = prepare_package(package_id, user=user, amigo_key=amigo_key)
    job_id = str(prep.get("job_id") or "")
    report = dict((prep.get("job") or {}).get("report") or {})
    run_prepare_pipeline(package_id, job_id, report)
    job = get_job(job_id) if job_id else None
    if not job or job.get("status") == "failed":
        fail_msg = (
            (job or {}).get("error_message")
            or ((job or {}).get("status") if job else None)
            or "no_job"
        )
        raise RuntimeError(f"prepare_failed:{fail_msg}")
    if job.get("status") != "ready":
        raise RuntimeError(f"prepare_not_ready:{job.get('status')}")

    validation = ((job.get("report") or {}).get("validation") or {}).get("level")
    if validation == "block":
        from amigo_inbox.client import patch_package

        patch_package(
            package_id,
            {
                "status": "error",
                "error_message": "auto_blocked_validation",
            },
        )
        raise RuntimeError("prepare_blocked_validation")

    if auto_mode == "prepare":
        _set_tick(
            ok=True,
            message=f"prepare listo ({package_id}); espere Apply en Studio",
            processed=package_id,
        )
        return

    _auto_apply_and_reconcile(
        package_id=package_id,
        job_id=job_id,
        amigo_key=amigo_key,
        user=user,
    )


def _staging_missing_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "staging_missing" in msg or (
        "atlas_staging" in msg and "does not exist" in msg
    )


def _reprepare_package(
    *,
    package_id: str,
    amigo_key: str,
    user: Dict[str, Any],
) -> Dict[str, Any]:
    """Vuelve a descargar/comparar (staging nuevo) y deja job ready."""
    # Permitir prepare aunque esté pending_apply/error
    patch_package(
        package_id,
        {"status": "validated", "error_message": None},
    )
    prep = prepare_package(package_id, user=user, amigo_key=amigo_key)
    job_id = str(prep.get("job_id") or "")
    report = dict((prep.get("job") or {}).get("report") or {})
    run_prepare_pipeline(package_id, job_id, report)
    job = get_job(job_id) if job_id else None
    if not job or job.get("status") != "ready":
        fail_msg = (
            (job or {}).get("error_message")
            or ((job or {}).get("status") if job else None)
            or "no_job"
        )
        raise RuntimeError(f"reprepare_failed:{fail_msg}")
    return {"job_id": job_id, "job": job}


def _auto_apply_and_reconcile(
    *,
    package_id: str,
    job_id: str,
    amigo_key: str,
    user: Dict[str, Any],
) -> None:
    if not auto_cve_ent() or not user.get("cve_ent") or not user.get("connection_key"):
        _set_tick(
            ok=False,
            message=(
                f"prepare OK ({package_id}) pero apply omitido: "
                "configure AMIGO_INBOX_AUTO_CVE_ENT"
            ),
            processed=package_id,
        )
        return

    try:
        apply_package(
            package_id,
            user=user,
            job_id=job_id,
            confirm=True,
            amigo_key=amigo_key,
        )
    except Exception as apply_exc:
        if not _staging_missing_error(apply_exc):
            raise
        logger.warning(
            "Staging ausente para %s; re-preparando automáticamente", package_id
        )
        _set_tick(
            ok=True,
            message=f"staging perdido; re-preparando {package_id}…",
            processed=package_id,
        )
        prep = _reprepare_package(
            package_id=package_id, amigo_key=amigo_key, user=user
        )
        apply_package(
            package_id,
            user=user,
            job_id=str(prep["job_id"]),
            confirm=True,
            amigo_key=amigo_key,
        )
    try:
        from amigo.martin.tile_publication import reconcile_all

        reconcile_all(validate_pg=True, smoke=False, apply_grants=True)
    except Exception as recon_exc:  # noqa: BLE001
        logger.warning("auto reconcile Martin: %s", recon_exc)
        _set_tick(
            ok=True,
            message=f"applied {package_id}; reconcile con aviso: {recon_exc}"[:400],
            processed=package_id,
        )
        return
    _set_tick(
        ok=True,
        message=f"applied+reconcile {package_id}",
        processed=package_id,
    )


def _resume_pending_applies() -> Dict[str, Any]:
    """
    Modo apply: completa paquetes ya en pending_apply con job ready.
    Por amigo_key elige el primer paquete cuyo job esté ready (lista ya desc).
    """
    rows, err = fetch_packages(limit=40)
    if err or not rows:
        return {"resumed": [], "errors": [], "waiting": 0, "job_notes": []}

    pending = []
    for r in rows:
        st = str(r.get("status") or "").lower()
        if st == "pending_apply":
            pending.append(r)
            continue
        if st == "error":
            em = str(r.get("error_message") or "").lower()
            if "staging" in em or "does not exist" in em or "auto_apply" in em:
                pending.append(r)
    resumed: list[str] = []
    errors: list[str] = []
    waiting = 0
    job_notes: list[str] = []
    user = _synthetic_user()

    # Agrupar por key; dentro, orden de fetch (más reciente primero)
    by_key: Dict[str, list[Dict[str, Any]]] = {}
    for row in pending:
        keys = row.get("amigo_keys") or []
        if isinstance(keys, str):
            keys = [keys]
        key_list = [str(k).strip().lower() for k in keys if str(k).strip()]
        if not key_list:
            continue
        by_key.setdefault(key_list[0], []).append(row)

    for amigo_key, group in by_key.items():
        if amigo_key in _inflight_keys:
            continue

        chosen: Optional[Dict[str, Any]] = None
        chosen_job: Optional[Dict[str, Any]] = None
        chosen_jid = ""
        for row in group:
            package_id = str(row.get("package_id") or "").strip()
            job_id = str(
                row.get("last_job_id") or job_id_from_notes(row.get("notes")) or ""
            ).strip()
            if not package_id or not job_id:
                job_notes.append(f"{package_id or '?'}:sin_job_id")
                waiting += 1
                continue
            job = get_job(job_id)
            if not job:
                job_notes.append(f"{package_id}:job_no_encontrado")
                waiting += 1
                continue
            st = str(job.get("status") or "")
            job_notes.append(f"{package_id}:{st}")
            if st in ("queued", "importing", "comparing"):
                waiting += 1
                continue
            if st == "applying":
                # Apply cortado (recreate API / crash). Volver a ready e intentar de nuevo.
                try:
                    update_job(job_id, status="ready", error_message="")
                    job = get_job(job_id) or job
                    st = "ready"
                    job_notes.append(f"{package_id}:recovered_applying→ready")
                except Exception as rec_exc:  # noqa: BLE001
                    logger.warning("No se pudo recuperar job applying %s: %s", job_id, rec_exc)
                    waiting += 1
                    continue
            if st == "failed":
                patch_package(
                    package_id,
                    {
                        "status": "error",
                        "error_message": (job.get("error_message") or "job_failed")[:800],
                    },
                )
                continue
            if st == "applied":
                # Job ya aplicado; alinear bandeja
                patch_package(
                    package_id,
                    {
                        "status": "applied",
                        "applied_at": datetime_utc_iso(),
                        "error_message": None,
                    },
                )
                resumed.append(package_id)
                continue
            if st != "ready":
                waiting += 1
                continue
            # Primer ready de esta key
            chosen = row
            chosen_job = job
            chosen_jid = job_id
            break

        if not chosen or not chosen_job:
            continue

        package_id = str(chosen.get("package_id") or "").strip()
        validation = ((chosen_job.get("report") or {}).get("validation") or {}).get(
            "level"
        )
        if validation == "block":
            patch_package(
                package_id,
                {"status": "error", "error_message": "auto_blocked_validation"},
            )
            continue

        _inflight_keys.add(amigo_key)
        try:
            _auto_apply_and_reconcile(
                package_id=package_id,
                job_id=chosen_jid,
                amigo_key=amigo_key,
                user=user,
            )
            resumed.append(package_id)
            for other in group:
                oid = str(other.get("package_id") or "").strip()
                if not oid or oid == package_id:
                    continue
                if str(other.get("status") or "").lower() != "pending_apply":
                    continue
                patch_package(
                    oid,
                    {
                        "status": "rejected",
                        "error_message": f"superseded_by:{package_id}",
                    },
                )
        except Exception as exc:  # noqa: BLE001
            logger.exception("auto resume apply fallo package=%s", package_id)
            errors.append(f"{package_id}:{exc}")
            patch_package(
                package_id,
                {"status": "error", "error_message": f"auto_apply:{exc}"[:800]},
            )
            _set_tick(ok=False, message=f"error apply {package_id}: {exc}"[:400])
        finally:
            _inflight_keys.discard(amigo_key)

    return {
        "resumed": resumed,
        "errors": errors,
        "waiting": waiting,
        "job_notes": job_notes,
    }


def _iter_drop_zips(drop_prefix: str) -> list[Dict[str, str]]:
    rows, err = list_storage_prefix(drop_prefix, limit=100)
    if err:
        raise RuntimeError(
            f"list_failed:{(err or {}).get('error')}:{(err or {}).get('detail')}"
        )
    out: list[Dict[str, str]] = []
    for row in rows or []:
        path = str(row.get("path") or "").strip()
        name = str(row.get("name") or PurePosixPath(path).name).strip()
        if not name.lower().endswith(".zip"):
            continue
        stem = PurePosixPath(name).stem.strip().lower()
        if stem not in SPATIAL_TARGETS:
            continue
        out.append({"path": path, "name": name, "amigo_key": stem})
    return out


def run_worker_once() -> Dict[str, Any]:
    """Un ciclo de poll (también útil para tests / endpoint manual)."""
    if not worker_enabled():
        _set_tick(ok=None, message="worker disabled (AMIGO_INBOX_WORKER_ENABLED)")
        return {"ok": True, "skipped": "worker_disabled", "last_tick": worker_status()["last_tick"]}

    try:
        from amigo_inbox.client import supabase_remote_active

        if not supabase_remote_active():
            _set_tick(ok=None, message="supabase inactive (local mode)")
            return {
                "ok": True,
                "skipped": "supabase_inactive",
                "last_tick": worker_status()["last_tick"],
            }
    except Exception:  # noqa: BLE001
        pass

    cfg = config_status()
    if not cfg.get("configured"):
        _set_tick(ok=False, message="missing Supabase config")
        return {"ok": False, "error": "missing_config", "last_tick": worker_status()["last_tick"]}

    settings, _ = fetch_settings()
    mode = str(settings.get("auto_mode") or "off").lower()
    if mode == "off":
        _set_tick(ok=True, message="auto_mode=off")
        return {"ok": True, "skipped": "auto_mode_off", "settings": settings}

    resumed_info: Dict[str, Any] = {"resumed": [], "errors": [], "waiting": 0}
    if mode == "apply":
        try:
            resumed_info = _resume_pending_applies()
        except Exception as exc:  # noqa: BLE001
            logger.warning("resume pending_apply: %s", exc)
            resumed_info = {"resumed": [], "errors": [str(exc)], "waiting": 0}

    drop_prefix = str(settings.get("drop_prefix") or "inbox/drop").strip().strip("/")
    try:
        zips = _iter_drop_zips(drop_prefix)
    except Exception as exc:  # noqa: BLE001
        _set_tick(ok=False, message=str(exc)[:400])
        return {
            "ok": False,
            "error": str(exc),
            "settings": settings,
            "resumed": resumed_info,
        }

    processed: list[str] = []
    errors: list[str] = list(resumed_info.get("errors") or [])
    skipped_busy: list[str] = []
    for item in zips:
        key = item["amigo_key"]
        if _key_busy(key):
            skipped_busy.append(key)
            continue
        _inflight_keys.add(key)
        claimed_pid: Optional[str] = None
        try:
            claimed = _claim_drop_zip(
                drop_path=item["path"],
                amigo_key=key,
                file_name=item["name"],
            )
            claimed_pid = str(claimed.get("package_id") or "")
            _process_claimed(claimed, auto_mode=mode)
            processed.append(key)
        except Exception as exc:  # noqa: BLE001
            logger.exception("auto-drop fallo key=%s path=%s", key, item["path"])
            errors.append(f"{key}:{exc}")
            _set_tick(ok=False, message=f"error {key}: {exc}"[:400], processed=None)
            if claimed_pid:
                try:
                    patch_package(
                        claimed_pid,
                        {
                            "status": "error",
                            "error_message": str(exc)[:800],
                        },
                    )
                except Exception:  # noqa: BLE001
                    pass
        finally:
            _inflight_keys.discard(key)

    if processed and not errors:
        # _process_claimed / resume ya set_tick
        pass
    elif resumed_info.get("resumed") and not errors:
        # resume ya set_tick (applied+reconcile) o alineó applied
        if not _last_tick.get("message") or "sin ZIP" in str(_last_tick.get("message") or ""):
            _set_tick(
                ok=True,
                message=f"retomados: {', '.join(resumed_info['resumed'])}"[:400],
            )
    elif resumed_info.get("waiting") and not processed and not errors:
        notes = resumed_info.get("job_notes") or []
        detail = "; ".join(notes[:4]) if notes else "sin detalle"
        _set_tick(
            ok=True,
            message=f"esperando job ready ({resumed_info['waiting']}): {detail}"[:400],
        )
    elif (
        mode == "apply"
        and not processed
        and not resumed_info.get("resumed")
        and not errors
        and not zips
    ):
        notes = resumed_info.get("job_notes") or []
        detail = "; ".join(notes[:4]) if notes else "sin jobs"
        _set_tick(
            ok=True,
            message=f"sin ZIP en drop/; pending sin ready: {detail}"[:400],
        )
    elif skipped_busy and not processed and not errors:
        _set_tick(
            ok=True,
            message=(
                "ZIP en drop pero key ocupada (paquete validated/pending_apply). "
                f"Keys: {', '.join(skipped_busy)}"
            )[:400],
        )
    elif not processed and not errors:
        _set_tick(ok=True, message="sin ZIP procesable en drop/")
    return {
        "ok": not errors,
        "processed": processed,
        "errors": errors,
        "skipped_busy": skipped_busy,
        "resumed": resumed_info,
        "settings": settings,
        "last_tick": worker_status()["last_tick"],
    }


def _worker_loop() -> None:
    logger.info("amigo_inbox worker loop iniciado")
    while True:
        poll = 60
        try:
            settings, _ = fetch_settings()
            try:
                poll = int(settings.get("poll_seconds") or 60)
            except (TypeError, ValueError):
                poll = 60
            poll = max(15, min(poll, 3600))
            run_worker_once()
        except Exception as exc:  # noqa: BLE001
            logger.warning("amigo_inbox worker tick: %s", exc)
            _set_tick(ok=False, message=f"tick_crash:{exc}"[:400])
        time.sleep(poll)


def start_inbox_worker() -> None:
    """Daemon thread: poll drop-zone si AMIGO_INBOX_WORKER_ENABLED."""
    global _worker_started
    if not worker_enabled():
        logger.info("AMIGO_INBOX_WORKER_ENABLED=false — worker bandeja desactivado")
        return
    try:
        from amigo_inbox.client import supabase_remote_active

        if not supabase_remote_active():
            logger.info(
                "AMIGO_INBOX_SUPABASE_ACTIVE=false — worker bandeja no arranca (modo local)"
            )
            return
    except Exception:  # noqa: BLE001
        pass
    if not config_status().get("configured"):
        logger.warning(
            "Worker bandeja no arranca: falta AMIGO_INBOX_SUPABASE_URL/clave"
        )
        return
    with _worker_lock:
        if _worker_started:
            return
        _worker_started = True
    t = threading.Thread(
        target=_worker_loop,
        name="amigo-inbox-worker",
        daemon=True,
    )
    t.start()
    logger.info(
        "Worker bandeja activo (AMIGO_INBOX_AUTO_MODE env=%s)",
        os.getenv("AMIGO_INBOX_AUTO_MODE") or "off",
    )
