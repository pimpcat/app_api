"""P15 pasos 1–2 — motor de etiquetas v2 (opt-in por plantilla; v1 intacto)."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

from shapely.geometry import LineString

from cartography_engine.label_placement_v2 import (
    MIN_FONT_PT,
    REPEAT_DISTANCE_PT,
    label_engine_from_template,
    measure_text,
    oriented_footprint,
    place_along_labels_v2,
)
from cartography_engine.layouts import Box
from cartography_engine.template_schema_v1 import validate_template_v1

BOUNDS = (0.0, 0.0, 1000.0, 1000.0)
FRAME = Box(0.0, 0.0, 1000.0, 1000.0)  # mundo = página (identidad)
ROOT = Path(__file__).resolve().parents[1]


def _eje(text: str, line: LineString, size: float = 4.8) -> dict:
    mid = line.interpolate(0.5, normalized=True)
    return {
        "text": text,
        "geometry": mid,
        "layer_id": "ejes",
        "bold": True,
        "size": size,
        "style": "along",
        "anchor": "center",
        "angle": 0.0,
        "offset": 0.0,
        "_line": line,
    }


def _place(ejes, sil=()):
    return place_along_labels_v2(
        [(list(sil), 5.5, 80), (list(ejes), 4.8, 380)],
        bounds=BOUNDS,
        frame=FRAME,
    )


def _footprint(p):
    tw, th = measure_text(p.text, p.font_size, bold=p.bold, italic=p.italic)
    return oriented_footprint(p.x + p.width / 2.0, p.y + p.height / 2.0, tw, th, p.angle)


def test_engine_flag_parsing():
    assert label_engine_from_template(None) == "v1"
    assert label_engine_from_template({}) == "v1"
    assert label_engine_from_template({"label_placement": {"engine": "v2"}}) == "v2"
    assert label_engine_from_template({"label_placement": {"engine": " V2 "}}) == "v2"
    assert label_engine_from_template({"label_placement": {"engine": "v9"}}) == "v1"


def test_only_rural_plano_opts_in():
    for folder in ("templates", "factory_templates"):
        for path in sorted((ROOT / folder).glob("*.json")):
            tpl = json.loads(path.read_text(encoding="utf-8"))
            want = "v2" if path.stem == "plano_localidad_rural" else "v1"
            assert label_engine_from_template(tpl) == want, f"{folder}/{path.name}"


def test_dense_grid_never_overlaps():
    ejes = []
    for i in range(15):
        v = 500.0 + i
        ejes.append(_eje(f"CALLE VERTICAL NUMERO {i} (000{i:02d})", LineString([(v, 300), (v, 700)])))
        ejes.append(_eje(f"CALLE HORIZONTAL NUMERO {i} (001{i:02d})", LineString([(300, v), (700, v)])))
        ejes.append(_eje(f"CALLE DIAGONAL NUMERO {i} (002{i:02d})", LineString([(300 + i, 300), (700 + i, 700)])))
    placed = _place(ejes)
    assert 0 < len(placed) < len(ejes)
    for a, b in itertools.combinations(placed, 2):
        assert not _footprint(a).intersects(_footprint(b)), (a.text, b.text)


def test_short_street_is_dropped_not_forced():
    tiny = _eje("AVENIDA DE LOS INSURGENTES (00001)", LineString([(500, 500), (520, 500)]))
    assert _place([tiny]) == []


def test_label_follows_straight_leg_of_curve():
    bent = LineString([(100, 500), (600, 500), (600, 520)])
    placed = _place([_eje("CALLE CURVA (00002)", bent)])
    assert placed
    for p in placed:
        assert abs(p.angle) < 0.5
        assert abs(p.y + p.height / 2.0 - 500.0) < 1.0


def test_readable_angle_range():
    down = LineString([(700, 200), (300, 600)])
    placed = _place([_eje("CALLE DIAGONAL (00003)", down)])
    assert placed
    assert all(abs(p.angle + 45.0) < 0.5 for p in placed)


def test_sil_and_ejes_share_space():
    road = LineString([(100, 500), (900, 500)])
    sil = {
        "text": "Corriente de Agua",
        "geometry": road.interpolate(0.5, normalized=True),
        "layer_id": "sil_corriente",
        "bold": True,
        "size": 5.5,
        "style": "along",
        "angle": 0.0,
        "offset": 0.0,
        "_line": road,
    }
    ejes = [_eje(f"CALLE PARALELA {i} (0020{i})", LineString([(100, 500 + d), (900, 500 + d)])) for i, d in enumerate((0.0, 2.0, -2.0))]
    placed = _place(ejes, sil=[sil])
    assert placed[0].layer_id == "sil_corriente"
    for a, b in itertools.combinations(placed, 2):
        assert not _footprint(a).intersects(_footprint(b)), (a.text, b.text)


def test_long_street_repeats_spaced():
    long = LineString([(20, 500), (980, 500)])
    placed = _place([_eje("BOULEVARD LARGO (00004)", long)])
    assert 2 <= len(placed) <= 3
    xs = sorted(p.x + p.width / 2.0 for p in placed)
    assert all(b - a >= REPEAT_DISTANCE_PT * 0.8 for a, b in zip(xs, xs[1:]))


def test_named_before_ninguno():
    shared = LineString([(300, 500), (700, 500)])
    placed = _place([_eje("NINGUNO (00009)", shared), _eje("HIDALGO (00010)", shared)])
    assert placed[0].text == "HIDALGO (00010)"


def _street_for(text: str, fs: float, extra: float = 6.0) -> LineString:
    w, _ = measure_text(text, fs, bold=True)
    return LineString([(500 - w / 2 - extra, 500), (500 + w / 2 + extra, 500)])


def _lab_with_name(text: str, name: str, line: LineString) -> dict:
    lab = _eje(text, line)
    lab["nomvial"] = name
    return lab


def test_cascade_shrinks_before_dropping_code():
    full = "IGNACIO ZARAGOZA (00005)"
    line = _street_for(full, MIN_FONT_PT)
    placed = _place([_lab_with_name(full, "IGNACIO ZARAGOZA", line)])
    assert [(p.text, p.font_size) for p in placed] == [(full, MIN_FONT_PT)]


def test_cascade_falls_back_to_name_only():
    full = "IGNACIO ZARAGOZA (00005)"
    line = _street_for("IGNACIO ZARAGOZA", 4.8, extra=2.0)
    placed = _place([_lab_with_name(full, "IGNACIO ZARAGOZA", line)])
    assert [(p.text, p.font_size) for p in placed] == [("IGNACIO ZARAGOZA", 4.8)]


def test_ninguno_never_becomes_bare_word():
    line = _street_for("NINGUNO", 4.8, extra=3.0)
    placed = _place([_lab_with_name("NINGUNO (00021)", "NINGUNO", line)])
    assert placed == []


def test_cascade_never_below_min_font():
    line = LineString([(495, 500), (505, 500)])
    assert _place([_lab_with_name("HIDALGO (00007)", "HIDALGO", line)]) == []


def test_schema_label_placement():
    base = {"id": "demo_blank", "layers": []}
    ok = validate_template_v1({**base, "label_placement": {"engine": "v2"}})
    assert not [i for i in ok.issues if "label_placement" in i.path]
    bad = validate_template_v1({**base, "label_placement": {"engine": "v9"}})
    assert any(i.path == "$.label_placement.engine" and i.level == "warning" for i in bad.issues)
    wrong = validate_template_v1({**base, "label_placement": "v2"})
    assert any(i.path == "$.label_placement" and i.level == "error" for i in wrong.issues)
