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


def test_repair_instance_entity_fills_empty_only(store, monkeypatch):
    from inegi_watcher import profile_store as ps

    monkeypatch.setattr("inegi_watcher.sources.list_source_ids", lambda: ["denue", "clues", "rnc"])
    store["db"]["denue"] = {
        "cve_ent": "",
        "slug": "",
        "last_known": {"edition": "2026/11"},
        "schedule_enabled": False,
    }
    store["db"]["clues"] = {"cve_ent": "", "slug": "morelos", "last_run": {"ok": True}, "enabled": True}
    store["db"]["rnc"] = {"cve_ent": "22", "slug": "queretaro", "last_deliver": {"n": 3}}
    before = {k: json.loads(json.dumps(v)) for k, v in store["db"].items()}

    res = ps.repair_instance_entity("amigo_17_mor", "17", "Morelos")

    assert res["ok"] is True
    assert (res["cve_ent"], res["slug"]) == ("17", "morelos")
    assert [r["source_id"] for r in res["repaired"]] == ["denue", "clues"]
    assert [r["filled"] for r in res["repaired"]] == [["cve_ent", "slug"], ["cve_ent"]]
    # La fila de otra entidad se reporta y queda intacta.
    assert res["conflict"] == [{"source_id": "rnc", "field": "cve_ent", "value": "22"}]
    # Solo cambian cve_ent / slug: last_* y flags quedan byte a byte.
    assert store["db"]["denue"] == {**before["denue"], "cve_ent": "17", "slug": "morelos"}
    assert store["db"]["clues"] == {**before["clues"], "cve_ent": "17"}
    assert store["db"]["rnc"] == before["rnc"]

    again = ps.repair_instance_entity("amigo_17_mor", "17", "Morelos")
    assert again["repaired"] == []
    assert again["kept"] == ["denue", "clues"]


def test_repair_instance_entity_reports_missing_and_rejects_bad_entity(store, monkeypatch):
    from inegi_watcher import profile_store as ps

    monkeypatch.setattr("inegi_watcher.sources.list_source_ids", lambda: ["denue"])
    res = ps.repair_instance_entity("amigo_17_mor", "17", "Morelos")
    assert res["missing"] == ["denue"]
    assert res["repaired"] == []
    assert store["saved"] == []
    with pytest.raises(ValueError):
        ps.repair_instance_entity("amigo_17_mor", "17", "")
    with pytest.raises(ValueError):
        ps.repair_instance_entity("amigo_17_mor", "", "Morelos")


def test_load_profile_fails_closed_without_db(store, monkeypatch):
    from amigo.session_instance import instance_scope
    from inegi_watcher import profile_store as ps

    monkeypatch.setattr(ps, "load_state", lambda sid: None)
    with instance_scope("amigo_17_mor"):
        with pytest.raises(ps.WatcherStoreUnavailable) as exc:
            store["prof"].load_profile("denue")
    assert exc.value.code == "WATCHER_PROFILE_STORE_UNAVAILABLE"
    assert str(exc.value).startswith("WATCHER_PROFILE_STORE_UNAVAILABLE")
    assert "denue" in str(exc.value)


def test_load_profile_uses_json_without_instance_scope(store, monkeypatch):
    from inegi_watcher import profile_store as ps

    monkeypatch.setattr(ps, "load_state", lambda sid: None)
    assert store["prof"].load_profile("denue")["cve_ent"] == "12"


def test_load_profile_fallback_legacy_only_with_escape(store, monkeypatch):
    from amigo.session_instance import instance_scope
    from inegi_watcher import profile_store as ps

    monkeypatch.setattr(ps, "load_state", lambda sid: None)
    monkeypatch.setenv(ps.FALLBACK_ENV, "legacy")
    with instance_scope("amigo_17_mor"):
        assert store["prof"].load_profile("denue")["cve_ent"] == "12"


def test_store_unavailable_maps_to_503():
    from http_errors import http_error

    exc = http_error(
        500, "WATCHER_PROFILE_STORE_UNAVAILABLE: sin BD", error="INEGI_WATCHER_STATUS"
    )
    assert exc.status_code == 503
    assert exc.detail["error"] == "WATCHER_PROFILE_STORE_UNAVAILABLE"


def test_pipeline_fails_before_download_when_store_unavailable(monkeypatch):
    from inegi_watcher import pipeline
    from inegi_watcher.profile_store import WatcherStoreUnavailable

    def _boom():
        raise WatcherStoreUnavailable("WATCHER_PROFILE_STORE_UNAVAILABLE: sin BD")

    downloads = []
    monkeypatch.setattr(pipeline, "load_profile", _boom)
    monkeypatch.setattr(pipeline, "run_dry_run", lambda **k: downloads.append(k) or {"ok": True})
    with pytest.raises(WatcherStoreUnavailable):
        pipeline.run_full_pipeline(background=False)
    assert downloads == []


def test_scheduler_skips_instance_without_store(monkeypatch):
    from amigo.session_instance import get_instance_key
    from inegi_watcher import worker
    from inegi_watcher.profile_store import WatcherStoreUnavailable

    monkeypatch.setattr(worker, "scheduler_instance_keys", lambda: ["amigo_17_mor", "amigo_22_que"])
    monkeypatch.setattr(worker, "list_source_ids", lambda: ["denue", "clues"])
    seen = []

    def _load(sid):
        if get_instance_key() == "amigo_17_mor":
            raise WatcherStoreUnavailable("WATCHER_PROFILE_STORE_UNAVAILABLE: sin BD")
        seen.append((get_instance_key(), sid))
        return {"schedule_enabled": False}

    monkeypatch.setattr(worker, "load_profile", _load)
    worker.run_scheduler_cycle()
    assert seen == [("amigo_22_que", "denue"), ("amigo_22_que", "clues")]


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


def _watchers_json_dir() -> Path:
    here = Path(__file__).resolve()
    for c in (here.parents[2] / "config" / "visor" / "watchers", Path("/config/visor/watchers")):
        if c.is_dir():
            return c
    return here.parents[2] / "config" / "visor" / "watchers"


def test_json_entity_hardcode_requires_legacy_marker():
    root = _watchers_json_dir()
    offenders = []
    for js in sorted(root.glob("*.json")):
        doc = json.loads(js.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            continue
        has_ent = bool(str(doc.get("cve_ent") or "").strip()) or bool(
            str(doc.get("slug") or "").strip()
        )
        if has_ent and doc.get("legacy_entity") is not True:
            offenders.append(js.name)
    assert offenders == [], (
        "JSON con entidad sin marcador legacy_entity (la entidad vive en la BD de la "
        "instancia): " + ", ".join(offenders)
    )
