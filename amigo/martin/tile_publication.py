"""Publicación incremental de fuentes Martin (A6 + A10)."""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any

from amigo.martin.allowlist import collect_allowlist
from amigo.martin.attribute_contract import (
    buckets_for_table,
    catalog_buckets_by_table,
    effective_mvt_properties_for_table,
    mvt_properties_for_table,
)
from amigo.martin.attribute_validator import validate_catalog_tables, validate_table
from amigo.martin.mvt_smoke import smoke_table_mvt
from amigo.martin.publication_view_builder import (
    rebuild_all_publication_views,
    rebuild_publication_view,
    rebuild_publication_views_from_catalog_layers,
)
from amigo.martin.publisher import publish_table_to_martin, regenerate_martin_config
from amigo.martin.settings import publication_mode

logger = logging.getLogger("amigo.martin.tile_publication")


def _repo_root() -> Path:
    stack = Path("/stack")
    if stack.is_dir():
        return stack
    return Path(__file__).resolve().parents[3]


def sync_htdocs_visor_catalog() -> str | None:
    """Copia config/visor/catalog.json → htdocs (fallback estático del navegador)."""
    src = _repo_root() / "config" / "visor" / "catalog.json"
    dst = _repo_root() / "htdocs" / "atlas_gro" / "config" / "visor" / "catalog.json"
    if not src.is_file():
        return None
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return str(dst)


def _contracts_output_path() -> Path:
    root = Path(__file__).resolve().parents[3]
    return root / "config" / "martin" / "attribute_contracts.generated.json"


def export_attribute_contracts_manifest() -> Path:
    """Escribe snapshot de contratos por tabla (diagnóstico / UI)."""
    by_table = catalog_buckets_by_table()
    payload = {
        "version": 1,
        "tables": {
            table: {
                "attributes": buckets.to_dict(),
                "required": sorted(buckets.required),
                "mvt_properties": effective_mvt_properties_for_table(table),
            }
            for table, buckets in sorted(by_table.items())
        },
    }
    path = _contracts_output_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def validate_resource(table: str, *, schema: str = "geo") -> dict[str, Any]:
    return validate_table(table, schema).to_dict()


def publish_resource(
    table: str,
    *,
    validate_pg: bool = True,
    smoke: bool = False,
    apply_grants: bool = True,
    extra_fields: set[str] | None = None,
) -> dict[str, Any]:
    """
    Republicación incremental de una tabla (Wizard → PUBLISHED).
    1. validar PG  2. persistir properties  3. regenerar YAML  4. smoke opcional
    """
    tn = (table or "").strip().lower()
    out: dict[str, Any] = {"table": tn, "status": "PUBLISHING"}

    if validate_pg:
        vr = validate_table(tn)
        out["validation"] = vr.to_dict()
        if vr.status == "INVALID":
            out["status"] = "PUBLISH_ERROR"
            out["message"] = vr.message
            return out
        if vr.status == "TABLE_NOT_FOUND":
            out["status"] = "PUBLISH_ERROR"
            out["message"] = vr.message
            return out

    props = effective_mvt_properties_for_table(tn)
    if not props:
        props = mvt_properties_for_table(tn)
    if not props:
        out["status"] = "PUBLISH_ERROR"
        out["message"] = f"Sin contrato de atributos para {tn}"
        return out

    from amigo.martin.constants import CORE_MARTIN_SOURCE_IDS

    kind = "core" if tn in CORE_MARTIN_SOURCE_IDS else "impl"
    view_result = rebuild_publication_view(tn, kind=kind, extra_fields=extra_fields)
    out["publication_view"] = view_result
    if not view_result.get("ok"):
        out["status"] = "PUBLISH_ERROR"
        out["message"] = "; ".join(view_result.get("errors") or ["View tiles falló"])
        return out

    if publication_mode() == "legacy_yaml":
        meta = publish_table_to_martin(tn, sorted(props.keys()), apply_grants=apply_grants)
    else:
        meta = regenerate_martin_config(apply_grants=apply_grants)
        meta["published_table"] = tn
        meta["needs_martin_restart"] = False
        meta["needs_martin_reload"] = True
        meta["message"] = "View tiles actualizada; Martin recargará en ~10s"
    out["bootstrap"] = meta
    out["mvt_properties"] = props
    out["attributes"] = buckets_for_table(tn).to_dict()

    if smoke:
        out["smoke"] = smoke_table_mvt(tn, required=set(props.keys()))
        if not out["smoke"].get("ok"):
            out["status"] = "PUBLISH_ERROR"
            out["message"] = out["smoke"].get("message") or "Smoke MVT falló"
            return out

    out["status"] = "PUBLISHED"
    out["message"] = meta.get("message") or "Regenerado martin.yaml; reinicie Martin"
    return out


def reconcile_all(
    *,
    validate_pg: bool = True,
    smoke: bool = False,
    smoke_limit: int = 5,
    apply_grants: bool = True,
    export_contracts: bool = True,
    sync_htdocs_catalog: bool = True,
) -> dict[str, Any]:
    """
    A10 — Reconstruye catálogo Martin completo desde contratos del catálogo visor.
    Equivalente a bootstrap + validación previa.
    """
    gro, core = collect_allowlist()
    tables = sorted(set(gro))

    validation_report = None
    if validate_pg:
        validation_report = validate_catalog_tables(tables)
        if not validation_report.get("ok"):
            logger.warning(
                "reconcile: %s tablas con contrato inválido",
                validation_report.get("invalid_count"),
            )

    contracts_path = None
    if export_contracts:
        try:
            contracts_path = str(export_attribute_contracts_manifest())
        except OSError as exc:
            logger.warning("No se pudo escribir attribute_contracts: %s", exc)

    htdocs_catalog = None
    if sync_htdocs_catalog:
        try:
            htdocs_catalog = sync_htdocs_visor_catalog()
        except OSError as exc:
            logger.warning("No se pudo sincronizar catalog htdocs: %s", exc)

    views_result = None
    filtered_views_result = None
    if publication_mode() == "tiles":
        try:
            views_result = rebuild_all_publication_views(gro, core)
        except Exception as exc:
            logger.warning("rebuild publication views: %s", exc)
            views_result = {"ok": False, "error": str(exc)}
        # INV: c_inv_point / c_inv_polygon en IMPL + federadas (skip sin geo.c_inv)
        try:
            from amigo.martin.inv_tile_publication import (
                rebuild_inv_publication_views_all,
            )

            inv_views = rebuild_inv_publication_views_all()
            if views_result is None:
                views_result = {}
            if isinstance(views_result, dict):
                views_result["inv_layers"] = inv_views
            if not inv_views.get("ok"):
                logger.warning("rebuild INV publication views: %s", inv_views)
        except Exception as exc:
            logger.warning("rebuild INV publication views: %s", exc)
            if isinstance(views_result, dict):
                views_result["inv_layers"] = {"ok": False, "error": str(exc)}
        # Vistas filtered (published_id ≠ tabla geo) según publication.tile_strategy
        try:
            from visor_catalog_loader import load_visor_catalog_raw
            from amigo.martin.instances import (
                admin_connect_kwargs_for_instance_key,
                list_federated_martin_targets,
            )

            layers = (load_visor_catalog_raw() or {}).get("layers") or {}
            filtered_views_result = rebuild_publication_views_from_catalog_layers(layers)
            if views_result is None:
                views_result = {}
            if isinstance(views_result, dict):
                views_result["filtered_layers"] = filtered_views_result

            federated_out: list[dict[str, Any]] = []
            for target in list_federated_martin_targets():
                ent = target.get("cve_ent") or ""
                key = target.get("connection_key") or ""
                try:
                    fed_layers = (
                        load_visor_catalog_raw(cve_ent=ent) or {}
                    ).get("layers") or {}
                    fed_kw = admin_connect_kwargs_for_instance_key(key)
                    if not fed_kw:
                        federated_out.append(
                            {
                                **{k: target.get(k) for k in ("cve_ent", "connection_key", "database_name", "source_prefix")},
                                "ok": False,
                                "skipped": True,
                                "error": "sin connect kwargs (¿misma BD que impl?)",
                            }
                        )
                        continue
                    fed_result = rebuild_publication_views_from_catalog_layers(
                        fed_layers, connect_kwargs=fed_kw
                    )
                    federated_out.append(
                        {
                            **{k: target.get(k) for k in ("cve_ent", "connection_key", "database_name", "source_prefix")},
                            **fed_result,
                        }
                    )
                except Exception as fed_exc:
                    logger.warning(
                        "rebuild filtered views federated %s: %s", ent, fed_exc
                    )
                    federated_out.append(
                        {
                            **{k: target.get(k) for k in ("cve_ent", "connection_key", "database_name", "source_prefix")},
                            "ok": False,
                            "error": str(fed_exc),
                        }
                    )
            if isinstance(views_result, dict):
                views_result["filtered_layers_federated"] = federated_out
        except Exception as exc:
            logger.warning("rebuild filtered publication views: %s", exc)
            filtered_views_result = {"ok": False, "error": str(exc)}
            if isinstance(views_result, dict):
                views_result["filtered_layers"] = filtered_views_result

    meta = regenerate_martin_config(apply_grants=apply_grants)
    if publication_mode() == "tiles":
        meta["needs_martin_restart"] = bool(meta.get("needs_martin_thematic_restart"))
        if not meta["needs_martin_restart"]:
            meta["needs_martin_reload"] = bool(meta.get("thematic_write", {}).get("content_changed"))
    else:
        meta["needs_martin_restart"] = bool(meta.get("thematic_write", {}).get("content_changed"))
        meta["needs_martin_reload"] = False

    smoke_results: dict[str, Any] = {}
    if smoke:
        for tn in tables[: max(0, smoke_limit)]:
            smoke_results[tn] = smoke_table_mvt(tn)

    return {
        "ok": validation_report.get("ok", True) if validation_report else True,
        "status": meta.get("status") or ("ALREADY_RECONCILED" if meta.get("noop") else "RECONCILED"),
        "gro_count": len(gro),
        "core_count": len(core),
        "tables": tables,
        "validation": validation_report,
        "contracts_manifest": contracts_path,
        "htdocs_catalog": htdocs_catalog,
        "bootstrap": meta,
        "publication_views": views_result,
        "smoke": smoke_results if smoke else None,
        "message": (
            "Views tiles.* + martin-thematic.yaml actualizados. martin_thematic recargará en ~10s"
            if publication_mode() == "tiles" and not (meta.get("needs_martin_thematic_restart"))
            else (
                "Config estructural: docker compose restart martin_thematic"
                if meta.get("needs_martin_thematic_restart")
                else (
                    "Sin cambios (ALREADY_RECONCILED)"
                    if meta.get("noop")
                    else "martin-thematic.yaml regenerado. Ejecute: docker compose restart martin_thematic"
                )
            )
        ),
    }
