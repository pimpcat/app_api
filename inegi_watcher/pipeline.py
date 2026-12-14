"""Pipe completo Vigilancia INEGI: dry-run → download → inventory → package → deliver → cleanup."""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from inegi_watcher.adapt import inventory_state_zip, package_visor_for_bandeja
from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.deliver import deliver_local_package, read_deliver_progress
from inegi_watcher.download import (
    download_state_zip,
    last_download_payload,
    staging_root,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.service import run_dry_run
from inegi_watcher.sources import pipeline_kind

logger = logging.getLogger(__name__)

_PROGRESS_LOCK = threading.Lock()
_PIPE_LOCK = threading.Lock()
_pipe_threads: Dict[str, threading.Thread] = {}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pipeline_progress_path() -> Path:
    return staging_root() / "pipeline_progress.json"


def write_pipeline_progress(payload: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(payload or {})
    out.setdefault("updated_at", _utc_now_iso())
    path = pipeline_progress_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with _PROGRESS_LOCK:
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    return out


def read_pipeline_progress() -> Optional[Dict[str, Any]]:
    path = pipeline_progress_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def pipeline_busy(source_id: Optional[str] = None) -> bool:
    sid = source_id or get_source_id()
    t = _pipe_threads.get(sid)
    return bool(t and t.is_alive())


def pipeline_busy_any_worker(source_id: Optional[str] = None) -> bool:
    """Como pipeline_busy, pero también ve el «Correr todo» que corre en otro worker."""
    sid = source_id or get_source_id()
    if pipeline_busy(sid):
        return True
    try:
        from inegi_watcher.run_all import run_all_current_source

        return run_all_current_source() == sid
    except Exception:  # noqa: BLE001
        return False


def _progress_age_seconds(progress: Dict[str, Any]) -> Optional[float]:
    raw = str(progress.get("updated_at") or "").strip()
    if not raw:
        return None
    try:
        # Acepta …Z o offset ISO.
        ts = raw.replace("Z", "+00:00")
        then = datetime.fromisoformat(ts)
        if then.tzinfo is None:
            then = then.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - then).total_seconds())
    except Exception:  # noqa: BLE001
        return None


def _delivered_edition(profile: Dict[str, Any], upc: Optional[str], corte: Optional[str]) -> bool:
    """True si el último pipe completo con entrega fue de esta edición (no solo aceptada)."""
    mark = profile.get("last_pipeline_delivered")
    if not isinstance(mark, dict):
        last = profile.get("last_pipeline")
        if not (isinstance(last, dict) and last.get("status") == "pipeline_done"):
            return False
        mark = last
    for want, key in ((upc, "upc"), (corte, "corte")):
        got = str(mark.get(key) or "").strip()
        if want and got and got != str(want).strip():
            return False
    return True


def last_pipeline_payload() -> Dict[str, Any]:
    profile = load_profile()
    last = profile.get("last_pipeline") if isinstance(profile.get("last_pipeline"), dict) else None
    progress = read_pipeline_progress()
    busy = pipeline_busy_any_worker()
    # Progreso huérfano solo si lleva rato sin hilo vivo.
    # Importante: no marcar al instante (carrera con multi-worker / poll GET).
    stale_statuses = (
        "queued",
        "dry_run",
        "download",
        "inventory",
        "package",
        "deliver",
        "accept",
        "cleanup",
    )
    if (
        not busy
        and isinstance(progress, dict)
        and str(progress.get("status") or "") in stale_statuses
    ):
        age = _progress_age_seconds(progress)
        is_deliver = str(progress.get("status") or "") == "deliver"
        alive = None
        if age is not None and age >= 120 and is_deliver:
            # La entrega puede vivir en otro worker: solo marcar si el job murió.
            try:
                from inegi_watcher.deliver import _job_alive, read_deliver_progress

                alive = _job_alive(str((read_deliver_progress() or {}).get("job_id") or ""))
            except Exception:  # noqa: BLE001
                alive = None
        if age is not None and age >= 120 and (not is_deliver or alive is False):
            stale = {
                **progress,
                "status": "error",
                "phase": "error",
                "progress": 100,
                "label": (
                    "Pipe interrumpido o no arrancó (progreso huérfano). "
                    "Vuelva a pulsar «Correr todo»."
                ),
                "error": "STALE_PIPELINE_PROGRESS",
                "stale_after_seconds": int(age),
                "updated_at": _utc_now_iso(),
            }
            try:
                write_pipeline_progress(stale)
                progress = stale
            except Exception:  # noqa: BLE001
                progress = stale
    return {
        "ok": True,
        "last_pipeline": last,
        "progress": progress,
        "pipeline_in_progress": busy,
    }


def _user_snapshot(user: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not user:
        return None
    out: Dict[str, Any] = {}
    for key in ("id", "username", "email", "cve_ent", "connection_key"):
        if key in user and user.get(key) is not None:
            out[key] = user.get(key)
    return out or None


def _step(status: str, label: str, *, progress: int, **extra: Any) -> None:
    write_pipeline_progress(
        {
            "status": status,
            "phase": status,
            "label": label,
            "progress": max(0, min(100, int(progress))),
            **extra,
        }
    )


def run_full_pipeline(
    *,
    force_download: bool = False,
    force_package: bool = True,
    accept_latest: bool = True,
    deliver: bool = True,
    cleanup: Optional[bool] = None,
    only_if_new: bool = False,
    background: bool = True,
    user: Optional[Dict[str, Any]] = None,
    trigger: str = "manual",
) -> Dict[str, Any]:
    """
    Ejecuta el tubo completo (opcionalmente en hilo).

    only_if_new: si dry-run no detecta novedad, termina sin bajar/aplicar.
    deliver=False: solo hasta empaquetar.
    """
    sid = get_source_id()
    # Solo bloquear al iniciar un pipe en background. El worker llama
    # run_full_pipeline(background=False) desde el mismo Thread registrado
    # en _pipe_threads; si chequeamos busy ahí, el hilo se ve a sí mismo
    # y aborta dejando el progreso eternamente en «queued».
    if background and pipeline_busy(sid):
        return {
            "ok": True,
            "status": "pipeline_in_progress",
            "message": "Ya hay un pipe en curso; consulte GET /pipeline.",
            "source_id": sid,
            "progress": read_pipeline_progress(),
            "async": True,
        }

    user_snap = _user_snapshot(user)

    if background:
        _step(
            "queued",
            "Pipe completo en cola…",
            progress=1,
            trigger=trigger,
            source_id=sid,
        )

        def _worker() -> None:
            try:
                with source_context(sid):
                    _step(
                        "dry_run",
                        "Iniciando pipe…",
                        progress=2,
                        trigger=trigger,
                        source_id=sid,
                    )
                    run_full_pipeline(
                        force_download=force_download,
                        force_package=force_package,
                        accept_latest=accept_latest,
                        deliver=deliver,
                        cleanup=cleanup,
                        only_if_new=only_if_new,
                        background=False,
                        user=user_snap,
                        trigger=trigger,
                    )
            except Exception as exc:  # noqa: BLE001
                logger.exception("run_full_pipeline failed")
                try:
                    with source_context(sid):
                        err_payload = {
                            "status": "error",
                            "phase": "error",
                            "progress": 100,
                            "label": f"Pipe falló: {exc}"[:400],
                            "error": str(exc)[:800],
                            "trigger": trigger,
                            "source_id": sid,
                        }
                        write_pipeline_progress(err_payload)
                        try:
                            from inegi_watcher.run_history import append_run

                            append_run(
                                {
                                    "ok": False,
                                    "status": "error",
                                    "trigger": trigger,
                                    "pipeline_kind": pipeline_kind(sid),
                                    "message": err_payload["label"],
                                    "error": str(exc)[:800],
                                    "finished_at": _utc_now_iso(),
                                },
                                source_id=sid,
                            )
                        except Exception:  # noqa: BLE001
                            logger.exception("run_history error append failed")
                except Exception:  # noqa: BLE001
                    logger.exception("no se pudo escribir error de pipeline")

        with _PIPE_LOCK:
            if pipeline_busy(sid):
                return {
                    "ok": True,
                    "status": "pipeline_in_progress",
                    "source_id": sid,
                    "progress": read_pipeline_progress(),
                    "async": True,
                }
            from inegi_watcher.context import context_thread

            t = context_thread(
                _worker, name=f"inegi-watcher-pipeline-{sid}", daemon=True
            )
            _pipe_threads[sid] = t
            t.start()
        return {
            "ok": True,
            "status": "pipeline_started",
            "source_id": sid,
            "message": (
                "Pipe completo iniciado (dry-run → download → package → apply → cleanup). "
                "Consulte GET /api/admin/inegi-watcher/pipeline"
            ),
            "async": True,
            "progress": read_pipeline_progress(),
        }

    steps: List[Dict[str, Any]] = []
    profile = load_profile()
    kind = pipeline_kind(sid)
    do_cleanup = (
        bool(profile.get("cleanup_after_deliver", True))
        if cleanup is None
        else bool(cleanup)
    )

    _step(
        "dry_run",
        "Dry-run / corte AGEEML…"
        if kind == "ageeml"
        else (
            "Dry-run / probe ZIP DENUE…"
            if kind == "denue"
            else (
                "Dry-run / manzanas INV…"
                if kind == "inv_manzana"
                else "Dry-run / scrape latest canónico…"
            )
        ),
        progress=5,
        trigger=trigger,
    )
    dry = run_dry_run(force=True, accept_latest=False)
    steps.append({"step": "dry_run", "status": dry.get("status"), "ok": bool(dry.get("ok"))})
    comparison = dry.get("comparison") or {}
    is_new = bool(comparison.get("is_new"))
    latest = comparison.get("latest") or dry.get("latest") or {}
    upc = str((latest or {}).get("upc") or "").strip() or None
    corte = str(
        (latest or {}).get("corte") or (latest or {}).get("edition") or ""
    ).strip() or None

    if only_if_new and not is_new and not _delivered_edition(load_profile(), upc, corte):
        is_new = True
        _step(
            "dry_run",
            "Edición conocida pero sin entrega completa en esta instancia; se reintenta…",
            progress=8,
            trigger=trigger,
        )
    if only_if_new and not is_new:
        msg = "Sin novedad vs last_known; pipe detenido (only_if_new)."
        summary = {
            "ok": True,
            "status": "up_to_date",
            "message": msg,
            "trigger": trigger,
            "is_new": False,
            "upc": upc,
            "corte": corte,
            "steps": steps,
            "finished_at": _utc_now_iso(),
        }
        write_pipeline_progress(
            {
                "status": "up_to_date",
                "phase": "done",
                "progress": 100,
                "label": msg,
                "result": summary,
                "trigger": trigger,
            }
        )
        profile = load_profile()
        profile["last_pipeline"] = summary
        save_profile(profile)
        try:
            from inegi_watcher.run_history import append_run

            append_run({**summary, "pipeline_kind": kind}, source_id=sid)
        except Exception:  # noqa: BLE001
            logger.exception("run_history up_to_date append failed")
        return {"ok": True, **summary, "progress": read_pipeline_progress()}

    if accept_latest and (upc or corte):
        _step("accept", "Aceptando latest como last_known…", progress=12, trigger=trigger)
        dry_acc = run_dry_run(force=True, accept_latest=True)
        steps.append({"step": "accept_latest", "ok": bool(dry_acc.get("ok"))})

    if kind == "ageeml":
        _step(
            "download",
            "Descargando localidades AGEEML (GAIA/CSV)…",
            progress=20,
            trigger=trigger,
            corte=corte,
        )
        dl = download_state_zip(
            dry_run=False, force=bool(force_download), background=False
        )
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "path": (dl.get("artifact") or {}).get("path"),
            }
        )
        if not dl.get("ok") and dl.get("status") not in (
            "already_present",
            "downloaded",
            "uploaded",
            "done",
        ):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_ageeml",
                "ok": True,
                "message": "AGEEML no inventaria ZIP Marco; normaliza tabular→SHP en package.",
            }
        )

        _step("package", "Empaquetando c_loc_punto…", progress=55, trigger=trigger)
        from inegi_watcher.ageeml_adapt import package_ageeml_loc_punto

        pkg = package_ageeml_loc_punto(force=bool(force_package))
    elif kind == "denue":
        _step(
            "download",
            "Descargando DENUE estatal (SHP)…",
            progress=20,
            trigger=trigger,
            upc=upc,
            corte=corte,
        )
        dl = download_state_zip(
            upc=upc, dry_run=False, force=bool(force_download), background=False
        )
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "path": (dl.get("artifact") or {}).get("path"),
            }
        )
        if not dl.get("ok") and dl.get("status") not in (
            "already_present",
            "downloaded",
            "uploaded",
            "done",
        ):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_denue",
                "ok": True,
                "message": "DENUE empaqueta directo a c_denue.zip (sin inventario Marco).",
            }
        )

        _step("package", "Empaquetando c_denue…", progress=55, trigger=trigger)
        from inegi_watcher.denue_adapt import package_denue_c_denue

        pkg = package_denue_c_denue(force=bool(force_package))
    elif kind == "aps":
        _step(
            "download",
            "Descargando ZIP APS nacional (SHP)…",
            progress=20,
            trigger=trigger,
            upc=upc,
            corte=corte,
        )
        dl = download_state_zip(
            upc=upc, dry_run=False, force=bool(force_download), background=False
        )
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "path": (dl.get("artifact") or {}).get("path"),
            }
        )
        if not dl.get("ok") and dl.get("status") not in (
            "already_present",
            "downloaded",
            "uploaded",
            "done",
        ):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_aps",
                "ok": True,
                "message": "APS mergea 5 SHP → c_agua_sanea en package (sin inventario Marco).",
            }
        )

        _step(
            "package",
            "Empaquetando c_agua_sanea (merge 5 SHP + tipo)…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.aps_adapt import package_aps_c_agua_sanea

        pkg = package_aps_c_agua_sanea(force=bool(force_package))
    elif kind == "rsu":
        _step(
            "download",
            "Descargando ZIP RSU nacional (SHP)…",
            progress=20,
            trigger=trigger,
            upc=upc,
            corte=corte,
        )
        dl = download_state_zip(
            upc=upc, dry_run=False, force=bool(force_download), background=False
        )
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "path": (dl.get("artifact") or {}).get("path"),
            }
        )
        if not dl.get("ok") and dl.get("status") not in (
            "already_present",
            "downloaded",
            "uploaded",
            "done",
        ):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_rsu",
                "ok": True,
                "message": "RSU mergea 4 SHP → c_residuo_solido en package.",
            }
        )

        _step(
            "package",
            "Empaquetando c_residuo_solido (merge 4 SHP + tipo)…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.rsu_adapt import package_rsu_c_residuo_solido

        pkg = package_rsu_c_residuo_solido(force=bool(force_package))
    elif kind == "clues":
        _step(
            "download",
            "Descargando XLSX CLUES (DGIS)…",
            progress=20,
            trigger=trigger,
            upc=upc,
            corte=corte,
        )
        from inegi_watcher.clues_fetch import download_clues_xlsx

        dl = download_clues_xlsx(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "path": (dl.get("artifact") or {}).get("path"),
            }
        )
        if not dl.get("ok") and dl.get("status") not in (
            "already_present",
            "downloaded",
            "uploaded",
            "done",
        ):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_clues",
                "ok": True,
                "message": "CLUES: XLSX → filtro cve_ent + sin BAJA → c_clues en package.",
            }
        )

        _step(
            "package",
            "Empaquetando c_clues (XLSX → SHP)…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.clues_adapt import package_clues_c_clues

        pkg = package_clues_c_clues(force=bool(force_package))
    elif kind == "rnc":
        _step(
            "download",
            "Descargando RNC nacional (GPKG/ZIP)…",
            progress=20,
            trigger=trigger,
            upc=upc,
            corte=corte,
        )
        from inegi_watcher.rnc_fetch import download_rnc_via_generic

        dl = download_rnc_via_generic(
            upc=upc, dry_run=False, force=bool(force_download), background=False
        )
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "path": (dl.get("artifact") or {}).get("path"),
            }
        )
        if not dl.get("ok") and dl.get("status") not in (
            "already_present",
            "downloaded",
            "uploaded",
            "done",
        ):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_rnc",
                "ok": True,
                "message": (
                    "RNC: red_vial → clip PostGIS geo.c_mun → c_rnc en package "
                    "(sin inventario Marco)."
                ),
            }
        )

        _step(
            "package",
            "Empaquetando c_rnc (clip geo.c_mun + cve_*)…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.rnc_adapt import package_rnc_c_rnc

        pkg = package_rnc_c_rnc(force=bool(force_package))
    elif kind == "indicator_poblacion":
        _step(
            "download",
            "Descargando tabulados CPV (latest + prev)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_poblacion_fetch import download_cpv_pair

        dl = download_cpv_pair(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": "Indicador Población: receta Excel → molde (sin inventario SHP).",
            }
        )

        _step(
            "package",
            "Armando molde_socio_poblacion.xlsx…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_poblacion_adapt import package_indicator_poblacion

        pkg = package_indicator_poblacion(force=bool(force_package))
    elif kind == "indicator_crecimiento":
        _step(
            "download",
            "Descargando tabulados CPV (latest + prev + prev_prev)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_crecimiento_fetch import download_cpv_triple

        dl = download_cpv_triple(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": "Indicador Crecimiento: receta Excel → molde (sin inventario SHP).",
            }
        )

        _step(
            "package",
            "Armando molde_socio_crecimiento.xlsx…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_crecimiento_adapt import (
            package_indicator_crecimiento,
        )

        pkg = package_indicator_crecimiento(force=bool(force_package))
    elif kind == "indicator_participacion_vivh":
        _step(
            "download",
            "Descargando tabulados CPV vivienda (latest + prev + prev_prev)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_participacion_vivh_fetch import download_cpv_vivh_triple

        dl = download_cpv_vivh_triple(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": "Indicador Participación vivh: receta Excel → molde (sin inventario SHP).",
            }
        )

        _step(
            "package",
            "Armando molde_viv_participacion_vivh.xlsx…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_participacion_vivh_adapt import (
            package_indicator_participacion_vivh,
        )

        pkg = package_indicator_participacion_vivh(force=bool(force_package))
    elif kind == "indicator_servicios_vivh":
        _step(
            "download",
            "Descargando ITER CPV (entidad activa + nacional) servicios vivh…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_servicios_vivh_fetch import (
            download_cpv_servicios_iter_pair,
        )

        dl = download_cpv_servicios_iter_pair(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition") or dl.get("year"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador Servicios vivh: ITER entidad+00 → "
                    "VPH_*/VIVPARH_CV (sin inventario SHP)."
                ),
            }
        )

        _step(
            "package",
            "Armando molde_viv_servicios_vivh.xlsx…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_servicios_vivh_adapt import (
            package_indicator_servicios_vivh,
        )

        pkg = package_indicator_servicios_vivh(force=bool(force_package))
    elif kind == "indicator_edad_mediana":
        _step(
            "download",
            "Descargando tabulado CPV (latest)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_edad_mediana_fetch import download_cpv_latest

        dl = download_cpv_latest(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": "Indicador Edad mediana: receta Excel hoja 04 → molde (sin inventario SHP).",
            }
        )

        _step(
            "package",
            "Armando molde_socio_edad_mediana.xlsx…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_edad_mediana_adapt import (
            package_indicator_edad_mediana,
        )

        pkg = package_indicator_edad_mediana(force=bool(force_package))
    elif kind == "indicator_nacimientos":
        _step(
            "download",
            "Descargando microdatos ENR (ZIP DBF nacional)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_nacimientos_fetch import download_enr_latest

        dl = download_enr_latest(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "published_at": dl.get("published_at"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador Nacimientos: ZIP DBF → agregación Ent/Mun_resid "
                    "(sin inventario SHP)."
                ),
            }
        )

        _step(
            "package",
            "Armando moldes socio_nacimientos (+ nacional)…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_nacimientos_adapt import (
            package_indicator_nacimientos,
        )

        pkg = package_indicator_nacimientos(force=bool(force_package))
    elif kind == "indicator_defunciones":
        _step(
            "download",
            "Descargando microdatos EDR (ZIP DBF nacional)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_defunciones_fetch import download_edr_latest

        dl = download_edr_latest(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "published_at": dl.get("published_at"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador Defunciones: ZIP DBF → agregación Ent/Mun_resid "
                    "(sin inventario SHP)."
                ),
            }
        )

        _step(
            "package",
            "Armando moldes socio_defunciones (+ nacional)…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_defunciones_adapt import (
            package_indicator_defunciones,
        )

        pkg = package_indicator_defunciones(force=bool(force_package))
    elif kind == "indicator_unidades_medicas":
        _step(
            "download",
            "Descargando XLSX CLUES (DGIS)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_unidades_medicas_fetch import download_um_clues_xlsx

        dl = download_um_clues_xlsx(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "published_at": dl.get("published_at"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador Unidades médicas: XLSX CLUES → filtro cve_ent + sin BAJA "
                    "→ conteo INS ADM (IMSS…SSA)."
                ),
            }
        )

        _step(
            "package",
            "Armando molde socio_unidades_medicas…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_unidades_medicas_adapt import (
            package_indicator_unidades_medicas,
        )

        pkg = package_indicator_unidades_medicas(force=bool(force_package))
    elif kind == "indicator_escolaridad":
        _step(
            "download",
            "Descargando Educación (EUM) + ITER entidad…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_escolaridad_fetch import download_cpv_escolaridad_pair

        dl = download_cpv_escolaridad_pair(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "year": dl.get("year"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador Escolaridad: tabulado Educación hoja 14 (entidades) "
                    "+ ITER GRAPROES (Total del Municipio)."
                ),
            }
        )

        _step(
            "package",
            "Armando moldes socio_escolaridad (+ nacional)…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_escolaridad_adapt import (
            package_indicator_escolaridad,
        )

        pkg = package_indicator_escolaridad(force=bool(force_package))
    elif kind == "indicator_analfabetismo":
        _step(
            "download",
            "Descargando Educación entidad+EUM (latest) + alfabetismo prev…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_analfabetismo_fetch import (
            download_cpv_analfabetismo_bundle,
        )

        dl = download_cpv_analfabetismo_bundle(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "year": dl.get("year"),
                "latest_year": dl.get("latest_year"),
                "prev_year": dl.get("prev_year"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador Analfabetismo: Educación entidad+EUM hoja 04 "
                    "(Total/Total) + prev alfabetismo estatal."
                ),
            }
        )

        _step(
            "package",
            "Armando moldes socio_analfabetismo (+ nacional)…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_analfabetismo_adapt import (
            package_indicator_analfabetismo,
        )

        pkg = package_indicator_analfabetismo(force=bool(force_package))
    elif kind == "indicator_poblacion_ocupada":
        _step(
            "download",
            "Descargando Características económicas entidad+EUM…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_poblacion_ocupada_fetch import (
            download_cpv_poblacion_ocupada_pair,
        )

        dl = download_cpv_poblacion_ocupada_pair(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "year": dl.get("year"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador Población ocupada: Características económicas hoja 04 "
                    "(entidad mun×escolaridad + EUM pea_ocup)."
                ),
            }
        )

        _step(
            "package",
            "Armando moldes eco_poblacion_ocupada (+ nacional)…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_poblacion_ocupada_adapt import (
            package_indicator_poblacion_ocupada,
        )

        pkg = package_indicator_poblacion_ocupada(force=bool(force_package))
    elif kind == "indicator_caracteristicas_economicas":
        _step(
            "download",
            "Descargando Censos Económicos entidad+nacional (datos abiertos)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_caracteristicas_economicas_fetch import (
            download_ce_caracteristicas_pair,
        )

        dl = download_ce_caracteristicas_pair(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "year": dl.get("year"),
                "program_year": dl.get("program_year"),
                "data_year": dl.get("data_year"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador Características económicas: CE datos abiertos "
                    "(CODIGO=TOTAL DE SECTOR, ID_ESTRATO vacío; UE/H001A/A111A)."
                ),
            }
        )

        _step(
            "package",
            "Armando molde eco_caracteristicas_economicas…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_caracteristicas_economicas_adapt import (
            package_indicator_caracteristicas_economicas,
        )

        pkg = package_indicator_caracteristicas_economicas(force=bool(force_package))
    elif kind == "indicator_unidades_economicas":
        _step(
            "download",
            "Reusando/descargando ZIP DENUE estatal…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_unidades_economicas_fetch import (
            download_ue_denue_zip,
        )

        dl = download_ue_denue_zip(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "path": dl.get("path"),
                "reused_from": dl.get("reused_from"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador Unidades económicas: conteo DENUE "
                    "(geo.c_denue o ZIP) → ue_den."
                ),
            }
        )

        _step(
            "package",
            "Armando molde eco_unidades_economicas…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_unidades_economicas_adapt import (
            package_indicator_unidades_economicas,
        )

        pkg = package_indicator_unidades_economicas(force=bool(force_package))
    elif kind == "indicator_superficie_agricultura":
        _step(
            "download",
            "Descargando AMCA cuadro 07 (XLSX)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_superficie_agricultura_fetch import (
            download_amca_superficie_xlsx,
        )

        dl = download_amca_superficie_xlsx(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "path": dl.get("path"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador Superficie con agricultura: AMCA cuadro 07 → "
                    "sup_cieloabtot / sembrada total·temporal·riego (entidad activa)."
                ),
            }
        )

        _step(
            "package",
            "Armando molde eco_superficie_agricultura…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_superficie_agricultura_adapt import (
            package_indicator_superficie_agricultura,
        )

        pkg = package_indicator_superficie_agricultura(force=bool(force_package))
    elif kind == "indicator_inversion_publica":
        _step(
            "download",
            "Descargando cuadro 24.10 de la entidad activa…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_inversion_publica_fetch import (
            download_inversion_publica_xls,
        )

        dl = download_inversion_publica_xls(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("data_year") or dl.get("edition"),
                "path": dl.get("path"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")
        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador Inversión pública: cuadro 24.10 → "
                    "total_inv / gob_inv / desoc_inv / desec_inv / otras_inv "
                    "(claves CORE por nombre; entidad activa)."
                ),
            }
        )
        _step(
            "package",
            "Armando molde gov_inversion_publica…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_inversion_publica_adapt import (
            package_indicator_inversion_publica,
        )

        pkg = package_indicator_inversion_publica(force=bool(force_package))
    elif kind == "indicator_instituciones_admin":
        _step(
            "download",
            "Descargando tabulado CNGMD de estructura organizacional…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_instituciones_admin_fetch import (
            download_instituciones_admin_xlsx,
        )

        dl = download_instituciones_admin_xlsx(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("data_year") or dl.get("edition"),
                "path": dl.get("path"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")
        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador instituciones admin: hojas 1 y 4 → "
                    "total_inst / inst_central / inst_parampal / personal "
                    "(entidad activa; nacional 00000; estatal CVE_MUN 000)."
                ),
            }
        )
        _step(
            "package",
            "Armando molde gov_instituciones_admin_publica…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_instituciones_admin_adapt import (
            package_indicator_instituciones_admin,
        )

        pkg = package_indicator_instituciones_admin(force=bool(force_package))
    elif kind == "indicator_habitantes_por_policia":
        _step(
            "download",
            "Descargando Recursos humanos de Seguridad pública…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_habitantes_por_policia_fetch import (
            download_habitantes_por_policia,
        )

        dl = download_habitantes_por_policia(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("data_year") or dl.get("edition"),
                "path": dl.get("path"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")
        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Indicador habitantes por policía: suma sexostt por municipio "
                    "y población del censo latest (entidad activa)."
                ),
            }
        )
        _step(
            "package",
            "Armando molde gov_habitantes_por_policia…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_habitantes_por_policia_adapt import (
            package_indicator_habitantes_por_policia,
        )

        pkg = package_indicator_habitantes_por_policia(force=bool(force_package))
    elif kind == "indicator_viviendas_particulares":
        _step(
            "download",
            "Descargando ITER de viviendas de la entidad…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.indicator_viviendas_particulares_fetch import (
            download_viviendas_particulares,
        )

        dl = download_viviendas_particulares(force=bool(force_download), background=False)
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "path": dl.get("path"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(
                "DOWNLOAD_FAILED:" + str(dl.get("message") or dl.get("status"))
            )
        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Viviendas particulares: totales municipales del ITER "
                    "(VIVPAR_HAB y TVIVPAR) de la entidad activa."
                ),
            }
        )
        _step(
            "package",
            "Armando molde home_kpi_viviendas…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.indicator_viviendas_particulares_adapt import (
            package_indicator_viviendas_particulares,
        )

        pkg = package_indicator_viviendas_particulares(force=bool(force_package))
    elif kind == "indicator_pobreza":
        _step(
            "download",
            "Descargando CSV completo de pobreza municipal…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.explorador_pobreza_fetch import download_pobreza

        dl = download_pobreza(force=bool(force_download), background=False)
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "path": dl.get("path"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(
                "DOWNLOAD_FAILED:" + str(dl.get("message") or dl.get("status"))
            )
        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Población en pobreza: CSV nacional, año más reciente, "
                    "pobreza_poblacion de la entidad activa."
                ),
            }
        )
        _step(
            "package",
            "Armando molde home_kpi_pobreza…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.explorador_pobreza_adapt import package_explorador_pobreza

        pkg = package_explorador_pobreza(force=bool(force_package))
    elif kind == "resumen_rezago":
        _step(
            "download",
            "Descargando CSV de rezago social municipal 2020…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.explorador_rezago_fetch import download_rezago

        dl = download_rezago(force=bool(force_download), background=False)
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "path": dl.get("path"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(
                "DOWNLOAD_FAILED:" + str(dl.get("message") or dl.get("status"))
            )
        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Rezago social: CSV nacional IRS 2020, "
                    "grs de la entidad activa → municipio_resumen."
                ),
            }
        )
        _step(
            "package",
            "Armando molde municipio_resumen (grado_rezago_social)…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.explorador_rezago_adapt import package_explorador_rezago

        pkg = package_explorador_rezago(force=bool(force_package))
    elif kind == "resumen_marginacion":
        _step(
            "download",
            "Descargando base municipal de marginación (CONAPO)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.explorador_marginacion_fetch import download_marginacion

        dl = download_marginacion(force=bool(force_download), background=False)
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "path": dl.get("path"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(
                "DOWNLOAD_FAILED:" + str(dl.get("message") or dl.get("status"))
            )
        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "Marginación: base nacional IMM, "
                    "GM_YYYY de la entidad activa → municipio_resumen."
                ),
            }
        )
        _step(
            "package",
            "Armando molde municipio_resumen (grado_marginacion)…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.explorador_marginacion_adapt import (
            package_explorador_marginacion,
        )

        pkg = package_explorador_marginacion(force=bool(force_package))
    elif kind == "iter_localidad":
        _step(
            "download",
            "Descargando ITER por localidad (XLSX)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.iter_localidad_fetch import download_iter_localidades

        dl = download_iter_localidades(force=bool(force_download))
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "path": dl.get("path"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")
        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "ITER por localidad: XLSX de la entidad, sin totales de "
                    "entidad ni municipio, hacia geo.iter."
                ),
            }
        )
        _step(
            "package",
            "Armando paquete de localidades ITER…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.iter_localidad_adapt import package_iter_localidades

        pkg = package_iter_localidades(force=bool(force_package))
    elif kind == "inv_manzana":
        _step(
            "download",
            "Descargando manzanas INV (SHP)…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        from inegi_watcher.inv_manzana_fetch import download_inv_manzanas

        dl = download_inv_manzanas(force=bool(force_download), background=False)
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "edition": dl.get("edition"),
                "path": dl.get("path"),
            }
        )
        if not dl.get("ok"):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")
        steps.append(
            {
                "step": "inventory",
                "status": "skipped_indicator",
                "ok": True,
                "message": (
                    "INV manzanas: SHP de la entidad activa, sin frentes ni SCINCE, "
                    "hacia geo.c_inv."
                ),
            }
        )
        _step(
            "package",
            "Empaquetando c_inv…",
            progress=55,
            trigger=trigger,
        )
        from inegi_watcher.inv_manzana_adapt import package_inv_manzanas

        pkg = package_inv_manzanas(force=bool(force_package))
    else:
        _step(
            "download",
            "Descargando ZIP estatal a staging…",
            progress=20,
            trigger=trigger,
            upc=upc,
        )
        dl = download_state_zip(
            upc=upc, dry_run=False, force=bool(force_download), background=False
        )
        steps.append(
            {
                "step": "download",
                "status": dl.get("status"),
                "ok": bool(dl.get("ok")),
                "path": (dl.get("artifact") or {}).get("path"),
            }
        )
        if not dl.get("ok") and dl.get("status") not in (
            "already_present",
            "downloaded",
            "done",
        ):
            raise RuntimeError(f"DOWNLOAD_FAILED:{dl.get('message') or dl.get('status')}")

        _step("inventory", "Inventariando SHP…", progress=40, trigger=trigger)
        inv = inventory_state_zip(upc=upc)
        steps.append(
            {"step": "inventory", "status": inv.get("status"), "ok": bool(inv.get("ok"))}
        )
        if not inv.get("ok"):
            raise RuntimeError(f"INVENTORY_FAILED:{inv.get('message') or inv.get('status')}")

        _step("package", "Empaquetando capas visor…", progress=55, trigger=trigger)
        pkg = package_visor_for_bandeja(upc=upc, force=bool(force_package))

    steps.append(
        {
            "step": "package",
            "status": pkg.get("status"),
            "ok": bool(pkg.get("ok")) or pkg.get("status") == "package_already_present",
            "package_id": (pkg.get("package") or {}).get("package_id") or pkg.get("package_id"),
        }
    )
    if not (pkg.get("ok") or pkg.get("status") == "package_already_present"):
        raise RuntimeError(f"PACKAGE_FAILED:{pkg.get('message') or pkg.get('status')}")

    deliver_result: Optional[Dict[str, Any]] = None
    if deliver:
        _step(
            "deliver",
            "Aplicando localidades ITER a geo.iter…"
            if kind == "iter_localidad"
            else "Aplicando manzanas INV a geo.c_inv…"
            if kind == "inv_manzana"
            else "Aplicando indicador (Data Refresh)…"
            if kind
            in (
                "indicator_poblacion",
                "indicator_crecimiento",
                "indicator_edad_mediana",
                "indicator_nacimientos",
                "indicator_defunciones",
                "indicator_unidades_medicas",
                "indicator_escolaridad",
                "indicator_analfabetismo",
                "indicator_participacion_vivh",
                "indicator_servicios_vivh",
                "indicator_poblacion_ocupada",
                "indicator_caracteristicas_economicas",
                "indicator_unidades_economicas",
                "indicator_superficie_agricultura",
                "indicator_inversion_publica",
                "indicator_instituciones_admin",
                "indicator_habitantes_por_policia",
                "indicator_viviendas_particulares",
                "indicator_pobreza",
                "resumen_rezago",
                "resumen_marginacion",
            )
            else "Aplicando a AMIGO (prepare+apply+bootstrap)…",
            progress=70,
            trigger=trigger,
        )
        last_pkg = load_profile().get("last_package")
        last_pkg = last_pkg if isinstance(last_pkg, dict) else {}
        package_id = (
            (pkg.get("package") or {}).get("package_id")
            or pkg.get("package_id")
            or last_pkg.get("package_id")
        )
        if kind == "indicator_poblacion":
            from inegi_watcher.indicator_poblacion_deliver import (
                deliver_indicator_poblacion,
            )

            deliver_result = deliver_indicator_poblacion(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_crecimiento":
            from inegi_watcher.indicator_crecimiento_deliver import (
                deliver_indicator_crecimiento,
            )

            deliver_result = deliver_indicator_crecimiento(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_participacion_vivh":
            from inegi_watcher.indicator_participacion_vivh_deliver import (
                deliver_indicator_participacion_vivh,
            )

            deliver_result = deliver_indicator_participacion_vivh(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_servicios_vivh":
            from inegi_watcher.indicator_servicios_vivh_deliver import (
                deliver_indicator_servicios_vivh,
            )

            deliver_result = deliver_indicator_servicios_vivh(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_edad_mediana":
            from inegi_watcher.indicator_edad_mediana_deliver import (
                deliver_indicator_edad_mediana,
            )

            deliver_result = deliver_indicator_edad_mediana(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_nacimientos":
            from inegi_watcher.indicator_nacimientos_deliver import (
                deliver_indicator_nacimientos,
            )

            deliver_result = deliver_indicator_nacimientos(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_defunciones":
            from inegi_watcher.indicator_defunciones_deliver import (
                deliver_indicator_defunciones,
            )

            deliver_result = deliver_indicator_defunciones(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_unidades_medicas":
            from inegi_watcher.indicator_unidades_medicas_deliver import (
                deliver_indicator_unidades_medicas,
            )

            deliver_result = deliver_indicator_unidades_medicas(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_escolaridad":
            from inegi_watcher.indicator_escolaridad_deliver import (
                deliver_indicator_escolaridad,
            )

            deliver_result = deliver_indicator_escolaridad(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_analfabetismo":
            from inegi_watcher.indicator_analfabetismo_deliver import (
                deliver_indicator_analfabetismo,
            )

            deliver_result = deliver_indicator_analfabetismo(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_poblacion_ocupada":
            from inegi_watcher.indicator_poblacion_ocupada_deliver import (
                deliver_indicator_poblacion_ocupada,
            )

            deliver_result = deliver_indicator_poblacion_ocupada(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_caracteristicas_economicas":
            from inegi_watcher.indicator_caracteristicas_economicas_deliver import (
                deliver_indicator_caracteristicas_economicas,
            )

            deliver_result = deliver_indicator_caracteristicas_economicas(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_unidades_economicas":
            from inegi_watcher.indicator_unidades_economicas_deliver import (
                deliver_indicator_unidades_economicas,
            )

            deliver_result = deliver_indicator_unidades_economicas(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_superficie_agricultura":
            from inegi_watcher.indicator_superficie_agricultura_deliver import (
                deliver_indicator_superficie_agricultura,
            )

            deliver_result = deliver_indicator_superficie_agricultura(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_inversion_publica":
            from inegi_watcher.indicator_inversion_publica_deliver import (
                deliver_indicator_inversion_publica,
            )

            deliver_result = deliver_indicator_inversion_publica(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_instituciones_admin":
            from inegi_watcher.indicator_instituciones_admin_deliver import (
                deliver_indicator_instituciones_admin,
            )

            deliver_result = deliver_indicator_instituciones_admin(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_habitantes_por_policia":
            from inegi_watcher.indicator_habitantes_por_policia_deliver import (
                deliver_indicator_habitantes_por_policia,
            )

            deliver_result = deliver_indicator_habitantes_por_policia(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_viviendas_particulares":
            from inegi_watcher.indicator_viviendas_particulares_deliver import (
                deliver_indicator_viviendas_particulares,
            )

            deliver_result = deliver_indicator_viviendas_particulares(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "indicator_pobreza":
            from inegi_watcher.explorador_pobreza_deliver import deliver_explorador_pobreza

            deliver_result = deliver_explorador_pobreza(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "resumen_rezago":
            from inegi_watcher.explorador_rezago_deliver import deliver_explorador_rezago

            deliver_result = deliver_explorador_rezago(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "resumen_marginacion":
            from inegi_watcher.explorador_marginacion_deliver import (
                deliver_explorador_marginacion,
            )

            deliver_result = deliver_explorador_marginacion(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        elif kind == "iter_localidad":
            from inegi_watcher.iter_localidad_deliver import deliver_iter_localidades

            deliver_result = deliver_iter_localidades(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        else:
            deliver_result = deliver_local_package(
                package_id=str(package_id) if package_id else None,
                confirm=True,
                background=False,
                reconcile=True,
                cleanup=do_cleanup,
                user=user_snap,
            )
        steps.append(
            {
                "step": "deliver",
                "status": deliver_result.get("status"),
                "ok": bool(deliver_result.get("ok")),
            }
        )
        if not deliver_result.get("ok"):
            raise RuntimeError(
                f"DELIVER_FAILED:{deliver_result.get('message') or deliver_result.get('status')}"
            )
        # Esperar a que el progreso de deliver quede terminal si vino async residual
        prog = read_deliver_progress() or {}
        if str(prog.get("status") or "").startswith("deliver") and "error" in str(
            prog.get("status")
        ):
            raise RuntimeError(f"DELIVER_PROGRESS_ERROR:{prog.get('label')}")

    cleanup_result = None
    if deliver_result and isinstance(deliver_result.get("cleanup"), dict):
        cleanup_result = deliver_result.get("cleanup")
        steps.append(
            {
                "step": "cleanup",
                "status": (cleanup_result or {}).get("status"),
                "ok": bool((cleanup_result or {}).get("ok", True)),
                "skipped": bool((cleanup_result or {}).get("skipped")),
            }
        )

    final_status = "pipeline_done"
    id_note = (
        f" (corte {corte})"
        if kind == "ageeml" and corte
        else (f" (UPC {upc})" if upc else "")
    )
    # Indicadores: el propio deliver_result ya es el resumen (kind=indicator_mold).
    # SHP: a veces anida bajo .deliver.
    deliver_report = None
    if deliver_result:
        if isinstance(deliver_result.get("deliver"), dict):
            deliver_report = deliver_result.get("deliver")
        elif str(deliver_result.get("kind") or "") in (
            "indicator_mold",
            "resumen_mold",
        ):
            deliver_report = deliver_result
        elif deliver_result.get("layers_applied") or deliver_result.get("scopes"):
            deliver_report = deliver_result
        elif deliver_result.get("ok") and deliver_result.get("apply"):
            deliver_report = deliver_result
    derived = (
        deliver_report.get("derived")
        if isinstance(deliver_report, dict)
        else None
    )
    derived_note = ""
    if isinstance(derived, dict):
        steps.append(
            {
                "step": "municipio_conteos",
                "status": "ok" if derived.get("ok") else "error",
                "ok": bool(derived.get("ok")),
                "municipios_actualizados": derived.get("municipios_actualizados"),
            }
        )
        if derived.get("ok"):
            n_mun = derived.get("municipios_actualizados")
            derived_note = (
                f" municipio_conteos OK"
                + (f" ({n_mun} mun)" if n_mun is not None else "")
                + "."
            )
        else:
            derived_note = (
                f" Aviso municipio_conteos: {derived.get('error') or 'falló'}."
            )
    msg = (
        f"Pipe completo OK"
        + id_note
        + (
            " · staging limpiado"
            if cleanup_result
            and cleanup_result.get("ok")
            and not cleanup_result.get("skipped")
            and cleanup_result.get("status") == "deleted"
            else ""
        )
        + "."
        + derived_note
    )
    # Tras pipe exitoso con accept_latest, la edición ya está consolidada.
    novelty_after = False if accept_latest else bool(is_new)
    summary = {
        "ok": True,
        "status": final_status,
        "message": msg,
        "trigger": trigger,
        "is_new": novelty_after,
        "upc": upc,
        "corte": corte,
        "pipeline_kind": kind,
        "derived": derived,
        "steps": steps,
        "deliver": deliver_report,
        "cleanup": cleanup_result,
        "finished_at": _utc_now_iso(),
        "download": last_download_payload().get("last_download"),
    }
    write_pipeline_progress(
        {
            "status": final_status,
            "phase": "done",
            "progress": 100,
            "label": msg,
            "result": summary,
            "trigger": trigger,
        }
    )
    profile = load_profile()
    profile["last_pipeline"] = summary
    # Consolida last_run para que Health/UI no queden en new_edition tras el pipe.
    if accept_latest and (upc or corte):
        known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
        fp = str(known.get("upc") or known.get("edition") or upc or corte or "").strip()
        prev_run = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
        latest_snap = prev_run.get("latest") if isinstance(prev_run.get("latest"), dict) else None
        if not latest_snap and fp:
            latest_snap = {
                "upc": fp,
                "edition": fp,
                "corte": known.get("corte") or fp,
                "title": known.get("title") or f"Edición {fp}",
            }
        profile["last_run"] = {
            **(prev_run or {}),
            "ran_at": _utc_now_iso(),
            "ok": True,
            "status": "ok",
            "message": (
                f"Pipe completo consolidó last_known={fp}."
                if fp
                else "Pipe completo OK; sin novedad pendiente."
            ),
            "is_new": False,
            "accepted_latest": True,
            "latest": latest_snap,
        }
    if deliver:
        profile["last_pipeline_delivered"] = {
            "upc": upc,
            "corte": corte,
            "finished_at": summary["finished_at"],
        }
    save_profile(profile)
    try:
        from inegi_watcher.run_history import append_run

        hist = dict(summary)
        if isinstance(deliver_result, dict) and deliver_result.get("data_year") is not None:
            hist["data_year"] = deliver_result.get("data_year")
        if isinstance(deliver_report, dict):
            hist["deliver_package_id"] = deliver_report.get("package_id")
            hist["deliver_totals"] = deliver_report.get("totals")
        append_run(hist, source_id=sid)
    except Exception:  # noqa: BLE001
        logger.exception("run_history pipeline_done append failed")
    return {"ok": True, **summary, "progress": read_pipeline_progress()}
