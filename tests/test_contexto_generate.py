"""Generación de textos de Datos Geográficos (Superficie y Ubicación)."""

from __future__ import annotations

import json


def test_deg_min_and_formats():
    from data_refresh.contexto_generate import _deg_min, _fmt_dec, _fmt_int, _join_es

    assert _deg_min(17.1667) == "17° 10'"
    assert _deg_min(-99.3833) == "99° 23'"
    assert _deg_min(99.9999) == "100° 00'"
    assert _fmt_int(2600) == "2 600"
    assert _fmt_dec(3.44) == "3.4"
    assert _join_es(["A", "B", "C"]) == "A, B y C"
    assert _join_es(["A"]) == "A"


def test_dir_of():
    from data_refresh.contexto_generate import _dir_of

    assert _dir_of(0, 10) == "n"
    assert _dir_of(0, -10) == "s"
    assert _dir_of(10, 1) == "e"
    assert _dir_of(-10, 1) == "o"


def test_ubicacion_text_with_neighbors_and_altitude():
    from data_refresh.contexto_generate import build_ubicacion_text

    text = build_ubicacion_text(
        nom_mun="Chilpancingo",
        lat_min=17.1667,
        lat_max=17.6167,
        lon_min=99.3833,
        lon_max=100.0667,
        alt_min=200,
        alt_max=2600,
        vecinos=[
            {"nombre": "Tixtla", "entidad": "", "dir": "e"},
            {"nombre": "Mochitlán", "entidad": "", "dir": "e"},
            {"nombre": "Eduardo Neri", "entidad": "", "dir": "n"},
            {"nombre": "Chilapa", "entidad": "Estado de Guerrero", "dir": "s"},
        ],
    )
    assert "paralelos 17° 10' y 17° 37'" in text
    assert "meridianos 99° 23' y 100° 04'" in text
    assert "altitud entre 200 y 2 600 m" in text
    assert "al norte con el municipio de Eduardo Neri" in text
    assert "al este con los municipios de Tixtla y Mochitlán" in text
    assert "al sur con el municipio de Chilapa (Estado de Guerrero)" in text
    assert "al oeste con" not in text


def test_ubicacion_text_without_altitude_or_neighbors():
    from data_refresh.contexto_generate import build_ubicacion_text

    text = build_ubicacion_text(
        nom_mun="Uno",
        lat_min=17.0,
        lat_max=18.0,
        lon_min=-100.0,
        lon_max=-99.0,
        vecinos=[],
    )
    assert "altitud" not in text
    assert "Colinda" not in text


def test_superficie_text_middle_rank():
    from data_refresh.contexto_generate import build_superficie_text

    t = build_superficie_text(
        sup_km2=2000,
        total_km2=20000,
        rank=5,
        total_mun=10,
        mayor="A",
        menor="B",
        nloc=105,
        densidad=129.94,
    )
    assert "10.0%" in t
    assert "lugar 5 del estado, después de A y antes de B" in t
    assert "105 localidades" in t
    assert "129.9 hab./km²" in t


def test_superficie_text_first_and_last():
    from data_refresh.contexto_generate import build_superficie_text

    first = build_superficie_text(sup_km2=5000, total_km2=10000, rank=1, total_mun=10)
    assert "más extenso" in first
    last = build_superficie_text(sup_km2=10, total_km2=10000, rank=10, total_mun=10, mayor="A")
    assert "después de A" in last
    assert "antes de" not in last


def test_templates_override(tmp_path, monkeypatch):
    from data_refresh import contexto_generate as cg

    custom = tmp_path / "tpl.json"
    custom.write_text(
        json.dumps({"tabs": {"superficie": {"localidades": "Tiene {nloc} localidades"}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(cg.TEMPLATES_ENV, str(custom))
    t = cg.load_templates()
    assert t["superficie"]["localidades"] == "Tiene {nloc} localidades"
    # lo no sobrescrito conserva el default
    assert "{pct}" in t["superficie"]["template"]


def test_upsert_sql_only_null():
    from data_refresh.contexto_generate import _upsert_sql

    only = _upsert_sql("superficie", True)
    forced = _upsert_sql("superficie", False)
    assert "geo.c_contexto.superficie IS NULL" in only
    assert "IS NULL" not in forced
    assert "ON CONFLICT (ent, cve_mun)" in only


class _Cur:
    def __init__(self, rowcount=1):
        self.rowcount = rowcount
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((" ".join(str(sql).split()), params))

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


def test_generate_contexto_writes_and_counts(monkeypatch):
    from data_refresh import contexto_generate as cg

    cur = _Cur(rowcount=1)
    bounds = {
        "001": {
            "cve_mun": "001",
            "nom_mun": "Uno",
            "lat_min": 17.0,
            "lat_max": 18.0,
            "lon_min": -100.0,
            "lon_max": -99.0,
        },
        "002": {
            "cve_mun": "002",
            "nom_mun": "Dos",
            "lat_min": 17.0,
            "lat_max": 18.0,
            "lon_min": -100.0,
            "lon_max": -99.0,
        },
    }
    monkeypatch.setattr(cg, "ensure_contexto_table", lambda ent: None)
    monkeypatch.setattr(cg, "get_geo_db_for_ent", lambda ent: _Conn(cur))
    monkeypatch.setattr(cg, "_core_bounds", lambda ent: bounds)
    monkeypatch.setattr(cg, "_core_neighbors", lambda ent: {})
    monkeypatch.setattr(
        cg,
        "_instance_data",
        lambda ent: {
            "sup": {"001": 100.0, "002": 50.0},
            "pob": {"001": 1000.0},
            "nloc": {"001": 5.0},
        },
    )
    out = cg.generate_contexto("15")
    assert out["ok"] is True
    assert out["tabs"]["superficie"]["escritos"] == 2
    assert out["tabs"]["ubicacion"]["escritos"] == 2
    cols = {sql.split("(ent, cve_mun, ")[1].split(")")[0] for sql, _ in cur.executed}
    assert cols == {"superficie", "ubicacion"}


def test_generate_contexto_respects_existing(monkeypatch):
    from data_refresh import contexto_generate as cg

    cur = _Cur(rowcount=0)  # el WHERE ... IS NULL no actualizó
    monkeypatch.setattr(cg, "ensure_contexto_table", lambda ent: None)
    monkeypatch.setattr(cg, "get_geo_db_for_ent", lambda ent: _Conn(cur))
    monkeypatch.setattr(
        cg,
        "_core_bounds",
        lambda ent: {
            "001": {
                "cve_mun": "001",
                "nom_mun": "Uno",
                "lat_min": 17.0,
                "lat_max": 18.0,
                "lon_min": -100.0,
                "lon_max": -99.0,
            }
        },
    )
    monkeypatch.setattr(cg, "_core_neighbors", lambda ent: {})
    monkeypatch.setattr(cg, "_instance_data", lambda ent: {"sup": {"001": 100.0}, "pob": {}, "nloc": {}})
    out = cg.generate_contexto("15")
    assert out["tabs"]["superficie"] == {"escritos": 0, "conservados": 1}
    assert out["tabs"]["ubicacion"] == {"escritos": 0, "conservados": 1}
