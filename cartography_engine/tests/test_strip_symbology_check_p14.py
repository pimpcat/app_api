"""P14 paso 4 — avisos de incongruencia LÍMITES de la tira ↔ capas del plano."""

from __future__ import annotations

import json
from pathlib import Path

from cartography_engine.checklist import _symbology_checks
from cartography_engine.panel_symbology_check import check_symbology
from cartography_engine.pdf.strip_symbology import default_strip_limits
from cartography_engine.strip_symbology_check import check_strip_symbology

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
PLANOS = ("plano_localidad", "plano_localidad_urbana", "plano_localidad_rural")


def _load(template_id: str) -> dict:
    return json.loads((TEMPLATES / f"{template_id}.json").read_text(encoding="utf-8"))


def _warns(rep: dict) -> list[dict]:
    return [i for i in rep["issues"] if i["level"] == "warn"]


def _set_symbol(tpl: dict, layer_id: str, **symbol) -> None:
    for raw in tpl["layers"]:
        if raw["id"] == layer_id:
            raw["symbol"] = {**(raw.get("symbol") or {}), **symbol}
            return
    raise AssertionError(layer_id)


def _custom(tpl: dict) -> dict:
    lim = default_strip_limits()
    tpl["layout"]["strip"]["simbologia"] = lim
    return lim


def test_factory_planos_have_no_warnings():
    for tid in PLANOS:
        rep = check_strip_symbology(_load(tid))
        assert rep["applies"] is True and rep["target"] == "strip" and rep["custom"] is False, tid
        assert _warns(rep) == [], tid
        no_layer = [i["label"] for i in rep["issues"] if "sin capa" in i["msg"]]
        assert no_layer == ["ESTATAL", "MUNICIPAL"], tid


def test_dispatch_panel_vs_strip():
    assert check_symbology(_load("plano_localidad_urbana"))["target"] == "strip"
    assert check_symbology(_load("grosig_croquis_municipal"))["target"] == "panel"
    assert check_strip_symbology(_load("grosig_croquis_municipal"))["applies"] is False


def test_linked_row_never_warns_on_color():
    tpl = _load("plano_localidad_urbana")
    _set_symbol(tpl, "manzanas", stroke="#0000FF")
    assert _warns(check_strip_symbology(tpl)) == []


def test_unlinked_row_with_different_color_warns():
    tpl = _load("plano_localidad_urbana")
    lim = _custom(tpl)
    lim["rows"][6]["link"] = False  # MANZANA #757575
    _set_symbol(tpl, "manzanas", stroke="#0000FF")
    warns = _warns(check_strip_symbology(tpl))
    assert len(warns) == 1 and warns[0]["layer"] == "manzanas" and warns[0]["row"] == 6
    assert "#0000FF" in warns[0]["msg"]


def test_missing_layer_warns_and_hidden_row_ignored():
    tpl = _load("plano_localidad_urbana")
    lim = _custom(tpl)
    lim["rows"][4]["layer"] = "no_existe"
    warns = _warns(check_strip_symbology(tpl))
    assert [w["layer"] for w in warns] == ["no_existe"]
    lim["rows"][4]["visible"] = False
    assert _warns(check_strip_symbology(tpl)) == []


def test_shape_notes():
    tpl = _load("plano_localidad_urbana")
    lim = _custom(tpl)
    lim["rows"][7]["swatch"] = {"kind": "line", "color": "#424242"}  # CASERÍO (punto) como línea
    lim["rows"][6]["swatch"]["dash"] = [2, 2]  # MANZANA continua en el mapa
    notes = {i["label"]: i["msg"] for i in check_strip_symbology(tpl)["issues"] if i["level"] == "info"}
    assert "punto" in notes["CASERÍO DISPERSO"]
    assert "continua" in notes["MANZANA"]


def test_disabled_strip_is_hidden():
    tpl = _load("plano_localidad_urbana")
    tpl["layout"]["strip"]["enabled"] = False
    rep = check_strip_symbology(tpl)
    assert rep["applies"] is True and rep["hidden"] is True and rep["issues"] == []


def test_checklist_strip_line():
    tpl = _load("plano_localidad_urbana")
    (ok,) = _symbology_checks(tpl)
    assert ok["key"] == "strip_symbology" and ok["status"] == "ok"
    assert "tira" in ok["label"]
    lim = _custom(tpl)
    lim["rows"][4]["layer"] = "no_existe"
    (warn,) = _symbology_checks(tpl)
    assert warn["status"] == "warn" and "no_existe" in warn["detail"]


def test_checklist_panel_line_unchanged():
    (row,) = _symbology_checks(_load("grosig_croquis_municipal"))
    assert row["key"] == "panel_symbology" and "panel" in row["label"]
