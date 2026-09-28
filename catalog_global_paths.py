"""Rutas globales de catálogos (sin sesión AMIGO) — evita imports circulares."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple

from config_io import catalog_candidate_paths, resolve_config_path

# domain -> (env, folder, filename, levels_to_repo)
_DOMAIN_SPECS: dict[str, Tuple[str, str, str, int]] = {
    "indicators": ("INDICATORS_CATALOG_PATH", "indicators", "catalog.json", 1),
    "visor": ("VISOR_CATALOG_PATH", "visor", "catalog.json", 1),
    "visor_analysis": (
        "VISOR_ANALYSIS_CATALOG_PATH",
        "visor",
        "analysis_catalog.json",
        1,
    ),
    "geography": ("GEOGRAPHY_CATALOG_PATH", "geography", "catalog.json", 1),
    "inv": ("INV_CATALOG_PATH", "inv", "catalog.json", 2),
    "explorer": ("EXPLORER_CATALOG_PATH", "explorer", "catalog.json", 1),
}

_REPO_ANCHOR = Path(__file__).resolve().parent


def global_catalog_path(domain: str) -> Path:
    spec = _DOMAIN_SPECS.get(domain)
    if not spec:
        raise ValueError(f"Dominio de catálogo desconocido: {domain!r}")
    env_name, folder, filename, levels = spec
    paths = catalog_candidate_paths(
        env_name,
        folder,
        filename=filename,
        module_file=_REPO_ANCHOR,
        levels_to_repo=levels,
    )
    # Indicators: copia servida al frontend (legacy).
    if domain == "indicators":
        paths.append(
            _REPO_ANCHOR.parent
            / "htdocs"
            / "atlas_gro"
            / "config"
            / "indicators"
            / filename
        )
    return resolve_config_path(paths, label=f"catalog.json de {domain}")


def try_global_catalog_path(domain: str) -> Optional[Path]:
    try:
        return global_catalog_path(domain)
    except FileNotFoundError:
        return None
