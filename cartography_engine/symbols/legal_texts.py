"""Textos legales del Cartography Engine (advertencias, fechas).

``ADVERTENCIA_TEXT`` y ``FECHA_ACTUALIZACION_DEFAULT`` permanecen como **fallback**
para stacks antiguos / Installer. En runtime se prefieren los valores de
``branding.json`` (Cartography Studio).
"""

from __future__ import annotations

ADVERTENCIA_TEXT = (
    "LA INFORMACIÓN CARTOGRÁFICA FUE ELABORADA A PARTIR DEL MARCO "
    "GEOSTADÍSTICO NACIONAL ÚNICO, IMPLEMENTADO POR EL INEGI. LOS LÍMITES DE LAS "
    "ÁREAS GEOESTADÍSTICAS (AGEE, AGEM Y AGEB) SE BASAN EN RASGOS FÍSICOS DEL "
    "TERRENO Y, EN SU CASO, EN LINDEROS POLÍTICO-ADMINISTRATIVOS. NO CONSTITUYEN "
    "DEFINICIÓN OFICIAL DE LÍMITES ESTATALES, MUNICIPALES O PROPIEDAD PRIVADA. "
    "FECHA DE ACTUALIZACIÓN: DICIEMBRE DEL 2024."
)

FECHA_ACTUALIZACION_DEFAULT = "DICIEMBRE DEL 2024"


def resolve_advertencia() -> str:
    """Texto de advertencia: branding.json → fallback ``ADVERTENCIA_TEXT``."""
    try:
        from cartography_engine.branding import get_branding

        raw = get_branding().get("advertencia")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    except Exception:
        pass
    return ADVERTENCIA_TEXT


def resolve_fecha_actualizacion() -> str:
    """Fecha de actualización: branding.json → fallback."""
    try:
        from cartography_engine.branding import get_branding

        raw = get_branding().get("fecha_actualizacion")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    except Exception:
        pass
    return FECHA_ACTUALIZACION_DEFAULT
