"""Watchers por instancia: estado en BD de la instancia, territorio desde la sesión."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import pytest


def _write_recipe(path: Path, **extra) -> None:
    doc = {
        "version": 1,
        "source_id": "denue",
        "source_key": "denue",
        "pipeline_kind": "denue",
        "state_zip_url_template": "https://x/denue_{cve_ent}_shp.zip",
        "cve_ent": "12",
        "slug": "guerrero",
        "schedule_enabled": True,
        "last_known": {"edition": "2026/11"},
        "last_run": {"ok": True},
    }
    doc.update(extra)
    path.write_text(json.dumps(doc), encoding="utf-8")


@pytest.fixture()
def store(tmp_path: Path, monkeypatch):
    from inegi_watcher import profile as prof
    from inegi_watcher import profile_store as ps

    path = tmp_path / "denue.json"
    _write_recipe(path)
    monkeypatch.setattr(prof, "profile_candidates", lambda *a, **k: [path])
    monkeypatch.setattr(prof, "profile_path", lambda *a, **k: path)
    monkeypatch.setenv(ps.STORE_ENV, "db")
    prof._state_cache.clear()
    db: dict = {}
    saved: list = []

    def _load(sid):
        return db.get(sid, ps._Missing(db.get("__impl__", False)))

    def _save(sid, state):
        db[sid] = dict(state)
        saved.append(sid)
        return True

    monkeypatch.setattr(ps, "load_state", _load)
    monkeypatch.setattr(ps, "save_state", _save)
    yield {"path": path, "db": db, "saved": saved, "prof": prof}
    prof._state_cache.clear()


def test_split_profile_keys():
    from inegi_watcher.profile_store import is_instance_key, split_profile

    for k in ("cve_ent", "slug", "enabled", "schedule_month", "last_known", "last_run"):
        assert is_instance_key(k)
    for k in ("catalog_url", "state_zip_url_template", "template_id", "source_id"):
        assert not is_instance_key(k)
    recipe, state = split_profile({"catalog_url": "u", "cve_ent": "12", "last_run": {}})
    assert recipe == {"catalog_url": "u"}
    assert set(state) == {"cve_ent", "last_run"}


def test_new_instance_starts_blank(store):
    p = store["prof"].load_profile("denue")
    assert p["cve_ent"] == ""
    assert p["slug"] == ""
    assert p["schedule_enabled"] is False
    assert p["last_run"] is None
    assert not (p.get("last_known") or {}).get("edition")
    assert p["state_zip_url_template"].endswith("denue_{cve_ent}_shp.zip")
    assert store["saved"] == []


def test_impl_inherits_legacy_json_state_once(store):
    store["db"]["__impl__"] = True
    p = store["prof"].load_profile("denue")
    assert p["cve_ent"] == "12"
    assert p["last_known"]["edition"] == "2026/11"
    assert store["saved"] == ["denue"]
    assert store["db"]["denue"]["cve_ent"] == "12"


def test_save_writes_state_to_db_and_recipe_to_json(store):
    prof = store["prof"]
    store["db"]["denue"] = {"cve_ent": "17", "slug": "morelos", "last_known": {}}
    cur = prof.load_profile("denue")
    cur["last_run"] = {"ok": True, "status": "new_edition"}
    cur["catalog_url"] = "https://nuevo"
    prof.save_profile(cur, source_id="denue")
    assert store["db"]["denue"]["last_run"]["status"] == "new_edition"
    assert store["db"]["denue"]["cve_ent"] == "17"
    on_disk = json.loads(store["path"].read_text(encoding="utf-8"))
    assert on_disk["catalog_url"] == "https://nuevo"
    assert on_disk["cve_ent"] == "12"
    assert on_disk["last_run"] == {"ok": True}


def test_territory_from_session_and_mismatch():
    from amigo.session_instance import instance_scope
    from inegi_watcher.territory import (
        TerritoryMismatchError,
        default_watcher_cve_ent,
        resolve_watcher_territory,
    )

    with instance_scope("amigo_17_mor"):
        t = resolve_watcher_territory({"cve_ent": "", "slug": ""})
        assert t["cve_ent"] == "17"
        assert default_watcher_cve_ent() == "17"
        with pytest.raises(TerritoryMismatchError):
            resolve_watcher_territory({"cve_ent": "12", "source_id": "denue"})
    with instance_scope("amigo_12_gro"):
        assert resolve_watcher_territory({"cve_ent": "12", "slug": "guerrero"})["cve_ent"] == "12"


def test_context_thread_keeps_instance():
    from amigo.session_instance import get_instance_key, instance_scope
    from inegi_watcher.context import context_thread

    seen = {}

    def _w():
        seen["key"] = get_instance_key()

    with instance_scope("amigo_17_mor"):
        t = context_thread(_w, name="t")
    t.start()
    t.join(5)
    assert seen["key"] == "amigo_17_mor"
    assert threading.current_thread() is not t


def test_deliver_refuses_package_of_other_entity():
    from amigo.session_instance import instance_scope
    from inegi_watcher.deliver import assert_package_matches_instance

    with instance_scope("amigo_17_mor"):
        with pytest.raises(ValueError, match="INSTANCE_MISMATCH"):
            assert_package_matches_instance({"cve_ent": "12"})
        assert_package_matches_instance({"cve_ent": "17"})
        assert_package_matches_instance({"cve_ent": "00"})
        assert_package_matches_instance({})
    with pytest.raises(ValueError, match="INSTANCE_MISMATCH"):
        assert_package_matches_instance({"cve_ent": "12"}, user={"connection_key": "amigo_17_mor"})


def test_indicator_job_refuses_other_entity():
    from amigo.session_instance import instance_scope
    from data_refresh.indicator_refresh import _assert_ent_matches_session

    with instance_scope("amigo_17_mor"):
        with pytest.raises(ValueError, match="INSTANCE_MISMATCH"):
            _assert_ent_matches_session("12")
        _assert_ent_matches_session("17")
        _assert_ent_matches_session("00")
    _assert_ent_matches_session("12")


def test_mismatch_maps_to_409():
    from http_errors import http_error

    exc = http_error(400, "TERRITORY_MISMATCH: x", error="OTRO")
    assert exc.status_code == 409
    assert exc.detail["error"] == "TERRITORY_MISMATCH"
    assert http_error(400, "otra cosa").status_code == 400


def test_scheduler_iterates_each_instance(monkeypatch):
    from amigo.session_instance import get_instance_key
    from inegi_watcher import worker

    monkeypatch.setattr(worker, "scheduler_instance_keys", lambda: [None, "amigo_17_mor"])
    monkeypatch.setattr(worker, "list_source_ids", lambda: ["denue"])
    seen = []

    def _load(sid):
        return {"schedule_enabled": get_instance_key() == "amigo_17_mor", "schedule_mode": "interval"}

    monkeypatch.setattr(worker, "load_profile", _load)
    monkeypatch.setattr(worker, "run_scheduler_once", lambda sid: seen.append((get_instance_key(), sid)))
    worker.run_scheduler_cycle()
    assert seen == [("amigo_17_mor", "denue")]


def test_seed_instance_sets_entity_and_schedule_off(store, monkeypatch):
    from inegi_watcher import profile_store as ps

    monkeypatch.setattr("inegi_watcher.sources.list_source_ids", lambda: ["denue"])
    res = ps.seed_instance("amigo_17_mor", "17", "Morelos")
    assert res["seeded"] == ["denue"]
    st = store["db"]["denue"]
    assert st["cve_ent"] == "17" and st["slug"] == "morelos"
    assert st["schedule_enabled"] is False
    assert st["last_run"] is None
    again = ps.seed_instance("amigo_17_mor", "17", "Morelos")
    assert again["kept"] == ["denue"] and again["seeded"] == []


_HARDCODE = re.compile(
    r'"cve_ent"\s*:\s*"12"|"slug"\s*:\s*"guerrero"|or\s+"12"\b|or\s+"gro"\b|"Gro"\s*$'
)


def test_no_entity_hardcode_in_watcher_code():
    root = Path(__file__).resolve().parents[1] / "inegi_watcher"
    hits = []
    for py in root.rglob("*.py"):
        for n, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
            if _HARDCODE.search(line):
                hits.append(f"{py.relative_to(root)}:{n}: {line.strip()}")
    assert hits == [], "Entidad fija en watcher:\n" + "\n".join(hits)
