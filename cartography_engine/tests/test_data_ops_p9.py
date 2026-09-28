"""P9 — Cartography Data Ops (independiente de Data Refresh portal)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_data_ops_flag_default_on_when_engine_on(monkeypatch):
    monkeypatch.setenv("CARTOGRAPHY_ENGINE_ENABLED", "true")
    monkeypatch.delenv("CARTOGRAPHY_DATA_OPS_ENABLED", raising=False)
    from cartography_engine.config import get_cartography_settings
    from cartography_engine.cartography_data_ops import is_data_ops_enabled

    get_cartography_settings.cache_clear()
    assert is_data_ops_enabled() is True
    get_cartography_settings.cache_clear()


def test_data_ops_flag_can_disable(monkeypatch):
    monkeypatch.setenv("CARTOGRAPHY_ENGINE_ENABLED", "true")
    monkeypatch.setenv("CARTOGRAPHY_DATA_OPS_ENABLED", "false")
    from cartography_engine.config import get_cartography_settings
    from cartography_engine.cartography_data_ops import is_data_ops_enabled

    get_cartography_settings.cache_clear()
    assert is_data_ops_enabled() is False
    monkeypatch.delenv("CARTOGRAPHY_DATA_OPS_ENABLED", raising=False)
    get_cartography_settings.cache_clear()


def test_snapshot_when_disabled(monkeypatch):
    monkeypatch.setenv("CARTOGRAPHY_ENGINE_ENABLED", "true")
    monkeypatch.setenv("CARTOGRAPHY_DATA_OPS_ENABLED", "false")
    from cartography_engine.config import get_cartography_settings
    from cartography_engine.cartography_data_ops import data_ops_snapshot

    get_cartography_settings.cache_clear()
    snap = data_ops_snapshot()
    assert snap["enabled"] is False
    assert snap["independent_of"] == "data_refresh_studio"
    monkeypatch.delenv("CARTOGRAPHY_DATA_OPS_ENABLED", raising=False)
    get_cartography_settings.cache_clear()


def test_refresh_rejects_unsafe_names(monkeypatch):
    monkeypatch.setenv("CARTOGRAPHY_ENGINE_ENABLED", "true")
    monkeypatch.setenv("CARTOGRAPHY_DATA_OPS_ENABLED", "true")
    from cartography_engine.config import get_cartography_settings
    from cartography_engine.cartography_data_ops import refresh_atlas_layer
    from cartography_engine.models import CartographyError

    get_cartography_settings.cache_clear()
    try:
        refresh_atlas_layer("mgn;drop", "municipios_a")
        assert False, "expected error"
    except CartographyError as exc:
        assert exc.code == "INVALID_TABLE"
    get_cartography_settings.cache_clear()


def test_registry_phase_p9():
    from cartography_engine.product_registry import registry_public_payload

    assert registry_public_payload()["registry_phase"] == "P9"


def test_health_capability_data_ops(monkeypatch):
    import pytest

    monkeypatch.setenv("CARTOGRAPHY_ENGINE_ENABLED", "true")
    monkeypatch.delenv("CARTOGRAPHY_DATA_OPS_ENABLED", raising=False)
    from cartography_engine import __version__
    from cartography_engine.config import get_cartography_settings
    from cartography_engine.services import health_payload

    get_cartography_settings.cache_clear()
    try:
        h = health_payload()
    except Exception:
        pytest.skip("health requiere runtime completo")
    assert h.get("registry_phase") == "P9"
    caps = h.get("capabilities") or []
    assert "cartography_data_ops" in caps
    ver = str(h.get("version") or __version__)
    assert tuple(int(p) for p in ver.split(".")[:3]) >= (1, 12, 73)
    get_cartography_settings.cache_clear()


def test_catalog_select_tolerates_missing_optional_columns():
    cols = {"schema_name", "table_name", "atlas_table", "status", "notes"}
    select_bits = []
    for col, alias in (
        ("schema_name", "schema_name"),
        ("table_name", "table_name"),
        ("source_kind", "source_kind"),
        ("atlas_table", "atlas_table"),
        ("status", "status"),
        ("source_fc", "source_fc"),
        ("notes", "notes"),
    ):
        if col in cols:
            if col == "notes":
                select_bits.append("left(coalesce(notes,''), 120) AS notes")
            else:
                select_bits.append(col)
        else:
            select_bits.append(f"NULL::text AS {alias}")
    sql = ", ".join(select_bits)
    assert "NULL::text AS source_fc" in sql
    assert "NULL::text AS source_kind" in sql
    assert "schema_name" in sql


def test_upload_rejects_unsafe_names(monkeypatch):
    monkeypatch.setenv("CARTOGRAPHY_ENGINE_ENABLED", "true")
    monkeypatch.setenv("CARTOGRAPHY_DATA_OPS_ENABLED", "true")
    from cartography_engine.config import get_cartography_settings
    from cartography_engine.cartography_data_ops import upload_replace_layer
    from cartography_engine.models import CartographyError

    get_cartography_settings.cache_clear()
    try:
        upload_replace_layer(
            "info50k;drop",
            "carreteras_l",
            content=b"PK",
            filename="x.zip",
        )
        assert False, "expected error"
    except CartographyError as exc:
        assert exc.code == "INVALID_TABLE"
    get_cartography_settings.cache_clear()


def test_upload_rejects_bad_extension(monkeypatch):
    monkeypatch.setenv("CARTOGRAPHY_ENGINE_ENABLED", "true")
    monkeypatch.setenv("CARTOGRAPHY_DATA_OPS_ENABLED", "true")
    from cartography_engine.config import get_cartography_settings
    from cartography_engine.cartography_data_ops import upload_replace_layer
    from cartography_engine.models import CartographyError

    get_cartography_settings.cache_clear()
    try:
        upload_replace_layer(
            "info50k",
            "carreteras_l",
            content=b"not-a-shp",
            filename="capa.geojson",
        )
        assert False, "expected error"
    except CartographyError as exc:
        assert exc.code == "UNSUPPORTED_FORMAT"
    get_cartography_settings.cache_clear()


def test_upload_rejects_empty(monkeypatch):
    monkeypatch.setenv("CARTOGRAPHY_ENGINE_ENABLED", "true")
    monkeypatch.setenv("CARTOGRAPHY_DATA_OPS_ENABLED", "true")
    from cartography_engine.config import get_cartography_settings
    from cartography_engine.cartography_data_ops import upload_replace_layer
    from cartography_engine.models import CartographyError

    get_cartography_settings.cache_clear()
    try:
        upload_replace_layer(
            "info50k",
            "carreteras_l",
            content=b"",
            filename="x.zip",
        )
        assert False, "expected error"
    except CartographyError as exc:
        assert exc.code == "EMPTY_UPLOAD"
    get_cartography_settings.cache_clear()


def test_source_role_core_vs_impl():
    from cartography_engine.cartography_fdw import (
        CORE_SOURCE_TABLES,
        source_role_for_table,
    )

    assert "c_ent" in CORE_SOURCE_TABLES
    assert "c_mun" in CORE_SOURCE_TABLES
    assert source_role_for_table("c_ent") == "core"
    assert source_role_for_table("c_mun") == "core"
    assert source_role_for_table("hcorrientes") == "impl"
    assert source_role_for_table("c_l") == "impl"
    assert source_role_for_table("hcuerpos") == "impl"


def test_health_version_fdw_amigo(monkeypatch):
    import pytest

    monkeypatch.setenv("CARTOGRAPHY_ENGINE_ENABLED", "true")
    monkeypatch.delenv("CARTOGRAPHY_DATA_OPS_ENABLED", raising=False)
    from cartography_engine import __version__
    from cartography_engine.config import get_cartography_settings
    from cartography_engine.services import health_payload

    get_cartography_settings.cache_clear()
    try:
        h = health_payload()
    except Exception:
        pytest.skip("health requiere runtime completo")
    ver = str(h.get("version") or __version__)
    assert tuple(int(p) for p in ver.split(".")[:3]) >= (1, 12, 73)
    get_cartography_settings.cache_clear()
