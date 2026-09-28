"""P14 paso 3 — filas de LÍMITES ligadas al color de su capa."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

from cartography_engine.layers import LayerData, parse_layer_def
from cartography_engine.layouts import Box
from cartography_engine.pdf import _layer_symbols
from cartography_engine.pdf.strip import StripContent, draw_info_strip
from cartography_engine.pdf.strip_symbology import (
    DEFAULT_STRIP_LIMITS,
    apply_strip_layer_styles,
    default_strip_limits,
)
from cartography_engine.symbols import PointSymbol

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
PLANOS = ("plano_localidad", "plano_localidad_urbana", "plano_localidad_rural")


def _symbols(template_id: str, overrides: dict | None = None) -> dict:
    data = json.loads((TEMPLATES / f"{template_id}.json").read_text(encoding="utf-8"))
    out = []
    for i, raw in enumerate(data["layers"]):
        if overrides and raw["id"] in overrides:
            raw = {**raw, "symbol": {**raw["symbol"], **overrides[raw["id"]]}}
        out.append(LayerData(definition=parse_layer_def(raw, i), geometry=None, feature_count=0))
    return _layer_symbols(out)


def _colors(limits: dict) -> dict:
    return {r["label"]: r["swatch"]["color"].upper() for r in limits["rows"]}


def test_factory_only_pe_and_cd_change():
    before = _colors(DEFAULT_STRIP_LIMITS)
    for tid in PLANOS:
        after = _colors(apply_strip_layer_styles(DEFAULT_STRIP_LIMITS, _symbols(tid)))
        changed = {k: after[k] for k in before if before[k] != after[k]}
        assert changed == {"POLÍGONO ENVOLVENTE": "#616161", "CASERÍO DISPERSO": "#424242"}, tid


def test_dash_and_kind_stay_from_strip():
    linked = apply_strip_layer_styles(DEFAULT_STRIP_LIMITS, _symbols("plano_localidad_urbana"))
    for old, new in zip(DEFAULT_STRIP_LIMITS["rows"], linked["rows"]):
        assert old["swatch"]["kind"] == new["swatch"]["kind"]
        assert old["swatch"].get("dash") == new["swatch"].get("dash")


def test_does_not_mutate_input():
    snapshot = json.dumps(DEFAULT_STRIP_LIMITS, sort_keys=True)
    apply_strip_layer_styles(DEFAULT_STRIP_LIMITS, _symbols("plano_localidad_urbana"))
    assert json.dumps(DEFAULT_STRIP_LIMITS, sort_keys=True) == snapshot


def test_layer_color_change_flows_to_strip():
    syms = _symbols("plano_localidad_urbana", {"manzanas": {"stroke": "#0000FF"}, "ageb": {"stroke": "#00AA00"}})
    after = _colors(apply_strip_layer_styles(DEFAULT_STRIP_LIMITS, syms))
    assert after["MANZANA"] == "#0000FF"
    assert after["AGEB URBANO"] == "#00AA00"


def test_unlinked_missing_or_no_layer_keep_own_color():
    lim = default_strip_limits()
    lim["rows"][6]["link"] = False  # MANZANA
    lim["rows"][4]["layer"] = "no_existe"  # POLÍGONO ENVOLVENTE
    syms = _symbols("plano_localidad_urbana", {"manzanas": {"stroke": "#0000FF"}})
    after = _colors(apply_strip_layer_styles(lim, syms))
    assert after["MANZANA"] == "#757575"
    assert after["POLÍGONO ENVOLVENTE"] == "#757575"
    assert after["ESTATAL"] == "#CC0000"


def test_point_with_white_outline_uses_fill():
    lim = {"title": "LÍMITES", "rows": [{"label": "P", "layer": "p", "swatch": {"kind": "triangle", "color": "#757575"}}]}
    syms = {"p": PointSymbol(fill_color="#AA0000", stroke_color="#FFFFFF")}
    assert apply_strip_layer_styles(lim, syms)["rows"][0]["swatch"]["color"] == "#AA0000"


def _strip_pdf(**kw) -> bytes:
    c = Canvas(BytesIO(), pagesize=(1300, 300), invariant=1, pageCompression=0)
    draw_info_strip(
        c,
        Box(20.0, 20.0, 1180.0, 150.0),
        StripContent(titulo="Plano", entidad="Guerrero", municipio="Acapulco", localidad="Acapulco", escala=5000.0),
        **kw,
    )
    return c.getpdfdata()


def test_strip_draws_linked_colors():
    syms = _symbols("plano_localidad_urbana")
    linked = _strip_pdf(layer_symbols=syms)
    assert linked == _strip_pdf(limits=apply_strip_layer_styles(DEFAULT_STRIP_LIMITS, syms))
    assert linked != _strip_pdf()
    assert _strip_pdf(layer_symbols={}) == _strip_pdf()
