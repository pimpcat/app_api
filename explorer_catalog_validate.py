"""Validación del catálogo Explorer Studio (estilos mínimos del Explorador)."""

from __future__ import annotations

import re
from typing import Any, Dict

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

DEFAULT_EXPLORER_CATALOG: Dict[str, Any] = {
    "version": 1,
    "description": "Estilos visuales mínimos del Explorador Municipal",
    "estado": {"line_color": "#0f172a", "line_width": 2.4},
    "municipios": {"line_color": "#475569", "line_width": 1.25},
    "municipio_seleccionado": {
        "fill_color": "#008b8b",
        "fill_opacity": 0.42,
    },
}


def _hex(value: Any, *, label: str) -> str:
    s = str(value or "").strip()
    if not _HEX_RE.match(s):
        raise ValueError(f"{label} debe ser color hex #RRGGBB")
    return s.lower()


def _width(value: Any, *, label: str) -> float:
    try:
        w = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} inválido") from exc
    if w < 0.5 or w > 12:
        raise ValueError(f"{label} debe estar entre 0.5 y 12")
    return round(w, 3)


def _opacity(value: Any, *, label: str) -> float:
    try:
        o = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} inválido") from exc
    if o < 0 or o > 1:
        raise ValueError(f"{label} debe estar entre 0 y 1")
    return round(o, 3)


def validate_explorer_catalog(data: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("El catálogo debe ser un objeto JSON")
    try:
        version = int(data.get("version", 1))
    except (TypeError, ValueError) as exc:
        raise ValueError("version inválida") from exc

    estado_in = data.get("estado") if isinstance(data.get("estado"), dict) else {}
    mun_in = data.get("municipios") if isinstance(data.get("municipios"), dict) else {}
    sel_in = (
        data.get("municipio_seleccionado")
        if isinstance(data.get("municipio_seleccionado"), dict)
        else {}
    )
    defaults = DEFAULT_EXPLORER_CATALOG

    out: Dict[str, Any] = {
        "version": version,
        "estado": {
            "line_color": _hex(
                estado_in.get("line_color", defaults["estado"]["line_color"]),
                label="estado.line_color",
            ),
            "line_width": _width(
                estado_in.get("line_width", defaults["estado"]["line_width"]),
                label="estado.line_width",
            ),
        },
        "municipios": {
            "line_color": _hex(
                mun_in.get("line_color", defaults["municipios"]["line_color"]),
                label="municipios.line_color",
            ),
            "line_width": _width(
                mun_in.get("line_width", defaults["municipios"]["line_width"]),
                label="municipios.line_width",
            ),
        },
        "municipio_seleccionado": {
            "fill_color": _hex(
                sel_in.get(
                    "fill_color",
                    defaults["municipio_seleccionado"]["fill_color"],
                ),
                label="municipio_seleccionado.fill_color",
            ),
            "fill_opacity": _opacity(
                sel_in.get(
                    "fill_opacity",
                    defaults["municipio_seleccionado"]["fill_opacity"],
                ),
                label="municipio_seleccionado.fill_opacity",
            ),
        },
    }
    if data.get("description"):
        out["description"] = str(data["description"])
    elif defaults.get("description"):
        out["description"] = defaults["description"]
    return out
