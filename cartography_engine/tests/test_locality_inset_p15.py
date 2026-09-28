"""P15 paso 3 — recuadro de ampliación de la localidad (opt-in, solo si conviene)."""

from __future__ import annotations

from io import BytesIO

from reportlab.pdfgen.canvas import Canvas
from shapely.geometry import LineString, Point
from shapely.geometry import box as shapely_box

from cartography_engine.layers import LayerData, LayerDef
from cartography_engine.layouts import Box, build_layout
from cartography_engine.pdf import draw_map_page
from cartography_engine.pdf.locality_inset import (
    DEFAULT_MAX_MAG,
    DEFAULT_MIN_MAG,
    inset_options,
    main_map_labels,
    plan_locality_inset,
    street_core,
)
from cartography_engine.symbols import PolygonSymbol
from cartography_engine.template_schema_v1 import validate_template_v1

FRAME = Box(0.0, 0.0, 1000.0, 600.0)
BOUNDS = (0.0, 0.0, 1000.0, 600.0)  # mundo = página
OPTS = {"min_magnification": DEFAULT_MIN_MAG, "max_magnification": DEFAULT_MAX_MAG}
SYM = PolygonSymbol(fill_color="#FFFFFF", fill_opacity=0.0, stroke_color="#757575", stroke_width=0.5)
FILLED = PolygonSymbol(fill_color="#81D4FA", fill_opacity=0.85, stroke_color="#0288D1", stroke_width=0.5)


def _layer(lid: str, geom) -> LayerData:
    return LayerData(definition=LayerDef(id=lid, label=lid, table="x.y", symbol=SYM), geometry=geom, feature_count=1)


PE = shapely_box(100, 60, 900, 240)
FOCUS = shapely_box(480, 130, 520, 170)


def test_options_parsing():
    assert inset_options(None) is None
    assert inset_options({"layout": {}}) is None
    assert inset_options({"layout": {"inset": {"enabled": "yes"}}}) is None
    assert inset_options({"layout": {"inset": {"enabled": True}}}) == OPTS
    clamped = inset_options({"layout": {"inset": {"enabled": True, "min_magnification": 0.5, "max_magnification": 1.0}}})
    assert clamped == {"min_magnification": 1.2, "max_magnification": 1.2}


def test_plan_uses_free_space_and_caps_zoom():
    plan = plan_locality_inset(
        focus=FOCUS, layers=[_layer("pe", PE), _layer("localidad", FOCUS)], labels=[], bounds=BOUNDS, frame=FRAME, options=OPTS
    )
    assert plan is not None
    assert abs(plan.magnification - DEFAULT_MAX_MAG) < 1e-6
    b = plan.box
    assert FRAME.x <= b.x and b.x2 <= FRAME.x2 and FRAME.y <= b.y and b.y2 <= FRAME.y2
    assert not shapely_box(b.x, b.y, b.x2, b.y2).intersects(PE)
    assert plan.scale > 0


def test_no_plan_without_room():
    full = shapely_box(0, 0, 1000, 600)
    filled = LayerData(definition=LayerDef(id="sia_agua", label="x", table="x.y", symbol=FILLED), geometry=full, feature_count=1)
    plan = plan_locality_inset(focus=FOCUS, layers=[filled], labels=[], bounds=BOUNDS, frame=FRAME, options=OPTS)
    assert plan is None


def test_unfilled_outline_does_not_block():
    huge = shapely_box(-50, -50, 1050, 650)
    plan = plan_locality_inset(focus=FOCUS, layers=[_layer("colindantes", huge)], labels=[], bounds=BOUNDS, frame=FRAME, options=OPTS)
    assert plan is not None


def test_hidden_layer_does_not_block():
    full = shapely_box(0, 0, 1000, 600)
    ejes = LayerData(
        definition=LayerDef(id="ejes", label="x", table="x.y", symbol=FILLED, draw=False), geometry=full, feature_count=1
    )
    assert plan_locality_inset(focus=FOCUS, layers=[ejes], labels=[], bounds=BOUNDS, frame=FRAME, options=OPTS) is not None


def test_no_plan_when_gain_is_small():
    big = shapely_box(200, 50, 800, 550)
    plan = plan_locality_inset(focus=big, layers=[_layer("localidad", big)], labels=[], bounds=BOUNDS, frame=FRAME, options=OPTS)
    assert plan is None


def test_plan_avoids_label_anchors():
    anchors = [{"text": "072-6", "layer_id": "ageb", "geometry": Point(x, y)} for x in range(40, 1000, 60) for y in range(20, 600, 40)]
    plan = plan_locality_inset(
        focus=FOCUS, layers=[_layer("pe", PE)], labels=anchors, bounds=BOUNDS, frame=FRAME, options=OPTS
    )
    assert plan is None


def test_main_map_drops_streets_and_blocks_in_focus():
    plan = plan_locality_inset(focus=FOCUS, layers=[_layer("pe", PE)], labels=[], bounds=BOUNDS, frame=FRAME, options=OPTS)
    labs = [
        {"text": "HIDALGO", "layer_id": "ejes", "geometry": Point(500, 150)},
        {"text": "7", "layer_id": "manzanas", "geometry": Point(505, 155)},
        {"text": "Corriente de Agua", "layer_id": "sil_corriente", "geometry": Point(500, 150)},
        {"text": "LEJOS", "layer_id": "ejes", "geometry": Point(150, 100)},
    ]
    kept = [lab["text"] for lab in main_map_labels(labs, plan)]
    assert kept == ["Corriente de Agua", "LEJOS"]


def _render(**extra) -> bytes:
    layout = build_layout(paper="letter", orientation="landscape", legend_items=0)
    mf = layout.map_frame
    bounds = (0.0, 0.0, mf.width, mf.height)
    pe = shapely_box(mf.width * 0.1, mf.height * 0.1, mf.width * 0.9, mf.height * 0.35)
    focus = shapely_box(mf.width * 0.48, mf.height * 0.2, mf.width * 0.52, mf.height * 0.26)
    street = LineString([(mf.width * 0.48, mf.height * 0.23), (mf.width * 0.52, mf.height * 0.23)])
    labels = [
        {
            "text": "HIDALGO (00001)",
            "geometry": street.interpolate(0.5, normalized=True),
            "layer_id": "ejes",
            "bold": True,
            "size": 4.8,
            "style": "along",
            "angle": 0.0,
            "offset": 0.0,
            "_line": street,
        }
    ]
    c = Canvas(BytesIO(), pagesize=(layout.page_width, layout.page_height), invariant=1, pageCompression=0)
    draw_map_page(
        c,
        layout=layout,
        title="",
        footer="",
        bounds=bounds,
        layers=[_layer("pe", pe), _layer("localidad", focus)],
        labels=labels,
        label_engine="v2",
        **extra,
    )
    c.showPage()
    return c.getpdfdata()


def test_pdf_draws_inset_only_when_enabled():
    layout = build_layout(paper="letter", orientation="landscape", legend_items=0)
    mf = layout.map_frame
    focus = shapely_box(mf.width * 0.48, mf.height * 0.2, mf.width * 0.52, mf.height * 0.26)
    with_inset = _render(inset_focus=focus, inset_options=OPTS)
    without = _render()
    assert b"AMPLIACI" in with_inset
    assert b"AMPLIACI" not in without
    assert b"HIDALGO" in with_inset


def test_render_report_collects_labels_and_inset():
    import json

    from cartography_engine.render_diagnostics import collect, header_value

    layout = build_layout(paper="letter", orientation="landscape", legend_items=0)
    mf = layout.map_frame
    focus = shapely_box(mf.width * 0.48, mf.height * 0.2, mf.width * 0.52, mf.height * 0.26)
    with collect() as diag:
        _render(inset_focus=focus, inset_options=OPTS)
    assert diag["inset"]["drawn"] is True
    assert diag["inset"]["magnification"] > 1.0 and diag["inset"]["scale"] > 0
    scopes = {run["scope"]: run["counts"] for run in diag["labels"]}
    assert scopes["recuadro"]["calles"] == [1, 1]
    assert json.loads(header_value(diag))["inset"]["drawn"] is True
    _render()  # fuera de collect(): no registra nada ni falla
    assert header_value(None) is None


def test_street_core_ignores_stray_road():
    from shapely.geometry import MultiLineString

    grid = [((400, y), (500, y)) for y in range(300, 401, 20)] + [((x, 300), (x, 400)) for x in range(400, 501, 20)]
    road = [((500, 350), (520, 350))]
    core = street_core(MultiLineString(grid + road))
    x0, y0, x1, y1 = core.bounds
    assert 395 <= x0 <= 410 and 490 <= x1 <= 505
    assert 295 <= y0 <= 310 and 390 <= y1 <= 405
    clipped = street_core(MultiLineString(grid), shapely_box(0, 0, 450, 1000))
    assert clipped.bounds[2] <= 450.0 + 1e-6


def test_schema_inset():
    base = {"id": "demo_blank", "layers": []}
    ok = validate_template_v1({**base, "layout": {"inset": {"enabled": True, "min_magnification": 2}}})
    assert not [i for i in ok.issues if "inset" in i.path]
    bad = validate_template_v1({**base, "layout": {"inset": {"enabled": "si"}}})
    assert any(i.path == "$.layout.inset.enabled" and i.level == "error" for i in bad.issues)
    wrong = validate_template_v1({**base, "layout": {"inset": True}})
    assert any(i.path == "$.layout.inset" and i.level == "error" for i in wrong.issues)
