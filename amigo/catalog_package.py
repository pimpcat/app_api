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
    """Ruta global del nodo (sin paquete de instancia)."""
    try:
        from catalog_global_paths import try_global_catalog_path

        return try_global_catalog_path(domain)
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
    Orden: connection_key explícito → TerritoryResolver(cve_ent|default estatal).
    Con connection_key (JWT Studio) no exige cve_ent en modo nacional.
    """
    from amigo.session_instance import ent_from_connection_key
    from amigo.territory_resolver import TerritoryNotFoundError, TerritoryResolver, normalize_cve_ent

    key = (connection_key or "").strip()
    instancia = ""
    source = "resolver"

    if key:
        # Instancia ya conocida (login admin): no llamar normalize_cve_ent(None).
        ent = "".join(ch for ch in str(cve_ent or "") if ch.isdigit())
        ent = ent.zfill(2)[-2:] if len(ent) >= 2 else ""
        if not ent:
            ent = ent_from_connection_key(key) or ""
        source = "connection_key"
    else:
        ent = normalize_cve_ent(cve_ent)
        try:
            ctx = TerritoryResolver().resolve(ent, None)
            key = (ctx.connection_key or "").strip()
            instancia = (ctx.instancia_clave or "").strip()
            ent = (ctx.cve_ent or ent).strip().zfill(2)[-2:]
            source = "resolver"
        except Exception as exc:
            logger.debug("resolver package: %s", exc)
            raise TerritoryNotFoundError(
                f"Sin paquete de catálogo para cve_ent={ent}: {exc}"
            ) from exc

    if not key:
        raise TerritoryNotFoundError(f"Sin connection_key para cve_ent={ent}")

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
        # Catálogos globales del nodo = los de la impl. Otra entidad sin paquete no los hereda.
        try:
            impl_ent = normalize_cve_ent(None)
        except Exception:
            impl_ent = ""
        if ent and impl_ent and ent != str(impl_ent).zfill(2)[-2:]:
            raise TerritoryNotFoundError(
                f"PACKAGE_MISSING: la instancia {key} (cve_ent={ent}) no tiene paquete de "
                "catálogos; repare el alta (Nodo → Kit Base) en lugar de usar los de la impl."
            )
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
