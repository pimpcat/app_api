"""Copias Data Refresh en dr_versiones (fuera de geo / indicadores / atlas)."""

from __future__ import annotations

import pytest

from data_refresh.versions import (
    KIND_AMIGO_VALOR,
    KIND_SPATIAL,
    VERSIONS_SCHEMA,
    move_table_to_schema,
    repoint_dependent_views,
    store_schema_of,
)


class _FakeCur:
    def __init__(self, existing, deps):
        self.existing = set(existing)
        self.deps = deps
        self.statements: list[str] = []
        self._result = None

    def execute(self, stmt, params=None):
        text = " ".join(str(stmt).split())
        self.statements.append(text)
        if "FROM pg_class c JOIN pg_namespace n" in text and "pg_index" in text:
            self._result = [{"relname": n, "relkind": k} for n, k in self.deps]
        elif text.startswith("SELECT 1 FROM pg_class"):
            self._result = [{"x": 1}] if tuple(params) in self.existing else []
        else:
            self._result = []

    def fetchone(self):
        return self._result[0] if self._result else None

    def fetchall(self):
        return list(self._result or [])


def test_store_schema_legacy_and_new():
    assert store_schema_of({"kind": KIND_SPATIAL, "schema_name": "geo"}) == "geo"
    assert (
        store_schema_of(
            {"kind": KIND_SPATIAL, "schema_name": "geo", "backup_schema": VERSIONS_SCHEMA}
        )
        == VERSIONS_SCHEMA
    )
    assert store_schema_of({"kind": KIND_AMIGO_VALOR}) == "indicadores"


def test_move_renames_colliding_index_and_sequence():
    cur = _FakeCur(
        existing={(VERSIONS_SCHEMA, "c_x_pkey"), (VERSIONS_SCHEMA, "c_x_gid_seq")},
        deps=[("c_x_pkey", "i"), ("c_x_geom_idx", "i"), ("c_x_gid_seq", "S")],
    )
    move_table_to_schema(cur, "geo", "c_x__dr_ver_20261211_abcd1234", VERSIONS_SCHEMA)
    renames = [s for s in cur.statements if " RENAME TO " in s]
    assert len(renames) == 2
    assert any(s.startswith('ALTER INDEX "geo"."c_x_pkey" RENAME TO "c_x_pkey_') for s in renames)
    assert any(
        s.startswith('ALTER SEQUENCE "geo"."c_x_gid_seq" RENAME TO "c_x_gid_seq_') for s in renames
    )
    assert cur.statements[-1] == (
        'ALTER TABLE "geo"."c_x__dr_ver_20261211_abcd1234" SET SCHEMA "dr_versiones"'
    )


def test_move_same_schema_is_noop():
    cur = _FakeCur(existing=set(), deps=[])
    move_table_to_schema(cur, "geo", "c_x", "geo")
    assert cur.statements == []


class _ViewCur:
    def __init__(self, views, defs, fail_on=None):
        self.views = views
        self.defs = defs
        self.fail_on = fail_on
        self.statements: list[str] = []
        self._result = None

    def execute(self, stmt, params=None):
        text = " ".join(str(stmt).split())
        self.statements.append(text)
        if "FROM pg_depend d" in text:
            self._result = list(self.views)
        elif text.startswith("SELECT pg_get_viewdef"):
            self._result = [{"def": self.defs[params[0]]}]
        elif text.startswith("CREATE OR REPLACE VIEW") and self.fail_on and self.fail_on in text:
            raise RuntimeError("cannot change data type of view column")
        else:
            self._result = []

    def fetchone(self):
        return self._result[0] if self._result else None

    def fetchall(self):
        return list(self._result or [])


def test_repoint_view_to_current_table():
    ver = "c_denue__dr_ver_20261211_abcd1234"
    cur = _ViewCur(
        views=[{"oid": 1, "view_schema": "tiles", "view_name": "denue_rastros", "relkind": "v"}],
        defs={1: f" SELECT {ver}.gid, {ver}.geom FROM {VERSIONS_SCHEMA}.{ver} WHERE ({ver}.codigo_act = '311611');"},
    )
    out = repoint_dependent_views(cur, VERSIONS_SCHEMA, ver, "geo", "c_denue")
    assert out == {"repointed": ["tiles.denue_rastros"], "failed": []}
    create = next(s for s in cur.statements if s.startswith("CREATE OR REPLACE VIEW"))
    assert '"geo"."c_denue"' in create
    assert ver not in create
    assert VERSIONS_SCHEMA not in create
    assert not create.endswith(";")


def test_repoint_view_shape_change_is_reported():
    ver = "c_x__dr_ver_1"
    cur = _ViewCur(
        views=[
            {"oid": 1, "view_schema": "tiles", "view_name": "a", "relkind": "v"},
            {"oid": 2, "view_schema": "tiles", "view_name": "b", "relkind": "m"},
        ],
        defs={1: f"SELECT {ver}.gid FROM {VERSIONS_SCHEMA}.{ver}"},
        fail_on='"tiles"."a"',
    )
    out = repoint_dependent_views(cur, VERSIONS_SCHEMA, ver, "geo", "c_x")
    assert out["repointed"] == []
    assert len(out["failed"]) == 2
    assert "ROLLBACK TO SAVEPOINT dr_repoint_view" in cur.statements


def test_move_refuses_existing_target():
    cur = _FakeCur(existing={(VERSIONS_SCHEMA, "c_x__dr_ver_1")}, deps=[])
    with pytest.raises(ValueError, match="MOVE_TARGET_EXISTS"):
        move_table_to_schema(cur, "geo", "c_x__dr_ver_1", VERSIONS_SCHEMA)
