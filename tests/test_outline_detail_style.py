"""Normalización de estilo polygon_outline_detail (halo / fill_hit)."""

from __future__ import annotations

import sys
from pathlib import Path

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_normalize_outline_detail_expands_color():
    from visor_catalog_validate import _normalize_outline_detail_style

    out = _normalize_outline_detail_style(
        {"color": "#3399ff", "opacity": 0.9},
        style_preset="polygon_outline_detail",
    )
    assert out["color"] == "#3399ff"
    assert out["halo_color"] == "#3399ff"
    assert out["fill_hit_color"] == "#3399ff"


def test_build_layer_entry_persists_expanded_outline_style():
    from visor_catalog_validate import build_layer_entry

    entry = build_layer_entry(
        {
            "layer_id": "ageb_urbanas",
            "label": "AGEBS Urbanas",
            "group_id": "marco",
            "geometry": "polygon",
            "style_preset": "polygon_outline_detail",
            "style": {"color": "#990000"},
            "data": {"table": "c_a"},
            "capabilities": {},
        }
    )
    assert entry["style"]["halo_color"] == "#990000"
    assert entry["style"]["fill_hit_color"] == "#990000"
