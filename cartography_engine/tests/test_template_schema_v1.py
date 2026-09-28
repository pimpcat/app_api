"""P0 — Template Schema v1 + Product Registry (sin PostGIS)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_schema_version_constant():
    from cartography_engine.template_schema_v1 import SCHEMA_VERSION

    assert SCHEMA_VERSION == "1.0"


def test_official_registry_covers_generate_products():
    from cartography_engine.product_registry import OFFICIAL_PRODUCTS, list_official_product_keys

    keys = set(list_official_product_keys())
    assert keys == {
        "plano_localidad",
        "grosig_croquis_municipal",
        "condensado_estatal",
        "croquis_municipal",
        "atlas_municipal",
    }
    for meta in OFFICIAL_PRODUCTS.values():
        assert meta["primary_template_id"] in meta["template_ids"]


def test_all_on_disk_templates_validate_v1():
    from cartography_engine.layers import parse_layers_from_template
    from cartography_engine.product_registry import NON_OFFICIAL_TEMPLATE_IDS
    from cartography_engine.template_schema_v1 import validate_all_templates_on_disk
    from cartography_engine.templates_loader import load_template

    reports = validate_all_templates_on_disk(strict_official=True)
    assert reports, "debe haber plantillas en disco"
    failed = [r for r in reports if not r.ok]
    assert not failed, {
        r.template_id: [i.message for i in r.issues if i.level == "error"] for r in failed
    }
    for r in reports:
        if r.template_id in NON_OFFICIAL_TEMPLATE_IDS:
            continue
        assert r.product_key, r.template_id
        tpl = load_template(r.template_id)
        layers = parse_layers_from_template(tpl)
        assert len(layers) == r.layer_count


def test_unknown_key_is_warning_not_error():
    from cartography_engine.template_schema_v1 import validate_template_v1

    report = validate_template_v1(
        {
            "id": "demo_blank",
            "product": "demo_blank",
            "future_studio_flag": True,
            "layout": {"preset": "default", "paper": "letter", "orientation": "portrait"},
            "layers": [
                {
                    "id": "x",
                    "label": "X",
                    "table": "c_mun",
                    "symbol": {"type": "polygon", "fill": "#fff", "stroke": "#000", "width": 1},
                }
            ],
        },
        template_id="demo_blank",
        strict_official=False,
    )
    assert report.ok
    assert any("future_studio_flag" in i.message for i in report.issues if i.level == "warning")


def test_bad_table_is_error():
    from cartography_engine.template_schema_v1 import validate_template_v1

    report = validate_template_v1(
        {
            "id": "x",
            "product": "croquis_municipal",
            "layers": [{"id": "bad", "table": "no.existe", "symbol": {"type": "line"}}],
        },
        template_id="x",
        strict_official=False,
    )
    assert not report.ok
    assert any("no permitida" in i.message for i in report.issues if i.level == "error")


def test_smoke_fixtures_match_registry():
    from cartography_engine.product_registry import OFFICIAL_PRODUCTS, SMOKE_FIXTURES

    products = {f["product"] for f in SMOKE_FIXTURES}
    assert products == set(OFFICIAL_PRODUCTS.keys())
