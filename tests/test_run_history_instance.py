"""Historial de corridas por instancia (revisión 3.4): sin mezclar entidades."""

from __future__ import annotations

import json
from pathlib import Path


def _setup(tmp_path, monkeypatch):
    from inegi_watcher import run_history as rh

    monkeypatch.setattr(rh, "staging_root", lambda sid=None: tmp_path)
    return rh


def _append(rh, key, message):
    from amigo.session_instance import instance_scope

    with instance_scope(key):
        return rh.append_run(
            {"ok": True, "status": "ok", "message": message}, source_id="denue"
        )


def _make_legacy(record):
    """Simula un registro previo al campo instance_key."""
    path = Path(record["path"])
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("instance_key", None)
    path.write_text(json.dumps(data), encoding="utf-8")
    index_path = path.parent / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    for item in index["runs"]:
        if item["run_id"] == record["run_id"]:
            item.pop("instance_key", None)
    index_path.write_text(json.dumps(index), encoding="utf-8")


def test_run_history_filters_by_instance(tmp_path, monkeypatch):
    rh = _setup(tmp_path, monkeypatch)
    from amigo.session_instance import instance_scope

    r17 = _append(rh, "amigo_17_mor", "morelos")
    r22 = _append(rh, "amigo_22_que", "queretaro")

    with instance_scope("amigo_17_mor"):
        res = rh.list_runs(source_id="denue")
        assert res["instance_key"] == "amigo_17_mor"
        assert [r["run_id"] for r in res["runs"]] == [r17["run_id"]]
        assert rh.get_run(r17["run_id"], source_id="denue")["message"] == "morelos"
        assert rh.get_run(r22["run_id"], source_id="denue") is None

    with instance_scope("amigo_22_que"):
        res = rh.list_runs(source_id="denue")
        assert [r["run_id"] for r in res["runs"]] == [r22["run_id"]]
        assert rh.get_run(r17["run_id"], source_id="denue") is None
        assert rh.get_run(r22["run_id"], source_id="denue")["message"] == "queretaro"

    # Explícito desde fuera de una sesión.
    assert [
        r["run_id"] for r in rh.list_runs(source_id="denue", instance_key="amigo_17_mor")["runs"]
    ] == [r17["run_id"]]


def test_run_history_legacy_visible_in_impl(tmp_path, monkeypatch):
    rh = _setup(tmp_path, monkeypatch)
    from amigo.session_instance import instance_scope

    legacy = _append(rh, "amigo_17_mor", "viejo")
    _make_legacy(legacy)

    # Sin sesión = impl: los registros legacy siguen visibles y se pueden abrir.
    res = rh.list_runs(source_id="denue")
    assert res["instance_key"] == "impl"
    assert [r["run_id"] for r in res["runs"]] == [legacy["run_id"]]
    assert rh.get_run(legacy["run_id"], source_id="denue")["message"] == "viejo"

    # Desde otra instancia ya no se ve.
    with instance_scope("amigo_17_mor"):
        assert rh.list_runs(source_id="denue")["runs"] == []
        assert rh.get_run(legacy["run_id"], source_id="denue") is None
