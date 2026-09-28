"""Composición del panel lateral croquis / condensado (P8).

Defaults = hardcodes históricos de croquis_panel / condensado_panel.
Sin claves en JSON el PDF no cambia.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Mapping, Optional

PanelKind = Literal["croquis", "condensado", "generic"]

# Hueco máximo entre bloques (equal_gap cap)
_DEFAULTS: dict[str, dict[str, float]] = {
    "croquis": {
        "gap_max": 56.0,
        "bottom_lift_min": 48.0,
        "bottom_lift_pad_mult": 3.5,
        "index_h_frac": 0.12,
        "index_h_ratio_w": 0.88,
        "index_h_max": 220.0,
        "index_h_min": 140.0,
        "type_scale": 1.0,
        "warn_floor_pad": 16.0,
    },
    "condensado": {
        "gap_max": 64.0,
        "bottom_lift_min": 56.0,
        "bottom_lift_pad_mult": 3.2,
        "index_h_frac": 0.13,
        "index_h_ratio_w": 0.92,
        "index_h_max": 260.0,
        "index_h_min": 160.0,
        "type_scale": 1.0,
        "warn_floor_pad": 18.0,
    },
}

PANEL_BLOCK_KEYS = (
    "simbologia",
    "claves",
    "identificacion",
    "indice",
    "referencia",
)


@dataclass(frozen=True)
class PanelComposeSpec:
    kind: str = "croquis"
    gap_max: float = 56.0
    bottom_lift_min: float = 48.0
    bottom_lift_pad_mult: float = 3.5
    index_h_frac: float = 0.12
    index_h_ratio_w: float = 0.88
    index_h_max: float = 220.0
    index_h_min: float = 140.0
    type_scale: float = 1.0
    warn_floor_pad: float = 16.0
    show_simbologia: bool = True
    show_claves: bool = True
    show_identificacion: bool = True
    show_indice: bool = True
    show_referencia: bool = True
    # layout.panel.simbologia saneada; None = simbología de fábrica del panel.
    symbology: Optional[list] = field(default=None, compare=False, hash=False)

    def enabled_blocks(self) -> tuple[str, ...]:
        flags = (
            ("simbologia", self.show_simbologia),
            ("claves", self.show_claves),
            ("identificacion", self.show_identificacion),
            ("indice", self.show_indice),
            ("referencia", self.show_referencia),
        )
        return tuple(k for k, on in flags if on)

    def to_template_dict(self) -> dict[str, Any]:
        return {
            "gap_max": self.gap_max,
            "bottom_lift_min": self.bottom_lift_min,
            "bottom_lift_pad_mult": self.bottom_lift_pad_mult,
            "index_h_frac": self.index_h_frac,
            "index_h_ratio_w": self.index_h_ratio_w,
            "index_h_max": self.index_h_max,
            "index_h_min": self.index_h_min,
            "type_scale": self.type_scale,
            "warn_floor_pad": self.warn_floor_pad,
            "blocks": {
                "simbologia": self.show_simbologia,
                "claves": self.show_claves,
                "identificacion": self.show_identificacion,
                "indice": self.show_indice,
                "referencia": self.show_referencia,
            },
        }


def infer_panel_kind(
    *,
    preset: Optional[str] = None,
    product: Optional[str] = None,
    template_id: Optional[str] = None,
) -> PanelKind:
    blob = " ".join(
        str(x or "").lower()
        for x in (preset, product, template_id)
    )
    if "condensado" in blob:
        return "condensado"
    if "croquis" in blob or "grosig_croquis" in blob:
        return "croquis"
    return "generic"


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in ("1", "true", "yes", "on", "si", "sí"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    return default


def parse_panel_compose(
    panel_raw: Optional[Mapping[str, Any]] = None,
    *,
    kind: PanelKind = "croquis",
) -> PanelComposeSpec:
    """Lee layout.panel → PanelComposeSpec. Ausencia = defaults del producto."""
    base_kind: PanelKind = kind if kind in _DEFAULTS else "croquis"
    defaults = _DEFAULTS[base_kind]
    raw = panel_raw if isinstance(panel_raw, Mapping) else {}
    blocks_raw = raw.get("blocks") if isinstance(raw.get("blocks"), Mapping) else {}

    def f(key: str, lo: float, hi: float) -> float:
        v = _as_float(raw.get(key), defaults[key])
        return min(hi, max(lo, v))

    def blk(key: str) -> bool:
        if key in blocks_raw:
            return _as_bool(blocks_raw.get(key), True)
        flat = f"show_{key}"
        if flat in raw:
            return _as_bool(raw.get(flat), True)
        return True

    from cartography_engine.pdf.panel_symbology import sanitize_panel_symbology

    return PanelComposeSpec(
        kind=base_kind,
        gap_max=f("gap_max", 0.0, 120.0),
        bottom_lift_min=f("bottom_lift_min", 0.0, 200.0),
        bottom_lift_pad_mult=f("bottom_lift_pad_mult", 0.0, 10.0),
        index_h_frac=f("index_h_frac", 0.05, 0.40),
        index_h_ratio_w=f("index_h_ratio_w", 0.40, 1.20),
        index_h_max=f("index_h_max", 40.0, 600.0),
        index_h_min=f("index_h_min", 20.0, 400.0),
        type_scale=f("type_scale", 0.70, 1.40),
        warn_floor_pad=f("warn_floor_pad", 0.0, 80.0),
        show_simbologia=blk("simbologia"),
        show_claves=blk("claves"),
        show_identificacion=blk("identificacion"),
        show_indice=blk("indice"),
        show_referencia=blk("referencia"),
        symbology=sanitize_panel_symbology(raw.get("simbologia")),
    )
