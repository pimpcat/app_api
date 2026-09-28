"""Constructor de etiquetas: plantilla {campo}, reglas campo=valor, estilos."""

from __future__ import annotations

import sys
from pathlib import Path

APP_API = Path(__file__).resolve().parents[2]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))

from cartography_engine.layers import (  # noqa: E402
    label_rule_matches,
    label_template_fields,
    parse_layer_def,
    render_label_template,
)


def _layer(labels: dict) -> dict:
    return {
        "id": "corrientes",
        "table": "info50k.corrientes_agua_l",
        "symbol": {"type": "line"},
        "labels": {"enabled": True, "field": "nombre", **labels},
    }


def test_template_fields_unique_in_order():
    assert label_template_fields("{tipo} {nombre} ({tipo})") == ["tipo", "nombre"]
    assert label_template_fields("Río {NOMBRE}") == ["nombre"]


def test_render_template_collapses_blanks():
    vals = {"tipo": "Rio", "nombre": "Papagayo"}
    assert render_label_template("{tipo} {nombre}", vals) == "Rio Papagayo"
    assert render_label_template("Río {nombre}", vals) == "Río Papagayo"
    assert render_label_template("{falta} {nombre}", vals) == "Papagayo"
    assert render_label_template("{falta}", vals) == ""


def test_rule_ops_case_insensitive():
    assert label_rule_matches("eq", "RIO", "rio")
    assert label_rule_matches("contains", "Rio intermitente", "RIO")
    assert not label_rule_matches("contains", "Arroyo", "rio")
    assert label_rule_matches("ne", "Arroyo", "rio")


def test_parse_layer_label_builder_fields():
    layer = parse_layer_def(
        _layer(
            {
                "italic": True,
                "underline": True,
                "template": "{nombre}",
                "rules": [
                    {"field": "tipo", "op": "contains", "value": "Rio", "template": "{tipo} {nombre}"},
                    {"field": "bad field!", "value": "x"},
                    {"field": "tipo", "op": "raro", "value": "Arroyo"},
                ],
                "rules_only": True,
            }
        )
    )
    assert layer.label_italic is True
    assert layer.label_underline is True
    assert layer.label_template == "{nombre}"
    assert layer.label_rules == (
        ("tipo", "contains", "Rio", "{tipo} {nombre}"),
        ("tipo", "eq", "Arroyo", ""),
    )
    assert layer.label_rules_only is True


def test_rules_only_requires_rules():
    layer = parse_layer_def(_layer({"rules_only": True}))
    assert layer.label_rules_only is False
    assert layer.label_underline is False
