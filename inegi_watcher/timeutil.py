"""Zona horaria operativa del watcher: Ciudad de México (CST, UTC−6 todo el año)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

# CDMX: desde oct 2022 sin horario de verano → America/Mexico_City = UTC−6 fijo.
try:
    from zoneinfo import ZoneInfo

    CDMX_TZ = ZoneInfo("America/Mexico_City")
except Exception:  # noqa: BLE001 — Windows sin tzdata, etc.
    CDMX_TZ = timezone(timedelta(hours=-6), name="America/Mexico_City")

CDMX_LABEL = "CDMX"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def cdmx_now() -> datetime:
    return datetime.now(CDMX_TZ)


def to_cdmx(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(CDMX_TZ)


def format_cdmx(dt_or_iso: Optional[datetime | str], *, with_label: bool = True) -> str:
    """Formato legible en hora de Ciudad de México."""
    if dt_or_iso is None or dt_or_iso == "":
        return "—"
    if isinstance(dt_or_iso, str):
        raw = dt_or_iso.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return dt_or_iso
    else:
        dt = dt_or_iso
    local = to_cdmx(dt)
    text = local.strftime("%Y-%m-%d %H:%M:%S")
    return f"{text} {CDMX_LABEL}" if with_label else text


def parse_iso_to_utc(iso: Optional[str]) -> Optional[datetime]:
    if not iso:
        return None
    raw = str(iso).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
