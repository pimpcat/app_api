"""Bloque SIMBOLOGÍA de los paneles croquis / condensado como datos (P13, paso 1).

``DEFAULT_PANEL_SYMBOLOGY`` reproduce valor por valor la simbología histórica
escrita a mano en ``croquis_panel`` y ``condensado_panel``; ``draw_symbology_block``
emite exactamente las mismas llamadas de dibujo. Cada fila anota en ``layer`` la
capa del mapa que representa.

Paso 2: la plantilla puede sustituirla con ``layout.panel.simbologia`` (misma forma);
sin esa clave se usa la de fábrica.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Callable, Dict, List, Optional

# Colores históricos (croquis_panel / condensado_panel).
_HYDRO_LINE = "#00FFFF"
_HYDRO_FILL = "#80FFFF"
_HYDRO_STROKE = "#00FFFF"
_URBAN_FILL = "#FFF59D"
_COND_HYDRO = "#00ADEE"
_COND_HYDRO_FILL = "#7DD4F7"
_COND_MUN = "#4F9A58"
_COND_EST = "#EE1C25"

SWATCH_KINDS = (
    "line",
    "mixed_double",
    "double_road",
    "estatal_cross",
    "poly",
    "point",
    "plane",
)


def _row(label: str, layer: Optional[str], swatch: Dict[str, Any], **extra: Any) -> Dict[str, Any]:
    return {"label": label, "layer": layer, "swatch": swatch, **extra}


DEFAULT_PANEL_SYMBOLOGY: Dict[str, List[Dict[str, Any]]] = {
    "croquis": [
        {
            "title": "Vías de comunicación",
            "rows": [
                _row("Carretera", "carreteras_doble", {"kind": "line", "color": "#212121", "width": 2.2}),
                _row("Carretera", "carreteras_dash", {"kind": "mixed_double", "color": "#212121"}),
                _row(
                    "Brecha",
                    "caminos",
                    {"kind": "line", "color": "#212121", "width": 0.9, "dash": [1.5, 2.2]},
                ),
                _row(
                    "Ferrocarril",
                    "via_ferrea",
                    {"kind": "line", "color": "#212121", "width": 1.2, "dash": [2, 2]},
                ),
            ],
        },
        {
            "title": "Rasgos hidrográficos",
            "rows": [
                _row("Corriente perenne", "corrientes", {"kind": "line", "color": _HYDRO_LINE, "width": 1.3}),
                _row(
                    "Cuerpo de agua",
                    "cuerpos",
                    {"kind": "poly", "fill": _HYDRO_FILL, "stroke": _HYDRO_STROKE, "hatch": False},
                ),
            ],
        },
        {
            "title": "Marco geoestadístico",
            "rows": [
                _row("Estatal", "estados_l", {"kind": "estatal_cross", "color": "#CC0000"}, swatch_w=34.0),
                _row(
                    "Límite municipal",
                    "municipio_limite",
                    {"kind": "line", "color": "#24C200", "width": 2.8, "dash": [8, 6]},
                ),
                _row(
                    "AGEB rural",
                    "ageb_rural",
                    {"kind": "line", "color": "#FFAA00", "width": 2.6, "dash": [7, 4]},
                ),
                _row(
                    "Localidad urbana",
                    "localidades_urbana",
                    {"kind": "poly", "fill": _URBAN_FILL, "stroke": "#B2B2B2", "hatch": False},
                ),
                _row(
                    "Rural amanzanada",
                    "localidades_rural",
                    {"kind": "poly", "fill": _URBAN_FILL, "stroke": "#B2B2B2", "hatch": True},
                ),
                _row("Rural (punto)", "localidades_p", {"kind": "point"}),
            ],
        },
    ],
    "condensado": [
        {
            "title": "Vías de comunicación",
            "rows": [
                _row("Carretera (doble línea)", "carreteras_doble", {"kind": "double_road", "color": "#212121"}),
                _row("Carretera (mixta)", "carreteras_dash", {"kind": "mixed_double", "color": "#212121"}),
                _row("Carretera", "carreteras_otra", {"kind": "line", "color": "#212121", "width": 1.2}),
            ],
        },
        {
            "title": "Rasgos hidrográficos",
            "rows": [
                _row("Corriente perenne", "corrientes", {"kind": "line", "color": _COND_HYDRO, "width": 1.5}),
                _row(
                    "Cuerpo de agua perenne",
                    "cuerpos",
                    {"kind": "poly", "fill": _COND_HYDRO_FILL, "stroke": _COND_HYDRO, "hatch": False},
                ),
            ],
        },
        {
            "title": "Marco geoestadístico",
            "rows": [
                _row("Estatal", "estados_l", {"kind": "estatal_cross", "color": _COND_EST}, swatch_w_min=36.0),
                _row(
                    "Límite municipal",
                    "municipios_l",
                    {"kind": "line", "color": _COND_MUN, "width": 2.6, "dash": [8, 6]},
                ),
                _row(
                    "Localidad urbana",
                    "localidades_urbana",
                    {"kind": "poly", "fill": _URBAN_FILL, "stroke": "#B2B2B2", "hatch": False},
                ),
            ],
        },
        {
            "title": "Infraestructura",
            "rows": [
                _row("Aeropuerto internacional", "aeropuerto_intl", {"kind": "plane", "size": 5.5}),
                _row("Aeropuerto nacional / local", "aeropuerto_local", {"kind": "plane", "size": 4.0}),
            ],
        },
    ],
}

# Hueco antes de cada subsección (múltiplo de section_gap), histórico por panel.
SECTION_LEAD = {"croquis": 0.4, "condensado": 0.35}


def default_panel_symbology(kind: str) -> List[Dict[str, Any]]:
    """Copia editable de la simbología de fábrica (croquis | condensado)."""
    return copy.deepcopy(DEFAULT_PANEL_SYMBOLOGY.get(kind) or DEFAULT_PANEL_SYMBOLOGY["croquis"])


MAX_SECTIONS = 12
MAX_ROWS = 40
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _num(value: Any, lo: float, hi: float) -> Optional[float]:
    """Número dentro de rango, conservando el tipo original (int/float) para salida idéntica."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if lo <= value <= hi else None


def _color(value: Any) -> Optional[str]:
    s = str(value or "").strip()
    return s if _HEX.match(s) else None


def _sanitize_swatch(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or raw.get("kind") not in SWATCH_KINDS:
        return None
    kind = raw["kind"]
    out: Dict[str, Any] = {"kind": kind}
    if kind == "line":
        color, width = _color(raw.get("color")), _num(raw.get("width"), 0.1, 10.0)
        if color is None or width is None:
            return None
        out.update(color=color, width=width)
        dash = raw.get("dash")
        if isinstance(dash, list) and dash:
            vals = [_num(d, 0.1, 60.0) for d in dash[:6]]
            if all(v is not None for v in vals):
                out["dash"] = vals
    elif kind in ("mixed_double", "double_road", "estatal_cross"):
        color = _color(raw.get("color"))
        if color is not None:
            out["color"] = color
    elif kind == "poly":
        fill, stroke = _color(raw.get("fill")), _color(raw.get("stroke"))
        if fill is None or stroke is None:
            return None
        out.update(fill=fill, stroke=stroke, hatch=bool(raw.get("hatch", False)))
    elif kind == "plane":
        size = _num(raw.get("size"), 1.0, 20.0)
        if size is None:
            return None
        out["size"] = size
    elif kind == "point":
        color = _color(raw.get("color"))
        if color is not None:
            out["color"] = color
    return out


def _sym_color(symbol: Any, attr: str) -> Optional[str]:
    return _color(getattr(symbol, attr, None))


def apply_layer_styles(
    sections: List[Dict[str, Any]], layer_symbols: Optional[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Paso 3: filas ligadas (``link`` ausente o True) toman color/relleno/trama de su capa.

    Grosor, guiones y tamaño de la muestra siguen siendo los del panel. Si la capa no
    está en el mapa (opcional sin datos, id inexistente) la fila conserva sus valores.
    """
    if not layer_symbols:
        return sections
    out = copy.deepcopy(sections)
    for sec in out:
        for row in sec.get("rows") or []:
            if row.get("link") is False or not row.get("layer"):
                continue
            symbol = layer_symbols.get(row["layer"])
            sw = row.get("swatch")
            if symbol is None or not isinstance(sw, dict):
                continue
            kind = sw.get("kind")
            if kind in ("line", "mixed_double", "double_road", "estatal_cross"):
                color = _sym_color(symbol, "stroke_color")
                if color:
                    sw["color"] = color
            elif kind == "poly":
                fill = _sym_color(symbol, "fill_color")
                stroke = _sym_color(symbol, "stroke_color")
                if fill:
                    sw["fill"] = fill
                if stroke:
                    sw["stroke"] = stroke
                if hasattr(symbol, "hatch"):
                    sw["hatch"] = bool(symbol.hatch)
            elif kind == "point":
                color = _sym_color(symbol, "fill_color")
                if color:
                    sw["color"] = color
    return out


def sanitize_panel_symbology(raw: Any) -> Optional[List[Dict[str, Any]]]:
    """``layout.panel.simbologia`` → secciones válidas; ``None`` si no es lista (= fábrica).

    Filas con muestra inválida se descartan (el esquema lo reporta como aviso).
    """
    if not isinstance(raw, list):
        return None
    sections: List[Dict[str, Any]] = []
    for sec in raw[:MAX_SECTIONS]:
        if not isinstance(sec, dict):
            continue
        rows: List[Dict[str, Any]] = []
        for r in (sec.get("rows") if isinstance(sec.get("rows"), list) else [])[:MAX_ROWS]:
            if not isinstance(r, dict):
                continue
            swatch = _sanitize_swatch(r.get("swatch"))
            if swatch is None:
                continue
            row: Dict[str, Any] = {
                "label": str(r.get("label") or "")[:80],
                "layer": str(r["layer"])[:80] if r.get("layer") else None,
                "swatch": swatch,
            }
            if r.get("visible") is False:
                row["visible"] = False
            if r.get("link") is False:
                row["link"] = False
            for key in ("swatch_w", "swatch_w_min"):
                val = _num(r.get(key), 20.0, 80.0)
                if val is not None:
                    row[key] = val
            rows.append(row)
        sections.append({"title": str(sec.get("title") or "")[:80], "rows": rows})
    return sections


def _swatch_drawer(cv: Any, spec: Dict[str, Any], pk: float) -> Callable[[float, float], None]:
    from cartography_engine.pdf.condensado_panel import _double_road_swatch, _plane_swatch
    from cartography_engine.pdf.croquis_panel import (
        _estatal_cross_swatch,
        _line_swatch,
        _mixed_double_swatch,
        _point_swatch,
        _poly_swatch,
    )

    kind = spec.get("kind")
    if kind == "line":
        return lambda sx, sy: _line_swatch(cv, sx, sy, spec["color"], spec["width"], spec.get("dash"))
    if kind == "mixed_double":
        return lambda sx, sy: _mixed_double_swatch(cv, sx, sy, spec.get("color", "#212121"))
    if kind == "double_road":
        return lambda sx, sy: _double_road_swatch(cv, sx, sy, spec.get("color", "#212121"), k=pk)
    if kind == "estatal_cross":
        return lambda sx, sy: _estatal_cross_swatch(cv, sx, sy, spec.get("color", "#CC0000"))
    if kind == "poly":
        return lambda sx, sy: _poly_swatch(
            cv, sx, sy, spec["fill"], spec["stroke"], hatch=bool(spec.get("hatch", False))
        )
    if kind == "point":
        return lambda sx, sy: _point_swatch(cv, sx, sy, spec.get("color"))
    if kind == "plane":
        return lambda sx, sy: _plane_swatch(cv, sx, sy, spec["size"] * pk / 1.3)
    raise ValueError(f"Tipo de muestra desconocido: {kind}")


def draw_symbology_block(
    cv: Any,
    sections: List[Dict[str, Any]],
    *,
    x0: float,
    x1: float,
    y: float,
    t: Dict[str, float],
    default_swatch_w: float,
    section_lead: float,
    pk: float = 1.3,
) -> float:
    """Dibuja SIMBOLOGÍA + subsecciones + filas con líderes; devuelve la nueva y."""
    from cartography_engine.pdf.croquis_panel import _leaders, _section

    sg = t["section_gap"]
    row = t["row"]
    y = _section(cv, x0, y, "SIMBOLOGÍA", t["section"], after=sg * 0.35)
    drawn = False
    for sec in sections:
        rows = [r for r in sec.get("rows") or [] if r.get("visible", True)]
        if not rows:
            continue
        lead = sg * section_lead if drawn else 0.0
        y = _section(cv, x0, y - lead, sec.get("title") or "", t["small"], after=sg)
        drawn = True
        for r in rows:
            sw = float(r.get("swatch_w") or default_swatch_w)
            if r.get("swatch_w_min") is not None:
                sw = max(sw, float(r["swatch_w_min"]))
            y = _leaders(
                cv, x0, y, r.get("label") or "", x1, t["body"], row=row, swatch_w=sw,
                draw_swatch=_swatch_drawer(cv, r.get("swatch") or {}, pk),
            )
    return y
