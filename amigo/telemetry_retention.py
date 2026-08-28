"""T9 — Retención: purga de telemetria.evento / sesion (resumen configurable)."""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from amigo.connection_manager import get_connection_manager

logger = logging.getLogger("amigo.telemetry.retention")


def _env_flag(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def retention_config() -> dict[str, Any]:
    """Política efectiva (días). 0 en resumen = no purgar resumen_diario."""
    return {
        "enabled": _env_flag("TELEMETRY_RETENTION_ENABLED", True),
        "evento_days": max(1, _env_int("TELEMETRY_RETENTION_EVENTO_DAYS", 365)),
        "sesion_days": max(1, _env_int("TELEMETRY_RETENTION_SESION_DAYS", 365)),
        "resumen_days": max(0, _env_int("TELEMETRY_RETENTION_RESUMEN_DAYS", 0)),
    }


def _cutoff_ts(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def _ensure_resumen_before_purge(cutoff: datetime) -> list[str]:
    """Recalcula resumen_diario para cada día UTC con eventos anteriores al corte."""
    from amigo.telemetry_aggregate import rebuild_resumen_diario

    mgr = get_connection_manager()
    days: list[date] = []
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT (e.fecha AT TIME ZONE 'UTC')::date AS d
                  FROM telemetria.evento e
                 WHERE e.fecha < %s
                 ORDER BY 1
                """,
                (cutoff,),
            )
            for row in cur.fetchall() or []:
                d = row.get("d") if isinstance(row, dict) else row[0]
                if d is not None:
                    days.append(d if isinstance(d, date) else date.fromisoformat(str(d)[:10]))
    rebuilt: list[str] = []
    for d in days:
        rebuild_resumen_diario(d)
        rebuilt.append(d.isoformat())
    return rebuilt


def run_retention(*, dry_run: bool = False) -> dict[str, Any]:
    """
    Purga eventos/sesiones viejos.
    Antes de borrar eventos: asegura resumen_diario de esos días (idempotente).
    resumen_days=0 → no borra telemetria.resumen_diario.
    """
    cfg = retention_config()
    if not cfg["enabled"] and not dry_run:
        return {"ok": True, "skipped": True, "reason": "TELEMETRY_RETENTION_ENABLED=false", **cfg}

    evento_cut = _cutoff_ts(int(cfg["evento_days"]))
    sesion_cut = _cutoff_ts(int(cfg["sesion_days"]))
    resumen_days = int(cfg["resumen_days"])
    resumen_cut: Optional[date] = None
    if resumen_days > 0:
        resumen_cut = (datetime.now(timezone.utc) - timedelta(days=resumen_days)).date()

    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*)::bigint AS n FROM telemetria.evento WHERE fecha < %s",
                (evento_cut,),
            )
            n_evento = int((cur.fetchone() or {}).get("n") or 0)
            cur.execute(
                """
                SELECT COUNT(*)::bigint AS n
                  FROM telemetria.sesion s
                 WHERE s.iniciada_en < %s
                   AND NOT EXISTS (
                        SELECT 1 FROM telemetria.evento e
                         WHERE e.sesion_id = s.sesion_id
                   )
                """,
                (sesion_cut,),
            )
            n_sesion = int((cur.fetchone() or {}).get("n") or 0)
            n_resumen = 0
            if resumen_cut is not None:
                cur.execute(
                    "SELECT COUNT(*)::bigint AS n FROM telemetria.resumen_diario WHERE fecha < %s",
                    (resumen_cut,),
                )
                n_resumen = int((cur.fetchone() or {}).get("n") or 0)

    out: dict[str, Any] = {
        "ok": True,
        "dry_run": dry_run,
        "cutoff_evento": evento_cut.isoformat(),
        "cutoff_sesion": sesion_cut.isoformat(),
        "cutoff_resumen": resumen_cut.isoformat() if resumen_cut else None,
        "would_delete": {
            "evento": n_evento,
            "sesion_huerfana": n_sesion,
            "resumen_diario": n_resumen,
        },
        **cfg,
    }

    if dry_run:
        return out

    rebuilt = []
    if n_evento > 0:
        try:
            rebuilt = _ensure_resumen_before_purge(evento_cut)
        except Exception as exc:
            logger.warning("retención: no se pudo asegurar resumen antes de purge: %s", exc)
            return {
                **out,
                "ok": False,
                "error": "RESUMEN_BEFORE_PURGE_FAILED",
                "message": str(exc)[:300],
            }

    deleted_evento = deleted_sesion = deleted_resumen = 0
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            if n_evento > 0:
                cur.execute(
                    "DELETE FROM telemetria.evento WHERE fecha < %s",
                    (evento_cut,),
                )
                deleted_evento = int(cur.rowcount or 0)
            cur.execute(
                """
                DELETE FROM telemetria.sesion s
                 WHERE s.iniciada_en < %s
                   AND NOT EXISTS (
                        SELECT 1 FROM telemetria.evento e
                         WHERE e.sesion_id = s.sesion_id
                   )
                """,
                (sesion_cut,),
            )
            deleted_sesion = int(cur.rowcount or 0)
            if resumen_cut is not None and n_resumen > 0:
                cur.execute(
                    "DELETE FROM telemetria.resumen_diario WHERE fecha < %s",
                    (resumen_cut,),
                )
                deleted_resumen = int(cur.rowcount or 0)
        conn.commit()

    out["deleted"] = {
        "evento": deleted_evento,
        "sesion_huerfana": deleted_sesion,
        "resumen_diario": deleted_resumen,
    }
    out["resumen_rebuilt_days"] = rebuilt
    logger.info(
        "retención: deleted evento=%s sesion=%s resumen=%s (rebuilt %s días)",
        deleted_evento,
        deleted_sesion,
        deleted_resumen,
        len(rebuilt),
    )
    return out


def run_retention_safe() -> Optional[dict[str, Any]]:
    """Para scheduler: nunca lanza."""
    if not retention_config()["enabled"]:
        return None
    try:
        return run_retention(dry_run=False)
    except Exception as exc:
        logger.warning("run_retention_safe: %s", exc)
        return None
