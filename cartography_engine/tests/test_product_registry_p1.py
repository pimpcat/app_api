"""P1 — Product Registry runtime + load_template schema gate (sin PostGIS)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_resolve_product_key_aliases():
    from cartography_engine.product_registry import resolve_product_key

    assert resolve_product_key("plano_localidad_urbana") == "plano_localidad"
    assert resolve_product_key("plano_localidad_rural") == "plano_localidad"
    assert resolve_product_key("croquis_map_focus") == "croquis_municipal"
    assert resolve_product_key("demo_blank") == "demo_blank"
    assert resolve_product_key("grosig_croquis_municipal") == "grosig_croquis_municipal"


def test_validate_product_params_croquis_requires_cve_mun():
    from cartography_engine.models import CartographyError
    from cartography_engine.product_registry import validate_product_params

    with pytest.raises(CartographyError) as ei:
        validate_product_params("croquis_municipal", {})
    assert ei.value.code == "MISSING_CVE_MUN"

    validate_product_params("croquis_municipal", {"cve_mun": "001"})


def test_validate_product_params_plano_localidad():
    from cartography_engine.models import CartographyError
    from cartography_engine.product_registry import validate_product_params

    with pytest.raises(CartographyError) as ei:
        validate_product_params("plano_localidad", {"cve_mun": "029"})
    assert ei.value.code == "MISSING_CVE_LOC"

    with pytest.raises(CartographyError) as ei2:
        validate_product_params("plano_localidad", {})
    assert ei2.value.code == "MISSING_CVE_LOC"

    validate_product_params(
        "plano_localidad", {"cve_mun": "029", "cve_loc": "0001"}
    )


def test_validate_atlas_accepts_scope_or_list():
    from cartography_engine.models import CartographyError
    from cartography_engine.product_registry import validate_product_params

    with pytest.raises(CartographyError) as ei:
        validate_product_params("atlas_municipal", {})
    assert ei.value.code == "MISSING_ATLAS_SCOPE"

    validate_product_params("atlas_municipal", {"cve_mun_list": ["001"]})
    validate_product_params("atlas_municipal", {"scope": "state"})


def test_ensure_product_disabled_raises():
    from cartography_engine.models import CartographyError
    from cartography_engine.product_registry import (
        OFFICIAL_PRODUCTS,
        ensure_product_dispatchable,
    )

    ensure_product_dispatchable("croquis_municipal")
    with pytest.raises(CartographyError) as ei:
        ensure_product_dispatchable("no_existe_xyz")
    assert ei.value.code == "UNSUPPORTED_PRODUCT"

    # enabled=False temporal (restaurar)
    meta = OFFICIAL_PRODUCTS["condensado_estatal"]
    prev = meta.get("enabled", True)
    try:
        meta["enabled"] = False
        with pytest.raises(CartographyError) as ei2:
            ensure_product_dispatchable("condensado_estatal")
        assert ei2.value.code == "PRODUCT_DISABLED"
    finally:
        meta["enabled"] = prev


def test_load_template_sets_schema_ok():
    from cartography_engine.templates_loader import load_template

    tpl = load_template("croquis_municipal")
    assert tpl.get("_schema_ok") is True
    assert tpl.get("_schema_version") == "1.0"
    assert tpl.get("_product_key") == "croquis_municipal"

    raw = load_template("croquis_municipal", validate=False)
    assert "_schema_ok" not in raw


def test_load_template_rejects_invalid_schema(tmp_path, monkeypatch):
    import json

    from cartography_engine import config as carto_config
    from cartography_engine.models import CartographyError
    from cartography_engine.templates_loader import load_template

    bad = {
        "id": "broken_p1",
        "product": "croquis_municipal",
        "layers": [{"id": "x", "table": "tabla.inexistente", "symbol": {"type": "line"}}],
    }
    (tmp_path / "broken_p1.json").write_text(json.dumps(bad), encoding="utf-8")

    monkeypatch.setenv("CARTOGRAPHY_TEMPLATES_DIR", str(tmp_path))
    carto_config.get_cartography_settings.cache_clear()
    try:
        with pytest.raises(CartographyError) as ei:
            load_template("broken_p1")
        assert ei.value.code == "TEMPLATE_SCHEMA_INVALID"
    finally:
        carto_config.get_cartography_settings.cache_clear()


def test_health_registry_phase_p1():
    from cartography_engine.product_registry import registry_public_payload

    payload = registry_public_payload()
    assert payload["registry_phase"] == "P9"
    assert payload["schema_version"] == "1.0"
    assert any(p["product_key"] == "plano_localidad" for p in payload["products"])
    pl = next(p for p in payload["products"] if p["product_key"] == "plano_localidad")
    assert "cve_mun" in pl["required_params"]
    assert "cve_loc" in pl["required_params"]
    assert pl["enabled"] is True
