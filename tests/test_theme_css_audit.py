"""Salud del tema: schema, defaults, catálogo y fallback de layout.css sincronizados."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))

from theme_catalog_loader import load_theme_defaults_raw, load_theme_schema_raw  # noqa: E402
from theme_catalog_validate import validate_theme_catalog  # noqa: E402
from theme_css_audit import (  # noqa: E402
    color_key,
    fallback_drift,
    hardcoded_theme_colors,
    parse_layout_fallback,
    resolve_vars,
    schema_keys,
    theme_health,
    ui_css_dir,
    undefined_vars,
)


def test_undefined_vars_detects_missing_only():
    files = {
        "a.css": ":root { --ok: red; }\n.x { color: var(--ok); background: var(--falta); }",
        "b.css": ".y { color: var(--otra, #fff); border-color: var(--token); }",
        "bootstrap/bootstrap.min.css": ".z { color: var(--bs-nada); }",
    }
    out = undefined_vars(files, ["--token"])
    assert [u["var"] for u in out] == ["--falta"]
    assert out[0]["first"] == "a.css:2"


def test_hardcoded_and_suspicious_light_in_dark():
    css = (
        'html[data-theme="oscuro"] .card {\n  background: #ffffff;\n  color: #111;\n}\n'
        'html[data-theme="oscuro"] .ok { background: rgba(10, 18, 32, 0.9); }\n'
        'html[data-theme="oscuro"] select option { background: #fff; }\n'
        'html[data-theme="claro"] .dark { background-color: #000; }\n'
        '.neutral { background: #fff; }\n'
    )
    rep = hardcoded_theme_colors({"main.css": css})
    assert rep["total"] == {"claro": 1, "oscuro": 4}
    sus = {(s["theme"], s["value"]) for s in rep["suspicious"]}
    assert sus == {("oscuro", "#ffffff"), ("claro", "#000")}
    assert rep["suspicious"][0]["line"] == 1


def test_theme_health_runs():
    rep = theme_health(load_theme_schema_raw(), load_theme_defaults_raw())
    assert rep["ok"] is True
    if rep["css_available"]:
        assert rep["fallback_drift"] == []
        assert "total" in rep["hardcoded"]


def test_color_key_equivalences():
    assert color_key("#003366") == color_key("rgb(0, 51, 102)")
    assert color_key("#fff") == color_key("rgba(255,255,255,1)")
    assert color_key("0, 51, 102") == (0.0, 51.0, 102.0, 1.0)
    assert color_key("var(--x)") is None


def test_resolve_vars_nested_and_fallback():
    scope = {"--a": "0, 51, 102", "--b": "rgb(var(--a))"}
    assert resolve_vars("var(--b)", scope) == "rgb(0, 51, 102)"
    assert resolve_vars("var(--nope, #fff)", scope) == "#fff"


def test_defaults_cover_schema_and_validate():
    schema = load_theme_schema_raw()
    defaults = load_theme_defaults_raw()
    validate_theme_catalog(defaults)
    keys = set(schema_keys(schema))
    for tid in ("claro", "oscuro"):
        missing = keys - set(defaults["themes"][tid]["tokens"])
        assert not missing, f"{tid}: faltan en catalog.defaults.json: {sorted(missing)}"


def test_layout_fallback_matches_defaults():
    css_dir = ui_css_dir()
    if css_dir is None:
        pytest.skip("layout.css no accesible (montar ./htdocs/atlas_gro/css en /data/ui_css)")
    css = (css_dir / "layout.css").read_text(encoding="utf-8")
    _root, blocks = parse_layout_fallback(css)
    assert blocks["claro"] and blocks["oscuro"]
    issues = fallback_drift(load_theme_schema_raw(), load_theme_defaults_raw(), css)
    assert not issues, "layout.css desfasado de catalog.defaults.json:\n" + "\n".join(map(str, issues))
