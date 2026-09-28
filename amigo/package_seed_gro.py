"""Copia catálogos globales (kit GRO) al paquete P4 de una instancia."""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any, Optional, Sequence

from amigo.package_templates import DOMAIN_WRITERS
from amigo.package_writer import packages_root, write_instance_package
from catalog_global_paths import global_catalog_path

logger = logging.getLogger("amigo.package_seed_gro")

# Dominios copiables desde config/ global del nodo (referencia GRO).
SEED_DOMAINS = tuple(DOMAIN_WRITERS.keys())

DOMAIN_LABELS: dict[str, str] = {
    "visor": "Visor geográfico (capas)",
    "visor_analysis": "Análisis espacial (visor)",
    "geography": "Geography / contexto municipal",
    "indicators": "Indicadores (dashboard)",
    "inv": "Inventario de viviendas (INV)",
    "explorer": "Explorador municipal (estilos)",
}


def _normalize_domains(domains: Optional[Sequence[str]]) -> list[str]:
    if not domains:
        return list(SEED_DOMAINS)
    out: list[str] = []
    for raw in domains:
        key = str(raw or "").strip().lower()
        if key in DOMAIN_WRITERS and key not in out:
            out.append(key)
    if not out:
        raise ValueError("Seleccione al menos un catálogo válido")
    return out


def _ensure_visor_outline_detail_styles(data: dict[str, Any]) -> None:
    """Completa halo/fill_hit y leyenda mínima en capas polygon_outline_detail."""
    layers = data.get("layers")
    if not isinstance(layers, dict):
        return
    for entry in layers.values():
        if not isinstance(entry, dict):
            continue
        preset = str(entry.get("style_preset") or "").strip()
        if preset != "polygon_outline_detail":
            continue
        style = entry.get("style") if isinstance(entry.get("style"), dict) else {}
        color = str(
            style.get("color") or style.get("halo_color") or style.get("fill_hit_color") or ""
        ).strip()
        if not color:
            continue
        style = dict(style)
        style.setdefault("color", color)
        style.setdefault("halo_color", color)
        style.setdefault("fill_hit_color", color)
        entry["style"] = style
        legend = entry.get("legend")
        if not isinstance(legend, dict) or not legend.get("items"):
            entry["legend"] = {
                "items": [
                    {
                        "kind": "line",
                        "color": color,
                        "label": str(entry.get("label") or "Límite"),
                    }
                ]
            }


def _patch_catalog(domain: str, data: dict[str, Any], *, cve_ent: str, clave: str) -> dict[str, Any]:
    out = copy.deepcopy(data)
    ent = str(cve_ent).zfill(2)[-2:]
    meta = {
        "seed": "gro_kit",
        "seed_source": "global_node",
        "instancia_clave": clave,
        "cve_ent": ent,
        "empty": False,
    }
    if domain == "geography":
        defaults = out.setdefault("defaults", {})
        defaults["ent_value"] = ent
        menu = out.setdefault("menu", {})
        if isinstance(menu, dict):
            menu["subtitle"] = f"{clave} · contexto municipal (kit base)"
        out["description"] = (
            f"Geography Context — {clave} (kit base). "
            f"Textos en geo.c_contexto filtrados por ent={ent}."
        )
    elif domain == "visor":
        out["description"] = (
            f"Catálogo visor — {clave} (kit base). "
            "Capas declaradas; los datos aparecen al cargar geometrías en la instancia."
        )
        _ensure_visor_outline_detail_styles(out)
    elif domain == "indicators":
        out["description"] = (
            f"Indicadores — {clave} (kit base). "
            "Plantillas listas; valores al refrescar tab_municipal / tab_nacional."
        )
    out["package_meta"] = meta
    return out


def _invalidate_catalog_caches() -> None:
    try:
        from visor_catalog_loader import invalidate_visor_catalog_cache

        invalidate_visor_catalog_cache()
    except Exception as exc:
        logger.debug("visor cache: %s", exc)
    try:
        from visor_analysis_loader import invalidate_analysis_catalog_cache

        invalidate_analysis_catalog_cache()
    except Exception as exc:
        logger.debug("analysis cache: %s", exc)
    try:
        from indicators_catalog_loader import invalidate_indicators_catalog_cache

        invalidate_indicators_catalog_cache()
    except Exception as exc:
        logger.debug("indicators cache: %s", exc)
    try:
        from geography_context.catalog_loader import invalidate_geography_catalog_cache

        invalidate_geography_catalog_cache()
    except Exception as exc:
        logger.debug("geography cache: %s", exc)
    try:
        from inv_engine.catalog_loader import invalidate_inv_catalog_cache

        invalidate_inv_catalog_cache()
    except Exception as exc:
        logger.debug("inv cache: %s", exc)
    try:
        from explorer_catalog_loader import invalidate_explorer_catalog_cache

        invalidate_explorer_catalog_cache()
    except Exception as exc:
        logger.debug("explorer cache: %s", exc)


def _domain_catalog_path(dest: Path, domain: str) -> Path:
    rel_path, _factory = DOMAIN_WRITERS[domain]
    return dest / rel_path


def _read_domain_meta(path: Path, domain: str) -> dict[str, Any]:
    if not path.is_file():
        return {"state": "missing", "seed": None, "empty": True}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"state": "invalid", "seed": None, "empty": True}
    meta = data.get("package_meta") if isinstance(data.get("package_meta"), dict) else {}
    seed = meta.get("seed")
    empty_flag = bool(meta.get("empty"))
    if seed == "gro_kit":
        return {"state": "gro_kit", "seed": seed, "empty": False}
    if empty_flag:
        return {"state": "empty", "seed": None, "empty": True}
    if domain_has_content(data, domain):
        return {"state": "custom", "seed": seed, "empty": False}
    return {"state": "empty", "seed": None, "empty": True}


def domain_has_content(data: dict[str, Any], domain: str) -> bool:
    """Heurística: ¿el catálogo tiene definiciones publicadas?"""
    if domain == "visor":
        return bool(data.get("layers"))
    if domain == "visor_analysis":
        return bool(data.get("layers"))
    if domain == "geography":
        tabs = data.get("tabs") or []
        return any(isinstance(t, dict) and t.get("layers") for t in tabs)
    if domain == "indicators":
        return bool(data.get("indicators"))
    if domain == "inv":
        return bool(data.get("indicators") or data.get("groups"))
    if domain == "explorer":
        return bool(data.get("estado") or data.get("municipios"))
    return bool(data)


def package_kit_status(ident: dict[str, str]) -> dict[str, Any]:
    """Estado del kit GRO por dominio (para UI de selección)."""
    connection_key = ident["connection_key"]
    dest = packages_root() / connection_key
    manifest_seed = None
    manifest_path = dest / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest_seed = manifest.get("seed")
        except Exception:
            manifest_seed = None

    domains_out: dict[str, Any] = {}
    for domain in SEED_DOMAINS:
        path = _domain_catalog_path(dest, domain)
        rel_path, _ = DOMAIN_WRITERS[domain]
        info = _read_domain_meta(path, domain)
        domains_out[domain] = {
            "label": DOMAIN_LABELS.get(domain, domain),
            "path": str(rel_path).replace("\\", "/"),
            **info,
        }

    return {
        "connection_key": connection_key,
        "cve_ent": str(ident["cve_ent"]).zfill(2)[-2:],
        "instancia_clave": ident.get("clave") or ident.get("instancia_clave") or "",
        "manifest_seed": manifest_seed,
        "domains": domains_out,
        "domain_options": [
            {"id": d, "label": DOMAIN_LABELS.get(d, d)} for d in SEED_DOMAINS
        ],
    }


def _write_manifest(
    ident: dict[str, str],
    *,
    seed: Optional[str] = None,
    notes: Optional[str] = None,
) -> Path:
    connection_key = ident["connection_key"]
    cve_ent = str(ident["cve_ent"]).zfill(2)[-2:]
    clave = ident.get("clave") or ident.get("instancia_clave") or connection_key
    dest = packages_root() / connection_key
    domain_paths = {
        domain: str(Path(rel).as_posix())
        for domain, (rel, _factory) in DOMAIN_WRITERS.items()
    }
    manifest: dict[str, Any] = {
        "package_id": connection_key,
        "connection_key": connection_key,
        "cve_ent": cve_ent,
        "instancia_clave": clave,
        "version": 1,
        "contract": "presentation_catalogs_v1",
        "domains": domain_paths,
        "theme_scope": "node_global",
    }
    if seed == "gro_kit":
        manifest["seed"] = "gro_kit"
        manifest["notes"] = notes or (
            f"Paquete {clave} sembrado desde kit base (catálogos globales del nodo). "
            "Datos tabulares/espaciales se cargan aparte (Refresh / Visor +)."
        )
    else:
        manifest["notes"] = notes or (
            f"Paquete propio {clave}: catálogos vacíos al provisionar. "
            "No hereda capas de Guerrero."
        )
    manifest_path = dest / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_path


def _manifest_seed_after_ops(dest: Path, cleared: Sequence[str], seeded: Sequence[str]) -> Optional[str]:
    if seeded:
        return "gro_kit"
    any_gro = False
    for domain in SEED_DOMAINS:
        info = _read_domain_meta(_domain_catalog_path(dest, domain), domain)
        if info.get("state") == "gro_kit":
            any_gro = True
            break
    return "gro_kit" if any_gro else None


def seed_package_from_gro(
    ident: dict[str, str],
    *,
    domains: Optional[Sequence[str]] = None,
    overwrite: bool = True,
) -> dict[str, Any]:
    """
    Copia los catálogos canónicos del nodo (GRO) al paquete de la instancia.
    Ajusta ent_value / metadatos; no copia datos PostGIS.
    """
    target_domains = _normalize_domains(domains)
    connection_key = ident["connection_key"]
    cve_ent = str(ident["cve_ent"]).zfill(2)[-2:]
    clave = ident.get("clave") or ident.get("instancia_clave") or connection_key
    dest = packages_root() / connection_key
    dest.mkdir(parents=True, exist_ok=True)

    written: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []

    for domain in target_domains:
        rel_path, _factory = DOMAIN_WRITERS[domain]
        rel = Path(rel_path)
        full = dest / rel
        if full.is_file() and not overwrite:
            skipped.append(domain)
            continue
        try:
            src_path = global_catalog_path(domain)
            raw = json.loads(src_path.read_text(encoding="utf-8"))
            payload = _patch_catalog(domain, raw, cve_ent=cve_ent, clave=clave)
        except Exception as exc:
            errors.append(f"{domain}: {exc}")
            logger.warning("seed %s: %s", domain, exc)
            continue
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        written.append(domain)

    seed_flag = _manifest_seed_after_ops(dest, (), written)
    manifest_path = _write_manifest(ident, seed=seed_flag)
    _invalidate_catalog_caches()

    upload_guide: dict[str, Any] | None = None
    if "visor" in written:
        try:
            from amigo.kit_upload_guide import persist_visor_upload_guide, upload_guide_status

            guide_path = persist_visor_upload_guide(ident)
            st = upload_guide_status(ident)
            upload_guide = {
                **st,
                "path": str(guide_path) if guide_path else None,
            }
        except Exception as exc:
            logger.warning("guía de carga post-seed: %s", exc)

    hint = (
        "Catálogos listos. Suba geometrías (Visor Studio +) e indicadores/contexto "
        "para ver datos en mapa y dashboard."
        if written
        else "Ningún catálogo se actualizó."
    )
    if upload_guide and upload_guide.get("available"):
        hint += (
            " Descargue la «Guía de carga de capas» (Excel) desde el panel Kit Base "
            "para ver nombres de tabla y tipo de shape por capa."
        )

    return {
        "ok": not errors or bool(written),
        "package_dir": str(dest),
        "connection_key": connection_key,
        "cve_ent": cve_ent,
        "instancia_clave": clave,
        "written_domains": written,
        "skipped_domains": skipped,
        "errors": errors,
        "manifest": str(manifest_path),
        "upload_guide": upload_guide,
        "hint": hint,
    }


def clear_gro_kit(
    ident: dict[str, str],
    *,
    domains: Optional[Sequence[str]] = None,
) -> dict[str, Any]:
    """Restaura plantillas vacías (quita kit GRO) en los dominios indicados."""
    target_domains = _normalize_domains(domains)
    connection_key = ident["connection_key"]
    cve_ent = str(ident["cve_ent"]).zfill(2)[-2:]
    clave = ident.get("clave") or ident.get("instancia_clave") or connection_key
    dest = packages_root() / connection_key
    dest.mkdir(parents=True, exist_ok=True)

    cleared: list[str] = []
    errors: list[str] = []

    for domain in target_domains:
        rel_path, factory = DOMAIN_WRITERS[domain]
        full = dest / rel_path
        try:
            payload = factory(clave, cve_ent)
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            cleared.append(domain)
        except Exception as exc:
            errors.append(f"{domain}: {exc}")
            logger.warning("clear kit %s: %s", domain, exc)

    seed_flag = _manifest_seed_after_ops(dest, cleared, ())
    manifest_path = _write_manifest(ident, seed=seed_flag)
    _invalidate_catalog_caches()
    return {
        "ok": not errors or bool(cleared),
        "package_dir": str(dest),
        "connection_key": connection_key,
        "cve_ent": cve_ent,
        "instancia_clave": clave,
        "cleared_domains": cleared,
        "errors": errors,
        "manifest": str(manifest_path),
        "hint": (
            "Catálogos restaurados a plantilla vacía. Recargue Visor / Indicators Studio."
            if cleared
            else "Ningún catálogo se restauró."
        ),
    }


def seed_or_empty_package(ident: dict[str, str]) -> dict[str, Any]:
    """Provision: paquete vacío (canónico). Seed GRO es acción explícita posterior."""
    return write_instance_package(ident, overwrite_manifest=True, overwrite_catalogs=True)
