"""P8 — composición panel lateral croquis/condensado (sin PostGIS)."""

from __future__ import annotations

import sys
from pathlib import Path

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_default_croquis_panel_compose():
    from cartography_engine.layouts.panel_compose import parse_panel_compose

    cmp = parse_panel_compose(None, kind="croquis")
    assert abs(cmp.gap_max - 56.0) < 1e-9
    assert abs(cmp.index_h_frac - 0.12) < 1e-9
    assert cmp.enabled_blocks() == (
        "simbologia",
        "claves",
        "identificacion",
        "indice",
        "referencia",
    )


def test_default_condensado_panel_compose():
    from cartography_engine.layouts.panel_compose import parse_panel_compose

    cmp = parse_panel_compose(None, kind="condensado")
    assert abs(cmp.gap_max - 64.0) < 1e-9
    assert abs(cmp.index_h_frac - 0.13) < 1e-9


def test_hide_blocks():
    from cartography_engine.layouts.panel_compose import parse_panel_compose

    cmp = parse_panel_compose(
        {"blocks": {"simbologia": True, "claves": False, "referencia": False}},
        kind="croquis",
    )
    assert "claves" not in cmp.enabled_blocks()
    assert "referencia" not in cmp.enabled_blocks()
    assert "simbologia" in cmp.enabled_blocks()


def test_parse_layout_attaches_panel_compose_for_croquis():
    from cartography_engine.layouts import build_layout, parse_layout_spec

    spec = parse_layout_spec(
        {
            "preset": "grosig_croquis_90x70",
            "legend": {"enabled": True, "width": 280},
            "panel": {"gap_max": 40, "type_scale": 1.1, "blocks": {"claves": False}},
        }
    )
    assert spec.panel_compose is not None
    assert abs(spec.panel_compose.gap_max - 40.0) < 1e-9
    assert abs(spec.panel_compose.type_scale - 1.1) < 1e-9
    assert spec.panel_compose.show_claves is False
    layout = build_layout(spec=spec, legend_items=5)
    assert layout.panel_compose is not None
    assert layout.legend is not None


def test_schema_rejects_bad_panel_gap():
    from cartography_engine.template_schema_v1 import validate_template_v1

    report = validate_template_v1(
        {
            "id": "grosig_croquis_municipal",
            "product": "grosig_croquis_municipal",
            "layout": {
                "preset": "grosig_croquis_90x70",
                "panel": {"gap_max": 999},
            },
            "layers": [
                {
                    "id": "m",
                    "table": "c_mun",
                    "symbol": {"type": "polygon", "fill": "#fff", "stroke": "#000", "width": 1},
                }
            ],
        },
        template_id="grosig_croquis_municipal",
        strict_official=False,
    )
    assert not report.ok
    assert any("panel.gap_max" in i.path for i in report.issues if i.level == "error")


def test_registry_phase_p8():
    from cartography_engine.product_registry import registry_public_payload

    assert registry_public_payload()["registry_phase"] == "P9"


def test_health_capability_side_panel():
    import pytest

    from cartography_engine import __version__
    from cartography_engine.services import health_payload

    try:
        h = health_payload()
    except Exception:
        pytest.skip("health requiere runtime completo")
    assert h.get("registry_phase") == "P9"
    assert "side_panel_compose" in (h.get("capabilities") or [])
    ver = str(h.get("version") or __version__)
    assert tuple(int(p) for p in ver.split(".")[:3]) >= (1, 12, 70)
