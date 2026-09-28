"""P5+ — Managed datasources (alta/baja sin PostGIS)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


@pytest.fixture()
def isolated_managed(tmp_path, monkeypatch):
    from cartography_engine import config as carto_config
    from cartography_engine.managed_datasources import clear_managed_cache

    path = tmp_path / "datasources_managed.json"
    monkeypatch.setenv("CARTOGRAPHY_MANAGED_DATASOURCES_FILE", str(path))
    carto_config.get_cartography_settings.cache_clear()
    clear_managed_cache()
    yield path
    clear_managed_cache()
    carto_config.get_cartography_settings.cache_clear()


def test_register_and_allow(isolated_managed):
    from cartography_engine.data_source_registry import is_table_allowed, list_datasources
    from cartography_engine.managed_datasources import register_managed_source
    from cartography_engine.models import CartographyError

    assert not is_table_allowed("aux.ayuntamientos")
    res = register_managed_source(
        "aux.ayuntamientos",
        label="Ayuntamientos",
        geom_kind="point",
        verify=False,
    )
    assert res["ok"] is True
    assert is_table_allowed("aux.ayuntamientos")
    ids = {s["source_id"] for s in list_datasources()}
    assert "aux.ayuntamientos" in ids

    with pytest.raises(CartographyError) as ei:
        register_managed_source("hack;drop", verify=False)
    assert ei.value.code == "INVALID_SOURCE_ID"


def test_disable_builtin_and_delete_managed(isolated_managed):
    from cartography_engine.data_source_registry import is_table_allowed
    from cartography_engine.managed_datasources import (
        delete_or_disable_source,
        register_managed_source,
        update_managed_source,
    )

    assert is_table_allowed("info50k.carreteras_l")
    delete_or_disable_source("info50k.carreteras_l")
    assert not is_table_allowed("info50k.carreteras_l")

    update_managed_source("info50k.carreteras_l", enabled=True)
    assert is_table_allowed("info50k.carreteras_l")

    register_managed_source("aux.foo_bar", verify=False)
    assert is_table_allowed("aux.foo_bar")
    delete_or_disable_source("aux.foo_bar")
    assert not is_table_allowed("aux.foo_bar")


def test_parse_layer_accepts_managed(isolated_managed):
    from cartography_engine.layers import parse_layer_def
    from cartography_engine.managed_datasources import register_managed_source

    register_managed_source("aux.ayuntamientos", geom_kind="point", verify=False)
    layer = parse_layer_def(
        {
            "id": "aytos",
            "label": "Ayuntamientos",
            "table": "aux.ayuntamientos",
            "symbol": {"type": "point", "size": 3},
        }
    )
    assert layer.table == "aux.ayuntamientos"


def test_humanize_and_discover_shape():
    from cartography_engine.managed_datasources import humanize_table_label

    assert humanize_table_label("ayuntamientos") == "Ayuntamientos"
    assert humanize_table_label("aux.carreteras_l") == "Carreteras"
    assert "Ayuntamientos" in humanize_table_label("mis_ayuntamientos")


def test_registry_version_1_1(isolated_managed):
    from cartography_engine.data_source_registry import REGISTRY_VERSION, registry_public_payload

    assert REGISTRY_VERSION == "1.1"
    payload = registry_public_payload()
    assert payload["allowlist_mode"] == "builtin+managed"
    assert "registerable_schemas" in payload
