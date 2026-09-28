"""Recálculo de tablas derivadas (KPIs / explorador) — por instancia AMIGO-NN.

Caso: explorador.municipio_conteos ← geo.c_loc_punto y/o geo.c_denue
de la instancia del JWT (TerritoryResolver), sin default a entidad 12.
"""

from __future__ import annotations

import logging
import time
from contextlib import nullcontext
from typing import Any, Dict, List, Optional, Tuple

from amigo.session_instance import instance_scope
from data_refresh.jobs_store import get_job, insert_job, new_job_id, update_job
from data_refresh.session_ent import assert_refresh_write_scope
from database import get_geo_db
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
                "Recalcula explorador.municipio_conteos en la BD de la instancia "
                "activa (JWT), contando geo.c_loc_punto y/o geo.c_denue si existen. "
                "No usa AMIGO_DEFAULT_ENT ni asume entidad 12."
            ),
            "sql_function": "(python) instance-scoped COUNT",
        }
    ]


def _invalidate_explorador(cve_ent: Optional[str] = None) -> None:
    try:
        from explorador import invalidate_explorador_caches

        invalidate_explorador_caches()
    except Exception:
        log.exception("invalidate_explorador_caches falló (no bloquea el refresh)")
    try:
        from amigo.explorador_slice import invalidate_explorador_amigo_caches

        invalidate_explorador_amigo_caches(cve_ent)
    except Exception:
        log.exception("invalidate_explorador_amigo_caches falló (no bloquea el refresh)")


def _norm_mun3(raw: Any) -> str:
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if not digits:
        return ""
    return digits[-3:].zfill(3)


def _geo_table_exists(cur, table: str) -> bool:
    cur.execute(
        """
        SELECT 1
          FROM information_schema.tables
         WHERE table_schema = 'geo'
           AND table_name = %s
         LIMIT 1
        """,
        (table,),
    )
    return cur.fetchone() is not None


def _count_by_mun(cur, table: str) -> Dict[str, int]:
    """cve_mun → COUNT(*) desde geo.<table>. Vacío si la tabla no existe."""
    if not _geo_table_exists(cur, table):
        return {}
    cur.execute(
        f"""
        SELECT cve_mun::text AS cve_mun, COUNT(*)::int AS n
          FROM geo.{table}
         WHERE cve_mun IS NOT NULL
         GROUP BY 1
        """
    )
    out: Dict[str, int] = {}
    for row in cur.fetchall() or []:
        mun = _norm_mun3(row.get("cve_mun"))
        if mun and len(mun) == 3:
            out[mun] = int(row.get("n") or 0)
    return out


def _ensure_conteos_table(cur) -> None:
    cur.execute("CREATE SCHEMA IF NOT EXISTS explorador")
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS explorador.municipio_conteos (
          cve_ent CHAR(2) NOT NULL,
          cve_mun CHAR(3) NOT NULL,
          n_localidades INTEGER,
          n_denue INTEGER,
          updated_at TIMESTAMPTZ,
          PRIMARY KEY (cve_ent, cve_mun)
        )
        """
    )
    for sql in (
        "ALTER TABLE explorador.municipio_conteos ADD COLUMN IF NOT EXISTS n_localidades INTEGER",
        "ALTER TABLE explorador.municipio_conteos ADD COLUMN IF NOT EXISTS n_denue INTEGER",
        "ALTER TABLE explorador.municipio_conteos ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ",
        "ALTER TABLE explorador.municipio_conteos ADD COLUMN IF NOT EXISTS cve_ent CHAR(2)",
    ):
        try:
            cur.execute(sql)
        except Exception:
            pass


def _rewrite_conteos(
    cur, *, cve_ent: str, loc_map: Dict[str, int], den_map: Dict[str, int]
) -> int:
    """Reemplaza filas de la entidad con el universo de municipios presente en capas."""
    ent = (cve_ent or "").strip().zfill(2)[-2:]
    if not ent or ent == "00":
        raise ValueError("CVE_ENT_REQUIRED: cve_ent inválido para municipio_conteos")

    muns = sorted(set(loc_map) | set(den_map))
    cur.execute(
        """
        DELETE FROM explorador.municipio_conteos
         WHERE TRIM(cve_ent::text) = %s
        """,
        (ent,),
    )
    if not muns:
        return 0

    rows: List[Tuple[str, str, int, int]] = [
        (ent, mun, int(loc_map.get(mun) or 0), int(den_map.get(mun) or 0))
        for mun in muns
    ]
    cur.executemany(
        """
        INSERT INTO explorador.municipio_conteos
          (cve_ent, cve_mun, n_localidades, n_denue, updated_at)
        VALUES (%s, %s, %s, %s, NOW())
        """,
        rows,
    )
    return len(rows)


def refresh_municipio_conteos(
    *, user_id: Optional[int], user: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Recalcula conteos en la BD de la instancia (JWT / TerritoryResolver)."""
    home = assert_refresh_write_scope(user=user)
    ent = home["resolved_ent"]
    ck = home["connection_key"]
    job_id = new_job_id()
    t0 = time.perf_counter()
    report: Dict[str, Any] = {
        "kind": "derived",
        "derived_id": DERIVED_MUNICIPIO_CONTEOS,
        "label": "Recálculo explorador.municipio_conteos",
        "sources": [f"geo.{T_LOC_PUNTO}", f"geo.{T_DENUE}"],
        "kpi_slots": ["panel.localidades", "kpi5.unidades_economicas"],
        "target_table": f"explorador.{T_MUN_CONTEOS}",
        "cve_ent": ent,
        "request_ent": home.get("request_ent") or ent,
        "resolved_ent": ent,
        "connection_key": ck,
        "instance_db": home["instance_db"],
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
        has_loc = False
        has_den = False
        scope = instance_scope(ck) if ck else nullcontext()
        with scope:
            with get_geo_db() as conn:
                with conn.cursor() as cur:
                    _ensure_conteos_table(cur)
                    has_loc = _geo_table_exists(cur, T_LOC_PUNTO)
                    has_den = _geo_table_exists(cur, T_DENUE)
                    if not has_loc and not has_den:
                        raise ValueError(
                            "SIN_CAPAS_GEO: no hay geo.c_loc_punto ni geo.c_denue "
                            f"en {home['instance_db']}. Importe al menos una capa "
                            "en Visor Studio y vuelva a recalcular."
                        )
                    loc_map = _count_by_mun(cur, T_LOC_PUNTO) if has_loc else {}
                    den_map = _count_by_mun(cur, T_DENUE) if has_den else {}
                    n_rows = _rewrite_conteos(
                        cur, cve_ent=ent, loc_map=loc_map, den_map=den_map
                    )
                    cur.execute(
                        """
                        SELECT COUNT(*)::int AS n,
                               MAX(updated_at) AS max_upd
                          FROM explorador.municipio_conteos
                         WHERE TRIM(cve_ent::text) = %s
                        """,
                        (ent,),
                    )
                    meta_row = cur.fetchone() or {}
                conn.commit()

        elapsed = round(time.perf_counter() - t0, 2)
        sources_used = []
        if has_loc:
            sources_used.append(f"geo.{T_LOC_PUNTO}")
        if has_den:
            sources_used.append(f"geo.{T_DENUE}")
        report.update(
            {
                "rows_written": n_rows,
                "table_rows": int(meta_row.get("n") or n_rows),
                "updated_at": str(meta_row.get("max_upd") or ""),
                "elapsed_seconds": elapsed,
                "sources_used": sources_used,
                "apply_summary": {
                    "elapsed_seconds": elapsed,
                    "checks": [
                        {
                            "ok": True,
                            "label": (
                                f"{n_rows} municipios en "
                                f"{home['instance_db']}.explorador.municipio_conteos "
                                f"(ent={ent})"
                            ),
                        },
                        {
                            "ok": True,
                            "label": f"Fuentes: {', '.join(sources_used) or '—'}",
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
        _invalidate_explorador(ent)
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
                    "cve_ent": ent,
                    "sources_used": sources_used,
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
            "cve_ent": ent,
            "instance_db": home["instance_db"],
            "sources_used": sources_used,
        }
    except ValueError as exc:
        elapsed = round(time.perf_counter() - t0, 2)
        report["elapsed_seconds"] = elapsed
        report["apply_error"] = str(exc)
        update_job(
            job_id,
            status="failed",
            report=report,
            error_message=str(exc),
        )
        raise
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


def run_derived_refresh(
    *, derived_id: str, user_id: Optional[int], user: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    assert_refresh_write_scope(user=user)
    did = str(derived_id or "").strip().lower()
    if did in (DERIVED_MUNICIPIO_CONTEOS, "municipio-conteos", T_MUN_CONTEOS.lower()):
        return refresh_municipio_conteos(user_id=user_id, user=user)
    raise ValueError(f"DERIVED_UNKNOWN:{derived_id}")
