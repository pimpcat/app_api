"""Tests Martin bootstrap Fase A."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _skip_if_not_in_catalog(layer: str) -> None:
    path = Path(__file__).resolve().parents[2] / "config" / "visor" / "catalog.json"
    if f'"{layer}"' not in path.read_text(encoding="utf-8"):
        pytest.skip(f"{layer} fuera del catálogo del visor")


@pytest.fixture(autouse=True)
def legacy_martin_publication(monkeypatch):
    """Tests de YAML legacy usan manifest explícito; tiles mode tiene test propio."""
    monkeypatch.setenv("MARTIN_PUBLICATION_MODE", "legacy_yaml")


def test_collect_allowlist_includes_core_and_gro(repo_root, monkeypatch):
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(repo_root / "config" / "visor" / "catalog.json"))
    monkeypatch.setenv(
        "GEOGRAPHY_CATALOG_PATH", str(repo_root / "config" / "geography" / "catalog.json")
    )
    monkeypatch.setenv("EXPLORER_CATALOG_PATH", str(repo_root / "config" / "explorer" / "catalog.json"))
    monkeypatch.setenv(
        "MARTIN_TABLE_PROPERTIES_PATH", str(repo_root / "config" / "martin" / "table_properties.json")
    )
    from amigo.martin.attribute_contract import (
        catalog_buckets_by_table,
        catalog_mvt_properties_by_table,
    )

    catalog_buckets_by_table.cache_clear()
    catalog_mvt_properties_by_table.cache_clear()

    from amigo.martin.allowlist import collect_allowlist

    gro, core = collect_allowlist()
    assert "amigo_c_ent" in core
    assert "amigo_c_mun" in core
    assert "c_denue" in gro
    assert "clima" in gro
    assert "c_contexto" not in gro
    assert "c_ent" not in gro or "c_ent" in core


def test_build_martin_config_manifest_no_autopublish(monkeypatch):
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.delenv("AMIGO_IMPL_MARTIN_DATABASE_URL", raising=False)
    monkeypatch.delenv("AMIGO_CORE_MARTIN_DATABASE_URL", raising=False)
    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config(["c_denue"], ["amigo_c_mun"])
    assert "postgres" in cfg
    gro = cfg["postgres"][0]
    assert gro["auto_publish"] is False
    assert "c_denue" in gro["tables"]
    assert gro["connection_string"] == "${AMIGO_IMPL_MARTIN_DATABASE_URL}"


def test_gro_loc_punto_includes_mun_filter_properties(monkeypatch):
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(Path(__file__).resolve().parents[2] / "config" / "visor" / "catalog.json"))
    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config(["c_loc_punto", "c_col_ase"], ["amigo_c_mun"])
    gro_tables = cfg["postgres"][0]["tables"]
    for table in ("c_loc_punto", "c_col_ase"):
        props = gro_tables[table].get("properties") or {}
        assert props.get("cve_mun") == "string"
        assert props.get("cvegeo") == "string"


def test_clima_includes_desc_mapa_for_style_match(monkeypatch):
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(Path(__file__).resolve().parents[2] / "config" / "visor" / "catalog.json"))
    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config(["clima"], ["amigo_c_mun"])
    props = cfg["postgres"][0]["tables"]["clima"].get("properties") or {}
    assert props.get("desc_mapa") == "string"
    assert props.get("cve_mun") == "string"


def test_regiones_includes_style_field_from_catalog(monkeypatch):
    _skip_if_not_in_catalog("c_regiones")
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(Path(__file__).resolve().parents[2] / "config" / "visor" / "catalog.json"))
    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config(["c_regiones"], ["amigo_c_mun"])
    props = cfg["postgres"][0]["tables"]["c_regiones"].get("properties") or {}
    assert props.get("region") == "string"


def test_agua_sanea_includes_nom_tipo_from_identify_join(monkeypatch):
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(Path(__file__).resolve().parents[2] / "config" / "visor" / "catalog.json"))
    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config(["c_agua_sanea"], ["amigo_c_mun"])
    props = cfg["postgres"][0]["tables"]["c_agua_sanea"].get("properties") or {}
    assert props.get("tipo") == "string"
    assert props.get("nom_tipo") == "string"


def test_regiones8_includes_region_from_catalog(monkeypatch):
    _skip_if_not_in_catalog("c_regiones8")
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(Path(__file__).resolve().parents[2] / "config" / "visor" / "catalog.json"))
    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config(["c_regiones8"], ["amigo_c_mun"])
    props = cfg["postgres"][0]["tables"]["c_regiones8"].get("properties") or {}
    assert props.get("region") == "string"


def test_tiles_mode_denue_includes_mvt_filter_properties(monkeypatch):
    monkeypatch.setenv("MARTIN_PUBLICATION_MODE", "tiles")
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(Path(__file__).resolve().parents[2] / "config" / "visor" / "catalog.json"))
    from amigo.martin.attribute_contract import (
        catalog_buckets_by_table,
        catalog_mvt_properties_by_table,
    )

    catalog_buckets_by_table.cache_clear()
    catalog_mvt_properties_by_table.cache_clear()

    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config(["c_denue", "c_rnc"], ["amigo_c_mun"])
    denue = cfg["postgres"][0]["tables"]["c_denue"]
    props = denue.get("properties") or {}
    assert props.get("codigo_act") == "string"
    assert props.get("cve_mun") == "string"
    assert props.get("nom_estab") == "string"
    assert denue.get("minzoom") == 8


def test_manifest_reload_interval_defaults_to_zero(monkeypatch):
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.delenv("MARTIN_RELOAD_INTERVAL", raising=False)
    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config(["c_denue"], ["amigo_c_mun"])
    assert cfg["postgres"][0]["reload_interval"] == "0s"
    assert cfg["postgres"][1]["reload_interval"] == "0s"


def test_build_martin_url_from_admin(monkeypatch):
    monkeypatch.setenv("AMIGO_IMPL_DATABASE_URL", "postgresql://postgres:secret@db_mapas:5432/AMIGO-12-GRO")
    monkeypatch.setenv("MARTIN_DB_USER", "grosig_martin")
    monkeypatch.setenv("MARTIN_DB_PASSWORD", "martin_pass")
    from amigo.martin.settings import build_martin_database_url

    url = build_martin_database_url("impl")
    assert "grosig_martin" in url
    assert "martin_pass" in url
    assert url.endswith("/AMIGO-12-GRO")


def test_admin_connect_kwargs_prefers_db_password(monkeypatch):
    monkeypatch.setenv("AMIGO_IMPL_DATABASE_URL", "postgresql://postgres:wrong@db_mapas:5432/AMIGO-12-GRO")
    monkeypatch.setenv("DB_USER", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "Clave2099*")
    from amigo.martin.settings import admin_connect_kwargs

    kw = admin_connect_kwargs("impl")
    assert kw["password"] == "Clave2099*"
    assert kw["user"] == "postgres"
    assert kw["dbname"] == "AMIGO-12-GRO"


def test_write_martin_yaml_writes_manifest_header(tmp_path, monkeypatch):
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.setattr(
        "amigo.martin.config_builder.list_federated_martin_targets",
        lambda: [],
    )
    from amigo.martin.config_builder import build_martin_config
    from amigo.martin.writer import write_martin_yaml

    out = tmp_path / "martin.yaml"
    cfg = build_martin_config(["c_denue"], ["amigo_c_mun"])
    write_martin_yaml(out, cfg)
    text = out.read_text(encoding="utf-8")
    assert "GENERADO por GroSIG Martin bootstrap" in text
    assert "auto_publish: false" in text.lower()


def test_normalize_pg_url_encodes_special_password():
    from amigo.martin.settings import normalize_pg_url

    url = "postgresql://postgres:Clave2099*@db_mapas:5432/AMIGO-12-GRO"
    norm = normalize_pg_url(url)
    assert "Clave2099%2A" in norm
