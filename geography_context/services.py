"""Servicios públicos: health, texto dinámico por pestaña."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from database import get_geo_db
from amigo.instance_geo import get_geo_db_for_ent
from geography_context import ENGINE_NAME, __version__
from geography_context.catalog_loader import (
    assert_sql_ident,
    catalog_status,
    enabled_tabs,
    load_geography_catalog_raw,
)
from tables import GEO_SCHEMA

_bulk_cache_by_ent: Dict[str, Dict[str, Any]] = {}


def invalidate_texto_cache() -> None:
    _bulk_cache_by_ent.clear()


def _norm_ent(cve_ent: Optional[str]) -> str:
    raw = (cve_ent or "").strip()
    if not raw:
        return ""
    digits = "".join(ch for ch in raw if ch.isdigit())
    return digits.zfill(2)[-2:] if digits else ""


def resolve_contexto_ent(cve_ent: Optional[str] = None) -> str:
    """Entidad activa para textos de c_contexto (normalize_cve_ent / TerritoryResolver)."""
    from amigo.settings import get_amigo_settings
    from amigo.territory_resolver import TerritoryNotFoundError, normalize_cve_ent

    settings = get_amigo_settings()
    source = (settings.get("indicators_data_source") or "legacy").strip().lower()
    if source in ("amigo", "dual"):
        try:
            from amigo.territory_resolver import TerritoryResolver

            ctx = TerritoryResolver().resolve(cve_ent=cve_ent)
            return ctx.cve_ent
        except Exception:
            pass

    try:
        return normalize_cve_ent(cve_ent, settings=settings)
    except TerritoryNotFoundError:
        # Legacy / catálogo: solo si hay cve_ent explícito o default estatal.
        ent = _norm_ent(cve_ent) or _norm_ent(settings.get("default_ent"))
        if ent:
            return ent
        catalog = load_geography_catalog_raw(cve_ent=cve_ent)
        defaults = catalog.get("defaults") or {}
        catalog_ent = _norm_ent(str(defaults.get("ent_value") or ""))
        if catalog_ent:
            return catalog_ent
        raise


def health_payload() -> Dict[str, Any]:
    cat = catalog_status()
    db_ok = False
    db_detail: Dict[str, Any] = {"ok": False}
    try:
        catalog = load_geography_catalog_raw()
        defaults = catalog.get("defaults") or {}
        tabs = enabled_tabs(catalog)
        sample_table = None
        if tabs:
            sample_table = (tabs[0].get("text") or {}).get("table")
        if sample_table:
            assert_sql_ident(sample_table, label="table")
            with get_geo_db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        f"""
                        SELECT 1
                          FROM information_schema.tables
                         WHERE table_schema = %s AND table_name = %s
                         LIMIT 1
                        """,
                        (GEO_SCHEMA, sample_table),
                    )
                    db_ok = cur.fetchone() is not None
            db_detail = {
                "ok": db_ok,
                "schema": GEO_SCHEMA,
                "sample_table": sample_table,
                "ent_value": defaults.get("ent_value"),
                "resolved_ent": resolve_contexto_ent(),
            }
        else:
            db_detail = {"ok": False, "error": "NO_TABS"}
    except Exception as exc:
        db_detail = {"ok": False, "error": str(exc)}

    return {
        "engine": ENGINE_NAME,
        "version": __version__,
        "enabled": True,
        "capabilities": [
            "tabs",
            "macro_map",
            "detail_map",
            "visor_layers",
            "dynamic_text",
            "legend",
        ],
        "catalog": cat,
        "contexto_db": db_detail,
    }


def _group_tabs(
    tabs: List[Dict[str, Any]],
    defaults: Dict[str, Any],
    ent_val: str,
) -> List[Tuple[str, str, str, str, List[Tuple[str, str]]]]:
    """Agrupa pestañas por (table, key_column, ent_column, ent_value) → [(tab_id, field)]."""
    groups: Dict[Tuple[str, str, str, str], List[Tuple[str, str]]] = {}
    ent_col = assert_sql_ident(
        str(defaults.get("ent_column") or "ent"), label="ent_column"
    )
    ent_filter = str(ent_val or defaults.get("ent_value") or "").strip()
    if not ent_filter:
        raise ValueError("ent_value / cve_ent requerido para textos de contexto")
    for tab in tabs:
        text = tab.get("text") or {}
        table = assert_sql_ident(str(text.get("table") or ""), label="table")
        field = assert_sql_ident(str(text.get("field") or ""), label="field")
        key = assert_sql_ident(
            str(text.get("key_column") or defaults.get("key_column") or "cve_mun"),
            label="key_column",
        )
        gkey = (table, key, ent_col, ent_filter)
        groups.setdefault(gkey, []).append((tab["id"], field))
    return [(t, k, e, v, fields) for (t, k, e, v), fields in groups.items()]


def _norm_cve(cve: Any) -> str:
    digits = "".join(ch for ch in str(cve or "") if ch.isdigit())
    if not digits:
        return ""
    return digits[-3:].zfill(3) if len(digits) >= 3 else digits.zfill(3)


def _load_bulk_rows(cve_ent: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    ent_val = resolve_contexto_ent(cve_ent)
    catalog = load_geography_catalog_raw(cve_ent=cve_ent or ent_val)
    defaults = catalog.get("defaults") or {}
    tabs = enabled_tabs(catalog)
    cache_key = str(
        [
            ent_val,
            [
                (
                    t["id"],
                    (t.get("text") or {}).get("table"),
                    (t.get("text") or {}).get("field"),
                    (t.get("text") or {}).get("key_column"),
                )
                for t in tabs
            ],
            defaults.get("ent_column"),
        ]
    )
    cached = _bulk_cache_by_ent.get(ent_val)
    if cached and cached.get("key") == cache_key and cached.get("rows") is not None:
        return cached["rows"]

    rows: Dict[str, Dict[str, Any]] = {}
    for table, key_col, ent_col, ent_filter, fields in _group_tabs(
        tabs, defaults, ent_val
    ):
        field_names = sorted({f for _, f in fields})
        select_cols = ", ".join(
            [f"TRIM({key_col}::text) AS _key"]
            + [f"{f} AS {f}" for f in field_names]
        )
        sql = f"""
          SELECT {select_cols}
            FROM {GEO_SCHEMA}.{table}
           WHERE TRIM({ent_col}::text) = %s
        """
        with get_geo_db_for_ent(cve_ent or ent_val) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (ent_filter,))
                for db_row in cur.fetchall():
                    cve = _norm_cve(db_row.get("_key"))
                    if not cve:
                        continue
                    out = rows.setdefault(cve, {})
                    for tab_id, field in fields:
                        out[tab_id] = db_row.get(field)

    _bulk_cache_by_ent[ent_val] = {"key": cache_key, "rows": rows}
    return rows


def get_contexto_row(
    cve_mun: str, cve_ent: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    cve = _norm_cve(cve_mun)
    if not cve:
        return None
    return _load_bulk_rows(cve_ent).get(cve)


def get_contexto_all(cve_ent: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    return _load_bulk_rows(cve_ent)


def public_catalog_payload(cve_ent: Optional[str] = None) -> Dict[str, Any]:
    ent_val = resolve_contexto_ent(cve_ent)
    cat = load_geography_catalog_raw(cve_ent=cve_ent or ent_val)
    tabs = enabled_tabs(cat)
    return {
        "ok": True,
        "engine": ENGINE_NAME,
        "version": __version__,
        "catalog": {
            "version": cat.get("version"),
            "menu": cat.get("menu"),
            "layout": cat.get("layout"),
            "defaults": cat.get("defaults"),
            "tabs": tabs,
        },
        "cve_ent": ent_val,
    }
