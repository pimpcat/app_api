"""Scheduler del watcher INEGI (multi-fuente; schedule_enabled por perfil).

Modos:
  - calendar (default): ventana mes/día en hora Ciudad de México + recurrencia.
  - interval: cada N minutos todo el año.

Recurrencia (solo modo calendar):
  mensual | semestral | anual | bianual | quinquenal | decenal
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher import profile_store
from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.pipeline import pipeline_busy, run_full_pipeline
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.service import run_dry_run
from inegi_watcher.sources import list_source_ids
from inegi_watcher.timeutil import cdmx_now, format_cdmx, to_cdmx, utc_now

logger = logging.getLogger(__name__)

_scheduler_lock = threading.Lock()
_scheduler_started = False
_last_ticks: Dict[str, Dict[str, Any]] = {}

# Periodo en años para recurrencias multi-año (ancla = schedule_anchor_year).
_RECURRENCE_YEARS = {
    "anual": 1,
    "bianual": 2,
    "quinquenal": 5,
    "decenal": 10,
}
_RECURRENCE_OK = frozenset(
    {"mensual", "semestral", "anual", "bianual", "quinquenal", "decenal"}
)


def _utc_now_iso() -> str:
    return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def _current_instance_key() -> str:
    from amigo.session_instance import get_instance_key

    return get_instance_key() or ""


def _tick_key(source_id: str) -> str:
    return f"{_current_instance_key() or 'impl'}:{source_id}"


def _get_tick(source_id: str) -> Optional[Dict[str, Any]]:
    return _last_ticks.get(_tick_key(source_id))


def _set_tick(source_id: str, **kwargs: Any) -> None:
    _last_ticks[_tick_key(source_id)] = {
        "at": _utc_now_iso(),
        "at_cdmx": format_cdmx(_utc_now_iso()),
        "source_id": source_id,
        "instance_key": _current_instance_key() or None,
        **kwargs,
    }


def scheduler_instance_keys() -> List[Optional[str]]:
    """Impl (None) + instancias federadas activas/piloto."""
    keys: List[Optional[str]] = [None]
    try:
        from amigo.martin.instances import list_federated_martin_targets

        for t in list_federated_martin_targets():
            ck = str(t.get("connection_key") or "").strip()
            if ck and ck not in keys:
                keys.append(ck)
    except Exception as exc:  # noqa: BLE001
        logger.debug("scheduler: sin instancias federadas (%s)", exc)
    return keys


def _schedule_mode(profile: Dict[str, Any]) -> str:
    mode = str(profile.get("schedule_mode") or "calendar").strip().lower()
    return mode if mode in ("calendar", "interval") else "calendar"


def schedule_recurrence(profile: Dict[str, Any]) -> str:
    raw = str(profile.get("schedule_recurrence") or "anual").strip().lower()
    # aliases
    aliases = {
        "monthly": "mensual",
        "semestrial": "semestral",
        "semianual": "semestral",
        "semi_anual": "semestral",
        "annual": "anual",
        "yearly": "anual",
        "bienal": "bianual",
        "biannual": "bianual",
        "biennial": "bianual",
        "quinquenial": "quinquenal",
        "decennial": "decenal",
    }
    raw = aliases.get(raw, raw)
    return raw if raw in _RECURRENCE_OK else "anual"


def _safe_month_day(year: int, month: int, day: int) -> date:
    try:
        return date(year, month, day)
    except ValueError:
        if month == 12:
            return date(year, 12, 31)
        return date(year, month + 1, 1) - timedelta(days=1)


def _window_days(profile: Dict[str, Any]) -> int:
    try:
        window = int(profile.get("schedule_window_days") or 21)
    except (TypeError, ValueError):
        window = 21
    return max(1, min(90, window))


def calendar_window(
    profile: Dict[str, Any],
    *,
    year: Optional[int] = None,
    month: Optional[int] = None,
) -> Tuple[date, date]:
    """Ventana [inicio, fin] inclusive en calendario CDMX."""
    today = cdmx_now().date()
    y = year if year is not None else today.year
    try:
        m = int(month if month is not None else (profile.get("schedule_month") or 12))
    except (TypeError, ValueError):
        m = 12
    m = max(1, min(12, m))
    try:
        day = int(profile.get("schedule_day") or 1)
    except (TypeError, ValueError):
        day = 1
    window = _window_days(profile)
    start = _safe_month_day(y, m, day)
    end = start + timedelta(days=window - 1)
    return start, end


def _semestral_months(profile: Dict[str, Any]) -> List[int]:
    try:
        m0 = int(profile.get("schedule_month") or 12)
    except (TypeError, ValueError):
        m0 = 12
    m0 = max(1, min(12, m0))
    m1 = ((m0 - 1 + 6) % 12) + 1
    return [m0, m1]


def _recurrence_year_ok(profile: Dict[str, Any], year: int) -> Dict[str, Any]:
    """Para bianual/quinquenal/decenal: ¿este año es de vigilancia?"""
    rec = schedule_recurrence(profile)
    period = _RECURRENCE_YEARS.get(rec)
    if not period or period <= 1:
        return {"ok": True, "recurrence": rec, "period_years": period or 1, "anchor_year": None}
    try:
        anchor = int(profile.get("schedule_anchor_year") or year)
    except (TypeError, ValueError):
        anchor = year
    due = (year - anchor) % period == 0
    return {
        "ok": due,
        "recurrence": rec,
        "period_years": period,
        "anchor_year": anchor,
        "year": year,
    }


def in_calendar_window(profile: Dict[str, Any], *, when: Optional[datetime] = None) -> Dict[str, Any]:
    if when is None:
        local = cdmx_now()
    else:
        local = to_cdmx(when)
    today = local.date()
    rec = schedule_recurrence(profile)
    try:
        hour = int(profile.get("schedule_hour_local") or 6)
    except (TypeError, ValueError):
        hour = 6
    after_hour = local.hour >= hour

    # Candidatos de ventana según recurrencia.
    candidates: List[Tuple[date, date]] = []
    if rec == "mensual":
        candidates.append(calendar_window(profile, year=today.year, month=today.month))
        # Cruce de mes: si estamos al final, también evaluar ventana del mes anterior
        # que aún no cerró (p. ej. día 1 + ventana 21 del mes previo).
        prev_month = today.month - 1 or 12
        prev_year = today.year if today.month > 1 else today.year - 1
        candidates.append(calendar_window(profile, year=prev_year, month=prev_month))
    elif rec == "semestral":
        for m in _semestral_months(profile):
            candidates.append(calendar_window(profile, year=today.year, month=m))
            # posible cruce de año en el segundo semestre
            if m >= 11:
                candidates.append(calendar_window(profile, year=today.year + 1, month=m))
            if m <= 2:
                candidates.append(calendar_window(profile, year=today.year - 1, month=m))
    else:
        # anual / bianual / quinquenal / decenal: mes/día configurados
        year_meta = _recurrence_year_ok(profile, today.year)
        if not year_meta["ok"]:
            # Fuera de año de recurrencia: reportar próxima ventana del siguiente due year.
            period = int(year_meta["period_years"] or 1)
            anchor = int(year_meta["anchor_year"] or today.year)
            # siguiente año due >= today.year
            k = max(0, (today.year - anchor + period - 1) // period)
            due_year = anchor + k * period
            if due_year < today.year:
                due_year += period
            start, end = calendar_window(profile, year=due_year)
            return {
                "active": False,
                "after_hour": after_hour,
                "should_run": False,
                "today_cdmx": today.isoformat(),
                "local_now": local.strftime("%Y-%m-%d %H:%M"),
                "hour_local": hour,
                "window_start": start.isoformat(),
                "window_end": end.isoformat(),
                "recurrence": rec,
                "recurrence_year_ok": False,
                "anchor_year": anchor,
                "period_years": period,
                "skip_reason": "outside_recurrence_year",
            }
        start, end = calendar_window(profile, year=today.year)
        if today < start and start.month == 1 and today.month == 12:
            start, end = calendar_window(profile, year=today.year + 1)
        candidates.append((start, end))

    active = False
    chosen_start, chosen_end = candidates[0]
    for start, end in candidates:
        if start <= today <= end:
            active = True
            chosen_start, chosen_end = start, end
            break
    if not active and candidates:
        # Elegir la ventana más cercana futura o la del año
        future = [c for c in candidates if c[0] >= today]
        chosen_start, chosen_end = min(future or candidates, key=lambda c: c[0])

    return {
        "active": active,
        "after_hour": after_hour,
        "should_run": active and after_hour,
        "today_cdmx": today.isoformat(),
        "local_now": local.strftime("%Y-%m-%d %H:%M"),
        "hour_local": hour,
        "window_start": chosen_start.isoformat(),
        "window_end": chosen_end.isoformat(),
        "recurrence": rec,
        "recurrence_year_ok": True,
    }


def scheduler_status() -> Dict[str, Any]:
    """Estado del scheduler para la fuente activa (+ resumen multi)."""
    sid = get_source_id()
    profile = load_profile(sid)
    mode = _schedule_mode(profile)
    win = in_calendar_window(profile) if mode == "calendar" else None
    by_source = []
    for other in list_source_ids():
        with source_context(other):
            p = load_profile(other)
            by_source.append(
                {
                    "source_id": other,
                    "schedule_enabled": bool(p.get("schedule_enabled")),
                    "enabled": bool(p.get("enabled")),
                    "last_tick": _get_tick(other) or p.get("last_schedule_tick"),
                }
            )
    try:
        anchor_year = int(profile.get("schedule_anchor_year") or 0) or None
    except (TypeError, ValueError):
        anchor_year = None
    return {
        "schedule_enabled": bool(profile.get("schedule_enabled")),
        "schedule_mode": mode,
        "schedule_recurrence": schedule_recurrence(profile),
        "schedule_anchor_year": anchor_year,
        "schedule_interval_minutes": int(profile.get("schedule_interval_minutes") or 360),
        "schedule_month": int(profile.get("schedule_month") or 12),
        "schedule_day": int(profile.get("schedule_day") or 1),
        "schedule_window_days": int(profile.get("schedule_window_days") or 21),
        "schedule_hour_local": int(profile.get("schedule_hour_local") or 6),
        "schedule_timezone": "America/Mexico_City",
        "schedule_timezone_note": "CST UTC−6 todo el año (sin horario de verano desde 2022)",
        "calendar_window": win,
        "auto_pipeline_on_new": bool(profile.get("auto_pipeline_on_new", True)),
        "source_id": sid,
        "instance_key": _current_instance_key() or None,
        "last_tick": _get_tick(sid) or profile.get("last_schedule_tick"),
        "sources": by_source,
    }


def _interval_seconds(profile: Dict[str, Any]) -> int:
    mode = _schedule_mode(profile)
    if mode == "calendar":
        win = in_calendar_window(profile)
        if win["active"] and win["after_hour"]:
            try:
                mins = int(
                    profile.get("schedule_poll_minutes_in_window")
                    or profile.get("schedule_interval_minutes")
                    or 360
                )
            except (TypeError, ValueError):
                mins = 360
            return max(30, min(mins, 24 * 60)) * 60
        return 60
    try:
        mins = int(profile.get("schedule_interval_minutes") or 360)
    except (TypeError, ValueError):
        mins = 360
    return max(15, min(mins, 24 * 60 * 7)) * 60


def run_scheduler_once(source_id: Optional[str] = None) -> Dict[str, Any]:
    """Un ciclo: dry-run; si hay novedad y auto_pipeline_on_new → pipe completo."""
    sid = source_id or get_source_id()
    with source_context(sid):
        profile = load_profile(sid)
        if not profile.get("enabled"):
            _set_tick(sid, ok=True, message="watcher disabled (enabled=false)", skipped="disabled")
            return {"ok": True, "skipped": "disabled", "source_id": sid, "last_tick": _get_tick(sid)}
        if not profile.get("schedule_enabled"):
            _set_tick(sid, ok=True, message="schedule_enabled=false", skipped="schedule_off")
            return {"ok": True, "skipped": "schedule_off", "source_id": sid, "last_tick": _get_tick(sid)}
        if pipeline_busy(sid):
            _set_tick(sid, ok=True, message="pipeline busy; tick diferido", skipped="pipeline_busy")
            return {
                "ok": True,
                "skipped": "pipeline_busy",
                "source_id": sid,
                "last_tick": _get_tick(sid),
            }

        mode = _schedule_mode(profile)
        if mode == "calendar":
            win = in_calendar_window(profile)
            if not win["active"]:
                msg = (
                    f"fuera de ventana {win['window_start']}→{win['window_end']} "
                    f"(hoy CDMX {win['today_cdmx']})"
                )
                _set_tick(sid, ok=True, message=msg, skipped="outside_window", calendar_window=win)
                profile["last_schedule_tick"] = {
                    "at": _utc_now_iso(),
                    "at_cdmx": format_cdmx(_utc_now_iso()),
                    "skipped": "outside_window",
                    "calendar_window": win,
                }
                save_profile(profile, source_id=sid)
                return {
                    "ok": True,
                    "skipped": "outside_window",
                    "source_id": sid,
                    "calendar_window": win,
                    "last_tick": _get_tick(sid),
                }
            if not win["after_hour"]:
                msg = (
                    f"en ventana pero antes de las {win['hour_local']:02d}:00 CDMX "
                    f"(ahora {win['local_now']})"
                )
                _set_tick(sid, ok=True, message=msg, skipped="before_hour", calendar_window=win)
                return {
                    "ok": True,
                    "skipped": "before_hour",
                    "source_id": sid,
                    "calendar_window": win,
                    "last_tick": _get_tick(sid),
                }

        dry = run_dry_run(force=True, accept_latest=False)
        comparison = dry.get("comparison") or {}
        is_new = bool(comparison.get("is_new"))
        profile["last_schedule_tick"] = {
            "at": _utc_now_iso(),
            "at_cdmx": format_cdmx(_utc_now_iso()),
            "is_new": is_new,
            "status": dry.get("status"),
            "upc": (comparison.get("latest") or {}).get("upc"),
            "schedule_mode": mode,
        }
        save_profile(profile, source_id=sid)

        if not is_new:
            _set_tick(sid, ok=True, message="sin novedad", is_new=False)
            return {
                "ok": True,
                "is_new": False,
                "source_id": sid,
                "dry_run": dry,
                "last_tick": _get_tick(sid),
            }

        if not bool(profile.get("auto_pipeline_on_new", True)):
            _set_tick(
                sid,
                ok=True,
                message="novedad detectada; auto_pipeline_on_new=false (solo aviso)",
                is_new=True,
            )
            return {
                "ok": True,
                "is_new": True,
                "pipeline_started": False,
                "source_id": sid,
                "dry_run": dry,
                "last_tick": _get_tick(sid),
            }

        _set_tick(sid, ok=True, message="novedad → iniciando pipe completo", is_new=True)
        pipe = run_full_pipeline(
            force_download=False,
            force_package=True,
            accept_latest=True,
            deliver=True,
            cleanup=None,
            only_if_new=False,
            background=True,
            user=None,
            trigger="schedule",
        )
        return {
            "ok": True,
            "is_new": True,
            "pipeline_started": True,
            "source_id": sid,
            "pipeline": pipe,
            "dry_run": dry,
            "last_tick": _get_tick(sid),
        }


def run_scheduler_cycle() -> int:
    """Un barrido instancia × fuente. Devuelve segundos sugeridos hasta el próximo."""
    from amigo.session_instance import instance_scope

    next_sleep = 60
    for ck in scheduler_instance_keys():
        with instance_scope(ck):
            for sid in list_source_ids():
                try:
                    with source_context(sid):
                        profile = load_profile(sid)
                        if not profile.get("schedule_enabled"):
                            continue
                        run_scheduler_once(sid)
                        next_sleep = min(next_sleep, _interval_seconds(profile))
                except profile_store.WatcherStoreUnavailable as exc:
                    # Misma BD para todas las fuentes: se omite la instancia entera,
                    # con un solo aviso, hasta que vuelva a responder.
                    logger.warning(
                        "scheduler: la instancia %s no tiene estado de watchers en BD; "
                        "se omite este barrido (%s)",
                        ck or "impl",
                        exc,
                    )
                    break
                except Exception as exc:  # noqa: BLE001
                    logger.exception("scheduler tick crash instance=%s source=%s", ck or "impl", sid)
                    _set_tick(sid, ok=False, message=f"tick_crash:{exc}"[:400])
    return next_sleep


def _scheduler_loop() -> None:
    logger.info("Scheduler Vigilancia INEGI arrancado (instancias × fuentes; America/Mexico_City)")
    while True:
        time.sleep(max(30, run_scheduler_cycle()))


def start_inegi_watcher_scheduler() -> None:
    """Daemon thread; cada perfil con schedule_enabled se tickea por separado."""
    global _scheduler_started
    raw = (os.getenv("INEGI_WATCHER_SCHEDULER_ENABLED") or "true").strip().lower()
    if raw in ("0", "false", "no", "off"):
        logger.info("INEGI_WATCHER_SCHEDULER_ENABLED=false — scheduler no arranca")
        return
    with _scheduler_lock:
        if _scheduler_started:
            return
        _scheduler_started = True
    t = threading.Thread(
        target=_scheduler_loop,
        name="inegi-watcher-scheduler",
        daemon=True,
    )
    t.start()
    logger.info(
        "Scheduler Vigilancia INEGI activo "
        "(multi-fuente; calendar/interval + recurrencia; hora CDMX UTC−6)"
    )
