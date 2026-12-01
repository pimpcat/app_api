"""Flags de encendido del SVTI (vigencia). Default: apagado operativo."""

from __future__ import annotations

import os


def env_bool(name: str, default: bool = False) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def vigencia_enabled() -> bool:
    """
    Master switch del módulo SVTI (rutas + registro en apply).

    Default False: el tubo Marco/INEGI watcher no depende de vigencia.
    Active con VIGENCIA_ENABLED=true solo si Informática lo usa de nuevo.
    """
    return env_bool("VIGENCIA_ENABLED", False)


def vigencia_health_enabled() -> bool:
    """Incluir bloque vigencia en health admin / Resumen. Requiere VIGENCIA_ENABLED."""
    return vigencia_enabled() and env_bool("VIGENCIA_HEALTH_ENABLED", False)
