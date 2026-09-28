"""P5 — Data Source Registry + instance overrides (sin PostGIS)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


@pytest.fixture()
def isolated_overrides(tmp_path, monkeypatch):
    from cartography_engine import config as carto_config
    from cartography_engine.instance_overrides import clear_overrides_cache

    path = tmp_path / "instance_overrides.json"
    path.write_text(json.dumps({"version": 1, "instances": {}}), encoding="utf-8")
    monkeypatch.setenv("CARTOGRAPHY_INSTANCE_OVERRIDES_FILE", str(path))
    carto_config.get_cartography_settings.cache_clear()
    clear_overrides_cache()
    yield path
    clear_overrides_cache()
    carto_config.get_cartography_settings.cache_clear()


def test_registry_mirrors_code_allowlist():
    from cartography_engine.data_source_registry import (
        BUILTIN_DATASOURCES,
        is_table_allowed,
        list_datasources,
    )
    from cartography_engine.layers import ALLOWED_LAYER_TABLES

    assert set(BUILTIN_DATASOURCES.keys()) == set(ALLOWED_LAYER_TABLES)
    assert is_table_allowed("c_mun")
    assert is_table_allowed("marco.m")
    assert not is_table_allowed("hack.drop_all")
    # list incluye builtins (+ managed si hay); al menos los del código
    ids = {s["source_id"] for s in list_datasources(include_disabled=True)}
    assert set(ALLOWED_LAYER_TABLES).issubset(ids)


def test_backend_inference():
    from cartography_engine.data_source_registry import datasource_backend

    assert datasource_backend("c_mun") == "core"
    assert datasource_backend("c_denue") == "geo"
    assert datasource_backend("marco.m") == "cartography"


def test_instance_disable_and_alias(isolated_overrides):
    from cartography_engine.data_source_registry import (
        assert_table_allowed,
        is_table_allowed,
        resolve_table_ref,
    )
    from cartography_engine.instance_overrides import put_instance_override
    from cartography_engine.models import CartographyError

    put_instance_override(
        "12",
        {
            "label": "Guerrero",
            "disabled_sources": ["c_denue"],
            "table_aliases": {"c_loc_punto": "c_loc_punto"},
        },
    )
    assert is_table_allowed("c_denue")  # sin instancia
    assert not is_table_allowed("c_denue", cve_ent="12")
    assert resolve_table_ref("c_loc_punto", "12") == "c_loc_punto"
    with pytest.raises(CartographyError) as ei:
        assert_table_allowed("c_denue", cve_ent="12")
    assert ei.value.code == "LAYER_TABLE_FORBIDDEN"


def test_alias_must_be_allowlisted(isolated_overrides):
    from cartography_engine.instance_overrides import put_instance_override
    from cartography_engine.models import CartographyError

    with pytest.raises(CartographyError) as ei:
        put_instance_override(
            "17",
            {"table_aliases": {"c_mun": "no.existe"}},
        )
    assert ei.value.code == "ALIAS_DST_FORBIDDEN"


def test_registry_phase_p5():
    from cartography_engine.product_registry import registry_public_payload

    assert registry_public_payload()["registry_phase"] == "P9"
