"""Tests Martin split: thematic vs basemap + firma estructural."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def tiles_publication(monkeypatch):
    monkeypatch.setenv("MARTIN_PUBLICATION_MODE", "tiles")
    monkeypatch.setattr(
        "amigo.martin.config_builder.list_federated_martin_targets",
        lambda: [],
    )


def test_thematic_config_excludes_mbtiles(monkeypatch):
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.setattr(
        "amigo.martin.config_builder.list_federated_martin_targets",
        lambda: [],
    )
    from amigo.martin.config_builder import build_martin_config

    cfg = build_martin_config(["c_denue"], ["amigo_c_mun"])
    assert "postgres" in cfg
    assert "mbtiles" not in cfg


def test_basemap_config_has_mbtiles_when_file_exists(monkeypatch, tmp_path):
    mb = tmp_path / "mexico.mbtiles"
    mb.write_bytes(b"fake")
    monkeypatch.setenv("MARTIN_MBTILES_HOST", str(mb))
    from amigo.martin.config_builder import build_martin_basemap_config

    cfg = build_martin_basemap_config()
    assert cfg.get("mbtiles", {}).get("sources", {}).get("mexico")


def test_basemap_config_declares_mbtiles_even_without_file(monkeypatch):
    monkeypatch.setenv("MARTIN_MBTILES_HOST", "/nonexistent/mexico.mbtiles")
    monkeypatch.delenv("MARTIN_MBTILES_MEXICO", raising=False)
    from amigo.martin.config_builder import build_martin_basemap_config

    cfg = build_martin_basemap_config()
    assert cfg.get("mbtiles", {}).get("sources", {}).get("mexico") == "/tiles/vector/mexico.mbtiles"
    assert cfg.get("on_invalid") == "warn"


def test_structural_signature_ignores_table_overrides():
    from amigo.martin.structural import structural_signature

    base = {
        "on_invalid": "warn",
        "base_path": "/tiles",
        "postgres": [
            {
                "connection_string": "${AMIGO_IMPL_MARTIN_DATABASE_URL}",
                "reload_interval": "10s",
                "auto_publish": {"tables": {"from_schemas": ["tiles"]}},
            }
        ],
    }
    with_override = {
        **base,
        "postgres": [
            {
                **base["postgres"][0],
                "tables": {"c_denue": {"properties": {"gid": "int8"}}},
            }
        ],
    }
    assert structural_signature(base) == structural_signature(with_override)


def test_compare_thematic_noop_on_identical_config():
    from amigo.martin.structural import compare_thematic_config

    cfg = {
        "on_invalid": "warn",
        "base_path": "/tiles",
        "postgres": [{"connection_string": "a", "reload_interval": "10s"}],
    }
    changed, structural, noop = compare_thematic_config(cfg, dict(cfg))
    assert noop is True
    assert changed is False
    assert structural is False


def test_compare_thematic_structural_on_new_connection():
    from amigo.martin.structural import compare_thematic_config

    old = {
        "on_invalid": "warn",
        "base_path": "/tiles",
        "postgres": [{"connection_string": "a", "reload_interval": "10s"}],
    }
    new = {
        "on_invalid": "warn",
        "base_path": "/tiles",
        "postgres": [
            {"connection_string": "a", "reload_interval": "10s"},
            {"connection_string": "b", "reload_interval": "10s"},
        ],
    }
    changed, structural, noop = compare_thematic_config(old, new)
    assert noop is False
    assert changed is True
    assert structural is True


def test_compare_basemap_writes_stub_on_first_run():
    from amigo.martin.structural import compare_basemap_config

    stub = {"on_invalid": "warn", "base_path": "/tiles"}
    changed, structural, noop = compare_basemap_config(None, stub)
    assert noop is False
    assert changed is True
    assert structural is False


def test_regenerate_martin_config_writes_thematic_only(tmp_path, monkeypatch):
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.setenv("MARTIN_APPLY_GRANTS_ON_BOOT", "false")
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(tmp_path / "catalog.json"))
    monkeypatch.setenv("GEOGRAPHY_CATALOG_PATH", str(tmp_path / "geo.json"))
    monkeypatch.setenv("EXPLORER_CATALOG_PATH", str(tmp_path / "explorer.json"))
    monkeypatch.setenv("MARTIN_TABLE_PROPERTIES_PATH", str(tmp_path / "table_properties.json"))
    (tmp_path / "catalog.json").write_text('{"layers":{}}', encoding="utf-8")
    (tmp_path / "geo.json").write_text('{"layers":{}}', encoding="utf-8")
    (tmp_path / "explorer.json").write_text('{"layers":{}}', encoding="utf-8")

    thematic = tmp_path / "martin-thematic.yaml"
    basemap = tmp_path / "martin-basemap.yaml"
    sentinel = "# SENTINEL static basemap — do not rewrite\n"
    basemap.write_text(sentinel, encoding="utf-8")
    from amigo.martin.publisher import regenerate_martin_config

    meta = regenerate_martin_config(
        apply_grants=False,
        output_path=str(thematic),
        basemap_output_path=str(basemap),
    )
    assert thematic.is_file()
    text = thematic.read_text(encoding="utf-8")
    assert "mbtiles" not in text
    assert "martin_thematic" in text or "PostGIS" in text
    assert basemap.read_text(encoding="utf-8") == sentinel
    assert meta.get("needs_martin_basemap_restart") is False
    assert meta.get("basemap_write", {}).get("skipped") is True


def test_regenerate_does_not_create_or_strip_basemap(tmp_path, monkeypatch):
    """Reconcile no crea ni toca martin-basemap.yaml (mapa base estático)."""
    monkeypatch.setenv("MARTIN_CATALOG_MODE", "manifest")
    monkeypatch.setenv("MARTIN_APPLY_GRANTS_ON_BOOT", "false")
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(tmp_path / "catalog.json"))
    monkeypatch.setenv("GEOGRAPHY_CATALOG_PATH", str(tmp_path / "geo.json"))
    monkeypatch.setenv("EXPLORER_CATALOG_PATH", str(tmp_path / "explorer.json"))
    monkeypatch.setenv("MARTIN_TABLE_PROPERTIES_PATH", str(tmp_path / "table_properties.json"))
    (tmp_path / "catalog.json").write_text('{"layers":{}}', encoding="utf-8")
    (tmp_path / "geo.json").write_text('{"layers":{}}', encoding="utf-8")
    (tmp_path / "explorer.json").write_text('{"layers":{}}', encoding="utf-8")
    thematic = tmp_path / "martin-thematic.yaml"
    missing = tmp_path / "martin-basemap.yaml"
    from amigo.martin.publisher import regenerate_martin_config

    regenerate_martin_config(
        apply_grants=False,
        output_path=str(thematic),
        basemap_output_path=str(missing),
    )
    assert thematic.is_file()
    assert not missing.exists()


def test_grant_targets_includes_studio_views_not_in_allowlist():
    from amigo.martin.grants import _grant_targets

    targets = _grant_targets(["c_denue", "c_rnc"], ["c_denue", "c_test_clima", "c_test_a"])
    assert "c_test_clima" in targets
    assert "c_test_a" in targets
    assert "c_denue" in targets
    assert "c_rnc" in targets
