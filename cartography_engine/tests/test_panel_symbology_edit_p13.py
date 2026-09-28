"""P13 paso 2 — simbología editable por plantilla (layout.panel.simbologia)."""

from __future__ import annotations

import copy
import json
from io import BytesIO
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

from cartography_engine.layouts import Box
from cartography_engine.layouts.panel_compose import parse_panel_compose
from cartography_engine.pdf.croquis_panel import CroquisPanelContent, draw_croquis_panel
from cartography_engine.pdf.panel_symbology import (
    default_panel_symbology,
    sanitize_panel_symbology,
)
from cartography_engine.template_schema_v1 import validate_template_v1

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"


def _panel_pdf(compose) -> bytes:
    c = Canvas(BytesIO(), pagesize=(2600, 2000), invariant=1, pageCompression=0)
    draw_croquis_panel(
        c,
        Box(2300, 50, 260, 1900),
        CroquisPanelContent(municipio="Acapulco", cve_mun="001", escala=100000),
        compose=compose,
    )
    c.showPage()
    return c.getpdfdata()


def test_absent_or_invalid_means_factory():
    assert sanitize_panel_symbology(None) is None
    assert sanitize_panel_symbology({"rows": []}) is None
    assert parse_panel_compose({}, kind="croquis").symbology is None


def test_factory_roundtrip_is_unchanged():
    for kind in ("croquis", "condensado"):
        default = default_panel_symbology(kind)
        assert sanitize_panel_symbology(copy.deepcopy(default)) == default


def test_saving_factory_as_custom_renders_identical():
    factory = parse_panel_compose({}, kind="croquis")
    custom = parse_panel_compose({"simbologia": default_panel_symbology("croquis")}, kind="croquis")
    assert custom.symbology is not None
    assert _panel_pdf(factory) == _panel_pdf(custom)


def test_invalid_rows_dropped_hidden_kept():
    raw = [
        {
            "title": "Prueba",
            "rows": [
                {"label": "ok", "swatch": {"kind": "line", "color": "#123456", "width": 1}},
                {"label": "color malo", "swatch": {"kind": "line", "color": "rojo", "width": 1}},
                {"label": "tipo raro", "swatch": {"kind": "estrella"}},
                {"label": "oculta", "visible": False, "swatch": {"kind": "point"}},
                {"label": "guion malo", "swatch": {"kind": "line", "color": "#123456", "width": 1, "dash": [0, "x"]}},
            ],
        },
        "no es sección",
    ]
    clean = sanitize_panel_symbology(raw)
    assert len(clean) == 1
    labels = [r["label"] for r in clean[0]["rows"]]
    assert labels == ["ok", "oculta", "guion malo"]
    assert clean[0]["rows"][1]["visible"] is False
    assert "dash" not in clean[0]["rows"][2]["swatch"]


def test_custom_label_reaches_pdf():
    sym = default_panel_symbology("croquis")
    sym[0]["rows"][0]["label"] = "Fila Prueba XYZ"
    pdf = _panel_pdf(parse_panel_compose({"simbologia": sym}, kind="croquis"))
    assert b"Fila Prueba XYZ" in pdf
    assert b"Fila Prueba XYZ" not in _panel_pdf(parse_panel_compose({}, kind="croquis"))


def _template_with_symbology(value):
    data = json.loads((TEMPLATES / "grosig_croquis_municipal.json").read_text(encoding="utf-8"))
    data["layout"]["panel"] = {"simbologia": value}
    return data


def test_schema_reports_symbology_problems():
    ok = validate_template_v1(_template_with_symbology(default_panel_symbology("croquis"))).to_dict()
    assert not [e for e in ok["errors"] if "simbologia" in e]
    assert not [w for w in ok["warnings"] if "fila" in w]

    bad = validate_template_v1(_template_with_symbology({"x": 1})).to_dict()
    assert any("simbologia" in e for e in bad["errors"])

    sym = default_panel_symbology("croquis")
    sym[0]["rows"][0]["swatch"]["color"] = "azul"
    warn = validate_template_v1(_template_with_symbology(sym)).to_dict()
    assert any("fila" in w for w in warn["warnings"])
