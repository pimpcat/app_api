"""Salvaguardas de la baja de instancias (sin tocar BD)."""

from __future__ import annotations

import pytest

from amigo import nodo_decommission as nd
from amigo.nodo_provision import ProvisionError


def _inv(**over):
    base = {
        "cve_ent": "17",
        "instancia": {"connection_key": "amigo_17_mor"},
        "database": {"name": "AMIGO-17-MOR", "exists": True},
        "package_dir": None,
        "package_exists": False,
        "cartography_override": False,
        "env_connection_map": False,
        "estado": "PILOTO",
        "requires_force": False,
        "blockers": [],
    }
    base.update(over)
    return base


def _no_side_effects(monkeypatch):
    calls = []
    for name in ("_mark_inactive", "_drop_database", "_delete_instancia_row", "_reconcile_martin_safe", "_audit"):
        monkeypatch.setattr(nd, name, lambda *a, _n=name, **k: calls.append(_n) or 1)
    monkeypatch.setattr(nd, "reset_connection_manager", lambda: None)
    return calls


def test_blockers_stop_before_any_change(monkeypatch):
    calls = _no_side_effects(monkeypatch)
    monkeypatch.setattr(nd, "inventory", lambda e: _inv(blockers=["es la BD impl"]))
    with pytest.raises(ProvisionError) as exc:
        nd.decommission_instance("17", confirm="AMIGO-17-MOR")
    assert exc.value.code == "BLOCKED"
    assert calls == []


def test_confirm_must_match_database_name(monkeypatch):
    calls = _no_side_effects(monkeypatch)
    monkeypatch.setattr(nd, "inventory", lambda e: _inv())
    with pytest.raises(ProvisionError) as exc:
        nd.decommission_instance("17", confirm="amigo-17-mor")
    assert exc.value.code == "CONFIRM_MISMATCH"
    assert calls == []


def test_active_instance_requires_force(monkeypatch):
    calls = _no_side_effects(monkeypatch)
    monkeypatch.setattr(nd, "inventory", lambda e: _inv(estado="ACTIVA", requires_force=True))
    with pytest.raises(ProvisionError) as exc:
        nd.decommission_instance("17", confirm="AMIGO-17-MOR")
    assert exc.value.code == "ESTADO_ACTIVA"
    assert calls == []


def test_happy_path_unfederates_before_drop(monkeypatch):
    calls = _no_side_effects(monkeypatch)
    monkeypatch.setattr(nd, "inventory", lambda e: _inv())
    out = nd.decommission_instance("17", confirm="AMIGO-17-MOR")
    assert out["ok"] is True
    assert calls.index("_mark_inactive") < calls.index("_drop_database")
    assert calls.index("_reconcile_martin_safe") < calls.index("_drop_database")
    assert "_delete_instancia_row" in calls
