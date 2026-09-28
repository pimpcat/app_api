"""Composición interna de la tira informativa (P7c).

Defaults = hardcodes históricos de pdf/strip.py — sin claves en JSON el PDF no cambia.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

# Pesos relativos de las 5 columnas de contenido (tras título + georreferencia).
# Suma canónica 1.00 (0.17+0.12+0.18+0.26+0.27).
DEFAULT_STRIP_COLUMN_WEIGHTS: dict[str, float] = {
    "limites": 0.17,
    "claves": 0.12,
    "servicios": 0.18,
    "indice": 0.26,
    "advertencia": 0.27,
}

STRIP_COLUMN_KEYS: tuple[str, ...] = tuple(DEFAULT_STRIP_COLUMN_WEIGHTS.keys())

# Logo: tope de ancho sobre usable_w; alto relativo a la caja de tira.
DEFAULT_LOGO_MAX_FRAC = 0.28
DEFAULT_LOGO_HEIGHT_FRAC = 0.96
DEFAULT_GAP_TABS = 2.0


@dataclass(frozen=True)
class StripComposeSpec:
    logo_max_frac: float = DEFAULT_LOGO_MAX_FRAC
    logo_height_frac: float = DEFAULT_LOGO_HEIGHT_FRAC
    gap_tabs: float = DEFAULT_GAP_TABS
    w_limites: float = 0.17
    w_claves: float = 0.12
    w_servicios: float = 0.18
    w_indice: float = 0.26
    w_advertencia: float = 0.27
    # P14: columna LÍMITES saneada (``layout.strip.simbologia``); None = fábrica.
    simbologia: Optional[dict] = field(default=None, compare=False, hash=False)

    def content_weights(self) -> tuple[float, float, float, float, float]:
        return (
            self.w_limites,
            self.w_claves,
            self.w_servicios,
            self.w_indice,
            self.w_advertencia,
        )

    def normalized_content_fracs(self) -> tuple[float, float, float, float, float]:
        weights = self.content_weights()
        total = sum(weights) or 1.0
        return tuple(w / total for w in weights)  # type: ignore[return-value]

    def content_col_widths(self, content_w: float) -> list[float]:
        return [float(content_w) * f for f in self.normalized_content_fracs()]

    def to_template_dict(self) -> dict[str, Any]:
        """Fragmento anidable en layout.strip (solo lo editable en Studio)."""
        return {
            "logo_max_frac": self.logo_max_frac,
            "logo_height_frac": self.logo_height_frac,
            "gap_tabs": self.gap_tabs,
            "columns": {
                "limites": self.w_limites,
                "claves": self.w_claves,
                "servicios": self.w_servicios,
                "indice": self.w_indice,
                "advertencia": self.w_advertencia,
            },
        }


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_strip_compose(strip_raw: Optional[Mapping[str, Any]] = None) -> StripComposeSpec:
    """Lee layout.strip → StripComposeSpec. Ausencia de claves = defaults canónicos."""
    raw = strip_raw if isinstance(strip_raw, Mapping) else {}
    cols_raw = raw.get("columns")
    cols: Mapping[str, Any] = cols_raw if isinstance(cols_raw, Mapping) else {}

    def col(key: str) -> float:
        if key in cols and cols.get(key) is not None:
            return max(0.01, _as_float(cols.get(key), DEFAULT_STRIP_COLUMN_WEIGHTS[key]))
        # aliases planos en strip (opcional)
        flat = f"w_{key}"
        if flat in raw and raw.get(flat) is not None:
            return max(0.01, _as_float(raw.get(flat), DEFAULT_STRIP_COLUMN_WEIGHTS[key]))
        return DEFAULT_STRIP_COLUMN_WEIGHTS[key]

    logo_max = _as_float(raw.get("logo_max_frac"), DEFAULT_LOGO_MAX_FRAC)
    logo_h = _as_float(raw.get("logo_height_frac"), DEFAULT_LOGO_HEIGHT_FRAC)
    gap_tabs = _as_float(raw.get("gap_tabs"), DEFAULT_GAP_TABS)

    # Clamps suaves (el schema valida rangos más estrictos en Studio)
    logo_max = min(0.45, max(0.10, logo_max))
    logo_h = min(1.0, max(0.70, logo_h))
    gap_tabs = min(4.0, max(0.0, gap_tabs))

    from cartography_engine.pdf.strip_symbology import sanitize_strip_limits

    return StripComposeSpec(
        simbologia=sanitize_strip_limits(raw.get("simbologia")),
        logo_max_frac=logo_max,
        logo_height_frac=logo_h,
        gap_tabs=gap_tabs,
        w_limites=col("limites"),
        w_claves=col("claves"),
        w_servicios=col("servicios"),
        w_indice=col("indice"),
        w_advertencia=col("advertencia"),
    )
