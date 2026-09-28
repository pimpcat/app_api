"""Tests flags Martin para Visor Studio (reload vs restart)."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def tiles_publication(monkeypatch):
    monkeypatch.setenv("MARTIN_PUBLICATION_MODE", "tiles")
    monkeypatch.setenv("MARTIN_RELOAD_INTERVAL", "10s")


def test_martin_publication_flags_tiles(monkeypatch):
    monkeypatch.setenv("MARTIN_PUBLICATION_MODE", "tiles")
    monkeypatch.setenv("MARTIN_RELOAD_INTERVAL", "15s")
    from visor_martin_status import martin_publication_flags

    flags = martin_publication_flags()
    assert flags["publication_mode"] == "tiles"
    assert flags["uses_hot_reload"] is True
    assert flags["reload_interval_hint_s"] == 15


def test_martin_status_tiles_pending_reload():
    from visor_martin_status import martin_status_from_wait

    status = martin_status_from_wait(
        {
            "table": "mi_capa",
            "in_martin": False,
            "martin_available": True,
            "timed_out": False,
        },
        bootstrap={"needs_martin_reload": True},
    )
    assert status["pending_martin"] is True
    assert status["needs_martin_reload"] is True
    assert status["needs_martin_restart"] is False
    assert "10" in status["message"]


def test_martin_status_tiles_in_martin_clears_flags():
    from visor_martin_status import martin_status_from_wait

    status = martin_status_from_wait(
        {
            "table": "mi_capa",
            "in_martin": True,
            "martin_available": True,
        },
        bootstrap={"needs_martin_reload": True, "needs_martin_restart": True},
    )
    assert status["in_martin"] is True
    assert status["pending_martin"] is False
    assert status["needs_martin_reload"] is False
    assert status["needs_martin_restart"] is False


def test_martin_status_tiles_martin_down():
    from visor_martin_status import martin_status_from_wait

    status = martin_status_from_wait(
        {
            "table": "mi_capa",
            "in_martin": False,
            "martin_available": False,
        }
    )
    assert status["needs_martin_restart"] is True
    assert status["pending_martin"] is False
    assert status["needs_martin_reload"] is False


def test_martin_status_legacy_missing_table(monkeypatch):
    monkeypatch.setenv("MARTIN_PUBLICATION_MODE", "legacy_yaml")
    from visor_martin_status import martin_status_from_wait

    status = martin_status_from_wait(
        {
            "table": "mi_capa",
            "in_martin": False,
            "martin_available": True,
        }
    )
    assert status["uses_hot_reload"] is False
    assert status["needs_martin_restart"] is True
    assert status["pending_martin"] is True
    assert status["needs_martin_reload"] is False
    assert "restart martin_thematic" in status["message"].lower()


def test_martin_status_from_publish_result_published(monkeypatch):
    monkeypatch.setenv("MARTIN_PUBLICATION_MODE", "tiles")

    def fake_has_table(name: str) -> bool:
        return name == "foo_bar"

    monkeypatch.setattr("visor_martin_ready.martin_has_table", fake_has_table)

    from visor_martin_status import martin_status_from_publish_result

    status = martin_status_from_publish_result(
        {
            "status": "PUBLISHED",
            "table": "foo_bar",
            "bootstrap": {"needs_martin_reload": True},
        }
    )
    assert status["in_martin"] is True
    assert status["needs_martin_restart"] is False
