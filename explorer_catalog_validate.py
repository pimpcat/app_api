"""Validación del catálogo Explorer Studio (estilos mínimos del Explorador)."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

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


HOME_VIEW_MODES = ("auto", "fixed")


def _bbox(value: Any, *, label: str) -> Optional[List[float]]:
    if value in (None, "", []):
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError(f"{label}: se esperan 4 números (oeste, sur, este, norte)")
    try:
        w, s, e, n = (float(v) for v in value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}: solo números") from exc
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError(f"{label}: fuera de rango (oeste < este, sur < norte, en grados)")
    return [round(w, 6), round(s, 6), round(e, 6), round(n, 6)]


def _home_view(value: Any) -> Dict[str, Any]:
    """Vista inicial del mapa: «auto» (calculada al abrir) o «fixed» (recuadro guardado)."""
    raw = value if isinstance(value, dict) else {}
    mode = str(raw.get("mode") or "auto").strip().lower()
    if mode not in HOME_VIEW_MODES:
        raise ValueError("home_view.mode debe ser auto o fixed")
    out: Dict[str, Any] = {
        "mode": mode,
        "entidad": _bbox(raw.get("entidad"), label="home_view.entidad"),
        "pais": _bbox(raw.get("pais"), label="home_view.pais"),
    }
    ent = re.sub(r"\D", "", str(raw.get("entidad_cve") or ""))
    out["entidad_cve"] = ent.zfill(2)[-2:] if ent else ""
    if mode == "fixed" and not (out["entidad"] or out["pais"]):
        out["mode"] = "auto"
    return out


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
    out["home_view"] = _home_view(data.get("home_view"))
    if data.get("description"):
        out["description"] = str(data["description"])
    elif defaults.get("description"):
        out["description"] = defaults["description"]
    return out
