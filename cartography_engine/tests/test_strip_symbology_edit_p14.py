"""P14 paso 2 — columna LÍMITES configurable con ``layout.strip.simbologia``."""

from __future__ import annotations

import copy
import json
from io import BytesIO
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

from cartography_engine.layouts import Box
from cartography_engine.layouts.strip_compose import parse_strip_compose
from cartography_engine.pdf.strip import StripContent, draw_info_strip
from cartography_engine.pdf.strip_symbology import (
    STRIP_MAX_ROWS,
    default_strip_limits,
    sanitize_strip_limits,
)
from cartography_engine.template_schema_v1 import validate_template_v1

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
BOX = Box(20.0, 20.0, 1180.0, 150.0)


def _strip_pdf(compose) -> bytes:
    c = Canvas(BytesIO(), pagesize=(1300, 300), invariant=1, pageCompression=0)
    draw_info_strip(
        c,
        BOX,
        StripContent(
            titulo="Plano de localidad",
            entidad="Guerrero",
            municipio="Acapulco de Juárez",
            localidad="Acapulco",
            escala=5000.0,
        ),
        compose=compose,
    )
    return c.getpdfdata()


def test_absent_or_invalid_means_factory():
    assert sanitize_strip_limits(None) is None
    assert sanitize_strip_limits([]) is None
    assert parse_strip_compose({}).simbologia is None
    assert parse_strip_compose({"simbologia": "x"}).simbologia is None


def test_factory_roundtrip_is_unchanged():
    default = default_strip_limits()
    assert sanitize_strip_limits(copy.deepcopy(default)) == default


def test_saving_factory_as_custom_renders_identical():
    factory = parse_strip_compose({})
    custom = parse_strip_compose({"simbologia": default_strip_limits()})
    assert custom.simbologia is not None
    assert _strip_pdf(factory) == _strip_pdf(custom)
    assert _strip_pdf(None) == _strip_pdf(factory)


def test_compose_equality_ignores_symbology():
    assert parse_strip_compose({}) == parse_strip_compose({"simbologia": default_strip_limits()})


def test_invalid_rows_dropped_hidden_kept():
    clean = sanitize_strip_limits(
        {
            "title": "",
            "rows": [
                {"label": "ok", "swatch": {"kind": "line", "color": "#123456", "dash": [4, 2]}},
                {"label": "color malo", "swatch": {"kind": "line", "color": "rojo"}},
                {"label": "tipo raro", "swatch": {"kind": "poly", "color": "#123456"}},
                {"label": "oculta", "visible": False, "layer": "pe", "swatch": {"kind": "triangle", "color": "#000000"}},
                {"label": "guion malo", "swatch": {"kind": "line", "color": "#123456", "dash": [0, "x"]}},
                {"label": "cruz con guion", "swatch": {"kind": "cross", "color": "#CC0000", "dash": [3, 3]}},
                "no es fila",
            ],
        }
    )
    assert clean["title"] == "LÍMITES"
    assert [r["label"] for r in clean["rows"]] == ["ok", "oculta", "guion malo", "cruz con guion"]
    assert clean["rows"][0]["swatch"]["dash"] == [4, 2]
    assert clean["rows"][1]["visible"] is False and clean["rows"][1]["layer"] == "pe"
    assert "dash" not in clean["rows"][2]["swatch"]
    assert "dash" not in clean["rows"][3]["swatch"]


def test_row_limit():
    rows = [{"label": f"F{i}", "swatch": {"kind": "line", "color": "#000000"}} for i in range(STRIP_MAX_ROWS + 5)]
    assert len(sanitize_strip_limits({"rows": rows})["rows"]) == STRIP_MAX_ROWS


def test_custom_label_and_title_reach_pdf():
    lim = default_strip_limits()
    lim["title"] = "LINDEROS XYZ"
    lim["rows"][0]["label"] = "FILA PRUEBA XYZ"
    pdf = _strip_pdf(parse_strip_compose({"simbologia": lim}))
    assert b"LINDEROS XYZ" in pdf and b"FILA PRUEBA XYZ" in pdf
    base = _strip_pdf(parse_strip_compose({}))
    assert b"FILA PRUEBA XYZ" not in base


def test_hidden_row_changes_pdf():
    lim = default_strip_limits()
    lim["rows"][0]["visible"] = False
    assert _strip_pdf(parse_strip_compose({"simbologia": lim})) != _strip_pdf(parse_strip_compose({}))


def _template_with_strip_symbology(value):
    data = json.loads((TEMPLATES / "plano_localidad_urbana.json").read_text(encoding="utf-8"))
    data["layout"].setdefault("strip", {})["simbologia"] = value
    return data


def test_schema_reports_strip_symbology_problems():
    ok = validate_template_v1(_template_with_strip_symbology(default_strip_limits())).to_dict()
    assert not [e for e in ok["errors"] if "simbologia" in e]
    assert not [w for w in ok["warnings"] if "fila" in w]

    bad = validate_template_v1(_template_with_strip_symbology([1, 2])).to_dict()
    assert any("simbologia" in e for e in bad["errors"])

    lim = default_strip_limits()
    lim["rows"][0]["swatch"]["color"] = "azul"
    warn = validate_template_v1(_template_with_strip_symbology(lim)).to_dict()
    assert any("fila" in w for w in warn["warnings"])
