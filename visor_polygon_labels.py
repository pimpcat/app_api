"""Puntos de etiqueta para polígonos del visor (una etiqueta por feature, sin duplicados MVT)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from database import get_geo_db
from tables import qualified_geo
from utils import is_mun_cve3, mun_where_sql, norm_cve_mun, quote_ident
from visor_attribute_filter import attribute_filter_where_sql, parse_attribute_filter
from visor_catalog_loader import load_visor_catalog_raw

_IDENT_RE = __import__("re").compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def _safe_column(name: str) -> str:
    raw = (name or "").strip()
    if not raw or not _IDENT_RE.match(raw):
        raise ValueError(f"COLUMN_INVALID:{raw}")
    return quote_ident(raw)


def _label_source(entry: Dict[str, Any]) -> str:
    labels = entry.get("labels") or {}
    source = str(labels.get("source") or "").strip().lower()
    if source in ("vector", "mvt", "tile"):
        return "vector"
    if source == "centroid":
        return "centroid"
    geometry = str(entry.get("geometry") or "").strip().lower()
    return "centroid" if geometry == "polygon" else "vector"


def polygon_label_geojson(
    layer_id: str,
    cve_mun: Optional[str] = None,
    *,
    state_wide: bool = False,
) -> Dict[str, Any]:
    """
    FeatureCollection de puntos (ST_PointOnSurface) para etiquetar polígonos sin
    duplicar texto por tesela vectorial.
    """
    lid = (layer_id or "").strip().lower()
    raw = load_visor_catalog_raw()
    layers = raw.get("layers") or {}
    entry = layers.get(lid)
    if not isinstance(entry, dict):
        raise ValueError("LAYER_NOT_FOUND")

    labels = entry.get("labels") or {}
    if labels.get("enabled") is False:
        return _empty_fc(lid, cve_mun, state_wide)

    if _label_source(entry) != "centroid":
        raise ValueError("NOT_CENTROID_LABELS")

    geometry = str(entry.get("geometry") or "").strip().lower()
    if geometry != "polygon":
        raise ValueError("NOT_POLYGON_LAYER")

    from visor_catalog_validate import collect_label_field_columns

    label_cols = collect_label_field_columns(labels)
    field = str(labels.get("field") or (label_cols[0] if label_cols else "")).strip()
    if not field and not label_cols:
        raise ValueError("LABEL_FIELD_REQUIRED")
    if field and field not in label_cols:
        label_cols = [field, *label_cols]

    data = entry.get("data") or {}
    table = str(data.get("table") or "").strip().lower()
    if not table:
        raise ValueError("TABLE_REQUIRED")

    search = entry.get("search") or {}
    id_col = str(labels.get("id_column") or search.get("id_column") or "gid").strip()

    cve = norm_cve_mun(cve_mun or "")
    mun_f = data.get("mun_filter")
    scoped = (
        not state_wide
        and bool(cve and is_mun_cve3(cve))
        and mun_f is not False
    )

    q_table = qualified_geo(table)
    q_id = _safe_column(id_col)
    geom_col = str(data.get("geom_column") or "the_geom").strip() or "the_geom"
    q_geom = quote_ident(geom_col)
    col_aliases = [(c, f"lbl_{i}") for i, c in enumerate(label_cols)]
    select_cols = ", ".join(
        f"TRIM({_safe_column(c)}::text) AS {alias}" for c, alias in col_aliases
    )
    nonempty = " OR ".join(
        f"TRIM(COALESCE({_safe_column(c)}::text, '')) <> ''" for c, _ in col_aliases
    )

    where_parts = [
        f"{q_geom} IS NOT NULL",
        f"({nonempty})",
    ]
    params: Dict[str, Any] = {}
    if scoped:
        with_cvegeo = data.get("mun_filter_cvegeo") is not False
        where_parts.append(mun_where_sql("", with_cvegeo=with_cvegeo))
        params["cve"] = cve

    attr_f = parse_attribute_filter(data)
    if attr_f:
        attr_sql, attr_params = attribute_filter_where_sql(attr_f)
        if attr_sql:
            where_parts.append(attr_sql)
            params.update(attr_params)

    where_sql = " AND ".join(where_parts)
    sql = f"""
        SELECT TRIM({q_id}::text) AS feat_id,
               {select_cols},
               ST_X(ST_Transform(ST_PointOnSurface({q_geom}), 4326)) AS lon,
               ST_Y(ST_Transform(ST_PointOnSurface({q_geom}), 4326)) AS lat
          FROM {q_table}
         WHERE {where_sql}
    """

    features: List[Dict[str, Any]] = []
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params or None)
            rows = cur.fetchall()

    for row in rows:
        lon, lat = row.get("lon"), row.get("lat")
        if lon is None or lat is None:
            continue
        props: Dict[str, Any] = {}
        has_text = False
        for col, alias in col_aliases:
            text = (row.get(alias) or "").strip()
            if text:
                has_text = True
            props[col] = text
            props[col.upper()] = text
        if not has_text:
            continue
        feat_id = row.get("feat_id")
        if feat_id is not None and str(feat_id).strip():
            props[id_col] = str(feat_id).strip()
            props[id_col.upper()] = str(feat_id).strip()
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [float(lon), float(lat)]},
                "properties": props,
            }
        )

    return {
        "ok": True,
        "layer_id": lid,
        "cve_mun": cve if scoped else None,
        "state_wide": state_wide,
        "count": len(features),
        "featureCollection": {"type": "FeatureCollection", "features": features},
    }


def _empty_fc(layer_id: str, cve_mun: Optional[str], state_wide: bool) -> Dict[str, Any]:
    cve = norm_cve_mun(cve_mun or "")
    return {
        "ok": True,
        "layer_id": layer_id,
        "cve_mun": cve if cve and not state_wide else None,
        "state_wide": state_wide,
        "count": 0,
        "featureCollection": {"type": "FeatureCollection", "features": []},
    }
