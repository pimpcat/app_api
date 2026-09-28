"""Columnas MVT por tabla — derivadas del contrato de atributos (catálogo visor)."""

from __future__ import annotations

from amigo.martin.attribute_contract import (
    LEGACY_STYLE_COLUMNS,
    MUN_FILTER_COLUMNS,
    AttributeBuckets,
    catalog_buckets_by_table,
    catalog_mvt_properties_by_table,
    merge_buckets,
    mvt_properties_for_table,
    mvt_properties_from_required,
    resolve_buckets_from_layer_entry,
    required_fields_for_table,
)

__all__ = [
    "LEGACY_STYLE_COLUMNS",
    "MUN_FILTER_COLUMNS",
    "AttributeBuckets",
    "catalog_buckets_by_table",
    "catalog_mvt_properties_by_table",
    "columns_from_layer_entry",
    "merge_buckets",
    "mvt_properties_for_table",
    "mvt_properties_from_required",
    "resolve_buckets_from_layer_entry",
    "required_fields_for_table",
]


def columns_from_layer_entry(entry: dict) -> set[str]:
    """Compat: unión plana de buckets requeridos para una capa."""
    return resolve_buckets_from_layer_entry(entry).required
