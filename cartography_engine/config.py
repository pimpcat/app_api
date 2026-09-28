"""Configuración del Cartography Engine (flag + rutas + CRS)."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path


from config import env_flag


PACKAGE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = PACKAGE_DIR / "templates"
# Copia canónica (fábrica) — publish NUNCA escribe aquí
FACTORY_TEMPLATES_DIR = PACKAGE_DIR / "factory_templates"
ASSETS_DIR = PACKAGE_DIR / "assets"
# Drafts / versiones (P2). Active sigue en templates/*.json
PRODUCT_STORE_DIR = PACKAGE_DIR / "store" / "products"

# Guerrero → UTM zona 14N (métrico) para escalas cartográficas.
DEFAULT_MAP_CRS = "EPSG:32614"
DEFAULT_SOURCE_CRS = "EPSG:4326"


@lru_cache
def get_cartography_settings() -> dict:
    branding_raw = os.getenv("CARTOGRAPHY_BRANDING_FILE", "").strip()
    return {
        "enabled": env_flag("CARTOGRAPHY_ENGINE_ENABLED", False),
        "templates_dir": Path(
            os.getenv("CARTOGRAPHY_TEMPLATES_DIR", str(TEMPLATES_DIR))
        ).resolve(),
        "factory_templates_dir": Path(
            os.getenv("CARTOGRAPHY_FACTORY_TEMPLATES_DIR", str(FACTORY_TEMPLATES_DIR))
        ).resolve(),
        "assets_dir": Path(
            os.getenv("CARTOGRAPHY_ASSETS_DIR", str(ASSETS_DIR))
        ).resolve(),
        # Opcional: ruta absoluta a branding.json (si vacío → assets/branding.json)
        "branding_file": Path(branding_raw).resolve() if branding_raw else None,
        "product_store_dir": Path(
            os.getenv("CARTOGRAPHY_PRODUCT_STORE_DIR", str(PRODUCT_STORE_DIR))
        ).resolve(),
        "instance_overrides_file": Path(
            os.getenv(
                "CARTOGRAPHY_INSTANCE_OVERRIDES_FILE",
                str(PACKAGE_DIR / "store" / "instance_overrides.json"),
            )
        ).resolve(),
        "managed_datasources_file": Path(
            os.getenv(
                "CARTOGRAPHY_MANAGED_DATASOURCES_FILE",
                str(PACKAGE_DIR / "store" / "datasources_managed.json"),
            )
        ).resolve(),
        "map_crs": os.getenv("CARTOGRAPHY_MAP_CRS", DEFAULT_MAP_CRS).strip()
        or DEFAULT_MAP_CRS,
        "source_crs": os.getenv("CARTOGRAPHY_SOURCE_CRS", DEFAULT_SOURCE_CRS).strip()
        or DEFAULT_SOURCE_CRS,
    }


def is_cartography_enabled() -> bool:
    return bool(get_cartography_settings()["enabled"])
