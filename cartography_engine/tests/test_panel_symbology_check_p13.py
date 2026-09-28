"""P13 paso 4 — avisos de incongruencia simbología del panel ↔ capas del mapa."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from cartography_engine.checklist import _symbology_checks
from cartography_engine.panel_symbology_check import check_panel_symbology
from cartography_engine.pdf.panel_symbology import default_panel_symbology

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"


def _load(template_id: str) -> dict:
    return json.loads((TEMPLATES / f"{template_id}.json").read_text(encoding="utf-8"))


def _set_symbol(tpl: dict, layer_id: str, **symbol) -> None:
    for raw in tpl["layers"]:
        if raw["id"] == layer_id:
            raw["symbol"] = {**(raw.get("symbol") or {}), **symbol}
            return
    raise AssertionError(layer_id)


def _warns(rep: dict) -> list[dict]:
    return [i for i in rep["issues"] if i["level"] == "warn"]


def test_croquis_factory_has_no_warnings():
    rep = check_panel_symbology(_load("grosig_croquis_municipal"))
    assert rep["applies"] is True and rep["kind"] == "croquis" and rep["custom"] is False
    assert _warns(rep) == []
    assert rep["warn_count"] == 0
    assert rep["info_count"] == len(rep["issues"])


def test_condensado_factory_has_no_warnings():
    rep = check_panel_symbology(_load("condensado_estatal"))
    assert rep["applies"] is True and rep["kind"] == "condensado"
    assert _warns(rep) == []


def test_changed_base_color_warns_about_ctx_layer():
    tpl = _load("grosig_croquis_municipal")
    _set_symbol(tpl, "corrientes", stroke="#8000FF")
    warns = _warns(check_panel_symbology(tpl))
    assert [w["layer"] for w in warns] == ["ctx_corrientes"]
    assert "dos colores" in warns[0]["msg"]


def test_changing_both_base_and_ctx_is_coherent():
    tpl = _load("grosig_croquis_municipal")
    _set_symbol(tpl, "corrientes", stroke="#8000FF")
    _set_symbol(tpl, "ctx_corrientes", stroke="#8000FF")
    assert _warns(check_panel_symbology(tpl)) == []


def _custom(tpl: dict, kind: str) -> list:
    sections = copy.deepcopy(default_panel_symbology(kind))
    tpl["layout"].setdefault("panel", {})["simbologia"] = sections
    return sections


def _find_row(sections: list, layer: str) -> dict:
    return next(r for s in sections for r in s["rows"] if r.get("layer") == layer)


def test_unlinked_row_with_different_color_warns():
    tpl = _load("grosig_croquis_municipal")
    sections = _custom(tpl, "croquis")
    row = _find_row(sections, "corrientes")
    row["link"] = False
    row["swatch"]["color"] = "#FF0000"
    warns = _warns(check_panel_symbology(tpl))
    assert len(warns) == 1 and warns[0]["layer"] == "corrientes"
    assert "#FF0000" in warns[0]["msg"]


def test_linked_row_with_stale_color_does_not_warn():
    tpl = _load("grosig_croquis_municipal")
    sections = _custom(tpl, "croquis")
    _find_row(sections, "corrientes")["swatch"]["color"] = "#FF0000"
    assert _warns(check_panel_symbology(tpl)) == []


def test_missing_layer_warns():
    tpl = _load("grosig_croquis_municipal")
    sections = _custom(tpl, "croquis")
    sections[0]["rows"][0]["layer"] = "no_existe"
    warns = _warns(check_panel_symbology(tpl))
    assert any(w["layer"] == "no_existe" and w["section"] == 0 and w["row"] == 0 for w in warns)


def test_hidden_rows_are_ignored():
    tpl = _load("grosig_croquis_municipal")
    sections = _custom(tpl, "croquis")
    sections[0]["rows"][0]["layer"] = "no_existe"
    sections[0]["rows"][0]["visible"] = False
    assert not any(i["layer"] == "no_existe" for i in check_panel_symbology(tpl)["issues"])


def test_hidden_block_skips_review():
    tpl = _load("grosig_croquis_municipal")
    tpl["layout"].setdefault("panel", {}).setdefault("blocks", {})["simbologia"] = False
    rep = check_panel_symbology(tpl)
    assert rep["applies"] is True and rep["hidden"] is True and rep["issues"] == []


def test_template_without_panel_does_not_apply():
    tpl = _load("grosig_croquis_municipal")
    tpl["layout"]["preset"] = "carta_vertical"
    assert check_panel_symbology(tpl)["applies"] is False
    assert _symbology_checks(tpl) == []


def test_checklist_status():
    tpl = _load("grosig_croquis_municipal")
    (ok,) = _symbology_checks(tpl)
    assert ok["key"] == "panel_symbology" and ok["status"] == "ok"
    _set_symbol(tpl, "corrientes", stroke="#8000FF")
    (warn,) = _symbology_checks(tpl)
    assert warn["status"] == "warn"
    assert "ctx_corrientes" in warn["detail"]
    assert any(i["level"] == "warn" for i in warn["issues"])
