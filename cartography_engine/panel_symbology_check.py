"""P13 paso 4 — incongruencias entre la simbología del panel y las capas del mapa.

Solo lectura: no modifica la plantilla ni el PDF. Niveles:

* ``warn`` — el panel puede engañar (color distinto, capa inexistente, vecinos de otro color).
* ``info`` — diferencias de forma conocidas o capas del mapa sin fila en el panel.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from cartography_engine.layers import _symbol_from_layer_dict
from cartography_engine.layouts.panel_compose import infer_panel_kind
from cartography_engine.pdf.panel_symbology import (
    default_panel_symbology,
    sanitize_panel_symbology,
)

_LINE_KINDS = ("line", "mixed_double", "double_road", "estatal_cross")
_DECORATION_KIND = {"cross": "estatal_cross", "double": "double_road", "double_dash": "mixed_double"}
_KIND_LABEL = {
    "line": "línea",
    "mixed_double": "carretera mixta",
    "double_road": "carretera doble",
    "estatal_cross": "cruces",
    "poly": "polígono",
    "point": "punto",
    "plane": "avión",
}
CTX_PREFIX = "ctx_"


def _hex(value: Any) -> Optional[str]:
    s = str(value or "").strip().upper()
    return s if len(s) == 7 and s.startswith("#") else None


def _layer_drawn(raw: Dict[str, Any]) -> bool:
    return raw.get("draw") is not False and raw.get("visible") is not False


def _invisible(symbol: Any) -> bool:
    """Capa que no deja trazo (polígono sin relleno ni borde, línea de grosor 0)."""
    stroke_w = float(getattr(symbol, "stroke_width", 1.0) or 0.0)
    fill_op = float(getattr(symbol, "fill_opacity", 0.0) or 0.0)
    if hasattr(symbol, "fill_opacity"):
        return stroke_w <= 0.0 and fill_op <= 0.0
    if hasattr(symbol, "size"):
        return float(getattr(symbol, "size", 1.0) or 0.0) <= 0.0
    return stroke_w <= 0.0


def _layer_main_color(symbol: Any) -> Optional[str]:
    if hasattr(symbol, "size"):
        return _hex(getattr(symbol, "fill_color", None))
    if hasattr(symbol, "fill_opacity") and float(symbol.fill_opacity or 0) > 0.01:
        return _hex(symbol.fill_color)
    return _hex(getattr(symbol, "stroke_color", None))


def _swatch_colors(sw: Dict[str, Any]) -> Dict[str, Optional[str]]:
    return {k: _hex(sw.get(k)) for k in ("color", "fill", "stroke") if sw.get(k)}


def _expected_colors(kind: str, symbol: Any) -> Dict[str, Optional[str]]:
    if kind in _LINE_KINDS:
        return {"color": _hex(getattr(symbol, "stroke_color", None))}
    if kind == "poly":
        return {"fill": _hex(getattr(symbol, "fill_color", None)), "stroke": _hex(getattr(symbol, "stroke_color", None))}
    if kind == "point":
        return {"color": _hex(getattr(symbol, "fill_color", None))}
    return {}


def _shape_notes(kind: str, sw: Dict[str, Any], symbol: Any) -> List[str]:
    notes: List[str] = []
    is_point = hasattr(symbol, "size")
    is_poly = hasattr(symbol, "fill_opacity")
    if is_point:
        want = "plane" if getattr(symbol, "marker", None) == "plane" else "point"
        if kind != want:
            notes.append(f"en el mapa es {_KIND_LABEL[want]}; la muestra es {_KIND_LABEL.get(kind, kind)}")
        return notes
    if is_poly:
        filled = float(symbol.fill_opacity or 0) > 0.01
        if filled and kind != "poly":
            notes.append(f"en el mapa es polígono con relleno; la muestra es {_KIND_LABEL.get(kind, kind)}")
        elif not filled and kind == "poly":
            notes.append("en el mapa el polígono no tiene relleno (solo borde); la muestra es polígono relleno")
        elif not filled and kind == "line":
            notes.extend(_dash_notes(sw, symbol))
        return notes
    decoration = getattr(symbol, "decoration", None)
    if decoration in _DECORATION_KIND:
        want = _DECORATION_KIND[decoration]
        if kind != want:
            notes.append(f"en el mapa es {_KIND_LABEL[want]}; la muestra es {_KIND_LABEL.get(kind, kind)}")
        return notes
    if decoration == "rail":
        notes.append("en el mapa es vía férrea (durmientes); no hay muestra equivalente")
        return notes
    if kind in ("poly", "point", "plane"):
        notes.append(f"en el mapa es línea; la muestra es {_KIND_LABEL.get(kind, kind)}")
    elif kind == "line":
        notes.extend(_dash_notes(sw, symbol))
    return notes


def _dash_notes(sw: Dict[str, Any], symbol: Any) -> List[str]:
    layer_dash = bool(getattr(symbol, "dash", None))
    row_dash = bool(sw.get("dash"))
    if layer_dash and not row_dash:
        return ["en el mapa es discontinua; la muestra es continua"]
    if row_dash and not layer_dash:
        return ["en el mapa es continua; la muestra es discontinua"]
    return []


def check_panel_symbology(template: Dict[str, Any]) -> Dict[str, Any]:
    """Revisa ``template`` (draft o publicado). ``applies`` = False si no tiene panel lateral."""
    layout = template.get("layout") if isinstance(template.get("layout"), dict) else {}
    kind = infer_panel_kind(preset=layout.get("preset"))
    if kind not in ("croquis", "condensado"):
        return {"ok": True, "applies": False, "issues": []}
    panel = layout.get("panel") if isinstance(layout.get("panel"), dict) else {}
    blocks = panel.get("blocks") if isinstance(panel.get("blocks"), dict) else {}
    custom = sanitize_panel_symbology(panel.get("simbologia"))
    sections = custom if custom is not None else default_panel_symbology(kind)
    base = {"ok": True, "applies": True, "kind": kind, "custom": custom is not None}
    if blocks.get("simbologia") is False:
        return {**base, "hidden": True, "issues": []}

    raw_layers = [l for l in template.get("layers") or [] if isinstance(l, dict) and l.get("id")]
    by_id = {str(l["id"]): l for l in raw_layers}
    symbols = {lid: _symbol_from_layer_dict(raw)[0] for lid, raw in by_id.items()}
    issues: List[Dict[str, Any]] = []

    def add(level: str, msg: str, *, si: Optional[int] = None, ri: Optional[int] = None,
            label: str = "", layer: Optional[str] = None) -> None:
        issues.append({"level": level, "msg": msg, "section": si, "row": ri, "label": label, "layer": layer})

    represented: set[str] = set()
    for si, sec in enumerate(sections):
        for ri, row in enumerate(sec.get("rows") or []):
            if row.get("visible") is False:
                continue
            label = row.get("label") or ""
            lid = row.get("layer")
            sw = row.get("swatch") or {}
            sk = sw.get("kind")
            if not lid:
                add("info", "fila sin capa asociada: no se puede comprobar", si=si, ri=ri, label=label)
                continue
            if lid not in by_id:
                add("warn", f"la capa «{lid}» no existe en el producto", si=si, ri=ri, label=label, layer=lid)
                continue
            represented.add(lid)
            symbol = symbols[lid]
            if not _layer_drawn(by_id[lid]):
                add("info", f"la capa «{lid}» está oculta en el mapa", si=si, ri=ri, label=label, layer=lid)
            if row.get("link") is False:
                own, want = _swatch_colors(sw), _expected_colors(sk, symbol)
                for key, val in want.items():
                    if val and own.get(key) and own[key] != val:
                        add("warn", f"color distinto a la capa ({own[key]} en el panel, {val} en el mapa)",
                            si=si, ri=ri, label=label, layer=lid)
                        break
            for note in _shape_notes(sk, sw, symbol):
                add("info", note, si=si, ri=ri, label=label, layer=lid)

    for lid, raw in by_id.items():
        symbol = symbols[lid]
        if not _layer_drawn(raw) or _invisible(symbol):
            continue
        base_id = lid[len(CTX_PREFIX):] if lid.startswith(CTX_PREFIX) else None
        if base_id and base_id in represented:
            own, ref = _layer_main_color(symbol), _layer_main_color(symbols[base_id])
            if own and ref and own != ref:
                add("warn", f"la capa de vecinos «{lid}» es {own} y «{base_id}» (en el panel) es {ref}: "
                            "en el mapa se ven dos colores y el panel muestra uno", layer=lid)
            continue
        if base_id and base_id in by_id:
            continue
        if lid not in represented:
            add("info", f"la capa «{raw.get('label') or lid}» ({lid}) sale en el mapa y no tiene fila en la simbología",
                layer=lid)

    warns = sum(1 for i in issues if i["level"] == "warn")
    return {**base, "issues": issues, "warn_count": warns, "info_count": len(issues) - warns}


def check_symbology(template: Dict[str, Any]) -> Dict[str, Any]:
    """Panel lateral (croquis / condensado) o, si no aplica, tira inferior (P14). ``target`` indica cuál."""
    rep = check_panel_symbology(template)
    if rep.get("applies"):
        return {**rep, "target": "panel"}
    from cartography_engine.strip_symbology_check import check_strip_symbology

    return check_strip_symbology(template)
