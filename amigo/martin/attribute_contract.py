"""Contrato de atributos GroSIG → columnas MVT (A3 del doc Attribute Contract)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from amigo.martin.constants import GEOGRAPHY_LAYER_TO_TABLE

IDENTITY_COLUMNS: tuple[str, ...] = ("gid",)
MUN_FILTER_COLUMNS: tuple[str, ...] = ("gid", "cve_mun", "cve_ent", "cvegeo")

# Paint MapLibre hardcodeado (martinLayerStyle.js) fuera de export_columns del catálogo.
LEGACY_STYLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "clima": ("desc_mapa",),
    "usosuelo": ("descripcio",),
    "c_denue": ("nom_estab",),
    # Hidrografía: color / dash por condicion (LAYER_PAINT.hcorrientes / hcuerposFill).
    "hcorrientes": ("condicion",),
    "hcuerpos": ("condicion",),
}


@dataclass
class AttributeBuckets:
    """Campos requeridos clasificados (§5 del doc)."""

    identity: set[str] = field(default_factory=set)
    style: set[str] = field(default_factory=set)
    label: set[str] = field(default_factory=set)
    filter: set[str] = field(default_factory=set)
    popup: set[str] = field(default_factory=set)

    @property
    def required(self) -> set[str]:
        out: set[str] = set()
        out.update(self.identity)
        out.update(self.style)
        out.update(self.label)
        out.update(self.filter)
        out.update(self.popup)
        return out

    def to_dict(self) -> dict[str, list[str]]:
        return {
            "identity": sorted(self.identity),
            "style": sorted(self.style),
            "label": sorted(self.label),
            "filter": sorted(self.filter),
            "popup": sorted(self.popup),
        }


def _add_col(bucket: set[str], name: Any) -> None:
    if name is None:
        return
    s = str(name).strip().lower()
    if s:
        bucket.add(s)


def _mun_filter_enabled(data: dict) -> bool:
    mf = data.get("mun_filter")
    if mf is False or mf == "false" or mf == 0 or mf == "none":
        return False
    return True


# Columnas que leen las plantillas JS de hover/identify (no el bloque tabular/export).
IDENTIFY_TEMPLATE_FIELDS: dict[str, tuple[str, ...]] = {
    "locs_punto": ("cvegeo", "nom_loc", "nomgeo"),
    "locs_atlas": ("cvegeo", "nomgeo"),
    "colonias": ("nom_asen",),
    "ageb_urbanas": ("cvegeo",),
    "ageb_rurales": ("cvegeo",),
    "manzanas": ("cvegeo", "ambito", "tipomza"),
    "vialidades": ("tipovial", "nomvial"),
    "rnc": ("tipo_vial", "nombre", "velocidad"),
    "saneamiento_agua": ("tipo", "nom_tipo"),
    "clues": ("nom_insti", "nom_comer", "nom_insadm"),
    "residuo_solido": ("tipo", "nom_tipo"),
    "uso_suelo": ("descripcio",),
    "hidro_corrientes": ("nombre",),
    "hidro_cuerpos": ("nombre",),
    "curvas_nivel": ("elev",),
    "denue": ("nom_estab", "codigo_act"),
}


def resolve_buckets_from_layer_entry(entry: dict) -> AttributeBuckets:
    """Contrato MVT: identity/style/label/filter + hover/identify (no tabular/export/search)."""
    buckets = AttributeBuckets()
    if not isinstance(entry, dict):
        return buckets

    data = entry.get("data") or {}
    style = entry.get("style") or {}
    identify = entry.get("identify") or {}
    labels = entry.get("labels") or {}

    for c in IDENTITY_COLUMNS:
        buckets.identity.add(c)

    if _mun_filter_enabled(data):
        for c in MUN_FILTER_COLUMNS:
            buckets.filter.add(c)
    mf = data.get("mun_filter")
    if isinstance(mf, str) and mf.strip():
        _add_col(buckets.filter, mf)

    filt = data.get("filter") or {}
    if isinstance(filt, dict):
        _add_col(buckets.filter, filt.get("field"))
        if filt.get("codigo_act"):
            buckets.filter.add("codigo_act")

    _add_col(buckets.style, style.get("field"))
    if isinstance(style.get("zoom"), dict):
        _add_col(buckets.style, style.get("field"))

    join = identify.get("join")
    if isinstance(join, dict):
        for c in join.get("left") or []:
            _add_col(buckets.style, c)
        for c in join.get("right") or []:
            _add_col(buckets.style, c)
            _add_col(buckets.popup, c)

    for fld in identify.get("fields") or []:
        if isinstance(fld, dict):
            _add_col(buckets.popup, fld.get("column") or fld.get("field"))
        else:
            _add_col(buckets.popup, fld)

    hover = entry.get("hover") or {}
    if isinstance(hover, dict):
        for fld in hover.get("fields") or []:
            if isinstance(fld, dict):
                _add_col(buckets.popup, fld.get("column") or fld.get("field"))
            else:
                _add_col(buckets.popup, fld)

    tmpl = str(identify.get("template") or "").strip().lower()
    for col in IDENTIFY_TEMPLATE_FIELDS.get(tmpl, ()):
        _add_col(buckets.popup, col)

    try:
        from visor_catalog_validate import collect_label_field_columns

        for name in collect_label_field_columns(labels):
            _add_col(buckets.label, name)
    except Exception:
        _add_col(buckets.label, labels.get("field"))

    return buckets


def merge_buckets(into: AttributeBuckets, other: AttributeBuckets) -> None:
    into.identity.update(other.identity)
    into.style.update(other.style)
    into.label.update(other.label)
    into.filter.update(other.filter)
    into.popup.update(other.popup)


def _catalog_path(env_key: str, default_rel: str) -> Path:
    env = (os.getenv(env_key) or "").strip()
    if env:
        return Path(env)
    root = Path(__file__).resolve().parents[3]
    return root / default_rel


def _load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _martin_col_type(name: str) -> str:
    n = (name or "").strip().lower()
    if n in ("gid", "ogc_fid"):
        return "int8"
    return "string"


def mvt_properties_from_required(required: set[str]) -> dict[str, str]:
    return {col: _martin_col_type(col) for col in sorted(required)}


def _session_catalog_file(domain: str, env_key: str, default_rel: str) -> Path:
    """Catálogo de la instancia (JWT / cve_ent), con fallback al global del nodo."""
    try:
        from catalog_session import resolve_catalog_path

        p = resolve_catalog_path(domain)
        if p and Path(p).is_file():
            return Path(p)
    except Exception:
        pass
    return _catalog_path(env_key, default_rel)


def _current_visor_catalog_path() -> str:
    return str(_session_catalog_file("visor", "VISOR_CATALOG_PATH", "config/visor/catalog.json"))


def _current_geography_catalog_path() -> str:
    return str(
        _session_catalog_file(
            "geography", "GEOGRAPHY_CATALOG_PATH", "config/geography/catalog.json"
        )
    )


def invalidate_attribute_contract_cache() -> None:
    """Invalida caché LRU del contrato (tras save_catalog o edición externa)."""
    _catalog_buckets_for_path.cache_clear()
    _catalog_mvt_for_path.cache_clear()


@lru_cache(maxsize=32)
def _catalog_buckets_for_path(visor_path: str, geography_path: str) -> dict[str, AttributeBuckets]:
    """Unión de buckets por tabla PostGIS (visor de instancia + geography + legacy)."""
    by_table: dict[str, AttributeBuckets] = {}

    visor = _load_json(Path(visor_path))
    for layer_id, entry in (visor.get("layers") or {}).items():
        if not isinstance(entry, dict):
            continue
        table = (entry.get("data") or {}).get("table")
        if not isinstance(table, str) or not table.strip():
            continue
        tn = table.strip().lower()
        buckets = by_table.setdefault(tn, AttributeBuckets())
        layer_buckets = resolve_buckets_from_layer_entry(entry)
        merge_buckets(buckets, layer_buckets)

    geography = _load_json(Path(geography_path))
    for tab in geography.get("tabs") or []:
        if not isinstance(tab, dict):
            continue
        for layer_id in tab.get("layers") or []:
            lid = str(layer_id or "").strip()
            if not lid:
                continue
            tn = GEOGRAPHY_LAYER_TO_TABLE.get(lid, lid).strip().lower()
            buckets = by_table.setdefault(tn, AttributeBuckets())
            for c in MUN_FILTER_COLUMNS:
                buckets.filter.add(c)

    for table, legacy_cols in LEGACY_STYLE_COLUMNS.items():
        tn = table.strip().lower()
        buckets = by_table.setdefault(tn, AttributeBuckets())
        for c in legacy_cols:
            buckets.style.add(c.lower())

    return by_table


@lru_cache(maxsize=32)
def _catalog_mvt_for_path(visor_path: str, geography_path: str) -> dict[str, dict[str, str]]:
    return {
        table: mvt_properties_from_required(buckets.required)
        for table, buckets in _catalog_buckets_for_path(visor_path, geography_path).items()
    }


def catalog_buckets_by_table() -> dict[str, AttributeBuckets]:
    return _catalog_buckets_for_path(
        _current_visor_catalog_path(), _current_geography_catalog_path()
    )


def catalog_mvt_properties_by_table() -> dict[str, dict[str, str]]:
    return _catalog_mvt_for_path(
        _current_visor_catalog_path(), _current_geography_catalog_path()
    )


catalog_buckets_by_table.cache_clear = invalidate_attribute_contract_cache
catalog_mvt_properties_by_table.cache_clear = invalidate_attribute_contract_cache


def mvt_properties_for_table(table: str) -> dict[str, str]:
    tn = (table or "").strip().lower()
    if not tn:
        return {}
    return dict(catalog_mvt_properties_by_table().get(tn) or {})


def buckets_for_table(table: str) -> AttributeBuckets:
    tn = (table or "").strip().lower()
    return catalog_buckets_by_table().get(tn, AttributeBuckets())


def required_fields_for_table(table: str) -> set[str]:
    return buckets_for_table(table).required


def layers_for_table(table: str) -> list[dict[str, Any]]:
    """Capas del catálogo (instancia activa) que referencian la tabla."""
    tn = (table or "").strip().lower()
    visor = _load_json(Path(_current_visor_catalog_path()))
    out: list[dict[str, Any]] = []
    for layer_id, entry in (visor.get("layers") or {}).items():
        if not isinstance(entry, dict):
            continue
        t = ((entry.get("data") or {}).get("table") or "").strip().lower()
        if t == tn:
            out.append({"id": layer_id, **entry})
    return out


# Alias lógico del catálogo → candidatos en PostgreSQL (misma idea que column_resolver / tabular).
GLOBAL_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "cvegeo": ("cvegeo", "cve_geo"),
    "nom_loc": ("nom_loc", "nomgeo"),
    "nomgeo": ("nomgeo", "nom_loc"),
}

TABLE_FIELD_CANDIDATES: dict[str, dict[str, tuple[str, ...]]] = {
    "c_loc_punto": {
        "nom_loc": ("nom_loc", "nomgeo"),
        "nomgeo": ("nomgeo", "nom_loc"),
        "nom_mun": ("nom_mun",),
    },
}


def split_critical_optional(buckets: AttributeBuckets) -> tuple[set[str], set[str]]:
    """Críticos = mapa (identity/style/label/filter). Hover/identify (popup) = opcionales."""
    critical: set[str] = set()
    critical.update(buckets.identity)
    critical.update(buckets.style)
    critical.update(buckets.label)
    critical.update(buckets.filter)
    optional = set(buckets.required) - critical
    return critical, optional


# cvegeo/cve_ent en MVT ayudan al filtro municipal pero no son obligatorios si cve_mun existe.
MUN_FILTER_SOFT_FIELDS: frozenset[str] = frozenset({"cvegeo", "cve_ent"})


def relax_mun_filter_missing(
    buckets: AttributeBuckets,
    missing_critical: set[str],
    resolved: dict[str, str],
) -> set[str]:
    """Si cve_mun está resuelto, no bloquear por ausencia de cvegeo/cve_ent."""
    if not missing_critical or not buckets.filter:
        return missing_critical
    if "cve_mun" in buckets.filter and "cve_mun" in resolved:
        return {m for m in missing_critical if m not in MUN_FILTER_SOFT_FIELDS}
    return missing_critical


def field_candidates(table: str, field: str) -> tuple[str, ...]:
    tn = (table or "").strip().lower()
    f = (field or "").strip().lower()
    extra = GLOBAL_FIELD_ALIASES.get(f, ()) + TABLE_FIELD_CANDIDATES.get(tn, {}).get(f, ())
    out: list[str] = []
    for c in (f, *extra):
        if c and c not in out:
            out.append(c)
    return tuple(out)


def resolve_physical_columns(
    conn,
    schema: str,
    table: str,
    fields: set[str],
) -> tuple[dict[str, str], set[str]]:
    """Mapea nombre lógico → columna física. Devuelve faltantes sin alias."""
    from column_resolver import resolve_column

    resolved: dict[str, str] = {}
    missing: set[str] = set()
    for logical in sorted(fields):
        physical = resolve_column(conn, schema, table, field_candidates(table, logical))
        if physical:
            resolved[logical] = physical.lower()
        else:
            missing.add(logical)
    return resolved, missing


def _geo_schema() -> str:
    try:
        from config import get_settings

        return (get_settings().get("geo_schema") or "geo").strip() or "geo"
    except Exception:
        return "geo"


def effective_mvt_properties_for_table(table: str, schema: str | None = None) -> dict[str, str]:
    """
    Columnas MVT publicables (nombres lógicos expuestos por tiles.*).
    """
    tn = (table or "").strip().lower()
    if not tn:
        return {}
    try:
        from amigo.martin.publication_view_builder import publication_logical_fields_for_table

        logical = publication_logical_fields_for_table(tn, schema=schema)
        if logical:
            return mvt_properties_from_required(logical)
    except Exception:
        pass

    buckets = buckets_for_table(tn)
    if not buckets.required:
        return {"gid": "int8"}

    sch = schema or _geo_schema()
    physical: set[str] = set()
    try:
        from database import get_geo_db

        with get_geo_db() as conn:
            resolved, _missing = resolve_physical_columns(
                conn, sch, tn, buckets.required
            )
            physical.update(resolved.values())
    except Exception:
        return mvt_properties_for_table(tn)

    if not physical:
        physical.add("gid")
    return mvt_properties_from_required(physical)
