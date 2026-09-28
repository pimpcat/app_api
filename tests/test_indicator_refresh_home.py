"""Refresh de indicadores no debe escribir en AMIGO_DEFAULT_ENT (Guerrero)."""

from __future__ import annotations

import sys
from pathlib import Path

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


class _Ctx:
    def __init__(self, ent, ck, db=None, core_only=False):
        self.cve_ent = ent
        self.connection_key = ck
        self.database_name = db or ck
        self.core_only = core_only

    @property
    def instance_db(self):
        return self.database_name


def test_ent_from_connection_key():
    from amigo.session_instance import ent_from_connection_key

    assert ent_from_connection_key("AMIGO-17-MOR") == "17"
    assert ent_from_connection_key("amigo_17_mor") == "17"
    assert ent_from_connection_key("AMIGO-12-GRO") == "12"
    assert ent_from_connection_key("AMIGO-00-CORE") == ""
    assert ent_from_connection_key("") == ""


def test_connection_for_home_resolves_session_ent_not_default():
    from amigo.session_instance import instance_scope
    from amigo.value_writer import _connection_for_home
    import amigo.value_writer as vw

    calls = []

    class Factory:
        def resolve_strict(self, cve_ent, cve_mun=None):
            calls.append(cve_ent)
            return _Ctx("17", "AMIGO-17-MOR")

    orig = vw.TerritoryResolver
    vw.TerritoryResolver = Factory
    try:
        with instance_scope("AMIGO-17-MOR"):
            ent, ck = _connection_for_home(None, None)
        assert calls == ["17"]
        assert ent == "17"
        assert ck == "AMIGO-17-MOR"
    finally:
        vw.TerritoryResolver = orig


def test_connection_for_home_explicit_args():
    from amigo.value_writer import _connection_for_home
    import amigo.value_writer as vw

    class Factory:
        def resolve_strict(self, cve_ent, cve_mun=None):
            return _Ctx("17", "AMIGO-17-MOR")

    orig = vw.TerritoryResolver
    vw.TerritoryResolver = Factory
    try:
        ent, ck = _connection_for_home("17", "AMIGO-17-MOR")
        assert ent == "17"
        assert ck == "AMIGO-17-MOR"
    finally:
        vw.TerritoryResolver = orig


def test_connection_for_home_never_default_ent():
    from amigo.value_writer import _connection_for_home

    try:
        _connection_for_home(None, None)
        raise AssertionError("debe abortar")
    except LookupError as exc:
        assert "falta cve_ent" in str(exc)


def test_job_refresh_home_prefers_report(monkeypatch):
    monkeypatch.setattr(
        "data_refresh.session_ent.resolve_contexto_ent",
        lambda e=None: (str(e).zfill(2)[-2:] if e else "12"),
    )
    from data_refresh.session_ent import job_refresh_home

    job = {"report": {"cve_ent": "17", "connection_key": "AMIGO-17-MOR"}}
    ent, ck = job_refresh_home(job, {"cve_ent": "12", "connection_key": "AMIGO-12-GRO"})
    assert ent == "17"
    assert ck == "AMIGO-17-MOR"


def test_assert_refresh_ok(monkeypatch):
    class Factory:
        def resolve_strict(self, cve_ent, cve_mun=None):
            assert cve_ent == "17"
            return _Ctx("17", "AMIGO-17-MOR", "AMIGO-17-MOR")

    monkeypatch.setattr("amigo.territory_resolver.TerritoryResolver", Factory)
    from data_refresh.session_ent import assert_refresh_write_scope

    out = assert_refresh_write_scope(
        user={"cve_ent": "17", "connection_key": "AMIGO-17-MOR"}
    )
    assert out["request_ent"] == "17"
    assert out["resolved_ent"] == "17"
    assert out["connection_key"] == "AMIGO-17-MOR"
    assert out["instance_db"] == "AMIGO-17-MOR"


def test_assert_refresh_abort_request_ne_resolved(monkeypatch):
    class Factory:
        def resolve_strict(self, cve_ent, cve_mun=None):
            return _Ctx("12", "AMIGO-12-GRO", "AMIGO-12-GRO")

    monkeypatch.setattr("amigo.territory_resolver.TerritoryResolver", Factory)
    from data_refresh.session_ent import assert_refresh_write_scope

    try:
        assert_refresh_write_scope(
            user={"cve_ent": "17", "connection_key": "AMIGO-17-MOR"}
        )
        raise AssertionError("debe abortar")
    except ValueError as exc:
        assert "REFRESH_HOME_ABORT" in str(exc)
        assert "request_ent=17" in str(exc)


def test_assert_refresh_abort_job_other_ent():
    from data_refresh.session_ent import assert_refresh_write_scope

    try:
        assert_refresh_write_scope(
            user={"cve_ent": "12", "connection_key": "AMIGO-12-GRO"},
            job={"report": {"cve_ent": "17", "connection_key": "AMIGO-17-MOR"}},
        )
        raise AssertionError("debe abortar")
    except ValueError as exc:
        assert "REFRESH_HOME_ABORT" in str(exc)
        assert "job cve_ent=17" in str(exc)


def test_assert_refresh_abort_missing_request_ent():
    from data_refresh.session_ent import assert_refresh_write_scope

    try:
        assert_refresh_write_scope(user={"connection_key": "AMIGO-17-MOR"})
        raise AssertionError("debe abortar")
    except ValueError as exc:
        assert "request_ent" in str(exc)


def test_assert_refresh_abort_instance_db(monkeypatch):
    class Factory:
        def resolve_strict(self, cve_ent, cve_mun=None):
            return _Ctx("17", "AMIGO-17-MOR", "AMIGO-12-GRO")

    monkeypatch.setattr("amigo.territory_resolver.TerritoryResolver", Factory)
    from data_refresh.session_ent import assert_refresh_write_scope

    try:
        assert_refresh_write_scope(
            user={"cve_ent": "17", "connection_key": "AMIGO-17-MOR"}
        )
        raise AssertionError("debe abortar")
    except ValueError as exc:
        assert "instance_db" in str(exc)


def test_backup_schema_for_kinds():
    from data_refresh.versions import (
        KIND_AMIGO_VALOR,
        KIND_SPATIAL,
        VALOR_SCHEMA,
        backup_schema_for,
    )
    from tables import GEO_SCHEMA, SCHEMA

    assert backup_schema_for(KIND_AMIGO_VALOR) == VALOR_SCHEMA
    assert backup_schema_for(KIND_SPATIAL) == GEO_SCHEMA
    assert backup_schema_for("indicator") == SCHEMA
    assert backup_schema_for(KIND_AMIGO_VALOR, "indicadores") == "indicadores"
    assert backup_schema_for(KIND_SPATIAL, "geo") == "geo"


def test_history_table_label_indicator_amigo():
    from data_refresh.jobs_store import history_table_label

    assert (
        history_table_label(
            "tab_municipal",
            {"kind": "indicator"},
            "indicator",
        )
        == "indicadores.valor"
    )
    assert (
        history_table_label(
            "tab_nacional",
            {"kind": "indicator", "scope": "nacional"},
            "indicator",
        )
        == "indicadores.valor"
    )
    assert (
        history_table_label(
            "tab_municipal",
            {"kind": "indicator", "apply_summary": {"atlas_write": True}},
            "indicator",
        )
        == "atlas.tab_municipal"
    )
    assert history_table_label("c_mun", {}, "spatial") == "geo.c_mun"
