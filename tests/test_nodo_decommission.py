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
    for name in (
        "_mark_inactive",
        "_drop_database",
        "_delete_instancia_row",
        "_reconcile_martin_safe",
        "_audit",
        "_watcher_artifacts",
        "_clean_watcher_artifacts",
        "_pg_dump_database",
    ):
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


def test_backup_runs_before_any_change(monkeypatch):
    calls = _no_side_effects(monkeypatch)
    monkeypatch.setattr(nd, "inventory", lambda e: _inv())
    out = nd.decommission_instance(
        "17", confirm="AMIGO-17-MOR", backup_database=True
    )
    assert out["steps"]["database_backup"] == 1
    assert calls.index("_pg_dump_database") < calls.index("_mark_inactive")


def test_pg_dump_command_uses_conninfo(monkeypatch, tmp_path):
    from pathlib import Path

    calls = {}

    class _P:
        returncode = 0
        stderr = ""
        stdout = ""

    def _run(cmd, **kw):
        calls["cmd"] = cmd
        calls["env"] = kw.get("env")
        Path(cmd[-1]).write_bytes(b"dump")
        return _P()

    monkeypatch.setattr(
        nd,
        "provisioner_dsn_for_database",
        lambda db: f"postgresql://postgres:secret@db_mapas:5432/{db}",
    )
    monkeypatch.setattr("subprocess.run", _run)
    out = nd._pg_dump_database("AMIGO-17-MOR", tmp_path / "bk")
    cmd = calls["cmd"]
    assert cmd[0] == "pg_dump" and "-Fc" in cmd
    assert cmd[cmd.index("-h") + 1] == "db_mapas"
    assert cmd[cmd.index("-p") + 1] == "5432"
    assert cmd[cmd.index("-U") + 1] == "postgres"
    assert cmd[cmd.index("-d") + 1] == "AMIGO-17-MOR"
    assert calls["env"]["PGPASSWORD"] == "secret"
    assert out["path"].endswith("AMIGO-17-MOR.backup")
    assert out["bytes"] == 4


def test_pg_dump_failure_blocks_deletion(monkeypatch, tmp_path):
    class _P:
        returncode = 1
        stderr = "disk full"
        stdout = ""

    monkeypatch.setattr(
        nd, "provisioner_dsn_for_database", lambda db: f"postgresql://u:p@h:5432/{db}"
    )
    monkeypatch.setattr("subprocess.run", lambda cmd, **kw: _P())
    with pytest.raises(ProvisionError) as exc:
        nd._pg_dump_database("AMIGO-17-MOR", tmp_path / "bk")
    assert exc.value.code == "BACKUP_FAILED"
    assert "disk full" in exc.value.message
