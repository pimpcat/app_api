"""Superficie municipal desde CORE (revisión: plan superficie-municipal-desde-core)."""

from __future__ import annotations


class _Cur:
    def __init__(self, rows=None, rowcount=1):
        self.rows = rows or []
        self.rowcount = rowcount
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((" ".join(str(sql).split()), params))

    def fetchall(self):
        return self.rows

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Conn:
    def __init__(self, cur):
        self._cur = cur

    def cursor(self):
        return self._cur

    def commit(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_upsert_sql_only_null():
    from data_refresh.superficie_refresh import upsert_sql

    only = upsert_sql(True)
    forced = upsert_sql(False)
    assert "ON CONFLICT" in only
    assert "sup_km2 IS NULL" in only
    assert "sup_km2 IS NULL" not in forced
    assert "SET sup_km2 = EXCLUDED.sup_km2" in forced


def test_normalize_area_rows():
    from data_refresh.superficie_refresh import normalize_area_rows

    rows = [
        {"cve_mun": "1", "km2": 10.456},
        {"cve_mun": "002", "km2": None},
        {"cve_mun": "", "km2": 5},
        {"cve_mun": "003", "km2": 0},
        {"cve_mun": "004", "km2": "7.2"},
    ]
    areas, skipped = normalize_area_rows(rows)
    assert areas == [("001", 10.46), ("004", 7.2)]
    assert skipped == 3


def test_refresh_writes_from_core(monkeypatch):
    from data_refresh import superficie_refresh as sr

    core_cur = _Cur(
        rows=[{"cve_mun": "001", "km2": 100.0}, {"cve_mun": "002", "km2": 50.5}]
    )
    inst_cur = _Cur(rowcount=1)
    monkeypatch.setattr(sr, "get_core_db", lambda: _Conn(core_cur))
    monkeypatch.setattr(sr, "get_geo_db_for_ent", lambda ent: _Conn(inst_cur))
    monkeypatch.setattr(sr, "ensure_resumen_table", lambda ent: None)

    out = sr.refresh_superficie_municipal("12")

    assert out["ok"] is True
    assert out["municipios"] == 2
    assert out["escritos"] == 2 and out["conservados"] == 0
    # CORE usa la entidad y el SQL no toca otras columnas.
    assert core_cur.executed[0][1] == ("12",)
    for sql, params in inst_cur.executed:
        assert "sup_km2" in sql
        assert "region" not in sql and "marginacion" not in sql
        assert params[0] == "12"


def test_refresh_respects_existing_values(monkeypatch):
    from data_refresh import superficie_refresh as sr

    core_cur = _Cur(rows=[{"cve_mun": "001", "km2": 100.0}])
    inst_cur = _Cur(rowcount=0)  # el WHERE ... IS NULL no actualizó
    monkeypatch.setattr(sr, "get_core_db", lambda: _Conn(core_cur))
    monkeypatch.setattr(sr, "get_geo_db_for_ent", lambda ent: _Conn(inst_cur))
    monkeypatch.setattr(sr, "ensure_resumen_table", lambda ent: None)

    out = sr.refresh_superficie_municipal("12")
    assert out["escritos"] == 0 and out["conservados"] == 1


def test_refresh_force_has_no_null_filter(monkeypatch):
    from data_refresh import superficie_refresh as sr

    core_cur = _Cur(rows=[{"cve_mun": "001", "km2": 100.0}])
    inst_cur = _Cur(rowcount=1)
    monkeypatch.setattr(sr, "get_core_db", lambda: _Conn(core_cur))
    monkeypatch.setattr(sr, "get_geo_db_for_ent", lambda ent: _Conn(inst_cur))
    monkeypatch.setattr(sr, "ensure_resumen_table", lambda ent: None)

    sr.refresh_superficie_municipal("12", only_null=False)
    assert "IS NULL" not in inst_cur.executed[0][0]


def test_refresh_reports_core_empty(monkeypatch):
    from data_refresh import superficie_refresh as sr

    monkeypatch.setattr(sr, "get_core_db", lambda: _Conn(_Cur(rows=[])))
    out = sr.refresh_superficie_municipal("12")
    assert out["ok"] is False and out["status"] == "core_empty"
