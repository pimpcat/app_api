"""Tests resolución de paquete P4 por instancia."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def mor_package(tmp_path, monkeypatch):
    pkg_dir = tmp_path / "amigo_17_mor"
    (pkg_dir / "visor").mkdir(parents=True)
    (pkg_dir / "visor" / "catalog.json").write_text(
        '{"version":1,"layers":{},"groups":[]}',
        encoding="utf-8",
    )
    (pkg_dir / "manifest.json").write_text(
        """{
  "package_id": "amigo_17_mor",
  "connection_key": "amigo_17_mor",
  "cve_ent": "17",
  "instancia_clave": "MOR",
  "domains": {"visor": "visor/catalog.json"}
}""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AMIGO_CATALOG_PACKAGE_ROOT", str(tmp_path))
    return pkg_dir


def test_resolve_catalog_path_by_connection_key(mor_package, monkeypatch):
    from amigo.session_instance import instance_scope
    from catalog_session import resolve_catalog_path

    with instance_scope("amigo_17_mor"):
        p = resolve_catalog_path("visor")
    assert p == mor_package / "visor" / "catalog.json"


def test_cve_ent_wins_over_jwt_instance_scope(mor_package, monkeypatch):
    """Visor con cve_ent=12 no debe usar catálogo vacío de JWT MOR."""
    from amigo.session_instance import instance_scope
    from catalog_session import resolve_catalog_path
    from catalog_global_paths import global_catalog_path

    gro_global = global_catalog_path("visor")
    with instance_scope("amigo_17_mor"):
        p = resolve_catalog_path("visor", cve_ent="12")
    assert p == gro_global


def test_resolve_catalog_path_by_cve_ent(mor_package, monkeypatch):
    from amigo.territory_resolver import TerritoryResolver

    class Ctx:
        connection_key = "amigo_17_mor"
        cve_ent = "17"
        instancia_clave = "MOR"

    monkeypatch.setattr(
        TerritoryResolver,
        "resolve",
        lambda self, cve_ent=None, *args, **kw: Ctx(),
    )
    from catalog_session import resolve_catalog_path

    p = resolve_catalog_path("visor", cve_ent="17")
    assert p == mor_package / "visor" / "catalog.json"


def test_seed_and_clear_selective_domains(mor_package, monkeypatch):
    from amigo.territory_resolver import TerritoryResolver
    from amigo.package_seed_gro import clear_gro_kit, package_kit_status, seed_package_from_gro

    class Ctx:
        connection_key = "amigo_17_mor"
        cve_ent = "17"
        instancia_clave = "MOR"

    monkeypatch.setattr(
        TerritoryResolver,
        "resolve",
        lambda self, cve_ent=None, *args, **kw: Ctx(),
    )
    ident = {
        "connection_key": "amigo_17_mor",
        "cve_ent": "17",
        "clave": "MOR",
        "instancia_clave": "MOR",
    }
    out = seed_package_from_gro(ident, domains=["visor"], overwrite=True)
    assert "visor" in out["written_domains"]
    status = package_kit_status(ident)
    assert status["domains"]["visor"]["state"] == "gro_kit"

    cleared = clear_gro_kit(ident, domains=["visor"])
    assert "visor" in cleared["cleared_domains"]
    status2 = package_kit_status(ident)
    assert status2["domains"]["visor"]["state"] == "empty"


def test_package_templates_empty_layers():
    from amigo.package_templates import empty_visor_catalog

    cat = empty_visor_catalog("MOR", "17")
    assert cat["layers"] == {}
    assert cat["package_meta"]["empty"] is True
