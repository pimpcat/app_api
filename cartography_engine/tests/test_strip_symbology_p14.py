"""P14 paso 1 — columna LÍMITES de la tira como datos: salida idéntica al código histórico."""

from __future__ import annotations

from io import BytesIO

from reportlab.lib.colors import HexColor, black, white
from reportlab.pdfgen.canvas import Canvas

from cartography_engine.layouts import Box
from cartography_engine.pdf import strip as strip_mod
from cartography_engine.pdf.strip import StripContent, _strip_type, draw_info_strip
from cartography_engine.pdf.strip_symbology import (
    DEFAULT_STRIP_LIMITS,
    STRIP_SWATCH_KINDS,
    default_strip_limits,
    draw_strip_limits_block,
)

BOXES = (
    Box(20.0, 20.0, 1180.0, 150.0),  # doble carta / plotter
    Box(10.0, 10.0, 760.0, 96.0),  # carta horizontal
    Box(30.0, 30.0, 2400.0, 260.0),  # plotter grande
)


def _canvas() -> Canvas:
    return Canvas(BytesIO(), pagesize=(2600, 400), invariant=1, pageCompression=0)


def _bytes(cv: Canvas) -> bytes:
    return cv.getpdfdata()


def _legacy_limits(c, xs1, t, _vcenter_top, title_gap):
    """Copia literal de la columna LÍMITES histórica de draw_info_strip."""
    lims = [
        ("ESTATAL", "#CC0000", "cross", None),
        ("MUNICIPAL", "#2E7D32", "dash", (6, 2, 1.2, 2)),
        ("AGEB RURAL COLINDANTE", "#757575", "dash", (6, 2, 1.2, 2)),
        ("LOCALIDAD URBANA Y/O RURAL", "#C62828", "dash", (5, 2.8)),
        ("POLÍGONO ENVOLVENTE", "#757575", "solid", None),
        ("AGEB URBANO", "#C62828", "dash", (7, 2.2, 1.5, 2.2)),
        ("MANZANA", "#757575", "solid", None),
        ("CASERÍO DISPERSO", "#757575", "triangle", None),
    ]
    lim_block_h = t.section + title_gap + t.row * len(lims)
    ly = _vcenter_top(lim_block_h) - t.section
    c.setFont("Helvetica-Bold", t.section)
    c.setFillColor(black)
    c.drawString(xs1, ly, "LÍMITES")
    ly -= title_gap
    for label, color, kind, dash in lims:
        c.setStrokeColor(HexColor(color))
        c.setFillColor(HexColor(color))
        c.setLineWidth(max(1.0, t.body * 0.15))
        lx0 = xs1
        lx1 = xs1 + t.line_w
        mid_y = ly + t.body * 0.2
        if kind == "triangle":
            cx = lx0 + t.line_w * 0.35
            s = max(2.6, t.body * 0.48)
            path = c.beginPath()
            path.moveTo(cx, mid_y + s * 0.55)
            path.lineTo(cx - s * 0.6, mid_y - s * 0.4)
            path.lineTo(cx + s * 0.6, mid_y - s * 0.4)
            path.close()
            c.setFillColor(white)
            c.setLineWidth(max(0.55, t.body * 0.08))
            c.drawPath(path, fill=0, stroke=1)
        elif kind == "cross":
            tick = max(1.8, t.body * 0.28)
            n = max(4, int(t.line_w / (tick * 2.8)))
            for i in range(n):
                mx = lx0 + (i + 0.5) * (t.line_w / n)
                c.line(mx - tick, mid_y, mx + tick, mid_y)
                c.line(mx, mid_y - tick, mx, mid_y + tick)
        else:
            if dash:
                c.setDash(list(dash), 0)
            else:
                c.setDash([], 0)
            c.line(lx0, mid_y, lx1, mid_y)
            c.setDash([], 0)
        c.setFillColor(black)
        c.setFont("Helvetica", t.small)
        c.drawString(xs1 + t.line_w + 5, ly, label)
        ly -= t.row


def _vcenter(box: Box):
    pad_y = max(1.5, box.height * 0.012)
    y0 = box.y + pad_y
    usable_h = box.height - 2 * pad_y
    return lambda h: y0 + (usable_h - h) / 2.0 + h


def test_limits_block_identical_to_legacy():
    for box in BOXES:
        t = _strip_type(box)
        vc = _vcenter(box)
        gap = max(t.row * 1.15, t.section * 1.05)
        old, new = _canvas(), _canvas()
        _legacy_limits(old, box.x + 300.0, t, vc, gap)
        draw_strip_limits_block(new, DEFAULT_STRIP_LIMITS, x=box.x + 300.0, t=t, vcenter_top=vc, title_gap=gap)
        assert _bytes(old) == _bytes(new), box


def _content() -> StripContent:
    return StripContent(
        titulo="Plano de localidad",
        entidad="Guerrero",
        municipio="Acapulco de Juárez",
        localidad="Acapulco",
        escala=5000.0,
    )


def test_full_strip_uses_legacy_block(monkeypatch):
    """La tira completa con la columna nueva = la tira con la columna histórica."""
    for box in BOXES:
        new = _canvas()
        draw_info_strip(new, box, _content())
        new_b = _bytes(new)

        def legacy_block(c, limits, *, x, t, vcenter_top, title_gap):
            _legacy_limits(c, x, t, vcenter_top, title_gap)

        monkeypatch.setattr(strip_mod, "draw_strip_limits_block", legacy_block)
        old = _canvas()
        draw_info_strip(old, box, _content())
        monkeypatch.undo()
        assert _bytes(old) == new_b, box


def test_explicit_default_equals_none():
    box = BOXES[0]
    a, b = _canvas(), _canvas()
    draw_info_strip(a, box, _content())
    draw_info_strip(b, box, _content(), limits=default_strip_limits())
    assert _bytes(a) == _bytes(b)


def test_default_limits_shape():
    rows = DEFAULT_STRIP_LIMITS["rows"]
    assert DEFAULT_STRIP_LIMITS["title"] == "LÍMITES"
    assert len(rows) == 8
    assert all(r["swatch"]["kind"] in STRIP_SWATCH_KINDS for r in rows)
    assert [r["layer"] for r in rows] == [
        None, None, "colindantes", "localidad", "pe", "ageb", "manzanas", "cd",
    ]
    copy = default_strip_limits()
    copy["rows"][0]["label"] = "X"
    assert DEFAULT_STRIP_LIMITS["rows"][0]["label"] == "ESTATAL"


def test_hidden_row_is_skipped():
    box = BOXES[0]
    t = _strip_type(box)
    vc = _vcenter(box)
    gap = max(t.row * 1.15, t.section * 1.05)
    lim = default_strip_limits()
    lim["rows"][0]["visible"] = False
    trimmed = {"title": "LÍMITES", "rows": lim["rows"][1:]}
    a, b = _canvas(), _canvas()
    draw_strip_limits_block(a, lim, x=100.0, t=t, vcenter_top=vc, title_gap=gap)
    draw_strip_limits_block(b, trimmed, x=100.0, t=t, vcenter_top=vc, title_gap=gap)
    assert _bytes(a) == _bytes(b)
