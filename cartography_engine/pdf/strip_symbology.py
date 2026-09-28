"""Columna LÍMITES de la tira inferior (planos de localidad) como datos (P14, paso 1).

``DEFAULT_STRIP_LIMITS`` reproduce valor por valor la columna histórica de
``pdf/strip.py``; ``draw_strip_limits_block`` emite las mismas operaciones de
dibujo, así que el PDF canónico no cambia.

Paso 2: la plantilla puede sustituirla con ``layout.strip.simbologia`` (misma forma).

Filas: ``{label, layer, swatch: {kind, color, dash?}, visible?}`` con ``kind`` ∈
``line`` (continua o con ``dash``), ``cross`` (cruces del límite estatal) y
``triangle`` (caserío disperso). ``layer`` anota la capa del plano que la fila
representa (``None`` si el plano no la dibuja).
"""

from __future__ import annotations

import copy
from typing import Any, Callable, Dict, List, Optional

from reportlab.lib.colors import HexColor, black, white
from reportlab.pdfgen.canvas import Canvas

from cartography_engine.pdf.panel_symbology import _color, _num

STRIP_SWATCH_KINDS = ("line", "cross", "triangle")

DEFAULT_STRIP_LIMITS: Dict[str, Any] = {
    "title": "LÍMITES",
    "rows": [
        {"label": "ESTATAL", "layer": None,
         "swatch": {"kind": "cross", "color": "#CC0000"}},
        {"label": "MUNICIPAL", "layer": None,
         "swatch": {"kind": "line", "color": "#2E7D32", "dash": [6, 2, 1.2, 2]}},
        {"label": "AGEB RURAL COLINDANTE", "layer": "colindantes",
         "swatch": {"kind": "line", "color": "#757575", "dash": [6, 2, 1.2, 2]}},
        {"label": "LOCALIDAD URBANA Y/O RURAL", "layer": "localidad",
         "swatch": {"kind": "line", "color": "#C62828", "dash": [5, 2.8]}},
        {"label": "POLÍGONO ENVOLVENTE", "layer": "pe",
         "swatch": {"kind": "line", "color": "#757575"}},
        {"label": "AGEB URBANO", "layer": "ageb",
         "swatch": {"kind": "line", "color": "#C62828", "dash": [7, 2.2, 1.5, 2.2]}},
        {"label": "MANZANA", "layer": "manzanas",
         "swatch": {"kind": "line", "color": "#757575"}},
        {"label": "CASERÍO DISPERSO", "layer": "cd",
         "swatch": {"kind": "triangle", "color": "#757575"}},
    ],
}


def default_strip_limits() -> Dict[str, Any]:
    """Copia editable de la columna LÍMITES de fábrica."""
    return copy.deepcopy(DEFAULT_STRIP_LIMITS)


def _layer_color(symbol: Any) -> Optional[str]:
    """Color de trazo con que la capa se ve en el mapa (puntos: contorno, o relleno si es blanco)."""
    stroke = _color(getattr(symbol, "stroke_color", None))
    if hasattr(symbol, "size") and (stroke is None or stroke.upper() == "#FFFFFF"):
        return _color(getattr(symbol, "fill_color", None))
    return stroke


def apply_strip_layer_styles(
    limits: Dict[str, Any], layer_symbols: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    """Paso 3: filas ligadas (``link`` ausente o True, con ``layer``) toman el color de su capa.

    Guiones y tamaño de muestra siguen siendo los de la tira. Si la capa no está en el
    plano la fila conserva su color.
    """
    if not layer_symbols:
        return limits
    out = copy.deepcopy(limits)
    for row in out.get("rows") or []:
        if row.get("link") is False or not row.get("layer"):
            continue
        symbol = layer_symbols.get(row["layer"])
        sw = row.get("swatch")
        if symbol is None or not isinstance(sw, dict):
            continue
        color = _layer_color(symbol)
        if color:
            sw["color"] = color
    return out


STRIP_MAX_ROWS = 12
STRIP_TITLE_MAX = 40


def _sanitize_strip_swatch(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or raw.get("kind") not in STRIP_SWATCH_KINDS:
        return None
    color = _color(raw.get("color"))
    if color is None:
        return None
    out: Dict[str, Any] = {"kind": raw["kind"], "color": color}
    dash = raw.get("dash")
    if raw["kind"] == "line" and isinstance(dash, list) and dash:
        vals = [_num(d, 0.1, 60.0) for d in dash[:6]]
        if all(v is not None for v in vals):
            out["dash"] = vals
    return out


def sanitize_strip_limits(raw: Any) -> Optional[Dict[str, Any]]:
    """``layout.strip.simbologia`` → columna LÍMITES válida; ``None`` si no es objeto (= fábrica).

    Filas con muestra inválida se descartan (el esquema lo reporta como aviso).
    """
    if not isinstance(raw, dict):
        return None
    rows: List[Dict[str, Any]] = []
    raw_rows = raw.get("rows") if isinstance(raw.get("rows"), list) else []
    for r in raw_rows[:STRIP_MAX_ROWS]:
        if not isinstance(r, dict):
            continue
        swatch = _sanitize_strip_swatch(r.get("swatch"))
        if swatch is None:
            continue
        row: Dict[str, Any] = {
            "label": str(r.get("label") or "")[:60],
            "layer": str(r["layer"])[:80] if r.get("layer") else None,
            "swatch": swatch,
        }
        if r.get("visible") is False:
            row["visible"] = False
        if r.get("link") is False:
            row["link"] = False
        rows.append(row)
    title = str(raw.get("title") or "").strip()[:STRIP_TITLE_MAX] or DEFAULT_STRIP_LIMITS["title"]
    return {"title": title, "rows": rows}


def draw_strip_limits_block(
    c: Canvas,
    limits: Dict[str, Any],
    *,
    x: float,
    t: Any,
    vcenter_top: Callable[[float], float],
    title_gap: float,
) -> None:
    """Título + filas centrados verticalmente en la columna que empieza en ``x``."""
    rows = [r for r in limits.get("rows") or [] if r.get("visible") is not False]
    block_h = t.section + title_gap + t.row * len(rows)
    ly = vcenter_top(block_h) - t.section
    c.setFont("Helvetica-Bold", t.section)
    c.setFillColor(black)
    c.drawString(x, ly, limits.get("title") or "LÍMITES")
    ly -= title_gap
    for row in rows:
        sw = row.get("swatch") or {}
        kind = sw.get("kind")
        color = sw.get("color") or "#757575"
        c.setStrokeColor(HexColor(color))
        c.setFillColor(HexColor(color))
        c.setLineWidth(max(1.0, t.body * 0.15))
        lx0 = x
        lx1 = x + t.line_w
        mid_y = ly + t.body * 0.2
        if kind == "triangle":
            cx = lx0 + t.line_w * 0.35
            s = max(2.6, t.body * 0.48)
            path = c.beginPath()
            path.moveTo(cx, mid_y + s * 0.55)
            path.lineTo(cx - s * 0.6, mid_y - s * 0.4)
            path.lineTo(cx + s * 0.6, mid_y - s * 0.4)
            path.close()
            c.setFillColor(white)
            c.setLineWidth(max(0.55, t.body * 0.08))
            c.drawPath(path, fill=0, stroke=1)
        elif kind == "cross":
            tick = max(1.8, t.body * 0.28)
            n = max(4, int(t.line_w / (tick * 2.8)))
            for i in range(n):
                mx = lx0 + (i + 0.5) * (t.line_w / n)
                c.line(mx - tick, mid_y, mx + tick, mid_y)
                c.line(mx, mid_y - tick, mx, mid_y + tick)
        else:
            dash = sw.get("dash")
            if dash:
                c.setDash(list(dash), 0)
            else:
                c.setDash([], 0)
            c.line(lx0, mid_y, lx1, mid_y)
            c.setDash([], 0)
        c.setFillColor(black)
        c.setFont("Helvetica", t.small)
        c.drawString(x + t.line_w + 5, ly, row.get("label") or "")
        ly -= t.row
