"""P10 — diff legible entre plantillas."""

from __future__ import annotations

from cartography_engine.template_diff import diff_templates


def _base():
    return {
        "id": "plano_localidad_urbana",
        "title": "PLANO",
        "layout": {"paper": "letter", "legend": {"enabled": True}},
        "layers": [
            {"id": "a", "label": "A", "table": "marco.m", "symbol": {"fill": "#fff"}},
            {"id": "b", "label": "B", "table": "marco.sil", "labels": {"enabled": False}},
            {"id": "c", "label": "C", "table": "marco.ea"},
        ],
    }


def test_identical():
    d = diff_templates(_base(), _base())
    assert d["identical"] is True
    assert d["total"] == 0


def test_sections_and_layers():
    old = _base()
    new = _base()
    new["title"] = "PLANO NUEVO"
    new["layout"]["paper"] = "dcarta_42x28"
    new["detail_scale"] = 5000
    new["layers"] = [
        {"id": "b", "label": "B", "table": "marco.sil", "labels": {"enabled": True, "field": "nombre"}},
        {"id": "a", "label": "A", "table": "marco.m", "symbol": {"fill": "#000"}, "show_outside": True},
        {"id": "d", "label": "D", "table": "marco.pe"},
    ]
    d = diff_templates(old, new)
    by_key = {s["key"]: s for s in d["sections"]}
    assert by_key["meta"]["changes"][0]["label"] == "Título"
    assert by_key["layout"]["changes"][0]["before"] == "letter"
    assert by_key["layout"]["changes"][0]["after"] == "dcarta_42x28"
    assert by_key["multipage"]["changes"][0]["kind"] == "added"

    L = d["layers"]
    assert [x["id"] for x in L["added"]] == ["d"]
    assert [x["id"] for x in L["removed"]] == ["c"]
    assert {x["id"] for x in L["moved"]} == {"a", "b"}
    changed = {x["id"]: x for x in L["changed"]}
    labels_a = {c["label"] for c in changed["a"]["changes"]}
    assert {"Relleno", "Mostrar fuera del territorio"} <= labels_a
    labels_b = {c["label"]: c for c in changed["b"]["changes"]}
    assert labels_b["Etiquetas activas"]["before"] == "no"
    assert labels_b["Etiquetas activas"]["after"] == "sí"
    assert labels_b["Campo de etiqueta"]["kind"] == "added"
    assert d["identical"] is False


def test_rules_list_shown_as_value():
    old = _base()
    new = _base()
    new["layers"][1]["labels"] = {
        "enabled": False,
        "rules": [{"field": "tipo", "op": "contains", "value": "Rio", "template": "{tipo} {nombre}"}],
    }
    d = diff_templates(old, new)
    ch = d["layers"]["changed"][0]["changes"]
    assert ch[0]["label"] == "Reglas de etiqueta"
    assert "Rio" in ch[0]["after"]
