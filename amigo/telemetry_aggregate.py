"""Agregación diaria telemetria.evento → telemetria.resumen_diario (CORE)."""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from amigo.connection_manager import get_connection_manager

logger = logging.getLogger("amigo.telemetry.aggregate")

_scheduler_started = False
_scheduler_lock = threading.Lock()


def _day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    return start, end


def rebuild_resumen_diario(day: date) -> dict[str, Any]:
    """Recalcula resumen_diario para un día (UTC). Idempotente: DELETE + INSERT."""
    ts_from, ts_to = _day_bounds_utc(day)
    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM telemetria.resumen_diario WHERE fecha = %s",
                (day,),
            )
            deleted = cur.rowcount if cur.rowcount is not None else 0
            cur.execute(
                """
                INSERT INTO telemetria.resumen_diario (
                    fecha, tipo_evento, cve_ent, cve_mun,
                    recurso_tipo, recurso_clave, cantidad
                )
                SELECT
                    %s::date,
                    e.tipo_evento,
                    e.cve_ent,
                    e.cve_mun,
                    e.recurso_tipo,
                    e.recurso_clave,
                    COUNT(*)::bigint
                  FROM telemetria.evento e
                 WHERE e.fecha >= %s
                   AND e.fecha < %s
                 GROUP BY
                    e.tipo_evento,
                    e.cve_ent,
                    e.cve_mun,
                    e.recurso_tipo,
                    e.recurso_clave
                """,
                (day, ts_from, ts_to),
            )
            inserted = cur.rowcount if cur.rowcount is not None else 0
        conn.commit()
    out = {
        "ok": True,
        "fecha": day.isoformat(),
        "deleted_rows": int(deleted),
        "inserted_rows": int(inserted),
    }
    logger.info(
        "resumen_diario %s: deleted=%s inserted=%s",
        day.isoformat(),
        deleted,
        inserted,
    )
    return out


def rebuild_resumen_rango(
    date_from: date,
    date_to: date,
) -> dict[str, Any]:
    """Recalcula varios días inclusive (UTC)."""
    d0, d1 = date_from, date_to
    if d0 > d1:
        d0, d1 = d1, d0
    days: list[dict[str, Any]] = []
    cur = d0
    while cur <= d1:
        days.append(rebuild_resumen_diario(cur))
        cur += timedelta(days=1)
    return {
        "ok": True,
        "from": d0.isoformat(),
        "to": d1.isoformat(),
        "days": len(days),
        "results": days,
    }


def ensure_yesterday_resumen() -> Optional[dict[str, Any]]:
    """Agrega el día UTC de ayer (útil al arrancar el API)."""
    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    try:
        return rebuild_resumen_diario(yesterday)
    except Exception as exc:
        logger.warning("ensure_yesterday_resumen falló: %s", exc)
        return None


def _aggregate_hour_utc() -> int:
    raw = (os.getenv("TELEMETRY_AGGREGATE_HOUR_UTC") or "6").strip()
    try:
        h = int(raw)
    except ValueError:
        h = 6
    return max(0, min(23, h))


def _seconds_until_next_run() -> float:
    hour = _aggregate_hour_utc()
    now = datetime.now(timezone.utc)
    target = now.replace(hour=hour, minute=5, second=0, microsecond=0)
    if now >= target:
        target = target + timedelta(days=1)
    return max(30.0, (target - now).total_seconds())


def _scheduler_loop() -> None:
    # Primera pasada: asegurar ayer sin esperar al reloj; luego retención.
    ensure_yesterday_resumen()
    try:
        from amigo.telemetry_retention import run_retention_safe

        run_retention_safe()
    except Exception as exc:
        logger.warning("telemetry retention on start: %s", exc)
    while True:
        try:
            time.sleep(_seconds_until_next_run())
            ensure_yesterday_resumen()
            try:
                from amigo.telemetry_retention import run_retention_safe

                run_retention_safe()
            except Exception as exc:
                logger.warning("telemetry retention daily: %s", exc)
        except Exception as exc:
            logger.warning("telemetry aggregate scheduler: %s", exc)
            time.sleep(300)


def start_aggregate_scheduler() -> None:
    """Daemon thread: una vez al día (hora UTC configurable) recalcula ayer."""
    global _scheduler_started
    if not (os.getenv("TELEMETRY_AGGREGATE_ENABLED") or "1").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    ):
        logger.info("TELEMETRY_AGGREGATE_ENABLED=false — scheduler desactivado")
        return
    with _scheduler_lock:
        if _scheduler_started:
            return
        _scheduler_started = True
    t = threading.Thread(
        target=_scheduler_loop,
        name="telemetry-resumen-diario",
        daemon=True,
    )
    t.start()
    logger.info(
        "Scheduler resumen_diario activo (hora UTC≈%s:05)",
        _aggregate_hour_utc(),
    )
