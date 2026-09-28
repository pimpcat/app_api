"""show_outside: capas que también muestran lo visible fuera del territorio foco."""

from __future__ import annotations

from shapely.geometry import LineString, Point, box

from cartography_engine.layers import LayerData, parse_layer_def


def _layer(lid: str, **extra):
    data = {
        "id": lid,
        "label": lid,
        "table": "marco.sil",
        "geometry": "line",
        "filter_cve_mun": True,
        "clip_to_municipio": True,
        **extra,
    }
    return parse_layer_def(data)


def test_parse_show_outside_default_off():
    assert _layer("carreteras").show_outside is False
    assert _layer("carreteras", show_outside=True).show_outside is True


def test_parse_show_outside_ignored_on_ctx_layers():
    assert _layer("ctx_carreteras", show_outside=True).show_outside is False


def test_schema_accepts_show_outside():
    from cartography_engine.template_schema_v1 import KNOWN_LAYER_KEYS

    assert "show_outside" in KNOWN_LAYER_KEYS


def test_merge_without_flag_is_noop(monkeypatch):
    from cartography_engine import services

    def boom(*_a, **_k):
        raise AssertionError("no debe consultar sin capas marcadas")

    monkeypatch.setattr(services, "fetch_layers_in_bbox", boom)
    monkeypatch.setattr(services, "fetch_labels_in_bbox", boom)
    L = _layer("carreteras")
    layers = [LayerData(definition=L, geometry=LineString([(0, 0), (1, 1)]), feature_count=1)]
    labels = [{"text": "A", "geometry": Point(0, 0), "layer_id": "carreteras"}]
    out_layers, out_labels = services._merge_outside_focus(
        [L],
        layers,
        labels,
        bounds=(0, 0, 10, 10),
        map_frame=None,
        focus_geom=box(2, 2, 8, 8),
        exclude_cve_mun="029",
    )
    assert out_layers == layers
    assert out_labels == labels


def test_merge_with_flag_inserts_below_and_filters_labels(monkeypatch):
    from cartography_engine import services

    seen: dict = {}

    def fake_layers(defs, **kw):
        seen["layers_defs"] = defs
        seen["layers_kw"] = kw
        return [
            LayerData(definition=d, geometry=LineString([(0, 0), (1, 0)]), feature_count=3)
            for d in defs
        ]

    def fake_labels(defs, **kw):
        seen["labels_kw"] = kw
        return [
            {"text": "Fuera", "geometry": Point(0.5, 0.5), "layer_id": "carreteras"},
            {"text": "Dentro", "geometry": Point(5, 5), "layer_id": "carreteras"},
        ]

    monkeypatch.setattr(services, "fetch_layers_in_bbox", fake_layers)
    monkeypatch.setattr(services, "fetch_labels_in_bbox", fake_labels)

    base = _layer("base")
    road = _layer("carreteras", show_outside=True, labels={"enabled": True, "field": "nombre"})
    layers = [
        LayerData(definition=base, geometry=None, feature_count=0),
        LayerData(definition=road, geometry=LineString([(3, 3), (4, 4)]), feature_count=1),
    ]
    out_layers, out_labels = services._merge_outside_focus(
        [base, road],
        layers,
        [],
        bounds=(0, 0, 10, 10),
        map_frame=None,
        focus_geom=box(2, 2, 8, 8),
        exclude_cve_mun="029",
    )

    ids = [ld.definition.id for ld in out_layers]
    assert ids == ["base", "out_carreteras", "carreteras"]
    out_def = out_layers[1].definition
    assert out_def.show_in_legend is False
    assert out_def.filter_cve_mun is False and out_def.clip_to_municipio is False
    assert [d.id for d in seen["layers_defs"]] == ["carreteras"]
    assert seen["layers_kw"]["exclude_cve_mun"] == "029"
    assert seen["layers_kw"]["bbox"] == (0, 0, 10, 10)
    assert [lab["text"] for lab in out_labels] == ["Fuera"]


def test_merge_skips_layers_with_ctx_twin(monkeypatch):
    from cartography_engine import services

    def boom(*_a, **_k):
        raise AssertionError("no debe consultar si ya existe ctx_ gemela")

    monkeypatch.setattr(services, "fetch_layers_in_bbox", boom)
    monkeypatch.setattr(services, "fetch_labels_in_bbox", boom)
    road = _layer("corrientes", show_outside=True)
    twin = _layer("ctx_corrientes")
    out_layers, _ = services._merge_outside_focus(
        [road, twin],
        [],
        [],
        bounds=(0, 0, 10, 10),
        map_frame=None,
        focus_geom=box(2, 2, 8, 8),
    )
    assert out_layers == []
