"""Resolución de catálogos por instancia (JWT / cve_ent) con fallback global."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from catalog_global_paths import global_catalog_path


def _package_for_request(*, cve_ent: Optional[str] = None):
    from amigo.catalog_package import resolve_package
    from amigo.session_instance import get_instance_key

    # cve_ent explícito (visor/dashboard) gana sobre JWT admin: el territorio
    # activo en UI define qué catálogo P4 mostrar, no la instancia del login Studio.
    ent = (cve_ent or "").strip()
    if ent:
        return resolve_package(cve_ent=ent)
    key = get_instance_key()
    if key:
        return resolve_package(connection_key=key)
    return None


def resolve_catalog_path(domain: str, *, cve_ent: Optional[str] = None) -> Path:
    """Ruta efectiva de catalog.json para un dominio."""
    pkg = _package_for_request(cve_ent=cve_ent)
    if pkg:
        p = pkg.path_for(domain)
        if p and p.is_file():
            return Path(p)
    return global_catalog_path(domain)


def package_meta_for_request(*, cve_ent: Optional[str] = None) -> Optional[dict[str, Any]]:
    pkg = _package_for_request(cve_ent=cve_ent)
    if not pkg:
        return None
    return {
        "package_id": pkg.package_id,
        "connection_key": pkg.connection_key,
        "cve_ent": pkg.cve_ent,
        "instancia_clave": pkg.instancia_clave,
        "source": pkg.source,
    }
