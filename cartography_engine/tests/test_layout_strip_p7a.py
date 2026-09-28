"""P7a — geometría de tira / alturas de marca (schema + layout; sin PostGIS)."""

from __future__ import annotations

import sys
from pathlib import Path

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def _base_tpl(**layout_extra):
    layout = {
        "preset": "grosig_localidad",
        "paper": "dcarta_42x28",
        "orientation": "landscape",
        "strip": {"enabled": True, "ratio": 0.10},
    }
    layout.update(layout_extra)
    return {
        "id": "plano_localidad",
        "product": "plano_localidad",
        "layout": layout,
        "layers": [
            {
                "id": "loc",
                "table": "c_mun",
                "symbol": {"type": "polygon", "fill": "#fff", "stroke": "#000", "width": 1},
            }
        ],
    }


def test_schema_accepts_official_strip_ratio():
    from cartography_engine.template_schema_v1 import validate_template_v1

    report = validate_template_v1(_base_tpl(), template_id="plano_localidad", strict_official=False)
    assert report.ok, report.to_dict()


def test_schema_rejects_strip_ratio_out_of_range():
    from cartography_engine.template_schema_v1 import validate_template_v1

    report = validate_template_v1(
        _base_tpl(strip={"enabled": True, "ratio": 0.5}),
        template_id="plano_localidad",
        strict_official=False,
    )
    assert not report.ok
    assert any("strip.ratio" in i.path for i in report.issues if i.level == "error")


def test_schema_rejects_brand_height_out_of_range():
    from cartography_engine.template_schema_v1 import validate_template_v1

    report = validate_template_v1(
        {
            "id": "croquis_municipal",
            "product": "croquis_municipal",
            "layout": {"preset": "default", "paper": "letter", "brand_height": 999},
            "layers": [
                {
                    "id": "m",
                    "table": "c_mun",
                    "symbol": {"type": "polygon", "fill": "#fff", "stroke": "#000", "width": 1},
                }
            ],
        },
        template_id="croquis_municipal",
        strict_official=False,
    )
    assert not report.ok
    assert any("brand_height" in i.path for i in report.issues if i.level == "error")


def test_parse_layout_strip_ratio_applied():
    from cartography_engine.layouts import build_layout, parse_layout_spec

    spec = parse_layout_spec(
        {
            "preset": "grosig_localidad",
            "strip": {"enabled": True, "ratio": 0.20},
        }
    )
    assert abs(spec.strip_ratio - 0.20) < 1e-9
    assert spec.strip_enabled is True
    layout = build_layout(spec=spec)
    assert layout.strip is not None
    assert layout.strip.height >= 70.0


def test_registry_phase_p7():
    from cartography_engine.product_registry import registry_public_payload

    assert registry_public_payload()["registry_phase"] == "P9"


def test_health_capability_layout_strip_geometry():
    import pytest

    from cartography_engine import __version__
    from cartography_engine.services import health_payload

    try:
        h = health_payload()
    except Exception:
        pytest.skip("health requiere runtime completo")
    assert h.get("registry_phase") == "P9"
    caps = h.get("capabilities") or []
    assert "layout_strip_geometry" in caps
    assert "studio_strip_ux" in caps
    assert "strip_compose_columns" in caps
    ver = str(h.get("version") or __version__)
    assert tuple(int(p) for p in ver.split(".")[:3]) >= (1, 12, 60)
