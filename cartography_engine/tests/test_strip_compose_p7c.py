"""P7c — composición interna de columnas de la tira (sin PostGIS)."""

from __future__ import annotations

import sys
from pathlib import Path

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_default_compose_matches_canonical_weights():
    from cartography_engine.layouts.strip_compose import (
        DEFAULT_STRIP_COLUMN_WEIGHTS,
        parse_strip_compose,
    )

    cmp = parse_strip_compose(None)
    assert abs(cmp.logo_max_frac - 0.28) < 1e-9
    assert abs(cmp.logo_height_frac - 0.96) < 1e-9
    assert abs(cmp.gap_tabs - 2.0) < 1e-9
    fracs = cmp.normalized_content_fracs()
    keys = list(DEFAULT_STRIP_COLUMN_WEIGHTS.keys())
    for i, key in enumerate(keys):
        assert abs(fracs[i] - DEFAULT_STRIP_COLUMN_WEIGHTS[key]) < 1e-9


def test_custom_columns_normalize():
    from cartography_engine.layouts.strip_compose import parse_strip_compose

    cmp = parse_strip_compose(
        {
            "columns": {
                "limites": 0.2,
                "claves": 0.2,
                "servicios": 0.2,
                "indice": 0.2,
                "advertencia": 0.2,
            }
        }
    )
    widths = cmp.content_col_widths(100.0)
    assert abs(sum(widths) - 100.0) < 1e-6
    assert all(abs(w - 20.0) < 1e-6 for w in widths)


def test_parse_layout_attaches_strip_compose():
    from cartography_engine.layouts import build_layout, parse_layout_spec

    spec = parse_layout_spec(
        {
            "preset": "grosig_localidad",
            "strip": {
                "enabled": True,
                "ratio": 0.10,
                "columns": {"limites": 0.30, "claves": 0.10, "servicios": 0.10, "indice": 0.25, "advertencia": 0.25},
            },
        }
    )
    assert spec.strip_compose is not None
    assert abs(spec.strip_compose.w_limites - 0.30) < 1e-9
    layout = build_layout(spec=spec)
    assert layout.strip_compose is not None
    assert abs(layout.strip_compose.w_limites - 0.30) < 1e-9


def test_schema_rejects_bad_column_weight():
    from cartography_engine.template_schema_v1 import validate_template_v1

    report = validate_template_v1(
        {
            "id": "plano_localidad",
            "product": "plano_localidad",
            "layout": {
                "preset": "grosig_localidad",
                "strip": {
                    "enabled": True,
                    "ratio": 0.10,
                    "columns": {"limites": 1.5},
                },
            },
            "layers": [
                {
                    "id": "m",
                    "table": "c_mun",
                    "symbol": {"type": "polygon", "fill": "#fff", "stroke": "#000", "width": 1},
                }
            ],
        },
        template_id="plano_localidad",
        strict_official=False,
    )
    assert not report.ok
    assert any("columns.limites" in i.path for i in report.issues if i.level == "error")


def test_health_capability_strip_compose():
    import pytest

    from cartography_engine import __version__
    from cartography_engine.services import health_payload

    try:
        h = health_payload()
    except Exception:
        pytest.skip("health requiere runtime completo")
    caps = h.get("capabilities") or []
    assert "strip_compose_columns" in caps
    ver = str(h.get("version") or __version__)
    assert tuple(int(p) for p in ver.split(".")[:3]) >= (1, 12, 69)
