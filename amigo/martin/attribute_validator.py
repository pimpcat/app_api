"""Validación required_fields ⊆ available_fields (A4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from amigo.martin.attribute_contract import (
    _geo_schema,
    buckets_for_table,
    effective_mvt_properties_for_table,
    layers_for_table,
    relax_mun_filter_missing,
    required_fields_for_table,
    resolve_physical_columns,
    split_critical_optional,
)


@dataclass
class ValidationResult:
    table: str
    schema: str
    status: str  # VALID | VALID_WITH_WARNINGS | INVALID | NO_CONTRACT | TABLE_NOT_FOUND
    required: list[str] = field(default_factory=list)
    available: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    missing_optional: list[str] = field(default_factory=list)
    resolved_fields: dict[str, str] = field(default_factory=dict)
    mvt_properties: dict[str, str] = field(default_factory=dict)
    buckets: dict[str, list[str]] | None = None
    layers: list[str] = field(default_factory=list)
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "table": self.table,
            "schema": self.schema,
            "status": self.status,
            "required": self.required,
            "available": self.available,
            "missing": self.missing,
            "missing_optional": self.missing_optional,
            "resolved_fields": self.resolved_fields,
            "mvt_properties": self.mvt_properties,
            "buckets": self.buckets,
            "layers": self.layers,
            "message": self.message,
        }


def available_columns(table: str, schema: str | None = None) -> set[str]:
    """Columnas físicas en PostgreSQL (sin geometría)."""
    name = (table or "").strip()
    if not name:
        return set()
    try:
        from visor_catalog_admin_service import list_table_columns

        rows = list_table_columns(name)
        return {(r.get("name") or "").lower() for r in rows if r.get("name")}
    except Exception:
        return set()


def filter_properties_to_available(
    table: str, props: dict[str, str], schema: str | None = None
) -> dict[str, str]:
    """Elimina del bloque MVT columnas que no existen físicamente en PG."""
    if not props:
        return {}
    avail = available_columns(table, schema)
    if not avail:
        return dict(props)
    out: dict[str, str] = {}
    for key, typ in props.items():
        k = (key or "").lower()
        if k in avail:
            out[k] = typ
            continue
        # Alias lógico del catálogo → columna física (p. ej. cvegeo → cve_geo).
        if k == "cvegeo" and "cve_geo" in avail:
            out["cve_geo"] = typ
    return out


def validate_table(table: str, schema: str | None = None) -> ValidationResult:
    tn = (table or "").strip().lower()
    sch = schema or _geo_schema()
    if not tn:
        return ValidationResult(
            table="",
            schema=sch,
            status="INVALID",
            message="Tabla vacía",
        )

    required = required_fields_for_table(tn)
    layer_entries = layers_for_table(tn)
    layer_ids = [str(e.get("id") or "") for e in layer_entries if e.get("id")]
    buckets = buckets_for_table(tn)

    if not required and not layer_entries:
        return ValidationResult(
            table=tn,
            schema=sch,
            status="NO_CONTRACT",
            layers=layer_ids,
            message=f"Sin capas del catálogo para {tn}",
        )

    if not required:
        required = {"gid"}

    avail = available_columns(tn, sch)
    if not avail:
        return ValidationResult(
            table=tn,
            schema=sch,
            status="TABLE_NOT_FOUND",
            required=sorted(required),
            layers=layer_ids,
            buckets=buckets.to_dict(),
            message=f"Tabla {sch}.{tn} no encontrada en PostgreSQL",
        )

    critical, optional = split_critical_optional(buckets)
    resolved: dict[str, str] = {}
    missing_critical: set[str] = set()
    missing_optional: set[str] = set()

    try:
        from database import get_geo_db

        with get_geo_db() as conn:
            rc, mc = resolve_physical_columns(conn, sch, tn, critical)
            ro, mo = resolve_physical_columns(conn, sch, tn, optional)
            resolved.update(rc)
            resolved.update(ro)
            missing_critical = mc
            missing_optional = mo
    except Exception:
        missing_critical = {c for c in critical if c not in avail}
        missing_optional = {c for c in optional if c not in avail}

    missing_critical = relax_mun_filter_missing(buckets, missing_critical, resolved)

    mvt_props = effective_mvt_properties_for_table(tn, sch)

    if missing_critical:
        return ValidationResult(
            table=tn,
            schema=sch,
            status="INVALID",
            required=sorted(required),
            available=sorted(avail),
            missing=sorted(missing_critical),
            missing_optional=sorted(missing_optional),
            resolved_fields=resolved,
            mvt_properties=mvt_props,
            buckets=buckets.to_dict(),
            layers=layer_ids,
            message=(
                f"Campos críticos faltantes en {sch}.{tn}: "
                f"{', '.join(sorted(missing_critical))}"
            ),
        )

    status = "VALID_WITH_WARNINGS" if missing_optional else "VALID"
    msg = "OK"
    if missing_optional:
        msg = (
            f"OK (popup/export omitidos: {', '.join(sorted(missing_optional))})"
        )

    return ValidationResult(
        table=tn,
        schema=sch,
        status=status,
        required=sorted(required),
        available=sorted(avail),
        missing=[],
        missing_optional=sorted(missing_optional),
        resolved_fields=resolved,
        mvt_properties=mvt_props,
        buckets=buckets.to_dict(),
        layers=layer_ids,
        message=msg,
    )


def validate_catalog_tables(tables: list[str], schema: str | None = None) -> dict[str, Any]:
    sch = schema or _geo_schema()
    results = [validate_table(t, sch).to_dict() for t in tables]
    invalid = [r for r in results if r["status"] == "INVALID"]
    return {
        "ok": len(invalid) == 0,
        "valid_count": sum(
            1 for r in results if r["status"] in ("VALID", "VALID_WITH_WARNINGS")
        ),
        "invalid_count": len(invalid),
        "results": results,
    }
