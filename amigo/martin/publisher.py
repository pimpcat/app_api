"""Regeneración de martin-thematic.yaml y publicación orquestada.

martin-basemap.yaml es estático (mexico.mbtiles): reconcile/Studio no lo escriben.
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from amigo.martin.allowlist import collect_allowlist, load_extra_table_properties
from amigo.martin.config_builder import build_martin_config
from amigo.martin.settings import (
    apply_grants_on_boot,
    catalog_mode,
    publication_mode,
    table_properties_path,
    yaml_basemap_output_path,
    yaml_output_path,
)
from amigo.martin.structural import (
    compare_thematic_config,
    config_body_hash,
    load_yaml_config,
    structural_signature,
)
from amigo.martin.writer import write_martin_yaml

logger = logging.getLogger("amigo.martin.publisher")


def _meta_path() -> Path:
    return Path(table_properties_path()).parent / "generated_meta.json"


def _legacy_thematic_alias_path(thematic_path: Path) -> Optional[Path]:
    """Compat: copia martin-thematic.yaml → martin.yaml en repo root."""
    root = Path("/stack")
    if not root.is_dir():
        root = Path(__file__).resolve().parents[3]
    alias = root / "martin.yaml"
    if alias.resolve() == thematic_path.resolve():
        return None
    return alias


def _write_config_if_changed(
    path: str | Path,
    config: Dict[str, Any],
    previous: Optional[Dict[str, Any]],
    *,
    compare_fn,
) -> Dict[str, Any]:
    target = Path(path)
    content_changed, structural_changed, noop = compare_fn(previous, config)
    info: Dict[str, Any] = {
        "path": str(target.resolve()),
        "content_changed": content_changed,
        "structural_changed": structural_changed,
        "noop": noop,
        "written": False,
        "content_hash": config_body_hash(config),
    }
    if noop and target.is_file():
        return info
    if noop:
        info["materialized"] = True
        info["noop"] = False
    write_martin_yaml(target, config)
    info["written"] = True
    return info


def save_table_properties(table: str, properties: Dict[str, Any]) -> None:
    path = Path(table_properties_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    data = load_extra_table_properties()
    data[table] = properties
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def regenerate_martin_config(
    *,
    apply_grants: Optional[bool] = None,
    output_path: Optional[str] = None,
    basemap_output_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Regenera solo martin-thematic.yaml.

    ``basemap_output_path`` se ignora (compat): el YAML del mapa base no se toca.
    Reemplazar mexico.mbtiles con el mismo nombre → restart martin_basemap, sin reconcile.
    """
    _ = basemap_output_path
    gro, core = collect_allowlist()
    thematic_config = build_martin_config(sorted(gro), sorted(core))

    thematic_path = Path(output_path or yaml_output_path())
    basemap_path = Path(yaml_basemap_output_path())

    prev_thematic = load_yaml_config(str(thematic_path))

    thematic_write = _write_config_if_changed(
        thematic_path,
        thematic_config,
        prev_thematic,
        compare_fn=compare_thematic_config,
    )
    basemap_write: Dict[str, Any] = {
        "path": str(basemap_path),
        "skipped": True,
        "reason": "static_basemap",
        "written": False,
        "noop": True,
        "content_changed": False,
        "structural_changed": False,
    }

    alias = _legacy_thematic_alias_path(thematic_path)
    if alias and thematic_write.get("written"):
        try:
            shutil.copy2(thematic_path, alias)
            thematic_write["legacy_alias"] = str(alias)
        except OSError as exc:
            logger.warning("No se pudo copiar alias martin.yaml: %s", exc)

    grants_result = None
    do_grants = apply_grants_on_boot() if apply_grants is None else bool(apply_grants)
    if do_grants and (thematic_write.get("written") or not thematic_write.get("noop")):
        from amigo.martin.grants import (
            apply_all_grants,
            apply_grants_for_named_database,
            verify_martin_urls_connect,
        )

        grants_result = apply_all_grants(gro, core)
        try:
            from amigo.martin.instances import list_federated_martin_targets

            extra_grants = {}
            for target in list_federated_martin_targets():
                extra_grants[target["database_name"]] = apply_grants_for_named_database(
                    target["database_name"], gro
                )
            if extra_grants:
                grants_result["federated_grants"] = extra_grants
        except Exception as exc:
            logger.warning("grants federados: %s", exc)
            grants_result["federated_grants_error"] = str(exc)[:200]
        ok, msg = verify_martin_urls_connect()
        grants_result["martin_connect_ok"] = ok
        if not ok:
            raise RuntimeError(f"MARTIN_DB_CONNECT_FAILED: {msg}")

    pub_mode = publication_mode()
    noop_all = bool(thematic_write.get("noop"))

    needs_thematic_restart = bool(thematic_write.get("structural_changed"))
    needs_basemap_restart = False

    if pub_mode == "tiles":
        needs_martin_reload = bool(thematic_write.get("content_changed")) and not needs_thematic_restart
        needs_martin_restart = False
    else:
        needs_martin_reload = False
        needs_martin_restart = bool(thematic_write.get("content_changed"))

    meta: Dict[str, Any] = {
        "catalog_mode": catalog_mode(),
        "publication_mode": pub_mode,
        "yaml": str(thematic_path.resolve()),
        "basemap_yaml": str(basemap_path.resolve()),
        "gro_count": len(gro),
        "core_count": len(core),
        "gro_tables": sorted(gro),
        "core_tables": sorted(core),
        "grants": grants_result,
        "noop": noop_all,
        "thematic_write": thematic_write,
        "basemap_write": basemap_write,
        "structural_signature": structural_signature(thematic_config),
        "needs_martin_thematic_restart": needs_thematic_restart,
        "needs_martin_basemap_restart": needs_basemap_restart,
        "needs_martin_restart": needs_martin_restart or needs_thematic_restart,
        "needs_martin_reload": needs_martin_reload,
        "status": "ALREADY_RECONCILED" if noop_all else "RECONCILED",
        "federated": [],
    }
    try:
        from amigo.martin.instances import list_federated_martin_targets

        meta["federated"] = [
            {
                "cve_ent": t["cve_ent"],
                "database_name": t["database_name"],
                "source_prefix": t["source_prefix"],
            }
            for t in list_federated_martin_targets()
        ]
    except Exception as exc:
        logger.warning("federated list: %s", exc)
    try:
        _meta_path().write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    return meta


def publish_table_to_martin(
    table: str,
    columns: Optional[List[str]] = None,
    *,
    apply_grants: bool = True,
) -> Dict[str, Any]:
    """
    Publicación orquestada: persiste properties MVT, regenera YAML temático, aplica GRANTs.
    Modo tiles: Martin recarga views en ~reload_interval (sin restart salvo cambio estructural).
    """
    t = (table or "").strip().lower()
    if not t:
        raise ValueError("INVALID_TABLE")
    props_block: Dict[str, Any] = {}
    if columns:
        from visor_martin_sync import _martin_property_type  # noqa: PLC0415

        props_block["properties"] = {c: _martin_property_type(c) for c in columns}
        save_table_properties(t, props_block)
    else:
        existing = load_extra_table_properties()
        if t not in existing:
            save_table_properties(t, {})
    meta = regenerate_martin_config(apply_grants=apply_grants)
    meta["published_table"] = t
    if meta.get("noop"):
        meta["message"] = "Sin cambios en configuración Martin."
    elif meta.get("needs_martin_thematic_restart"):
        meta["needs_martin_restart"] = True
        meta["needs_martin_reload"] = False
        meta["message"] = (
            "Configuración estructural actualizada. "
            "Reinicie martin_thematic: docker compose restart martin_thematic"
        )
    elif publication_mode() == "tiles":
        meta["needs_martin_restart"] = False
        meta["needs_martin_reload"] = True
        meta["message"] = "View tiles actualizada; Martin recargará en ~10s"
    else:
        meta["needs_martin_restart"] = True
        meta["needs_martin_reload"] = False
        meta["message"] = (
            "Catálogo Martin regenerado. Reinicie martin_thematic: docker compose restart martin_thematic"
        )
    return meta
