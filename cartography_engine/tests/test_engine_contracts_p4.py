"""P4 — Engine contracts + render metrics (sin PostGIS)."""

from __future__ import annotations

import sys
from pathlib import Path

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_contracts_payload_shape():
    from cartography_engine.engine_contracts import (
        CONTRACTS_VERSION,
        contracts_public_payload,
        label_contract,
        layout_contract,
        symbol_contract,
    )

    assert CONTRACTS_VERSION == "1.0"
    sym = symbol_contract()
    assert "polygon" in sym["types"]
    assert "fill" in sym["aliases"]
    lab = label_contract()
    assert "color" in lab["input_fields"]
    lay = layout_contract()
    assert "letter" in lay["papers"]
    assert "grosig_localidad" in lay["presets"]
    all_c = contracts_public_payload()
    assert all_c["metrics_phases"] == ["layers", "labels", "render", "total"]


def test_record_render_and_averages():
    from cartography_engine.render_metrics import (
        metrics_public_payload,
        recent_renders,
        record_render,
    )

    record_render(
        product_key="demo_blank",
        template_id="demo_blank",
        layers_s=0.1,
        labels_s=0.05,
        render_s=0.2,
        total_s=0.35,
        feature_count=2,
        label_count=1,
        output_bytes=1200,
        log_prefix="demo metrics",
    )
    recent = recent_renders(limit=5)
    assert recent
    assert recent[0]["product_key"] == "demo_blank"
    assert recent[0]["phases_ms"]["total"] == 350.0
    summary = metrics_public_payload()
    assert "demo_blank" in summary["avg_total_ms_by_product"]


def test_registry_phase_p4():
    from cartography_engine.product_registry import registry_public_payload

    assert registry_public_payload()["registry_phase"] == "P9"


def test_schema_known_keys_include_p4_formalized():
    from cartography_engine.template_schema_v1 import (
        KNOWN_LAYER_KEYS,
        KNOWN_LAYOUT_KEYS,
        KNOWN_TEMPLATE_KEYS,
    )

    assert "brand_height" in KNOWN_LAYOUT_KEYS
    assert "filter_exclude" in KNOWN_LAYER_KEYS
    assert "router" in KNOWN_TEMPLATE_KEYS
