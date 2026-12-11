"""Tests publication_view_builder (views tiles.*)."""

from __future__ import annotations

from amigo.martin.publication_view_builder import (
    PublicationViewSpec,
    _mirror_name_pair_fields,
    resolve_publication_field_map,
    render_view_sql,
)


class _FakeCursor:
    def __init__(self, columns: list[str], db: str = "AMIGO-17-MOR"):
        self._columns = columns
        self._db = db
        self._sql = ""

    def execute(self, query, params=None):
        self._sql = str(query)

    def fetchone(self):
        if "current_database" in self._sql.lower():
            return {"db": self._db}
        return None

    def fetchall(self):
        return [{"column_name": c} for c in self._columns]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeConn:
    def __init__(self, columns: list[str], db: str = "AMIGO-17-MOR"):
        self._columns = columns
        self._db = db

    def cursor(self):
        return _FakeCursor(self._columns, self._db)


def test_loc_punto_view_exposes_nom_loc_and_nomgeo_aliases():
    field_map = {"gid": "gid", "cvegeo": "cvegeo"}
    _mirror_name_pair_fields(
        {"gid": "gid", "cvegeo": "cvegeo", "nom_loc": "nom_loc"},
        "c_loc_punto",
        field_map,
    )
    assert field_map["nom_loc"] == "nom_loc"
    assert field_map["nomgeo"] == "nom_loc"
    sql = render_view_sql(
        PublicationViewSpec(
            resource_id="c_loc_punto",
            source_schema="geo",
            source_table="c_loc_punto",
            field_map=field_map,
        )
    )
    assert '"nom_loc" AS "nomgeo"' in sql or "nom_loc AS nomgeo" in sql.lower()


def test_resolve_publication_field_map_includes_nom_loc_from_geo():
    fmap, warnings = resolve_publication_field_map(
        _FakeConn(["gid", "cvegeo", "cve_mun", "nom_loc", "ambito"]),
        "geo",
        "c_loc_punto",
        extra_fields={"nom_loc", "cvegeo"},
    )
    assert fmap["nom_loc"] == "nom_loc"
    assert fmap["nomgeo"] == "nom_loc"


def test_column_cache_is_per_database():
    from column_resolver import clear_column_cache, resolve_column

    clear_column_cache("geo", "c_loc_punto")
    gro = resolve_column(_FakeConn(["nomgeo"], db="AMIGO-12-GRO"), "geo", "c_loc_punto", ("nom_loc", "nomgeo"))
    mor = resolve_column(_FakeConn(["nom_loc"], db="AMIGO-17-MOR"), "geo", "c_loc_punto", ("nom_loc", "nomgeo"))
    assert gro == "nomgeo"
    assert mor == "nom_loc"


def test_render_view_sql_alias_cvegeo():
    spec = PublicationViewSpec(
        resource_id="c_agua_sanea",
        source_schema="geo",
        source_table="c_agua_sanea",
        field_map={
            "gid": "gid",
            "cvegeo": "cve_geo",
            "cve_mun": "cve_mun",
            "tipo": "tipo",
        },
    )
    sql = render_view_sql(spec)
    assert 'CREATE VIEW "tiles"."c_agua_sanea" AS' in sql
    assert '"cve_geo" AS "cvegeo"' in sql
    assert 'FROM "geo"."c_agua_sanea"' in sql


def test_build_martin_tiles_autopublish(monkeypatch):
    monkeypatch.setenv("MARTIN_PUBLICATION_MODE", "tiles")
    monkeypatch.setenv("MARTIN_RELOAD_INTERVAL", "10s")
    monkeypatch.setattr(
        "amigo.martin.config_builder.list_federated_martin_targets",
        lambda: [],
    )
    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config([], [])
    gro = cfg["postgres"][0]
    core = cfg["postgres"][1]
    assert gro["auto_publish"]["tables"]["from_schemas"] == ["tiles"]
    assert gro["reload_interval"] == "10s"
    assert "tables" not in gro or not gro.get("tables")
    assert "tables" not in core
    assert len(cfg["postgres"]) == 2


def test_build_martin_tiles_includes_federated_instance(monkeypatch):
    monkeypatch.setenv("MARTIN_PUBLICATION_MODE", "tiles")
    monkeypatch.setenv(
        "AMIGO_IMPL_MARTIN_DATABASE_URL",
        "postgresql://grosig_martin:x@db_mapas:5432/AMIGO-12-GRO",
    )
    monkeypatch.setattr(
        "amigo.martin.config_builder.list_federated_martin_targets",
        lambda: [
            {
                "cve_ent": "17",
                "connection_key": "amigo_17_mor",
                "database_name": "AMIGO-17-MOR",
                "source_prefix": "amigo_17_mor",
            }
        ],
    )
    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config(["c_denue"], [])
    assert len(cfg["postgres"]) == 3
    extra = cfg["postgres"][2]
    assert "AMIGO-17-MOR" in extra["connection_string"]
    assert extra["auto_publish"]["tables"]["source_id_format"] == "amigo_17_mor_{table}"
    assert "source_id_format" not in cfg["postgres"][0]["auto_publish"]["tables"]
    gro_tables = cfg["postgres"][0].get("tables") or {}
    if "c_denue" in gro_tables:
        fed = extra["tables"]["amigo_17_mor_c_denue"]
        assert fed["table"] == "c_denue"
        assert fed["schema"] == gro_tables["c_denue"]["schema"]
