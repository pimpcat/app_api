"""
Data Source Registry (P5+) — catálogo formal de fuentes cartográficas.

Allow-list efectivo:
  1) Código: ``layers.ALLOWED_LAYER_TABLES`` (builtins)
  2) Managed: ``store/datasources_managed.json`` (alta admin)
  3) Soft-delete builtins: ``disabled_builtins``
  4) Overrides por instancia: disable / alias por ``cve_ent``

Publish / generate no inventan SQL: solo autorizan referencias schema.tabla seguras.
"""

from __future__ import annotations

from typing import Any, Optional

from cartography_engine.layers import (
    ALLOWED_ATTR_FILTER_COLUMNS,
    ALLOWED_LAYER_TABLES,
    CARTOGRAPHY_SCHEMAS,
    parse_table_ref,
)
from cartography_engine.models import CartographyError

REGISTRY_VERSION = "1.1"


def _infer_backend(table_id: str) -> str:
    schema, bare = parse_table_ref(table_id)
    if schema in CARTOGRAPHY_SCHEMAS or schema in ("public", "custom"):
        return "cartography"
    if bare in ("c_mun", "c_ent"):
        return "core"
    return "geo"


def _infer_label(table_id: str) -> str:
    return table_id.replace(".", " · ")


def _build_builtin_catalog() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for tid in sorted(ALLOWED_LAYER_TABLES):
        out[tid] = {
            "source_id": tid,
            "label": _infer_label(tid),
            "backend": _infer_backend(tid),
            "enabled": True,
            "in_code_allowlist": True,
            "origin": "builtin",
            "filter_columns": sorted(ALLOWED_ATTR_FILTER_COLUMNS),
            "geom_kinds": ["auto"],
        }
    return out


BUILTIN_DATASOURCES: dict[str, dict[str, Any]] = _build_builtin_catalog()


def list_datasources(*, include_disabled: bool = True) -> list[dict[str, Any]]:
    from cartography_engine.managed_datasources import (
        disabled_builtins,
        list_managed_sources,
    )

    disabled = disabled_builtins()
    rows: list[dict[str, Any]] = []
    for sid, meta in sorted(BUILTIN_DATASOURCES.items()):
        row = dict(meta)
        if sid in disabled:
            row["enabled"] = False
            row["soft_disabled"] = True
        if not include_disabled and not row.get("enabled", True):
            continue
        rows.append(row)

    for m in list_managed_sources(include_disabled=include_disabled):
        sid = m.get("source_id")
        if sid in BUILTIN_DATASOURCES:
            continue
        row = dict(m)
        row.setdefault("in_code_allowlist", False)
        row.setdefault("origin", "managed")
        row.setdefault("filter_columns", sorted(ALLOWED_ATTR_FILTER_COLUMNS))
        row.setdefault("geom_kinds", [row.get("geom_kind") or "auto"])
        rows.append(row)

    rows.sort(key=lambda r: str(r.get("source_id") or ""))
    return rows


def get_datasource(source_id: str) -> Optional[dict[str, Any]]:
    sid = str(source_id or "").strip()
    for row in list_datasources(include_disabled=True):
        if row.get("source_id") == sid:
            return dict(row)
    return None


def resolve_table_ref(table_id: str, cve_ent: Optional[str] = None) -> str:
    """Aplica alias de instancia; si no hay override, devuelve table_id."""
    from cartography_engine.instance_overrides import resolve_table_alias

    tid = str(table_id or "").strip()
    if not tid:
        return tid
    return resolve_table_alias(tid, cve_ent)


def is_table_allowed(table_id: str, *, cve_ent: Optional[str] = None) -> bool:
    """
    Allow-list efectivo:
    - tid y resolved ∈ effective (builtin∪managed − soft-disabled)
    - No disabled en overrides de instancia
    """
    from cartography_engine.instance_overrides import is_source_disabled_for_instance
    from cartography_engine.managed_datasources import is_in_effective_allowlist

    tid = str(table_id or "").strip()
    if not tid or not is_in_effective_allowlist(tid):
        return False
    resolved = resolve_table_ref(tid, cve_ent)
    if not is_in_effective_allowlist(resolved):
        return False
    if is_source_disabled_for_instance(tid, cve_ent):
        return False
    if resolved != tid and is_source_disabled_for_instance(resolved, cve_ent):
        return False
    return True


def assert_table_allowed(table_id: str, *, cve_ent: Optional[str] = None) -> str:
    """Valida y devuelve la referencia efectiva (tras alias)."""
    tid = str(table_id or "").strip()
    if not is_table_allowed(tid, cve_ent=cve_ent):
        raise CartographyError(
            "LAYER_TABLE_FORBIDDEN",
            f"Tabla no permitida (registry/allow-list): {table_id}",
            status_code=400,
        )
    return resolve_table_ref(tid, cve_ent)


def datasource_backend(table_id: str) -> str:
    meta = get_datasource(table_id)
    if meta:
        return str(meta.get("backend") or _infer_backend(table_id))
    return _infer_backend(table_id)


def registry_public_payload() -> dict[str, Any]:
    from cartography_engine.instance_overrides import overrides_public_summary
    from cartography_engine.managed_datasources import (
        disabled_builtins,
        list_managed_sources,
    )

    sources = list_datasources(include_disabled=True)
    return {
        "registry_version": REGISTRY_VERSION,
        "allowlist_mode": "builtin+managed",
        "code_allowlist_count": len(ALLOWED_LAYER_TABLES),
        "managed_count": len(list_managed_sources(include_disabled=True)),
        "disabled_builtins_count": len(disabled_builtins()),
        "sources_count": len(sources),
        "backends": ["cartography", "geo", "core"],
        "registerable_schemas": sorted(
            set(CARTOGRAPHY_SCHEMAS) | {"public", "custom"}
        ),
        "sources": sources,
        "instance_overrides": overrides_public_summary(),
    }
