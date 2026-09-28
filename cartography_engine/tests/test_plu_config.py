"""Configuración de cartas de detalle PLU desde plantilla + preview con draft."""

from __future__ import annotations

from types import SimpleNamespace

from cartography_engine.plu_multipage import (
    PLU_DETAIL_AGEB_SIZE,
    PLU_DETAIL_MZA_SIZE,
    PLU_DETAIL_VIAL_SIZE,
    detail_label_sizes,
    index_paper,
    style_plu_detail_page_labels,
)


def test_detail_label_sizes_defaults():
    assert detail_label_sizes(None) == {
        "manzana": PLU_DETAIL_MZA_SIZE,
        "ageb": PLU_DETAIL_AGEB_SIZE,
        "vialidad": PLU_DETAIL_VIAL_SIZE,
    }


def test_detail_label_sizes_override_and_clamp():
    sizes = detail_label_sizes(
        {"detail_label_sizes": {"manzana": 6, "ageb": "x", "vialidad": 99}}
    )
    assert sizes["manzana"] == 6.0
    assert sizes["ageb"] == PLU_DETAIL_AGEB_SIZE
    assert sizes["vialidad"] == PLU_DETAIL_VIAL_SIZE


def test_index_paper():
    assert index_paper({}) == "plotter_90x120"
    assert index_paper({"index_paper": "plotter_90x70"}) == "plotter_90x70"
    assert index_paper({"index_paper": "letter"}) == "plotter_90x120"


def test_style_detail_labels_uses_sizes():
    labs = [
        {"layer_id": "manzanas", "size": 1},
        {"layer_id": "ejes", "size": 1},
    ]
    out = style_plu_detail_page_labels(labs, {"manzana": 7.0, "ageb": 9.0, "vialidad": 3.3})
    assert out[0]["size"] == 7.0
    assert out[1]["size"] == 3.3
    assert style_plu_detail_page_labels(labs)[0]["size"] == PLU_DETAIL_MZA_SIZE


def test_schema_accepts_multipage_keys():
    from cartography_engine.template_schema_v1 import KNOWN_TEMPLATE_KEYS

    assert {"index_paper", "detail_label_sizes", "detail_scale"} <= KNOWN_TEMPLATE_KEYS


def test_plano_template_respects_matching_draft():
    from cartography_engine.services import _resolve_plano_localidad_template

    urban = SimpleNamespace(ambito="Urbana")
    rural = SimpleNamespace(ambito="Rural")
    draft = {"id": "plano_localidad_urbana", "profile": "PLU", "title": "DRAFT"}
    assert _resolve_plano_localidad_template(urban, draft) is draft
    # Draft urbano con localidad rural → plantilla rural activa
    assert _resolve_plano_localidad_template(rural, draft)["profile"] == "PLR"
    # Visor (template_id genérico) → sigue cargando la activa
    generic = {"id": "plano_localidad"}
    assert _resolve_plano_localidad_template(urban, generic)["profile"] == "PLU"
    assert _resolve_plano_localidad_template(urban, generic) is not generic
