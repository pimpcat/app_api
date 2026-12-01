"""Pruebas unitarias del motor SVTI (sin BD)."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))

from vigencia.engine import (  # noqa: E402
    FreshnessStatus,
    build_alert_key,
    calculate_review_date,
    evaluate_freshness,
)

DENUE_POLICY = {
    "frequency_type": "ANNUAL",
    "policy_mode": "calendar",
    "expected_release_month": 5,
    "expected_release_day": 1,
    "grace_period_days": 14,
    "upcoming_window_days": 30,
}

MARCO_POLICY = {
    "frequency_type": "ANNUAL",
    "policy_mode": "calendar",
    "expected_release_month": 12,
    "expected_release_day": 1,
    "grace_period_days": 14,
    "upcoming_window_days": 30,
}


def test_missing_edition():
    r = evaluate_freshness(DENUE_POLICY, None, now=date(2026, 10, 28))
    assert r.status == FreshnessStatus.TEMPORALITY_MISSING


def test_exempt():
    r = evaluate_freshness(
        {**DENUE_POLICY, "policy_mode": "exempt"},
        {"edition_label": "x"},
        now=date(2026, 10, 28),
    )
    assert r.status == FreshnessStatus.EXEMPT


def test_irregular_unknown():
    r = evaluate_freshness(
        {**DENUE_POLICY, "policy_mode": "irregular", "frequency_type": "IRREGULAR"},
        {"edition_label": "x"},
        now=date(2026, 10, 28),
    )
    assert r.status == FreshnessStatus.UNKNOWN


def test_denue_review_required_after_may_plus_grace():
    edition = {
        "edition_label": "Mayo 2025",
        "reference_period_label": "2025",
        "publication_date": "2025-05-15",
        "loaded_at": "2025-06-01",
    }
    # Ciclo siguiente a mayo 2025 = mayo 2026; en junio 2026 (+gracia 14d) → REVIEW
    r = evaluate_freshness(DENUE_POLICY, edition, now=date(2026, 6, 1))
    assert r.status == FreshnessStatus.REVIEW_REQUIRED
    assert r.review_date == date(2026, 5, 1)


def test_denue_current_before_next_cycle():
    edition = {
        "edition_label": "Mayo 2026",
        "publication_date": "2026-05-20",
        "loaded_at": "2026-05-25",
    }
    # Publicada mayo 2026 → próxima revisión mayo 2027
    r = evaluate_freshness(DENUE_POLICY, edition, now=date(2026, 10, 28))
    assert r.status == FreshnessStatus.CURRENT
    assert r.next_review_at == date(2027, 5, 1)


def test_denue_upcoming_near_review():
    edition = {
        "edition_label": "Mayo 2025",
        "publication_date": "2025-05-10",
        "loaded_at": "2025-05-15",
    }
    # review = 2026-05-01; ventana 30 días → desde 2026-04-01 upcoming
    r = evaluate_freshness(DENUE_POLICY, edition, now=date(2026, 4, 15))
    assert r.status == FreshnessStatus.UPCOMING_REVIEW


def test_marco_january_review_required():
    edition = {
        "edition_label": "Diciembre 2025",
        "publication_date": "2025-12-15",
        "loaded_at": "2025-12-20",
    }
    # Próxima revisión dic 2026; en ene 2027 (+gracia) → REVIEW
    r = evaluate_freshness(MARCO_POLICY, edition, now=date(2027, 1, 20))
    assert r.status == FreshnessStatus.REVIEW_REQUIRED
    assert r.review_date == date(2026, 12, 1)


def test_confirm_shifts_next_cycle():
    edition = {
        "edition_label": "Mayo 2025",
        "publication_date": "2025-05-10",
    }
    # Tras confirmar en oct 2026, last_reviewed fuerza ciclo → mayo 2027
    r = evaluate_freshness(
        DENUE_POLICY,
        edition,
        now=date(2026, 10, 28),
        last_reviewed_at=date(2026, 10, 28),
    )
    assert r.status == FreshnessStatus.CURRENT
    assert r.next_review_at == date(2027, 5, 1)


def test_pending_later_edition():
    r = evaluate_freshness(
        DENUE_POLICY,
        {"edition_label": "Mayo 2025"},
        now=date(2026, 10, 28),
        pending_later_edition=True,
    )
    assert r.status == FreshnessStatus.NEW_EDITION_RECORDED


def test_calculate_review_no_edition():
    assert calculate_review_date(DENUE_POLICY, None) is None


def test_alert_key_stable():
    k = build_alert_key("denue", FreshnessStatus.REVIEW_REQUIRED, edition_id=3)
    assert k == "denue:REVIEW_REQUIRED:e3"


def test_monthly_cycle_from_publication():
    policy = {
        "frequency_type": "MONTHLY",
        "policy_mode": "calendar",
        "grace_period_days": 3,
        "upcoming_window_days": 5,
    }
    edition = {
        "edition_label": "Sep 2026",
        "publication_date": "2026-09-10",
    }
    assert calculate_review_date(policy, edition) == date(2026, 10, 10)
    r = evaluate_freshness(policy, edition, now=date(2026, 10, 20))
    assert r.status == FreshnessStatus.REVIEW_REQUIRED


def test_quarterly_from_last_review():
    policy = {
        "frequency_type": "QUARTERLY",
        "policy_mode": "calendar",
        "grace_period_days": 7,
        "upcoming_window_days": 14,
    }
    edition = {"edition_label": "Q1", "publication_date": "2026-01-15"}
    nxt = calculate_review_date(
        policy, edition, last_reviewed_at=date(2026, 4, 1)
    )
    assert nxt == date(2026, 7, 1)


def test_static_exempt_no_alert_without_edition():
    policy = {
        "frequency_type": "NONE",
        "policy_mode": "exempt",
    }
    r = evaluate_freshness(
        policy, None, now=date(2026, 10, 28), requires_temporality=False
    )
    assert r.status == FreshnessStatus.EXEMPT


def test_quinquennial_economic_census():
    policy = {
        "frequency_type": "QUINQUENNIAL",
        "policy_mode": "calendar",
        "expected_release_month": 7,
        "expected_release_day": 1,
        "grace_period_days": 60,
        "upcoming_window_days": 120,
    }
    edition = {
        "edition_label": "2019",
        "publication_date": "2019-07-15",
    }
    # Publicada jul 2019 → próxima jul 2024
    assert calculate_review_date(policy, edition) == date(2024, 7, 1)
    r = evaluate_freshness(policy, edition, now=date(2026, 10, 28))
    assert r.status == FreshnessStatus.REVIEW_REQUIRED


def test_decennial_population_census():
    policy = {
        "frequency_type": "DECENNIAL",
        "policy_mode": "calendar",
        "expected_release_month": 3,
        "expected_release_day": 1,
        "grace_period_days": 90,
        "upcoming_window_days": 180,
    }
    edition = {
        "edition_label": "CPV 2020",
        "publication_date": "2021-03-15",
    }
    # Publicada mar 2021 (después del 1-mar-2021) → próxima mar 2031
    assert calculate_review_date(policy, edition) == date(2031, 3, 1)
    r = evaluate_freshness(policy, edition, now=date(2026, 10, 28))
    assert r.status == FreshnessStatus.CURRENT
    assert r.next_review_at == date(2031, 3, 1)
