"""El buscador del visor lee geo.*, no vistas tiles.*."""

from __future__ import annotations

import sys
from pathlib import Path

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_search_sql_uses_geo_schema_not_tiles(monkeypatch):
    repo_root = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(repo_root / "config" / "visor" / "catalog.json"))

    from visor_search_loader import (
        build_search_sql_for_entry,
        clear_search_catalog_cache,
        search_index_from_catalog,
        wgs84_coords_sql,
    )

    clear_search_catalog_cache()
    entries = search_index_from_catalog()
    assert entries, "el catálogo debe exponer fuentes de búsqueda"

    poly = next((e for e in entries if e.get("geom_mode") in ("centroid", "polygon")), entries[0])
    sql, _params = build_search_sql_for_entry(
        poly, scoped=True, limit_per_source=5, filter_ent=True
    )
    sql_lc = sql.lower()
    assert "%(ent)s" in sql
    assert "cve_ent" in sql_lc
    assert 'geo."' in sql_lc or "geo." in sql_lc
    assert "tiles." not in sql_lc
    assert "st_envelope" in sql_lc

    point_sql = wgs84_coords_sql("point")
    assert "ST_Envelope" not in point_sql
    assert "ST_PointOnSurface" in point_sql
    assert "ST_Transform" in point_sql


def test_name_column_fallbacks_prefer_nomgeo_alias():
    from visor_search_loader import with_name_column_fallbacks

    entry = {
        "table": "c_loc_punto",
        "name_column": "nom_loc",
        "search_columns": ["nom_loc", "cvegeo"],
        "id_column": "cvegeo",
        "mun_filter": True,
        "tipo": "Localidad",
        "geom_mode": "point",
    }
    variants = with_name_column_fallbacks(entry)
    names = [v["name_column"] for v in variants]
    assert names[0] == "nom_loc"
    assert "nomgeo" in names
    assert all("cvegeo" in v["search_columns"] for v in variants)


def test_ent_where_sql_normalizes_padded_cve_ent():
    from utils import ent_where_sql

    sql = ent_where_sql("", use_cve_ent=True, use_cvegeo=False)
    assert "%(ent)s" in sql
    assert "lpad" in sql.lower()
    assert "cvegeo" not in sql.lower()


def test_search_sql_executable_without_subquery_wrapper(monkeypatch):
    repo_root = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(repo_root / "config" / "visor" / "catalog.json"))

    from visor_search_loader import (
        build_search_sql_for_entry,
        clear_search_catalog_cache,
        search_index_from_catalog,
    )

    clear_search_catalog_cache()
    entries = search_index_from_catalog()
    entry = next(e for e in entries if e.get("table") == "c_loc_punto")
    sql, _ = build_search_sql_for_entry(
        entry, scoped=True, limit_per_source=3, as_subquery=False
    )
    assert sql.lstrip().upper().startswith("SELECT")
    assert not sql.lstrip().startswith("(")