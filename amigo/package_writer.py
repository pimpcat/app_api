"""Escritura idempotente del paquete P4 (catálogos vacíos por instancia)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from amigo.package_templates import DOMAIN_WRITERS

logger = logging.getLogger("amigo.package_writer")


def packages_root() -> Path:
    raw = os.getenv("AMIGO_CATALOG_PACKAGE_ROOT") or ""
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[2] / "config" / "packages"


def package_uses_global_domains(connection_key: str) -> bool:
    manifest_path = packages_root() / connection_key / "manifest.json"
    if not manifest_path.is_file():
        return True
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return True
    domains = data.get("domains") or {}
    if not domains:
        return True
    return any(
        str(v).strip().lower() in ("", "global", "global_default")
        for v in domains.values()
    )


def write_instance_package(
    ident: dict[str, str],
    *,
    overwrite_manifest: bool = True,
    overwrite_catalogs: bool = False,
) -> dict[str, Any]:
    """
    Crea o actualiza el paquete de presentación de una instancia.

    Por defecto escribe manifest + catálogos que falten (no pisa catálogos existentes).
    """
    connection_key = ident["connection_key"]
    cve_ent = str(ident["cve_ent"]).zfill(2)[-2:]
    clave = ident.get("clave") or ident.get("instancia_clave") or connection_key
    dest = packages_root() / connection_key
    dest.mkdir(parents=True, exist_ok=True)

    domain_paths: dict[str, str] = {}
    written: list[str] = []
    skipped: list[str] = []

    for domain, (rel_path, factory) in DOMAIN_WRITERS.items():
        rel = Path(rel_path)
        full = dest / rel
        domain_paths[domain] = str(rel).replace("\\", "/")
        if full.is_file() and not overwrite_catalogs:
            skipped.append(domain)
            continue
        full.parent.mkdir(parents=True, exist_ok=True)
        payload = factory(clave, cve_ent)
        full.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        written.append(domain)

    manifest_path = dest / "manifest.json"
    if overwrite_manifest or not manifest_path.is_file():
        manifest = {
            "package_id": connection_key,
            "connection_key": connection_key,
            "cve_ent": cve_ent,
            "instancia_clave": clave,
            "version": 1,
            "contract": "presentation_catalogs_v1",
            "notes": (
                f"Paquete propio {clave}: catálogos vacíos al provisionar. "
                "No hereda capas de Guerrero."
            ),
            "domains": domain_paths,
            "theme_scope": "node_global",
        }
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return {
        "package_dir": str(dest),
        "connection_key": connection_key,
        "cve_ent": cve_ent,
        "instancia_clave": clave,
        "written_domains": written,
        "skipped_domains": skipped,
        "manifest": str(manifest_path),
    }
