"""Tests contrato de atributos Martin (A3–A7)."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _clear_contract_cache() -> None:
    from amigo.martin.attribute_contract import invalidate_attribute_contract_cache

    invalidate_attribute_contract_cache()


def test_resolve_buckets_includes_style_label_and_join(repo_root, monkeypatch):
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(repo_root / "config" / "visor" / "catalog.json"))
    _clear_contract_cache()
    from amigo.martin.attribute_contract import layers_for_table, resolve_buckets_from_layer_entry

    layers = layers_for_table("c_agua_sanea")
    assert layers, "capa agua en catálogo"
    buckets = resolve_buckets_from_layer_entry(layers[0])
    assert "tipo" in buckets.style
    assert "nom_tipo" in buckets.style
    assert "cve_mun" in buckets.filter


def test_mvt_properties_includes_regiones8_region(repo_root, monkeypatch):
    """Contrato MVT: style.field (no export/tabular)."""
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(repo_root / "config" / "visor" / "catalog.json"))
    _clear_contract_cache()
    from amigo.martin.config_builder import merge_mvt_properties

    props = merge_mvt_properties("c_regiones8")
    assert props.get("region") == "string"


def test_legacy_manifest_tables_include_regiones8_region(repo_root, monkeypatch):
    """Modo legacy_yaml: bloque tables explícito en martin.yaml."""
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.setenv("MARTIN_PUBLICATION_MODE", "legacy_yaml")
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(repo_root / "config" / "visor" / "catalog.json"))
    _clear_contract_cache()
    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config(["c_regiones8"], ["amigo_c_mun"])
    props = cfg["postgres"][0]["tables"]["c_regiones8"].get("properties") or {}
    assert props.get("region") == "string"


def test_loc_punto_catalog_uses_nomgeo_not_phantom_columns(repo_root, monkeypatch):
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(repo_root / "config" / "visor" / "catalog.json"))
    _clear_contract_cache()
    from amigo.martin.attribute_contract import buckets_for_table

    popup = buckets_for_table("c_loc_punto").popup
    assert "nomgeo" in popup
    assert "nom_loc" in popup
    assert "altitud" not in popup
    assert "pob_total" not in popup
    assert "nom_ent" not in popup


def test_loc_punto_name_aliases_are_bidirectional():
    from amigo.martin.attribute_contract import field_candidates

    loc = field_candidates("c_loc_punto", "nom_loc")
    geo = field_candidates("c_loc_punto", "nomgeo")
    assert "nomgeo" in loc
    assert "nom_loc" in geo


def test_resolve_buckets_ignores_tabular_and_export():
    from amigo.martin.attribute_contract import resolve_buckets_from_layer_entry

    buckets = resolve_buckets_from_layer_entry(
        {
            "data": {
                "table": "c_loc_punto",
                "mun_filter": "cve_mun",
                "export": {"mode": "columns", "columns": ["pob_total", "ambito"]},
            },
            "identify": {"fields": [{"column": "nom_loc"}]},
            "search": {"name_column": "nom_loc", "search_columns": ["nom_ent"]},
            "tabular": {"columns": [{"field": "pob_mascul"}, {"field": "nom_mun"}]},
        }
    )
    assert "nom_loc" in buckets.popup
    assert "pob_total" not in buckets.required
    assert "pob_mascul" not in buckets.required
    assert "nom_ent" not in buckets.required
    assert "nom_mun" not in buckets.required
    assert "ambito" not in buckets.required


def test_resolve_buckets_includes_hover_fields():
    from amigo.martin.attribute_contract import resolve_buckets_from_layer_entry

    buckets = resolve_buckets_from_layer_entry(
        {
            "data": {"table": "c_loc_punto", "mun_filter": "cve_mun"},
            "identify": {"fields": [{"column": "cvegeo"}]},
            "hover": {"fields": [{"column": "nom_loc", "label": "Localidad"}]},
        }
    )
    assert "cvegeo" in buckets.popup
    assert "nom_loc" in buckets.popup


def test_instance_catalog_popup_includes_nom_loc(tmp_path, monkeypatch):
    """Contrato MVT debe leer el catálogo del paquete (JWT), no el global GRO."""
    import json

    pkg = tmp_path / "amigo_17_mor"
    visor = pkg / "visor"
    visor.mkdir(parents=True)
    (visor / "catalog.json").write_text(
        json.dumps(
            {
                "version": 1,
                "layers": {
                    "locspunto": {
                        "data": {"table": "c_loc_punto", "mun_filter": "cve_mun"},
                        "identify": {
                            "fields": [
                                {"column": "cvegeo"},
                                {"column": "nom_loc"},
                            ]
                        },
                        "hover": {"fields": [{"column": "nom_loc"}]},
                        "tabular": {
                            "columns": [
                                {"field": "nom_loc"},
                                {"field": "pob_total"},
                                {"field": "nom_ent"},
                            ]
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (pkg / "manifest.json").write_text(
        json.dumps(
            {
                "package_id": "amigo_17_mor",
                "connection_key": "amigo_17_mor",
                "cve_ent": "17",
                "instancia_clave": "MOR",
                "domains": {"visor": "visor/catalog.json"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("AMIGO_CATALOG_PACKAGE_ROOT", str(tmp_path))
    _clear_contract_cache()

    from amigo.session_instance import instance_scope
    from amigo.martin.attribute_contract import buckets_for_table

    with instance_scope("amigo_17_mor"):
        _clear_contract_cache()
        popup = buckets_for_table("c_loc_punto").popup

    assert "nom_loc" in popup
    assert "pob_total" not in popup
    assert "nom_ent" not in popup


def test_legacy_hidro_style_requires_condicion(repo_root, monkeypatch):
    """Paint MapLibre de hidrografía usa get(condicion); debe ir en tiles.*."""
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(repo_root / "config" / "visor" / "catalog.json"))
    _clear_contract_cache()
    from amigo.martin.attribute_contract import buckets_for_table

    assert "condicion" in buckets_for_table("hcorrientes").style
    assert "condicion" in buckets_for_table("hcorrientes").required
    assert "condicion" in buckets_for_table("hcuerpos").style
    assert "condicion" in buckets_for_table("hcuerpos").required


def test_mvt_smoke_missing_keys():
    from amigo.martin.mvt_smoke import _keys_in_pbf

    # PBF simulado con cadenas de claves MVT
    blob = b"\x08\x01gid\x12nomgeo\x1aregion"
    found, missing = _keys_in_pbf(blob, {"gid", "region", "tipo"})
    assert "gid" in found
    assert "region" in found
    assert "tipo" in missing
