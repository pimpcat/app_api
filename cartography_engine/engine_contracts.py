"""
Engine Contracts P4 — formalización de Symbol / Label / Layout.

No cambia el render: documenta y expone el contrato que ya consumen
`symbols`, `layers`, `layouts` y `template_schema_v1`.
"""

from __future__ import annotations

from typing import Any

from cartography_engine.layouts import PAGE_UNITS, PAPER_LABELS, PAPER_SIZES, PRESETS
from cartography_engine.symbols import LineSymbol, PointSymbol, PolygonSymbol
from cartography_engine.template_schema_v1 import (
    KNOWN_LABEL_FORMATS,
    KNOWN_LABEL_KEYS,
    KNOWN_LABEL_STYLES,
    KNOWN_LAYOUT_KEYS,
    KNOWN_SYMBOL_KEYS,
    KNOWN_SYMBOL_TYPES,
    KNOWN_TEMPLATE_KEYS,
    SCHEMA_VERSION,
)

CONTRACTS_VERSION = "1.0"

# Defaults canónicos (espejo de dataclasses; no alterar valores)
SYMBOL_DEFAULTS = {
    "polygon": {
        "fill_color": PolygonSymbol.fill_color,
        "fill_opacity": PolygonSymbol.fill_opacity,
        "stroke_color": PolygonSymbol.stroke_color,
        "stroke_width": PolygonSymbol.stroke_width,
        "hatch": PolygonSymbol.hatch,
    },
    "line": {
        "stroke_color": LineSymbol.stroke_color,
        "stroke_width": LineSymbol.stroke_width,
        "decoration": None,
    },
    "point": {
        "fill_color": PointSymbol.fill_color,
        "stroke_color": PointSymbol.stroke_color,
        "size": PointSymbol.size,
        "marker": None,
    },
}

SYMBOL_ALIASES = {
    "fill": "fill_color",
    "stroke": "stroke_color",
    "width": "stroke_width",
    "color": "stroke_color|fill_color",
    "line_decoration": "decoration",
}

LABEL_PHASES_IO = {
    "input_fields": sorted(KNOWN_LABEL_KEYS),
    "formats": sorted(x for x in KNOWN_LABEL_FORMATS if x),
    "styles": sorted(x for x in KNOWN_LABEL_STYLES if x),
    "placement_engine": "label_collision.resolve_label_collisions",
    "text_helpers": ["text_format.to_proper_name", "text_format.wrap_name_lines"],
}

LAYOUT_PHASES = {
    "papers": sorted(PAPER_SIZES.keys()),
    "paper_labels": dict(PAPER_LABELS),
    "page_units": list(PAGE_UNITS),
    "presets": sorted(PRESETS.keys()) if isinstance(PRESETS, dict) else list(PRESETS),
    "spec_keys": sorted(KNOWN_LAYOUT_KEYS),
    "resolve": "layouts.resolve_layout_spec → build_layout",
}


def symbol_contract() -> dict[str, Any]:
    return {
        "contract": "symbol",
        "version": CONTRACTS_VERSION,
        "types": sorted(KNOWN_SYMBOL_TYPES),
        "keys": sorted(KNOWN_SYMBOL_KEYS),
        "aliases": dict(SYMBOL_ALIASES),
        "defaults": SYMBOL_DEFAULTS,
        "parsers": [
            "symbols.polygon_symbol_from_dict",
            "symbols.line_symbol_from_dict",
            "symbols.point_symbol_from_dict",
            "layers._symbol_from_layer_dict",
        ],
    }


def label_contract() -> dict[str, Any]:
    return {
        "contract": "label",
        "version": CONTRACTS_VERSION,
        **LABEL_PHASES_IO,
    }


def layout_contract() -> dict[str, Any]:
    return {
        "contract": "layout",
        "version": CONTRACTS_VERSION,
        "papers": sorted(PAPER_SIZES.keys()),
        "paper_labels": dict(PAPER_LABELS),
        "page_units": list(PAGE_UNITS),
        "presets": sorted(PRESETS.keys()),
        "keys": sorted(KNOWN_LAYOUT_KEYS),
        "resolve": "layouts.resolve_layout_spec → build_layout",
    }


def contracts_public_payload() -> dict[str, Any]:
    """Fragmento seguro para health / Studio / docs."""
    return {
        "contracts_version": CONTRACTS_VERSION,
        "schema_version": SCHEMA_VERSION,
        "template_keys": sorted(KNOWN_TEMPLATE_KEYS),
        "symbol": symbol_contract(),
        "label": label_contract(),
        "layout": layout_contract(),
        "metrics_phases": ["layers", "labels", "render", "total"],
    }
