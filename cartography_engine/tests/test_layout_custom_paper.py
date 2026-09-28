"""Layout custom page size (cm/mm/in/pt/px)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_to_points_cm():
    from cartography_engine.layouts import from_points, to_points

    pt = to_points(2.54, "cm")
    assert abs(pt - 72.0) < 0.01
    assert abs(from_points(72.0, "cm") - 2.54) < 0.01
    assert abs(to_points(1.0, "in") - 72.0) < 0.01
    assert abs(to_points(96.0, "px") - 72.0) < 0.01


def test_custom_page_size_build():
    from cartography_engine.layouts import build_layout, parse_layout_spec

    spec = parse_layout_spec(
        {
            "preset": "default",
            "paper": "custom",
            "width": 42,
            "height": 28,
            "unit": "cm",
            "orientation": "landscape",
        }
    )
    assert spec.paper == "custom"
    assert spec.custom_width == 42
    assert spec.custom_height == 28
    layout = build_layout(spec=spec, legend_items=0)
    # 42cm landscape should be wider than tall
    assert layout.page_width > layout.page_height
    # ~42 cm in points
    assert abs(layout.page_width / 72.0 * 2.54 - 42.0) < 0.2


def test_custom_requires_dims():
    from cartography_engine.layouts import parse_layout_spec
    from cartography_engine.models import CartographyError

    with pytest.raises(CartographyError):
        parse_layout_spec({"paper": "custom", "orientation": "portrait"})
