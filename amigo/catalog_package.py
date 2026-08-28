"""Paquete de catálogos de presentación por instancia AMIGO-NN (P4).

CORE = contratos; el paquete = qué se publica (menú, capas, geography, INV, explorer).
Theme permanece global del nodo (no por entidad) en esta slice.

Transición: mientras solo exista GRO, el kit en disco = paquete ``amigo_12_gro``.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("amigo.catalog_package")

# Dominios autónomos por instancia (theme excluido a propósito).
PACKAGE_DOMAINS = (
    "indicators",
    "visor",
    "visor_analysis",
    "geography",
    "inv",
    "explorer",
)


@dataclass(frozen=True)
class CatalogPackage:
    package_id: str
    connection_key: str
    cve_ent: str
    instancia_clave: str
    version: int = 1
    # domain -> ruta absoluta a catalog.json (o None = resolver global del loader)
    paths: dict[str, Optional[Path]] = field(default_factory=dict)
    source: str = "registry"  # registry | manifest | fallback

    def public_dict(self) -> dict[str, Any]:
        return {
            "package_id": self.package_id,
            "connection_key": self.connection_key,
            "cve_ent": self.cve_ent,
            "instancia_clave": self.instancia_clave,
            "version": self.version,
            "domains": list(PACKAGE_DOMAINS),
            "theme_scope": "node_global",
            "source": self.source,
            "paths_resolved": {
                d: (str(p) if p else "global_default")
                for d, p in self.paths.items()
            },
        }

    def path_for(self, domain: str) -> Optional[Path]:
        return self.paths.get(domain)


def _packages_root() -> Path:
    env = (os.getenv("AMIGO_CATALOG_PACKAGE_ROOT") or "").strip()
    if env:
        return Path(env)
    here = Path(__file__).resolve().parents[2]  # Stack_Martin
    return here / "config" / "packages"


def _global_domain_path(domain: str) -> Optional[Path]:
    """Delega al resolver canónico de cada loader (sin romper comportamiento)."""
    try:
        if domain == "indicators":
            from indicators_catalog_loader import indicators_catalog_path

            return Path(indicators_catalog_path())
        if domain == "visor":
            from visor_catalog_loader import catalog_path as visor_catalog_path

            return Path(visor_catalog_path())
        if domain == "visor_analysis":
            from visor_analysis_loader import analysis_catalog_path

            return Path(analysis_catalog_path())
        if domain == "geography":
            from geography_context.catalog_loader import geography_catalog_path

            return Path(geography_catalog_path())
        if domain == "inv":
            from inv_engine.catalog_loader import inv_catalog_path

            return Path(inv_catalog_path())
        if domain == "explorer":
            from explorer_catalog_loader import explorer_catalog_path

            return Path(explorer_catalog_path())
    except Exception as exc:
        logger.debug("global path %s: %s", domain, exc)
    return None


def _read_manifest(package_id: str) -> Optional[dict[str, Any]]:
    path = _packages_root() / package_id / "manifest.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.warning("manifest %s ilegible: %s", path, exc)
        return None


def _paths_from_manifest(manifest: dict[str, Any], package_dir: Path) -> dict[str, Optional[Path]]:
    out: dict[str, Optional[Path]] = {}
    domains = manifest.get("domains") or {}
    for domain in PACKAGE_DOMAINS:
        spec = domains.get(domain, "global")
        if spec in (None, "", "global", "global_default"):
            out[domain] = _global_domain_path(domain)
            continue
        rel = Path(str(spec))
        cand = rel if rel.is_absolute() else (package_dir / rel)
        out[domain] = cand if cand.is_file() else _global_domain_path(domain)
    return out


def resolve_package(
    *,
    connection_key: Optional[str] = None,
    cve_ent: Optional[str] = None,
) -> CatalogPackage:
    """
    Resuelve paquete de presentación.
    Orden: connection_key explícito → TerritoryResolver(cve_ent|default) → amigo_12_gro.
    """
    from amigo.settings import get_amigo_settings

    settings = get_amigo_settings()
    key = (connection_key or "").strip()
    ent = (cve_ent or settings.get("default_ent") or "12").strip().zfill(2)[-2:]
    instancia = "GRO"
    source = "fallback"

    if not key:
        try:
            from amigo.territory_resolver import TerritoryResolver

            ctx = TerritoryResolver().resolve(ent, None)
            key = (ctx.connection_key or "").strip()
            instancia = (ctx.instancia_clave or instancia).strip() or instancia
            ent = (ctx.cve_ent or ent).strip().zfill(2)[-2:]
            source = "resolver"
        except Exception as exc:
            logger.debug("resolver package: %s", exc)
            key = "amigo_12_gro"
            source = "fallback"

    if not key:
        key = "amigo_12_gro"

    package_id = key
    manifest = _read_manifest(package_id)
    if manifest:
        package_id = str(manifest.get("package_id") or package_id)
        ent = str(manifest.get("cve_ent") or ent).zfill(2)[-2:]
        instancia = str(manifest.get("instancia_clave") or instancia)
        key = str(manifest.get("connection_key") or key)
        version = int(manifest.get("version") or 1)
        paths = _paths_from_manifest(manifest, _packages_root() / package_id)
        source = "manifest"
    else:
        version = 1
        paths = {d: _global_domain_path(d) for d in PACKAGE_DOMAINS}
        if source == "fallback":
            source = "registry_global"

    return CatalogPackage(
        package_id=package_id,
        connection_key=key,
        cve_ent=ent,
        instancia_clave=instancia,
        version=version,
        paths=paths,
        source=source,
    )


def catalog_path_for(
    domain: str,
    *,
    connection_key: Optional[str] = None,
    cve_ent: Optional[str] = None,
) -> Optional[Path]:
    """Ruta de catalog.json para un dominio del paquete resuelto."""
    pkg = resolve_package(connection_key=connection_key, cve_ent=cve_ent)
    return pkg.path_for(domain)
