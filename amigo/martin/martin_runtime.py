"""URLs y helpers de runtime para Martin temático vs basemap."""

from __future__ import annotations

import os


def martin_thematic_base_url() -> str:
    raw = (os.getenv("MARTIN_THEMATIC_URL") or os.getenv("MARTIN_URL") or "").strip()
    if raw:
        return raw.rstrip("/")
    # Compat: servicio monolítico legacy `martin`
    legacy = (os.getenv("MARTIN_LEGACY_URL") or "http://martin_thematic:3000").strip()
    return legacy.rstrip("/")


def martin_basemap_base_url() -> str:
    raw = (os.getenv("MARTIN_BASEMAP_URL") or "").strip()
    if raw:
        return raw.rstrip("/")
    return "http://martin_basemap:3000"


def martin_catalog_url() -> str:
    explicit = (os.getenv("MARTIN_CATALOG_URL") or "").strip()
    if explicit:
        return explicit
    return f"{martin_thematic_base_url()}/catalog"


def martin_tiles_base_url() -> str:
    """Base HTTP para smoke MVT (sin prefijo /tiles del proxy nginx)."""
    raw = (os.getenv("MARTIN_TILES_URL") or "").strip()
    if raw:
        return raw.rstrip("/")
    return f"{martin_thematic_base_url()}/tiles"
