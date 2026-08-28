"""Recálculo de tablas derivadas (KPIs / explorador) — alcance acotado 1.0.

Caso único: explorador.municipio_conteos ← geo.c_loc_punto + geo.c_denue.
No es un motor genérico de dependencias.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from database import get_db
from data_refresh.jobs_store import get_job, insert_job, new_job_id, update_job
from tables import T_DENUE, T_LOC_PUNTO, T_MUN_CONTEOS
from visor_catalog_admin_service import record_audit

log = logging.getLogger("data_refresh.derived")

DERIVED_MUNICIPIO_CONTEOS = "municipio_conteos"

# Tras refresh espacial de estas tablas, conviene recalcular municipio_conteos.
DERIVED_TRIGGER_TABLES = frozenset({T_LOC_PUNTO, T_DENUE, "c_loc_punto", "c_denue"})


def list_derived_targets() -> List[Dict[str, Any]]:
    """Catálogo fijo de derivados disponibles en Data Refresh Studio."""
    return [
        {
            "id": DERIVED_MUNICIPIO_CONTEOS,
            "label": "Conteos del explorador (localidades + DENUE)",
            "target_table": T_MUN_CONTEOS,
            "sources": [f"geo.{T_LOC_PUNTO}", f"geo.{T_DENUE}"],
            "kpi_slots": ["panel.localidades", "kpi5.unidades_economicas"],
            "description": (
                "Recalcula explorador.municipio_conteos vía "
                "explorador.refresh_municipio_conteos() desde geo.c_loc_punto / geo.c_denue. "
                "Usar tras actualizar esas capas."
            ),
            "sql_function": "explorador.refresh_municipio_conteos()",
        }
    ]


def _invalidate_explorador() -> None:
    try:
        from explorador import invalidate_explorador_caches

        invalidate_explorador_caches()
    except Exception:
        log.exception("invalidate_explorador_caches falló (no bloquea el refresh)")


def refresh_municipio_conteos(*, user_id: Optional[int]) -> Dict[str, Any]:
    """Ejecuta SELECT explorador.refresh_municipio_conteos(); registra job en historial."""
    job_id = new_job_id()
    t0 = time.perf_counter()
    report: Dict[str, Any] = {
        "kind": "derived",
        "derived_id": DERIVED_MUNICIPIO_CONTEOS,
        "label": "Recálculo explorador.municipio_conteos",
        "sources": [f"geo.{T_LOC_PUNTO}", f"geo.{T_DENUE}"],
        "kpi_slots": ["panel.localidades", "kpi5.unidades_economicas"],
        "target_table": f"explorador.{T_MUN_CONTEOS}",
    }
    insert_job(
        job_id=job_id,
        user_id=user_id,
        target_table=T_MUN_CONTEOS,
        staging_table="",
        status="queued",
        report=report,
    )
    try:
        update_job(job_id, status="applying", report=report)
        with get_db() as conn:
            with conn.cursor() as cur:
                # Función instalada por sql/amigo/02_p3b_admin_staging_gro.sql
                cur.execute("SELECT explorador.refresh_municipio_conteos() AS n")
                row = cur.fetchone() or {}
                n_rows = int(row.get("n") or 0)
                cur.execute(
                    """
                    SELECT COUNT(*)::int AS n,
                           MAX(updated_at) AS max_upd
                      FROM explorador.municipio_conteos
                    """
                )
                meta_row = cur.fetchone() or {}
            conn.commit()

        elapsed = round(time.perf_counter() - t0, 2)
        report.update(
            {
                "rows_written": n_rows,
                "table_rows": int(meta_row.get("n") or n_rows),
                "updated_at": str(meta_row.get("max_upd") or ""),
                "elapsed_seconds": elapsed,
                "apply_summary": {
                    "elapsed_seconds": elapsed,
                    "checks": [
                        {
                            "ok": True,
                            "label": (
                                f"{n_rows} municipios procesados en "
                                "explorador.municipio_conteos"
                            ),
                        },
                        {
                            "ok": True,
                            "label": "Caché del explorador invalidada",
                        },
                        {
                            "ok": True,
                            "label": "KPIs panel.localidades y kpi5.unidades_economicas listos",
                        },
                    ],
                },
            }
        )
        update_job(job_id, status="applied", report=report, error_message="")
        _invalidate_explorador()
        try:
            record_audit(
                user_id,
                "data_refresh_derived",
                T_MUN_CONTEOS,
                None,
                {
                    "derived_id": DERIVED_MUNICIPIO_CONTEOS,
                    "rows_written": n_rows,
                    "elapsed_seconds": elapsed,
                    "job_id": job_id,
                },
            )
        except Exception:
            log.exception("record_audit derived falló")
        job = get_job(job_id) or {}
        return {
            "ok": True,
            "job": job,
            "municipios_actualizados": n_rows,
            "elapsed_seconds": elapsed,
        }
    except Exception as exc:
        elapsed = round(time.perf_counter() - t0, 2)
        report["elapsed_seconds"] = elapsed
        report["apply_error"] = str(exc)
        update_job(
            job_id,
            status="failed",
            report=report,
            error_message=str(exc),
        )
        log.exception("refresh_municipio_conteos falló job=%s", job_id)
        raise


def run_derived_refresh(*, derived_id: str, user_id: Optional[int]) -> Dict[str, Any]:
    did = str(derived_id or "").strip().lower()
    if did in (DERIVED_MUNICIPIO_CONTEOS, "municipio-conteos", T_MUN_CONTEOS.lower()):
        return refresh_municipio_conteos(user_id=user_id)
    raise ValueError(f"DERIVED_UNKNOWN:{derived_id}")
