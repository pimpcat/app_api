"""P13 paso 3 — filas de simbología ligadas al estilo de su capa."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

from cartography_engine.layers import LayerData, parse_layer_def
from cartography_engine.layouts import Box
from cartography_engine.pdf import _layer_symbols
from cartography_engine.pdf.croquis_panel import CroquisPanelContent, draw_croquis_panel
from cartography_engine.pdf.panel_symbology import (
    apply_layer_styles,
    default_panel_symbology,
    sanitize_panel_symbology,
)

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"


def _template_layers(template_id: str, overrides: dict | None = None) -> list[LayerData]:
    data = json.loads((TEMPLATES / f"{template_id}.json").read_text(encoding="utf-8"))
    out = []
    for i, raw in enumerate(data["layers"]):
        if overrides and raw["id"] in overrides:
            raw = {**raw, "symbol": {**raw["symbol"], **overrides[raw["id"]]}}
        out.append(LayerData(definition=parse_layer_def(raw, i), geometry=None, feature_count=0))
    return out


def _rows(sections):
    return {(r["label"], r["layer"]): r for s in sections for r in s["rows"]}


def test_condensado_factory_unchanged_when_linked():
    symbols = _layer_symbols(_template_layers("condensado_estatal"))
    default = default_panel_symbology("condensado")
    assert apply_layer_styles(default, symbols) == default


def test_croquis_factory_only_point_changes():
    symbols = _layer_symbols(_template_layers("grosig_croquis_municipal"))
    default = default_panel_symbology("croquis")
    linked = apply_layer_styles(default, symbols)
    before, after = _rows(default), _rows(linked)
    changed = [k for k in before if before[k] != after[k]]
    assert changed == [("Rural (punto)", "localidades_p")]
    assert after[("Rural (punto)", "localidades_p")]["swatch"]["color"].upper() == "#212121"


def test_layer_color_change_flows_to_panel():
    layers = _template_layers(
        "grosig_croquis_municipal",
        {"corrientes": {"stroke": "#0000FF"}, "localidades_rural": {"hatch": False, "fill": "#FFCC00"}},
    )
    linked = _rows(apply_layer_styles(default_panel_symbology("croquis"), _layer_symbols(layers)))
    corr = linked[("Corriente perenne", "corrientes")]["swatch"]
    assert corr["color"].upper() == "#0000FF"
    assert corr["width"] == 1.3
    rural = linked[("Rural amanzanada", "localidades_rural")]["swatch"]
    assert rural["fill"].upper() == "#FFCC00" and rural["hatch"] is False


def test_unlinked_and_unknown_rows_keep_own_style():
    sym = default_panel_symbology("croquis")
    sym[1]["rows"][0]["link"] = False
    sym[1]["rows"][1]["layer"] = "no_existe"
    layers = _template_layers("grosig_croquis_municipal", {"corrientes": {"stroke": "#0000FF"}})
    linked = apply_layer_styles(sym, _layer_symbols(layers))
    assert linked[1]["rows"][0]["swatch"]["color"] == "#00FFFF"
    assert linked[1]["rows"][1]["swatch"] == sym[1]["rows"][1]["swatch"]


def test_sanitize_keeps_link_flag_and_point_color():
    sym = default_panel_symbology("croquis")
    row = sym[2]["rows"][-1]
    row["link"] = False
    row["swatch"]["color"] = "#336699"
    clean = sanitize_panel_symbology(sym)
    assert clean[2]["rows"][-1]["link"] is False
    assert clean[2]["rows"][-1]["swatch"]["color"] == "#336699"


def test_linked_color_reaches_pdf():
    layers = _template_layers("grosig_croquis_municipal", {"corrientes": {"stroke": "#0000FF"}})

    def pdf(layer_symbols):
        c = Canvas(BytesIO(), pagesize=(2600, 2000), invariant=1, pageCompression=0)
        draw_croquis_panel(
            c,
            Box(2300, 50, 260, 1900),
            CroquisPanelContent(municipio="Acapulco", cve_mun="001", escala=100000),
            layer_symbols=layer_symbols,
        )
        c.showPage()
        return c.getpdfdata()

    assert b"0 0 1 RG" in pdf(_layer_symbols(layers))
    assert b"0 0 1 RG" not in pdf(None)
