"""Guía Excel de carga de capas tras kit GRO."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.fixture
def mor_visor_catalog(tmp_path, monkeypatch):
    pkg_dir = tmp_path / "amigo_17_mor"
    visor_dir = pkg_dir / "visor"
    visor_dir.mkdir(parents=True)
    catalog = {
        "version": 1,
        "groups": [
            {
                "id": "demo",
                "label": "Demo",
                "layers": ["locspunto", "denue_rastros"],
            }
        ],
        "layers": {
            "locspunto": {
                "label": "Localidades",
                "geometry": "point",
                "data": {"table": "c_loc_punto"},
            },
            "denue_rastros": {
                "label": "Rastros",
                "geometry": "point",
                "data": {
                    "table": "c_denue",
                    "filter": {"codigo_act": [311611]},
                },
            },
        },
    }
    (visor_dir / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setenv("AMIGO_CATALOG_PACKAGE_ROOT", str(tmp_path))
    return pkg_dir, catalog


def test_collect_visor_upload_guide_rows(mor_visor_catalog):
    from amigo.kit_upload_guide import collect_visor_upload_guide_rows

    _, catalog = mor_visor_catalog
    rows = collect_visor_upload_guide_rows(
        catalog, cve_ent="17", instancia_clave="MOR"
    )
    assert len(rows) == 2
    assert rows[0]["tabla"] == "c_loc_punto"
    assert "Punto" in rows[0]["geometria"]
    assert rows[1]["tabla"] == "c_denue"
    assert "Capa con filtro en catálogo" in rows[1]["notas"]


def test_build_and_persist_guide(mor_visor_catalog):
    from amigo.kit_upload_guide import (
        build_visor_upload_guide_xlsx,
        guide_path_for_package,
        persist_visor_upload_guide,
    )

    ident = {
        "connection_key": "amigo_17_mor",
        "cve_ent": "17",
        "instancia_clave": "MOR",
        "clave": "MOR",
    }
    filename, blob = build_visor_upload_guide_xlsx(ident)
    assert filename.endswith(".xlsx")
    assert blob[:2] == b"PK"
    path = persist_visor_upload_guide(ident)
    assert path is not None
    assert path == guide_path_for_package("amigo_17_mor")
    assert path.stat().st_size > 100
