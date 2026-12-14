"""Entrega paquete local watcher → Data Refresh (prepare+apply) + bootstrap Martin.

Flujo oficial (política refresh):
  packages/mg-…/{manifest.json, c_*.zip}
    → por cada capa: enqueue → pipeline (ogr2ogr+diff) → apply (swap+índices)
    → reconcile_all (vistas tiles.* / catálogo Martin)
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from amigo_inbox.targets import resolve_spatial_target, temporality_from_item
from data_refresh.jobs_store import get_job, update_job
from data_refresh.service import apply_job, enqueue_job_from_upload, run_job_pipeline
from data_refresh.session_ent import stamp_refresh_home
from inegi_watcher.adapt import packages_root
from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.download import staging_root
from inegi_watcher.profile import load_profile, save_profile

logger = logging.getLogger(__name__)

_PROGRESS_LOCK = threading.Lock()
_DELIVER_LOCK = threading.Lock()
_deliver_threads: Dict[str, threading.Thread] = {}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def deliver_progress_path() -> Path:
    return staging_root() / "deliver_progress.json"


def deliver_reports_dir() -> Path:
    return staging_root() / "deliver_reports"


def deliver_report_path(package_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (package_id or "unknown"))
    return deliver_reports_dir() / f"{safe}.json"


def write_deliver_progress(payload: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(payload or {})
    out.setdefault("updated_at", _utc_now_iso())
    path = deliver_progress_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with _PROGRESS_LOCK:
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    return out


def read_deliver_progress() -> Optional[Dict[str, Any]]:
    path = deliver_progress_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _comparison_from_report(report: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Extrae métricas tipo Data Refresh (antes / staging / después)."""
    rep = report if isinstance(report, dict) else {}
    key_diff = rep.get("key_diff") if isinstance(rep.get("key_diff"), dict) else {}
    apply_summary = (
        rep.get("apply_summary") if isinstance(rep.get("apply_summary"), dict) else {}
    )
    prod = rep.get("production_count")
    stg = rep.get("staging_count")
    final = rep.get("final_count")
    delta = rep.get("delta_count")
    if delta is None and prod is not None and stg is not None:
        try:
            delta = int(stg) - int(prod)
        except (TypeError, ValueError):
            delta = None
    return {
        "production_count": prod,
        "staging_count": stg,
        "delta_count": delta,
        "final_count": final,
        "strategy_label": rep.get("strategy_label") or apply_summary.get("strategy_label"),
        "validation_level": (rep.get("validation") or {}).get("level")
        if isinstance(rep.get("validation"), dict)
        else None,
        "key": key_diff.get("key"),
        "would_delete": key_diff.get("would_delete"),
        "would_insert": key_diff.get("would_insert"),
        "would_keep_or_update": key_diff.get("would_keep_or_update"),
        "key_diff_skipped": bool(key_diff.get("skipped")),
        "key_diff_note": key_diff.get("note") or key_diff.get("reason"),
        "indexes_ok": apply_summary.get("indexes_ok"),
        "indexes_note": apply_summary.get("indexes_note"),
        "warnings": list(rep.get("warnings") or [])[:8],
        "infos": list(rep.get("infos") or [])[:6],
    }


def enrich_layer_result(layer: Dict[str, Any]) -> Dict[str, Any]:
    """Completa conteos/diff desde el job Data Refresh si faltan."""
    out = dict(layer or {})
    if out.get("production_count") is not None and out.get("final_count") is not None:
        return out
    jid = str(out.get("job_id") or "").strip()
    if not jid:
        return out
    try:
        job = get_job(jid) or {}
    except Exception:  # noqa: BLE001
        return out
    rep = job.get("report") if isinstance(job.get("report"), dict) else {}
    cmp_ = _comparison_from_report(rep)
    for k, v in cmp_.items():
        if out.get(k) is None and v is not None:
            out[k] = v
    if out.get("final_count") is None and rep.get("final_count") is not None:
        out["final_count"] = rep.get("final_count")
    out["job_status"] = job.get("status")
    return out


def enrich_deliver_summary(summary: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(summary, dict):
        return summary
    out = dict(summary)
    layers = out.get("layers_applied")
    if isinstance(layers, list):
        out["layers_applied"] = [
            enrich_layer_result(x) if isinstance(x, dict) else x for x in layers
        ]
    return out


def save_deliver_report(summary: Dict[str, Any]) -> Dict[str, Any]:
    """Persiste resumen consultable en staging (y copia junto al paquete)."""
    enriched = enrich_deliver_summary(dict(summary or {})) or {}
    package_id = str(enriched.get("package_id") or "unknown")
    report = {
        **enriched,
        "saved_at": _utc_now_iso(),
        "ok": True,
        "status": enriched.get("status")
        or (
            "delivered_with_reconcile_warning"
            if enriched.get("reconcile_error")
            else "delivered"
        ),
    }
    path = deliver_report_path(package_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(path)

    pkg_dir = enriched.get("package_dir")
    if pkg_dir:
        try:
            colocated = Path(str(pkg_dir)) / "deliver_report.json"
            if colocated.parent.is_dir():
                colocated.write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                report["package_report_path"] = str(colocated)
        except OSError as exc:
            logger.warning("No se pudo escribir deliver_report en paquete: %s", exc)

    # Puntero estable a la última entrega
    latest = deliver_reports_dir() / "latest.json"
    try:
        latest.write_text(
            json.dumps(
                {
                    "package_id": package_id,
                    "report_path": str(path),
                    "finished_at": report.get("finished_at"),
                    "layers_count": report.get("layers_count"),
                    "status": report.get("status"),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass
    return report


def load_deliver_report(package_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    pid = (package_id or "").strip()
    if not pid:
        latest = deliver_reports_dir() / "latest.json"
        if latest.is_file():
            try:
                meta = json.loads(latest.read_text(encoding="utf-8"))
                pid = str((meta or {}).get("package_id") or "").strip()
            except Exception:  # noqa: BLE001
                pid = ""
    if not pid:
        return None
    path = deliver_report_path(pid)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return enrich_deliver_summary(data) if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


_RUNNING_DELIVER = ("queued", "starting", "preparing", "comparing", "applying", "bootstrap", "derived")
# Sin hilo vivo (deliver ni pipe) y sin latido: la API se reinició a media entrega.
_STALE_DELIVER_SEC = 300
# Estados en curso de un job de Data Refresh (BD, compartida entre workers).
_JOB_RUNNING = ("queued", "importing", "comparing", "applying")


def _job_alive(job_id: str, *, max_age_min: int = 30) -> Optional[bool]:
    """
    True/False si el job de Data Refresh sigue vivo; None si no se pudo verificar.

    Un job en curso con latido reciente NO debe marcarse huérfano: la corrida
    puede vivir en otro worker del API. Una fila trabada deja de latir.
    """
    jid = (job_id or "").strip()
    if not jid:
        return None
    try:
        job = get_job(jid)
    except Exception:  # noqa: BLE001
        return None
    if not job:
        return False
    if str(job.get("status") or "").lower() not in _JOB_RUNNING:
        return False
    raw = str(job.get("updated_at") or "").strip()
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - ts).total_seconds()
    except ValueError:
        return None
    return age < max_age_min * 60


def _mark_stale_deliver(progress: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(progress, dict) or str(progress.get("status") or "") not in _RUNNING_DELIVER:
        return progress
    from inegi_watcher.pipeline import _progress_age_seconds, pipeline_busy_any_worker

    if _deliver_busy() or pipeline_busy_any_worker():
        return progress
    if _job_alive(str(progress.get("job_id") or "")) is not False:
        return progress
    age = _progress_age_seconds(progress)
    if age is None or age < _STALE_DELIVER_SEC:
        return progress
    stale = {
        **progress,
        "status": "error",
        "phase": "error",
        "label": (
            "Entrega interrumpida (la API se reinició o el hilo murió). "
            "Vuelva a pulsar «Aplicar a AMIGO» o «Correr todo»."
        ),
        "error": "STALE_DELIVER_PROGRESS",
        "stale_after_seconds": int(age),
        "updated_at": _utc_now_iso(),
    }
    try:
        write_deliver_progress(stale)
    except Exception:  # noqa: BLE001
        logger.warning("no se pudo marcar deliver huérfano")
    return stale


def last_deliver_payload() -> Dict[str, Any]:
    profile = load_profile()
    last = profile.get("last_deliver") if isinstance(profile.get("last_deliver"), dict) else None
    progress = _mark_stale_deliver(read_deliver_progress())
    # Preferir reporte en disco (más completo); enriquecer jobs si hace falta
    report = None
    pid = None
    if isinstance(last, dict):
        pid = str(last.get("package_id") or "").strip() or None
    if not pid and isinstance(progress, dict):
        pid = str(progress.get("package_id") or "").strip() or None
        if not pid and isinstance(progress.get("result"), dict):
            pid = str(progress["result"].get("package_id") or "").strip() or None
    report = load_deliver_report(pid) if pid else load_deliver_report(None)
    if report is None and isinstance(progress, dict) and isinstance(progress.get("result"), dict):
        # Backfill: primera consulta tras entrega antigua sin archivo de reporte
        try:
            report = save_deliver_report(progress["result"])
        except Exception as exc:  # noqa: BLE001
            logger.warning("backfill deliver report: %s", exc)
            report = enrich_deliver_summary(progress.get("result"))
    elif report is None and last:
        try:
            report = save_deliver_report(last)
        except Exception as exc:  # noqa: BLE001
            logger.warning("backfill deliver report from profile: %s", exc)
            report = enrich_deliver_summary(last)
    else:
        report = enrich_deliver_summary(report) if report else None
        if last:
            last = enrich_deliver_summary(last)

    return {
        "ok": True,
        "last_deliver": report or last,
        "progress": progress,
        "deliver_in_progress": _deliver_busy(),
        "report_path": (report or {}).get("report_path") if isinstance(report, dict) else None,
    }


def _deliver_busy(source_id: Optional[str] = None) -> bool:
    sid = source_id or get_source_id()
    t = _deliver_threads.get(sid)
    return bool(t and t.is_alive())


def _user_snapshot(user: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not user:
        return None
    out: Dict[str, Any] = {}
    for key in ("id", "username", "email", "cve_ent", "connection_key"):
        if key in user and user.get(key) is not None:
            out[key] = user.get(key)
    return out or None


def _user_id(user: Optional[Dict[str, Any]]) -> Optional[int]:
    if not user or user.get("id") is None:
        return None
    try:
        uid = int(user["id"])
        return uid if uid > 0 else None
    except (TypeError, ValueError):
        return None


def resolve_package_dir(
    *,
    package_id: Optional[str] = None,
    package_dir: Optional[str] = None,
) -> Path:
    """Resuelve carpeta del paquete local (manifest + zips)."""
    if package_dir:
        p = Path(str(package_dir)).expanduser().resolve()
        if not p.is_dir():
            raise ValueError(f"PACKAGE_DIR_NOT_FOUND:{p}")
        return p

    pid = (package_id or "").strip()
    if not pid:
        profile = load_profile()
        last = profile.get("last_package") if isinstance(profile.get("last_package"), dict) else {}
        pid = str(last.get("package_id") or "").strip()
        cached = str(last.get("package_dir") or "").strip()
        if cached:
            cp = Path(cached)
            if cp.is_dir() and (cp / "manifest.json").is_file():
                return cp.resolve()

    if not pid:
        raise ValueError(
            "MISSING_PACKAGE: empaquete primero (POST /package) o indique package_id"
        )

    candidate = packages_root() / pid
    if not candidate.is_dir():
        raise ValueError(f"PACKAGE_NOT_FOUND:{pid}")
    return candidate.resolve()


def load_local_manifest(pkg_dir: Path) -> Dict[str, Any]:
    man_path = pkg_dir / "manifest.json"
    if not man_path.is_file():
        raise ValueError(f"MANIFEST_MISSING:{man_path}")
    try:
        data = json.loads(man_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"MANIFEST_INVALID_JSON:{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("MANIFEST_NOT_OBJECT")
    items = data.get("items")
    has_items = isinstance(items, list) and bool(items)
    # Paquetes indicador (molde XLSX) no llevan items SHP.
    kind = str(data.get("kind") or "").strip()
    mold = str(data.get("mold_file") or "").strip()
    is_indicator_mold = bool(mold) or kind.startswith("indicator_")
    if not has_items and not is_indicator_mold:
        raise ValueError("MANIFEST_EMPTY_ITEMS")
    return data


def assert_package_matches_instance(
    manifest: Dict[str, Any], *, user: Optional[Dict[str, Any]] = None
) -> None:
    """Un paquete de la entidad X nunca se aplica en la instancia de la entidad Y."""
    from amigo.session_instance import ent_from_connection_key
    from inegi_watcher.territory import session_instance_ent

    pkg_ent = str((manifest or {}).get("cve_ent") or "").strip()
    if not pkg_ent:
        return
    pkg_ent = pkg_ent.zfill(2)[-2:]
    if pkg_ent == "00":
        return
    ck = str((user or {}).get("connection_key") or "").strip()
    dest = ent_from_connection_key(ck) or session_instance_ent()
    if dest and dest != pkg_ent:
        raise ValueError(
            f"INSTANCE_MISMATCH: el paquete es de la entidad {pkg_ent} y la instancia "
            f"destino es {dest}; no se aplica."
        )


def _apply_one_layer(
    *,
    pkg_dir: Path,
    package_id: str,
    item: Dict[str, Any],
    user: Optional[Dict[str, Any]],
    index: int,
    total: int,
) -> Dict[str, Any]:
    amigo_key = str(item.get("amigo_key") or "").strip().lower()
    if not amigo_key:
        raise ValueError("ITEM_SIN_AMIGO_KEY")
    target_meta = resolve_spatial_target(amigo_key)
    if not target_meta:
        raise ValueError(f"AMIGO_KEY_UNSUPPORTED:{amigo_key}")
    target_table = target_meta["target_table"]
    file_name = str(item.get("file") or f"{amigo_key}.zip").strip()
    zip_path = pkg_dir / file_name
    if not zip_path.is_file():
        raise ValueError(f"LAYER_ZIP_MISSING:{file_name}")

    phase_base = int(5 + (index / max(total, 1)) * 80)
    write_deliver_progress(
        {
            "status": "preparing",
            "phase": "prepare",
            "package_id": package_id,
            "amigo_key": amigo_key,
            "target_table": target_table,
            "index": index + 1,
            "total": total,
            "progress": phase_base,
            "label": f"Preparando {amigo_key} ({index + 1}/{total})…",
        }
    )

    content = zip_path.read_bytes()
    # Hilo de deliver no hereda ContextVar de instancia del request HTTP
    from contextlib import nullcontext

    from amigo.session_instance import instance_scope

    from amigo.session_instance import get_instance_key

    ck = str((user or {}).get("connection_key") or get_instance_key() or "").strip()
    scope = instance_scope(ck) if ck else nullcontext()
    with scope:
        job = enqueue_job_from_upload(
            content=content,
            filename=file_name,
            target_table=target_table,
            user_id=_user_id(user),
        )
    job_id = str(job.get("id") or "")
    report = dict(job.get("report") or {})
    stamp_refresh_home(report, user=user)
    temporality = temporality_from_item(item)
    report["inegi_watcher"] = {
        "package_id": package_id,
        "amigo_key": amigo_key,
        "local_path": str(zip_path),
        "temporality": temporality,
    }
    # Compat apply_job / SVTI (mismo shape que amigo_inbox)
    report["amigo_inbox"] = {
        "package_id": package_id,
        "amigo_key": amigo_key,
        "storage_path": str(zip_path),
        "temporality": temporality,
        "source": "inegi_watcher_local",
    }
    update_job(job_id, report=report)

    write_deliver_progress(
        {
            "status": "comparing",
            "phase": "pipeline",
            "package_id": package_id,
            "amigo_key": amigo_key,
            "job_id": job_id,
            "index": index + 1,
            "total": total,
            "progress": phase_base + 5,
            "label": f"Comparando {amigo_key} (Data Refresh)…",
        }
    )
    run_job_pipeline(job_id)
    job = get_job(job_id) or {}
    if job.get("status") == "failed":
        raise RuntimeError(
            f"PREPARE_FAILED:{amigo_key}:{(job.get('error_message') or 'job_failed')}"
        )
    if job.get("status") != "ready":
        raise RuntimeError(f"JOB_NOT_READY:{amigo_key}:{job.get('status')}")

    ready_report = job.get("report") if isinstance(job.get("report"), dict) else {}
    comparison = _comparison_from_report(ready_report)

    write_deliver_progress(
        {
            "status": "applying",
            "phase": "apply",
            "package_id": package_id,
            "amigo_key": amigo_key,
            "job_id": job_id,
            "index": index + 1,
            "total": total,
            "progress": phase_base + 12,
            "label": (
                f"Aplicando {amigo_key} a AMIGO "
                f"(antes={comparison.get('production_count')} → "
                f"staging={comparison.get('staging_count')})…"
            ),
            "comparison": {
                "amigo_key": amigo_key,
                **comparison,
            },
        }
    )
    applied = apply_job(
        job_id,
        user_id=_user_id(user),
        user=user,
        temporality=temporality or None,
    )
    applied_rep = (
        (applied.get("report") or {}) if isinstance(applied, dict) else {}
    )
    after = _comparison_from_report(applied_rep)
    final_count = after.get("final_count")
    if final_count is None:
        final_count = applied_rep.get("final_count")
    return {
        "amigo_key": amigo_key,
        "target_table": target_table,
        "job_id": job_id,
        "file": file_name,
        "status": "applied",
        "production_count": comparison.get("production_count"),
        "staging_count": comparison.get("staging_count"),
        "delta_count": comparison.get("delta_count"),
        "final_count": final_count,
        "strategy_label": comparison.get("strategy_label") or after.get("strategy_label"),
        "validation_level": comparison.get("validation_level"),
        "key": comparison.get("key"),
        "would_delete": comparison.get("would_delete"),
        "would_insert": comparison.get("would_insert"),
        "would_keep_or_update": comparison.get("would_keep_or_update"),
        "key_diff_skipped": comparison.get("key_diff_skipped"),
        "key_diff_note": comparison.get("key_diff_note"),
        "indexes_ok": after.get("indexes_ok"),
        "indexes_note": after.get("indexes_note"),
        "version_id": applied_rep.get("version_id"),
        "backup_table": applied_rep.get("backup_table"),
        "warnings": comparison.get("warnings") or [],
        "infos": comparison.get("infos") or [],
    }


def _run_reconcile() -> Dict[str, Any]:
    write_deliver_progress(
        {
            "status": "bootstrap",
            "phase": "reconcile",
            "progress": 92,
            "label": "Bootstrap Martin: regenerando vistas e índices (reconcile_all)…",
        }
    )
    from amigo.martin.tile_publication import reconcile_all

    return reconcile_all(validate_pg=True, smoke=False, apply_grants=True)


def _applied_amigo_keys(applied_layers: List[Dict[str, Any]]) -> set[str]:
    keys: set[str] = set()
    for x in applied_layers:
        if not isinstance(x, dict):
            continue
        for field in ("amigo_key", "target_table"):
            v = str(x.get(field) or "").strip()
            if v:
                keys.add(v)
    return keys


def _run_municipio_conteos(user: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Recalcula explorador.municipio_conteos tras apply de c_loc_punto / c_denue."""
    write_deliver_progress(
        {
            "status": "derived",
            "phase": "municipio_conteos",
            "progress": 96,
            "label": "Recalculando explorador.municipio_conteos (localidades / DENUE)…",
        }
    )
    from data_refresh.derived_refresh import refresh_municipio_conteos

    return refresh_municipio_conteos(user_id=_user_id(user), user=user)


def _promote_last_known_after_deliver(
    profile: Dict[str, Any],
    *,
    manifest: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """
    Tras apply exitoso: lo implementado pasa a last_known (mismo efecto que
    «Aceptar último como conocido»), para no seguir marcando novedad.
    """
    src = manifest.get("source") if isinstance(manifest.get("source"), dict) else {}
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    ld = (
        profile.get("last_download")
        if isinstance(profile.get("last_download"), dict)
        else {}
    )
    lp = (
        profile.get("last_package")
        if isinstance(profile.get("last_package"), dict)
        else {}
    )

    corte = (
        latest.get("corte")
        or src.get("corte")
        or src.get("edition")
        or lp.get("edition")
        or ld.get("edition")
    )
    upc = latest.get("upc") or src.get("upc") or ld.get("upc") or lp.get("upc")
    title = latest.get("title") or ld.get("title") or lp.get("title")
    edition = (
        latest.get("edition")
        or src.get("edition")
        or corte
        or ld.get("edition")
        or lp.get("edition")
    )
    published = latest.get("published") or src.get("published")

    if not str(corte or "").strip() and not str(upc or "").strip():
        return None

    known: Dict[str, Any] = {
        "title": title,
        "edition": edition,
        "upc": upc,
    }
    if corte:
        known["corte"] = str(corte).strip()
        known["published"] = published
        if not known.get("edition"):
            known["edition"] = known["corte"]
    profile["last_known"] = known

    if lr:
        lr2 = dict(lr)
        lr2["is_new"] = False
        lr2["accepted_latest"] = True
        if str(lr2.get("status") or "") == "new_edition":
            lr2["status"] = "ok"
        profile["last_run"] = lr2
    return known


def _deliver_sync(
    *,
    pkg_dir: Path,
    manifest: Dict[str, Any],
    items: List[Dict[str, Any]],
    user: Optional[Dict[str, Any]],
    reconcile: bool,
    cleanup: Optional[bool] = None,
) -> Dict[str, Any]:
    package_id = str(manifest.get("package_id") or pkg_dir.name)
    total = len(items)
    applied_layers: List[Dict[str, Any]] = []
    write_deliver_progress(
        {
            "status": "starting",
            "phase": "start",
            "package_id": package_id,
            "package_dir": str(pkg_dir),
            "total": total,
            "progress": 2,
            "label": f"Iniciando entrega de {total} capa(s)…",
        }
    )

    for idx, item in enumerate(items):
        layer_result = _apply_one_layer(
            pkg_dir=pkg_dir,
            package_id=package_id,
            item=item,
            user=user,
            index=idx,
            total=total,
        )
        applied_layers.append(layer_result)

    reconcile_meta: Optional[Dict[str, Any]] = None
    reconcile_error: Optional[str] = None
    if reconcile:
        try:
            reconcile_meta = _run_reconcile()
        except Exception as recon_exc:  # noqa: BLE001
            logger.warning("deliver reconcile_all: %s", recon_exc)
            reconcile_error = str(recon_exc)[:400]

    applied_keys = _applied_amigo_keys(applied_layers)
    derived_superficie: Optional[Dict[str, Any]] = None
    if applied_keys & {"c_mun", "c_m"}:
        try:
            from data_refresh.superficie_refresh import refresh_superficie_municipal

            sup = refresh_superficie_municipal(
                str(manifest.get("cve_ent") or ""),
                connection_key=str((user or {}).get("connection_key") or "") or None,
            )
            derived_superficie = {
                "ok": bool(sup.get("ok")),
                "escritos": sup.get("escritos"),
                "conservados": sup.get("conservados"),
                "sin_geometria": sup.get("sin_geometria"),
            }
        except Exception as sup_exc:  # noqa: BLE001
            logger.warning("deliver superficie municipal: %s", sup_exc)
            derived_superficie = {"ok": False, "error": str(sup_exc)[:400]}
    derived_meta: Optional[Dict[str, Any]] = None
    derived_error: Optional[str] = None
    if applied_keys & {"c_loc_punto", "c_denue"}:
        try:
            derived_raw = _run_municipio_conteos(user)
            derived_meta = {
                "ok": True,
                "derived_id": "municipio_conteos",
                "municipios_actualizados": derived_raw.get("municipios_actualizados"),
                "elapsed_seconds": derived_raw.get("elapsed_seconds"),
                "cve_ent": derived_raw.get("cve_ent"),
                "instance_db": derived_raw.get("instance_db"),
                "sources_used": derived_raw.get("sources_used"),
                "job_id": (derived_raw.get("job") or {}).get("id")
                if isinstance(derived_raw.get("job"), dict)
                else None,
            }
        except Exception as der_exc:  # noqa: BLE001
            logger.warning("deliver municipio_conteos: %s", der_exc)
            derived_error = str(der_exc)[:400]
            derived_meta = {
                "ok": False,
                "derived_id": "municipio_conteos",
                "error": derived_error,
            }

    if reconcile_error and derived_error:
        final_status = "delivered_with_warnings"
    elif reconcile_error:
        final_status = "delivered_with_reconcile_warning"
    elif derived_error:
        final_status = "delivered_with_derived_warning"
    else:
        final_status = "delivered"
    summary = {
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "layers_applied": applied_layers,
        "layers_count": len(applied_layers),
        "status": final_status,
        "reconcile_ok": reconcile_error is None if reconcile else None,
        "reconcile_error": reconcile_error,
        "reconcile": {
            "ok": reconcile_error is None,
            "status": (reconcile_meta or {}).get("status")
            if isinstance(reconcile_meta, dict)
            else None,
            "gro_count": (reconcile_meta or {}).get("gro_count")
            if isinstance(reconcile_meta, dict)
            else None,
            "views_ok": ((reconcile_meta or {}).get("views") or {}).get("ok")
            if isinstance((reconcile_meta or {}).get("views"), dict)
            else None,
        }
        if reconcile
        else None,
        "derived": derived_meta,
        "derived_superficie": derived_superficie,
        "derived_ok": (
            None
            if derived_meta is None
            else bool(derived_meta.get("ok")) and not derived_error
        ),
        "finished_at": _utc_now_iso(),
    }

    profile = load_profile()
    known = _promote_last_known_after_deliver(profile, manifest=manifest)
    if known:
        summary["last_known"] = known
        summary["accepted_as_last_known"] = True
    saved_report = save_deliver_report(summary)
    profile["last_deliver"] = saved_report
    save_profile(profile)

    message = (
        f"Aplicadas {len(applied_layers)} capa(s) del paquete {package_id}."
        + (
            " Bootstrap Martin OK."
            if reconcile and not reconcile_error
            else (
                f" Apply OK; bootstrap con aviso: {reconcile_error}"
                if reconcile_error
                else " (sin reconcile)."
            )
        )
    )
    if derived_meta and derived_meta.get("ok"):
        n_mun = derived_meta.get("municipios_actualizados")
        message += (
            f" municipio_conteos OK"
            + (f" ({n_mun} municipios)" if n_mun is not None else "")
            + "."
        )
    elif derived_error:
        message += f" Aviso municipio_conteos: {derived_error}"
    if known:
        label = known.get("corte") or known.get("upc") or known.get("edition")
        message += f" last_known ← {label}."
    cleanup_result = None
    profile_now = load_profile()
    do_cleanup = (
        bool(profile_now.get("cleanup_after_deliver", True))
        if cleanup is None
        else bool(cleanup)
    )
    if do_cleanup:
        try:
            from inegi_watcher.download import delete_staging

            src = manifest.get("source") if isinstance(manifest.get("source"), dict) else {}
            upc_clean = str(src.get("upc") or "").strip() or None
            if not upc_clean:
                ld = profile_now.get("last_download")
                if isinstance(ld, dict):
                    upc_clean = str(ld.get("upc") or "").strip() or None
            cleanup_result = delete_staging(
                upc=upc_clean,
                include_packages=bool(profile_now.get("cleanup_include_packages", True)),
            )
            saved_report["cleanup"] = cleanup_result
            if cleanup_result.get("ok"):
                message += " Staging limpiado."
            profile_now = load_profile()
            profile_now["last_deliver"] = saved_report
            save_profile(profile_now)
        except Exception as clean_exc:  # noqa: BLE001
            logger.warning("cleanup post-deliver: %s", clean_exc)
            cleanup_result = {"ok": False, "error": str(clean_exc)[:400]}
            saved_report["cleanup"] = cleanup_result
    else:
        cleanup_result = {"skipped": True, "reason": "cleanup_disabled"}
        saved_report["cleanup"] = cleanup_result

    write_deliver_progress(
        {
            "status": final_status,
            "phase": "done",
            "package_id": package_id,
            "progress": 100,
            "label": message,
            "result": saved_report,
            "report_path": saved_report.get("report_path"),
            "cleanup": cleanup_result,
        }
    )
    return {
        "ok": True,
        "status": final_status,
        "message": message,
        "deliver": saved_report,
        "progress": read_deliver_progress(),
        "report_path": saved_report.get("report_path"),
        "cleanup": cleanup_result,
    }


def deliver_local_package(
    *,
    package_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    amigo_keys: Optional[List[str]] = None,
    confirm: bool = False,
    background: bool = True,
    reconcile: bool = True,
    cleanup: Optional[bool] = None,
    user: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Engancha el paquete local al ciclo completo Data Refresh + bootstrap.

    confirm=True es obligatorio (escribe en geo.*).
    background=True arranca hilo y responde al instante (poll GET /deliver).
    cleanup: si None, usa profile.cleanup_after_deliver.
    """
    if not confirm:
        raise ValueError(
            "CONFIRM_REQUIRED: pase confirm=true para aplicar el paquete a AMIGO"
        )

    if _deliver_busy():
        prog = read_deliver_progress() or {}
        return {
            "ok": True,
            "status": "deliver_in_progress",
            "message": "Ya hay una entrega en curso; use GET /deliver para el progreso.",
            "progress": prog,
            "async": True,
        }

    pkg_dir = resolve_package_dir(package_id=package_id, package_dir=package_dir)
    manifest = load_local_manifest(pkg_dir)
    assert_package_matches_instance(manifest, user=user)
    items = [x for x in (manifest.get("items") or []) if isinstance(x, dict)]
    if amigo_keys:
        wanted = {str(k).strip().lower() for k in amigo_keys if str(k).strip()}
        items = [x for x in items if str(x.get("amigo_key") or "").strip().lower() in wanted]
    if not items:
        raise ValueError("NO_ITEMS_TO_DELIVER")

    user_snap = _user_snapshot(user)

    if background:
        write_deliver_progress(
            {
                "status": "queued",
                "phase": "queued",
                "package_id": str(manifest.get("package_id") or pkg_dir.name),
                "package_dir": str(pkg_dir),
                "total": len(items),
                "progress": 1,
                "label": "Entrega en cola…",
            }
        )

        sid = get_source_id()

        def _worker() -> None:
            with source_context(sid):
                try:
                    _deliver_sync(
                        pkg_dir=pkg_dir,
                        manifest=manifest,
                        items=items,
                        user=user_snap,
                        reconcile=bool(reconcile),
                        cleanup=cleanup,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.exception("deliver_local_package failed")
                    write_deliver_progress(
                        {
                            "status": "error",
                            "phase": "error",
                            "progress": 100,
                            "label": f"Error en entrega: {exc}"[:400],
                            "error": str(exc)[:800],
                            "package_id": str(manifest.get("package_id") or pkg_dir.name),
                            "source_id": sid,
                        }
                    )

        with _DELIVER_LOCK:
            if _deliver_busy(sid):
                return {
                    "ok": True,
                    "status": "deliver_in_progress",
                    "message": "Ya hay una entrega en curso.",
                    "source_id": sid,
                    "progress": read_deliver_progress(),
                    "async": True,
                }
            from inegi_watcher.context import context_thread

            t = context_thread(
                _worker,
                name=f"inegi-watcher-deliver-{sid}",
                daemon=True,
            )
            _deliver_threads[sid] = t
            t.start()

        return {
            "ok": True,
            "status": "deliver_started",
            "message": (
                f"Entrega iniciada: {len(items)} capa(s) → prepare/apply + bootstrap. "
                "Consulte GET /api/admin/inegi-watcher/deliver"
            ),
            "package_id": str(manifest.get("package_id") or pkg_dir.name),
            "package_dir": str(pkg_dir),
            "items_count": len(items),
            "async": True,
            "progress": read_deliver_progress(),
        }

    return _deliver_sync(
        pkg_dir=pkg_dir,
        manifest=manifest,
        items=items,
        user=user_snap,
        reconcile=bool(reconcile),
        cleanup=cleanup,
    )
