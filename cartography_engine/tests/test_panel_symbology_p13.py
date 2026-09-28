"""P13 paso 1 — simbología de paneles como datos: salida idéntica al código histórico."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

from cartography_engine.layouts import Box
from cartography_engine.pdf import condensado_panel as cond
from cartography_engine.pdf import croquis_panel as crq
from cartography_engine.pdf.panel_symbology import (
    SECTION_LEAD,
    default_panel_symbology,
    draw_symbology_block,
)

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"


def _canvas() -> Canvas:
    return Canvas(BytesIO(), pagesize=(1200, 1600), invariant=1, pageCompression=0)


def _legacy_croquis(cv, x0, x1, y, t):
    """Copia literal del block_sym histórico de croquis_panel."""
    _section, _leaders = crq._section, crq._leaders
    _line_swatch, _mixed_double_swatch = crq._line_swatch, crq._mixed_double_swatch
    _poly_swatch, _point_swatch = crq._poly_swatch, crq._point_swatch
    _estatal_cross_swatch = crq._estatal_cross_swatch
    _HYDRO_LINE, _HYDRO_FILL, _HYDRO_STROKE = "#00FFFF", "#80FFFF", "#00FFFF"
    _URBAN_FILL = "#FFF59D"
    sg = t["section_gap"]
    row = t["row"]
    y = _section(cv, x0, y, "SIMBOLOGÍA", t["section"], after=sg * 0.35)
    y = _section(cv, x0, y, "Vías de comunicación", t["small"], after=sg)
    y = _leaders(cv, x0, y, "Carretera", x1, t["body"], row=row,
                 draw_swatch=lambda sx, sy: _line_swatch(cv, sx, sy, "#212121", 2.2))
    y = _leaders(cv, x0, y, "Carretera", x1, t["body"], row=row,
                 draw_swatch=lambda sx, sy: _mixed_double_swatch(cv, sx, sy))
    y = _leaders(cv, x0, y, "Brecha", x1, t["body"], row=row,
                 draw_swatch=lambda sx, sy: _line_swatch(cv, sx, sy, "#212121", 0.9, [1.5, 2.2]))
    y = _leaders(cv, x0, y, "Ferrocarril", x1, t["body"], row=row,
                 draw_swatch=lambda sx, sy: _line_swatch(cv, sx, sy, "#212121", 1.2, [2, 2]))
    y = _section(cv, x0, y - sg * 0.4, "Rasgos hidrográficos", t["small"], after=sg)
    y = _leaders(cv, x0, y, "Corriente perenne", x1, t["body"], row=row,
                 draw_swatch=lambda sx, sy: _line_swatch(cv, sx, sy, _HYDRO_LINE, 1.3))
    y = _leaders(cv, x0, y, "Cuerpo de agua", x1, t["body"], row=row,
                 draw_swatch=lambda sx, sy: _poly_swatch(cv, sx, sy, _HYDRO_FILL, _HYDRO_STROKE))
    y = _section(cv, x0, y - sg * 0.4, "Marco geoestadístico", t["small"], after=sg)
    y = _leaders(cv, x0, y, "Estatal", x1, t["body"], row=row, swatch_w=34.0,
                 draw_swatch=lambda sx, sy: _estatal_cross_swatch(cv, sx, sy))
    y = _leaders(cv, x0, y, "Límite municipal", x1, t["body"], row=row,
                 draw_swatch=lambda sx, sy: _line_swatch(cv, sx, sy, "#24C200", 2.8, [8, 6]))
    y = _leaders(cv, x0, y, "AGEB rural", x1, t["body"], row=row,
                 draw_swatch=lambda sx, sy: _line_swatch(cv, sx, sy, "#FFAA00", 2.6, [7, 4]))
    y = _leaders(cv, x0, y, "Localidad urbana", x1, t["body"], row=row,
                 draw_swatch=lambda sx, sy: _poly_swatch(cv, sx, sy, _URBAN_FILL, "#B2B2B2"))
    y = _leaders(cv, x0, y, "Rural amanzanada", x1, t["body"], row=row,
                 draw_swatch=lambda sx, sy: _poly_swatch(cv, sx, sy, _URBAN_FILL, "#B2B2B2", hatch=True))
    y = _leaders(cv, x0, y, "Rural (punto)", x1, t["body"], row=row,
                 draw_swatch=lambda sx, sy: _point_swatch(cv, sx, sy))
    return y


def _legacy_condensado(cv, x0, x1, y, t, sw, pk):
    """Copia literal del block_sym histórico de condensado_panel."""
    _section, _leaders = crq._section, crq._leaders
    _line_swatch, _mixed_double_swatch = crq._line_swatch, crq._mixed_double_swatch
    _poly_swatch, _estatal_cross_swatch = crq._poly_swatch, crq._estatal_cross_swatch
    _double_road_swatch, _plane_swatch = cond._double_road_swatch, cond._plane_swatch
    _COND_HYDRO, _COND_HYDRO_FILL, _COND_MUN, _COND_EST = "#00ADEE", "#7DD4F7", "#4F9A58", "#EE1C25"
    _URBAN_FILL = "#FFF59D"
    sg = t["section_gap"]
    row = t["row"]
    y = _section(cv, x0, y, "SIMBOLOGÍA", t["section"], after=sg * 0.35)
    y = _section(cv, x0, y, "Vías de comunicación", t["small"], after=sg)
    y = _leaders(cv, x0, y, "Carretera (doble línea)", x1, t["body"], row=row, swatch_w=sw,
                 draw_swatch=lambda sx, sy: _double_road_swatch(cv, sx, sy, k=pk))
    y = _leaders(cv, x0, y, "Carretera (mixta)", x1, t["body"], row=row, swatch_w=sw,
                 draw_swatch=lambda sx, sy: _mixed_double_swatch(cv, sx, sy))
    y = _leaders(cv, x0, y, "Carretera", x1, t["body"], row=row, swatch_w=sw,
                 draw_swatch=lambda sx, sy: _line_swatch(cv, sx, sy, "#212121", 1.2))
    y = _section(cv, x0, y - sg * 0.35, "Rasgos hidrográficos", t["small"], after=sg)
    y = _leaders(cv, x0, y, "Corriente perenne", x1, t["body"], row=row, swatch_w=sw,
                 draw_swatch=lambda sx, sy: _line_swatch(cv, sx, sy, _COND_HYDRO, 1.5))
    y = _leaders(cv, x0, y, "Cuerpo de agua perenne", x1, t["body"], row=row, swatch_w=sw,
                 draw_swatch=lambda sx, sy: _poly_swatch(cv, sx, sy, _COND_HYDRO_FILL, _COND_HYDRO))
    y = _section(cv, x0, y - sg * 0.35, "Marco geoestadístico", t["small"], after=sg)
    y = _leaders(cv, x0, y, "Estatal", x1, t["body"], row=row, swatch_w=max(sw, 36.0),
                 draw_swatch=lambda sx, sy: _estatal_cross_swatch(cv, sx, sy, _COND_EST))
    y = _leaders(cv, x0, y, "Límite municipal", x1, t["body"], row=row, swatch_w=sw,
                 draw_swatch=lambda sx, sy: _line_swatch(cv, sx, sy, _COND_MUN, 2.6, [8, 6]))
    y = _leaders(cv, x0, y, "Localidad urbana", x1, t["body"], row=row, swatch_w=sw,
                 draw_swatch=lambda sx, sy: _poly_swatch(cv, sx, sy, _URBAN_FILL, "#B2B2B2"))
    y = _section(cv, x0, y - sg * 0.35, "Infraestructura", t["small"], after=sg)
    y = _leaders(cv, x0, y, "Aeropuerto internacional", x1, t["body"], row=row, swatch_w=sw,
                 draw_swatch=lambda sx, sy: _plane_swatch(cv, sx, sy, 5.5 * pk / 1.3))
    y = _leaders(cv, x0, y, "Aeropuerto nacional / local", x1, t["body"], row=row, swatch_w=sw,
                 draw_swatch=lambda sx, sy: _plane_swatch(cv, sx, sy, 4.0 * pk / 1.3))
    return y


def _render(fn):
    cv = _canvas()
    y = fn(cv)
    cv.showPage()
    return y, cv.getpdfdata()


def test_croquis_symbology_identical():
    box = Box(900, 0, 260, 1500)
    t = crq._fs(box)
    x0, x1 = box.x + t["pad"], box.x2 - t["pad"]
    y_old, pdf_old = _render(lambda cv: _legacy_croquis(cv, x0, x1, 1400.0, t))
    y_new, pdf_new = _render(
        lambda cv: draw_symbology_block(
            cv, default_panel_symbology("croquis"), x0=x0, x1=x1, y=1400.0, t=t,
            default_swatch_w=28.0, section_lead=SECTION_LEAD["croquis"],
        )
    )
    assert y_old == y_new
    assert pdf_old == pdf_new


def test_condensado_symbology_identical():
    box = Box(800, 0, 340, 1500)
    t = cond._fs(box)
    x0, x1 = box.x + t["pad"], box.x2 - t["pad"]
    sw, pk = t["swatch"], float(t["paper_k"])
    y_old, pdf_old = _render(lambda cv: _legacy_condensado(cv, x0, x1, 1400.0, t, sw, pk))
    y_new, pdf_new = _render(
        lambda cv: draw_symbology_block(
            cv, default_panel_symbology("condensado"), x0=x0, x1=x1, y=1400.0, t=t,
            default_swatch_w=sw, section_lead=SECTION_LEAD["condensado"], pk=pk,
        )
    )
    assert y_old == y_new
    assert pdf_old == pdf_new


def test_default_rows_reference_existing_layers():
    for kind, template in (("croquis", "grosig_croquis_municipal"), ("condensado", "condensado_estatal")):
        data = json.loads((TEMPLATES / f"{template}.json").read_text(encoding="utf-8"))
        ids = {layer["id"] for layer in data["layers"]}
        for sec in default_panel_symbology(kind):
            for row in sec["rows"]:
                assert row["layer"] in ids, f"{kind}: {row['label']} → {row['layer']}"


def test_hidden_rows_and_empty_sections_are_skipped():
    box = Box(900, 0, 260, 1500)
    t = crq._fs(box)
    x0, x1 = box.x + t["pad"], box.x2 - t["pad"]
    full = default_panel_symbology("croquis")
    trimmed = default_panel_symbology("croquis")
    for row in trimmed[0]["rows"]:
        row["visible"] = False
    kw = dict(x0=x0, x1=x1, y=1400.0, t=t, default_swatch_w=28.0, section_lead=0.4)
    y_full = draw_symbology_block(_canvas(), full, **kw)
    y_trim = draw_symbology_block(_canvas(), trimmed, **kw)
    assert y_trim > y_full


def test_default_copy_is_independent():
    a = default_panel_symbology("croquis")
    a[0]["rows"][0]["label"] = "X"
    assert default_panel_symbology("croquis")[0]["rows"][0]["label"] == "Carretera"
