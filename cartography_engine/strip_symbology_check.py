"""P14 paso 4 — incongruencias entre la columna LÍMITES de la tira y las capas del plano.

Solo lectura. Niveles como en P13 (``warn`` / ``info``). A diferencia del panel no se
reportan capas del plano sin fila: LÍMITES solo representa límites; vialidades,
servicios y áreas tienen su propia simbología o ninguna.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from cartography_engine.layers import _symbol_from_layer_dict
from cartography_engine.layouts.panel_compose import infer_panel_kind
from cartography_engine.panel_symbology_check import _dash_notes, _hex, _layer_drawn
from cartography_engine.pdf.strip_symbology import (
    _layer_color,
    default_strip_limits,
    sanitize_strip_limits,
)

_KIND_LABEL = {"line": "línea", "cross": "cruces", "triangle": "triángulo"}


def _shape_notes(kind: str, sw: Dict[str, Any], symbol: Any) -> List[str]:
    label = _KIND_LABEL.get(kind, kind)
    if hasattr(symbol, "size"):
        marker = getattr(symbol, "marker", None)
        if kind != "triangle":
            return [f"en el mapa es punto; la muestra es {label}"]
        if marker and marker != "triangle":
            return [f"en el mapa el punto es «{marker}»; la muestra es triángulo"]
        return []
    if kind == "triangle":
        return [f"en el mapa es {'polígono' if hasattr(symbol, 'fill_opacity') else 'línea'}; la muestra es triángulo"]
    if hasattr(symbol, "fill_opacity"):
        if float(symbol.fill_opacity or 0) > 0.01:
            return [f"en el mapa es polígono con relleno; la muestra es {label}"]
        return _dash_notes(sw, symbol) if kind == "line" else []
    decoration = getattr(symbol, "decoration", None)
    if kind == "cross":
        return [] if decoration == "cross" else ["la muestra es de cruces; en el mapa la línea no lleva cruces"]
    if decoration == "cross":
        return ["en el mapa la línea lleva cruces; la muestra es línea"]
    return _dash_notes(sw, symbol)


def check_strip_symbology(template: Dict[str, Any]) -> Dict[str, Any]:
    """Revisa ``template`` (draft o publicado). ``applies`` = False si no tiene tira inferior."""
    layout = template.get("layout") if isinstance(template.get("layout"), dict) else {}
    strip = layout.get("strip")
    if not isinstance(strip, dict) or infer_panel_kind(preset=layout.get("preset")) != "generic":
        return {"ok": True, "applies": False, "issues": []}
    custom = sanitize_strip_limits(strip.get("simbologia"))
    limits = custom if custom is not None else default_strip_limits()
    base = {"ok": True, "applies": True, "target": "strip", "custom": custom is not None}
    if strip.get("enabled") is False:
        return {**base, "hidden": True, "issues": []}

    raw_layers = [l for l in template.get("layers") or [] if isinstance(l, dict) and l.get("id")]
    by_id = {str(l["id"]): l for l in raw_layers}
    issues: List[Dict[str, Any]] = []

    def add(level: str, msg: str, *, ri: Optional[int] = None, label: str = "", layer: Optional[str] = None) -> None:
        issues.append({"level": level, "msg": msg, "section": 0, "row": ri, "label": label, "layer": layer})

    for ri, row in enumerate(limits.get("rows") or []):
        if row.get("visible") is False:
            continue
        label = row.get("label") or ""
        lid = row.get("layer")
        sw = row.get("swatch") or {}
        if not lid:
            add("info", "fila sin capa asociada: no se puede comprobar", ri=ri, label=label)
            continue
        if lid not in by_id:
            add("warn", f"la capa «{lid}» no existe en el producto", ri=ri, label=label, layer=lid)
            continue
        symbol = _symbol_from_layer_dict(by_id[lid])[0]
        if not _layer_drawn(by_id[lid]):
            add("info", f"la capa «{lid}» está oculta en el mapa", ri=ri, label=label, layer=lid)
        if row.get("link") is False:
            own, want = _hex(sw.get("color")), _hex(_layer_color(symbol))
            if own and want and own != want:
                add("warn", f"color distinto a la capa ({own} en la tira, {want} en el mapa)",
                    ri=ri, label=label, layer=lid)
        for note in _shape_notes(sw.get("kind"), sw, symbol):
            add("info", note, ri=ri, label=label, layer=lid)

    warns = sum(1 for i in issues if i["level"] == "warn")
    return {**base, "issues": issues, "warn_count": warns, "info_count": len(issues) - warns}
