"""Motor de vigencia: calcula estado a partir de política + edición activa."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum
from typing import Any, Mapping, Optional


class FreshnessStatus(str, Enum):
    CURRENT = "CURRENT"
    UPCOMING_REVIEW = "UPCOMING_REVIEW"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    NEW_EDITION_RECORDED = "NEW_EDITION_RECORDED"
    TEMPORALITY_MISSING = "TEMPORALITY_MISSING"
    EXEMPT = "EXEMPT"
    UNKNOWN = "UNKNOWN"


STATUS_MESSAGES = {
    FreshnessStatus.CURRENT: "Temporalidad registrada dentro del periodo esperado",
    FreshnessStatus.UPCOMING_REVIEW: "Próxima revisión de temporalidad",
    FreshnessStatus.REVIEW_REQUIRED: (
        "La fecha de revisión ya pasó: corresponde comprobar si existe una edición más reciente"
    ),
    FreshnessStatus.NEW_EDITION_RECORDED: (
        "Hay una edición posterior registrada; revisar su incorporación"
    ),
    FreshnessStatus.TEMPORALITY_MISSING: (
        "La temporalidad de este insumo no está registrada"
    ),
    FreshnessStatus.EXEMPT: (
        "Insumo sin temporalidad / estático: no genera avisos de revisión"
    ),
    FreshnessStatus.UNKNOWN: (
        "No se puede determinar la vigencia con los metadatos disponibles"
    ),
}

# Meses a sumar desde la ancla (publicación o última revisión) si no hay mes fijo.
_FREQ_MONTHS = {
    "MONTHLY": 1,
    "QUARTERLY": 3,
    "ANNUAL": 12,
    "BIENNIAL": 24,
    "QUINQUENNIAL": 60,  # cada 5 años
    "DECENNIAL": 120,  # cada 10 años
}

# Paso en años para calendario con mes/día esperados.
_FREQ_YEARS = {
    "ANNUAL": 1,
    "BIENNIAL": 2,
    "QUINQUENNIAL": 5,
    "DECENNIAL": 10,
}

_CALENDAR_FIXED_MONTH = frozenset(_FREQ_YEARS.keys())


@dataclass(frozen=True)
class FreshnessResult:
    status: FreshnessStatus
    reason: str
    review_date: Optional[date] = None
    next_review_at: Optional[date] = None

    @property
    def alert_worthy(self) -> bool:
        return self.status in {
            FreshnessStatus.REVIEW_REQUIRED,
            FreshnessStatus.NEW_EDITION_RECORDED,
            FreshnessStatus.TEMPORALITY_MISSING,
            FreshnessStatus.UPCOMING_REVIEW,
        }


def _as_date(value: Any) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _add_months(base: date, months: int) -> date:
    """Suma meses civiles conservando el día cuando sea posible."""
    y = base.year + (base.month - 1 + months) // 12
    m = (base.month - 1 + months) % 12 + 1
    return _safe_ymd(y, m, base.day) or base


def _safe_ymd(year: int, month: int, day: int) -> Optional[date]:
    for d in range(day, 0, -1):
        try:
            return date(year, month, d)
        except ValueError:
            continue
    return None


def _edition_anchor(active_edition: Optional[Mapping[str, Any]]) -> Optional[date]:
    if not active_edition:
        return None
    return _as_date(active_edition.get("publication_date")) or _as_date(
        active_edition.get("loaded_at")
    )


def calculate_review_date(
    policy: Mapping[str, Any],
    active_edition: Optional[Mapping[str, Any]],
    *,
    last_reviewed_at: Optional[date] = None,
) -> Optional[date]:
    """Fecha a partir de la cual corresponde revisar la fuente."""
    mode = str(policy.get("policy_mode") or "calendar").strip().lower()
    if mode in ("exempt", "irregular"):
        return None
    if mode == "manual":
        return last_reviewed_at  # next_review se fija al confirmar

    freq = str(policy.get("frequency_type") or "ANNUAL").upper()
    if freq in ("IRREGULAR", "NONE"):
        return None

    anchor = _edition_anchor(active_edition)
    day = max(1, min(31, int(policy.get("expected_release_day") or 1)))
    month = policy.get("expected_release_month")

    # Mensual / trimestral (y ciclos largos sin mes fijo): desde ancla o última revisión.
    if freq in ("MONTHLY", "QUARTERLY") or (freq in _CALENDAR_FIXED_MONTH and not month):
        base = last_reviewed_at or anchor
        if not base:
            interval = policy.get("review_interval_days")
            if interval and anchor:
                return anchor + timedelta(days=int(interval))
            return None
        months = int(_FREQ_MONTHS.get(freq) or 12)
        return _add_months(base, months)

    # Calendario con mes/día esperados (anual, bienal, quinquenio, decenio).
    if not month:
        interval = policy.get("review_interval_days")
        if interval and (anchor or last_reviewed_at):
            base = last_reviewed_at or anchor
            assert base is not None
            return base + timedelta(days=int(interval))
        return None

    month = int(month)
    years_step = int(_FREQ_YEARS.get(freq) or 1)

    if last_reviewed_at and (anchor is None or last_reviewed_at >= anchor):
        year = last_reviewed_at.year
        candidate = _safe_ymd(year, month, day)
        if candidate and candidate <= last_reviewed_at:
            candidate = _safe_ymd(year + years_step, month, day)
        return candidate

    if anchor:
        year = anchor.year
        candidate = _safe_ymd(year, month, day)
        if candidate is None:
            return None
        if anchor >= candidate:
            return _safe_ymd(year + years_step, month, day)
        return candidate

    # Sin edición: no inventar fecha de revisión automática.
    return None


def evaluate_freshness(
    policy: Optional[Mapping[str, Any]],
    active_edition: Optional[Mapping[str, Any]],
    *,
    now: Optional[date] = None,
    pending_later_edition: bool = False,
    last_reviewed_at: Optional[date] = None,
    manual_next_review: Optional[date] = None,
    requires_temporality: bool = True,
) -> FreshnessResult:
    today = now or date.today()

    if not policy:
        return FreshnessResult(
            FreshnessStatus.UNKNOWN,
            STATUS_MESSAGES[FreshnessStatus.UNKNOWN],
        )

    mode = str(policy.get("policy_mode") or "calendar").strip().lower()
    if mode == "exempt":
        return FreshnessResult(
            FreshnessStatus.EXEMPT,
            STATUS_MESSAGES[FreshnessStatus.EXEMPT],
        )

    if pending_later_edition:
        return FreshnessResult(
            FreshnessStatus.NEW_EDITION_RECORDED,
            STATUS_MESSAGES[FreshnessStatus.NEW_EDITION_RECORDED],
            next_review_at=today,
        )

    if not active_edition:
        if requires_temporality:
            return FreshnessResult(
                FreshnessStatus.TEMPORALITY_MISSING,
                STATUS_MESSAGES[FreshnessStatus.TEMPORALITY_MISSING],
            )
        return FreshnessResult(
            FreshnessStatus.UNKNOWN,
            STATUS_MESSAGES[FreshnessStatus.UNKNOWN],
        )

    if requires_temporality:
        label = (active_edition.get("edition_label") or "").strip()
        period = (active_edition.get("reference_period_label") or "").strip()
        if not label and not period:
            return FreshnessResult(
                FreshnessStatus.TEMPORALITY_MISSING,
                STATUS_MESSAGES[FreshnessStatus.TEMPORALITY_MISSING],
            )

    if mode == "manual":
        nxt = manual_next_review or _as_date(
            active_edition.get("next_review_at")
        )
        if nxt is None:
            return FreshnessResult(
                FreshnessStatus.UNKNOWN,
                STATUS_MESSAGES[FreshnessStatus.UNKNOWN],
            )
        return _status_from_dates(today, nxt, policy)

    if mode == "irregular" or str(policy.get("frequency_type") or "").upper() in (
        "IRREGULAR",
        "NONE",
    ):
        if manual_next_review:
            return _status_from_dates(today, manual_next_review, policy)
        return FreshnessResult(
            FreshnessStatus.UNKNOWN,
            STATUS_MESSAGES[FreshnessStatus.UNKNOWN],
        )

    review_date = calculate_review_date(
        policy, active_edition, last_reviewed_at=last_reviewed_at
    )
    if manual_next_review:
        review_date = manual_next_review
    if review_date is None:
        return FreshnessResult(
            FreshnessStatus.UNKNOWN,
            STATUS_MESSAGES[FreshnessStatus.UNKNOWN],
        )
    return _status_from_dates(today, review_date, policy)


def _status_from_dates(
    today: date, review_date: date, policy: Mapping[str, Any]
) -> FreshnessResult:
    upcoming = int(policy.get("upcoming_window_days") or 30)
    grace = int(policy.get("grace_period_days") or 0)
    upcoming_start = review_date - timedelta(days=upcoming)
    grace_end = review_date + timedelta(days=grace)

    if today < upcoming_start:
        return FreshnessResult(
            FreshnessStatus.CURRENT,
            STATUS_MESSAGES[FreshnessStatus.CURRENT],
            review_date=review_date,
            next_review_at=review_date,
        )
    if today <= grace_end and today < review_date:
        return FreshnessResult(
            FreshnessStatus.UPCOMING_REVIEW,
            STATUS_MESSAGES[FreshnessStatus.UPCOMING_REVIEW],
            review_date=review_date,
            next_review_at=review_date,
        )
    if today <= grace_end:
        # Dentro del margen posterior al mes esperado: aún "próxima", no alarma dura.
        return FreshnessResult(
            FreshnessStatus.UPCOMING_REVIEW,
            STATUS_MESSAGES[FreshnessStatus.UPCOMING_REVIEW],
            review_date=review_date,
            next_review_at=review_date,
        )
    return FreshnessResult(
        FreshnessStatus.REVIEW_REQUIRED,
        STATUS_MESSAGES[FreshnessStatus.REVIEW_REQUIRED],
        review_date=review_date,
        next_review_at=review_date,
    )


def build_alert_key(
    source_key: str,
    status: FreshnessStatus | str,
    *,
    edition_id: Optional[int] = None,
    next_review_at: Optional[date] = None,
) -> str:
    status_s = status.value if isinstance(status, FreshnessStatus) else str(status)
    parts = [source_key, status_s]
    if edition_id is not None:
        parts.append(f"e{edition_id}")
    if next_review_at is not None:
        parts.append(next_review_at.isoformat())
    return ":".join(parts)
