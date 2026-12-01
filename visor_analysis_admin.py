"""Administración del catálogo de análisis espacial (Visor Studio → pestaña Análisis espacial).

- Censales (INV / ITER): ``analysis_catalog.json → layers.<id>.sections`` y ``ui``.
- DENUE / CLUES: ``analysis_catalog.json → shared.<familia>`` (detalle, sumas, desglose)
  y ``catalog.json → capabilities.spatial_analysis`` por capa.
- Elementos de análisis por reglas: ``analysis_catalog.json → elements.<id>`` (solo análisis,
  no se publican en el mapa).

Tabla, geometría, SRID y join de ITER no se editan desde aquí.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional

from config_io import list_stamped_backups, save_json_atomic
from database import get_geo_db
from tables import T_CLUES, T_DENUE
from visor_analysis_loader import (
    SHARED_FAMILIES,
    analysis_catalog_path,
    invalidate_analysis_catalog_cache,
    load_analysis_catalog_raw,
)

logger = logging.getLogger(__name__)

LOCKED_KEYS = ("id", "tabla", "geom_column", "srid_almacenamiento", "geom_tabla", "join_column", "modo", "grupo")
FAMILY_TABLES = {"denue": T_DENUE, "clues": T_CLUES}
MAX_SECTIONS = 30
MAX_FIELDS = 300
MAX_DETAIL_COLUMNS = 40
_NUMERIC_TYPES = frozenset({"smallint", "integer", "bigint", "numeric", "double precision", "real"})
_TEXT_TYPES = frozenset({"character varying", "text", "character"})
_GEOM_UDT = frozenset({"geometry", "geography"})


def _catalog_file() -> Path:
    return Path(analysis_catalog_path())


def _raw_copy() -> Dict[str, Any]:
    return json.loads(json.dumps(load_analysis_catalog_raw()))


def _refresh_engine() -> None:
    invalidate_analysis_catalog_cache()
    try:
        from spatial_analysis import refresh_capas_analisis

        refresh_capas_analisis()
    except Exception:
        logger.exception("No se pudo refrescar CAPAS_ANALISIS tras guardar")


def _save(data: Dict[str, Any]) -> Dict[str, Any]:
    result = save_json_atomic(_catalog_file(), data)
    _refresh_engine()
    return result


# ------------------------------------------------------------------ lectura ---

def table_columns(table: str) -> List[Dict[str, Any]]:
    from tables import GEO_SCHEMA

    with get_geo_db() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT column_name, data_type, udt_name
              FROM information_schema.columns
             WHERE table_schema = %s AND table_name = %s
             ORDER BY ordinal_position
            """,
            (GEO_SCHEMA, table),
        )
        rows = cur.fetchall() or []
    out: List[Dict[str, Any]] = []
    for r in rows:
        name = str(r.get("column_name") or "").lower()
        udt = str(r.get("udt_name") or "").lower()
        tipo = str(r.get("data_type") or "").lower()
        if not name or udt in _GEOM_UDT:
            continue
        out.append(
            {
                "name": name,
                "type": tipo,
                "numeric": tipo in _NUMERIC_TYPES,
                "aggregatable": tipo in _NUMERIC_TYPES or tipo in _TEXT_TYPES,
            }
        )
    return out


def _source_table(source: str) -> str:
    key = (source or "").strip().lower()
    if key in FAMILY_TABLES:
        return FAMILY_TABLES[key]
    entry = (load_analysis_catalog_raw().get("layers") or {}).get(key)
    if not isinstance(entry, dict):
        raise ValueError("ANALYSIS_SOURCE_NOT_FOUND")
    return str(entry.get("tabla") or key)


def columns_for_source(source: str) -> Dict[str, Any]:
    table = _source_table(source)
    cols = table_columns(table)
    if not cols:
        raise ValueError(f"TABLE_NOT_FOUND:{table}")
    return {"source": source, "table": table, "columns": cols}


def _family_layers(family: str) -> List[Dict[str, Any]]:
    from visor_catalog_loader import load_visor_catalog_raw

    table = FAMILY_TABLES[family]
    out: List[Dict[str, Any]] = []
    for layer_id, entry in (load_visor_catalog_raw().get("layers") or {}).items():
        if not isinstance(entry, dict):
            continue
        data = entry.get("data") or {}
        if str(data.get("table") or "").lower() != table:
            continue
        if family == "denue" and not (data.get("filter") or {}).get("codigo_act"):
            continue
        out.append(
            {
                "id": str(layer_id),
                "label": entry.get("label") or str(layer_id),
                "enabled": bool((entry.get("capabilities") or {}).get("spatial_analysis")),
            }
        )
    out.sort(key=lambda x: str(x["label"]).lower())
    return out


def _studio_layers() -> List[Dict[str, Any]]:
    from visor_catalog_loader import load_visor_catalog_raw

    out: List[Dict[str, Any]] = []
    family_tables = set(FAMILY_TABLES.values())
    for layer_id, entry in (load_visor_catalog_raw().get("layers") or {}).items():
        if not isinstance(entry, dict):
            continue
        spatial = entry.get("spatial_analysis")
        table = str((entry.get("data") or {}).get("table") or "").lower()
        if not isinstance(spatial, dict) or not spatial or table in family_tables:
            continue
        out.append(
            {
                "id": str(layer_id),
                "label": entry.get("label") or str(layer_id),
                "modo": spatial.get("modo") or "",
                "enabled": bool((entry.get("capabilities") or {}).get("spatial_analysis")),
            }
        )
    out.sort(key=lambda x: str(x["label"]).lower())
    return out


def admin_state() -> Dict[str, Any]:
    raw = load_analysis_catalog_raw()
    censales = []
    for layer_id, entry in (raw.get("layers") or {}).items():
        if not isinstance(entry, dict):
            continue
        censales.append(
            {
                "id": str(layer_id),
                "etiqueta": entry.get("etiqueta") or str(layer_id),
                "descripcion": entry.get("descripcion") or "",
                "locked": {k: entry.get(k) for k in LOCKED_KEYS if entry.get(k) is not None},
                "sections": entry.get("sections") or [],
                "ui": entry.get("ui") or {},
            }
        )
    shared = raw.get("shared") or {}
    path = _catalog_file()
    return {
        "ok": True,
        "catalog_path": str(path),
        "backups": len(list_stamped_backups(path)),
        "censales": censales,
        "families": {
            fam: {
                "table": FAMILY_TABLES[fam],
                "config": shared.get(fam) if isinstance(shared.get(fam), dict) else {},
                "layers": _family_layers(fam),
            }
            for fam in SHARED_FAMILIES
        },
        "studio_layers": _studio_layers(),
        "elements": list_elements(),
    }


# --------------------------------------------------------------- validación ---

def _col_index(table: str) -> Dict[str, Dict[str, Any]]:
    cols = table_columns(table)
    if not cols:
        raise ValueError(f"TABLE_NOT_FOUND:{table}")
    return {c["name"]: c for c in cols}


def _clean_text(value: Any, *, max_len: int = 200) -> str:
    return str(value or "").strip()[:max_len]


def _validate_fields(
    fields: Any, cols: Dict[str, Dict[str, Any]], *, where: str, seen: set
) -> List[Dict[str, str]]:
    if not isinstance(fields, list):
        raise ValueError(f"FIELDS_INVALID:{where}")
    out: List[Dict[str, str]] = []
    for f in fields:
        if not isinstance(f, dict):
            raise ValueError(f"FIELDS_INVALID:{where}")
        col = _clean_text(f.get("columna"), max_len=63).lower()
        if col not in cols:
            raise ValueError(f"COLUMN_NOT_FOUND:{col or '?'}")
        if not cols[col]["aggregatable"]:
            raise ValueError(f"COLUMN_NOT_NUMERIC:{col}")
        if col in seen:
            raise ValueError(f"COLUMN_DUPLICATED:{col}")
        seen.add(col)
        agg = _clean_text(f.get("agregacion")).lower() or "sum"
        if agg not in ("sum", "avg"):
            raise ValueError(f"AGGREGATION_INVALID:{col}")
        out.append({"columna": col, "etiqueta": _clean_text(f.get("etiqueta")) or col, "agregacion": agg})
    return out


def _validate_ui(ui: Any) -> Dict[str, str]:
    if not isinstance(ui, dict):
        return {}
    out = {}
    for key in ("unidad_registro", "empty_msg"):
        val = _clean_text(ui.get(key), max_len=400)
        if val:
            out[key] = val
    return out


def validate_censal(layer_id: str, sections: Any, ui: Any) -> Dict[str, Any]:
    table = _source_table(layer_id)
    cols = _col_index(table)
    if not isinstance(sections, list) or not sections:
        raise ValueError("SECTIONS_EMPTY")
    if len(sections) > MAX_SECTIONS:
        raise ValueError("SECTIONS_TOO_MANY")
    seen: set = set()
    clean_sections = []
    for i, sec in enumerate(sections, start=1):
        if not isinstance(sec, dict):
            raise ValueError("SECTIONS_INVALID")
        titulo = _clean_text(sec.get("titulo"))
        if not titulo:
            raise ValueError(f"SECTION_TITLE_EMPTY:{i}")
        campos = _validate_fields(sec.get("campos"), cols, where=titulo, seen=seen)
        if not campos:
            raise ValueError(f"SECTION_EMPTY:{titulo}")
        clean_sections.append({"titulo": titulo, "campos": campos})
    if len(seen) > MAX_FIELDS:
        raise ValueError("FIELDS_TOO_MANY")
    return {"sections": clean_sections, "ui": _validate_ui(ui)}


def validate_shared(family: str, cfg: Any) -> Dict[str, Any]:
    fam = (family or "").strip().lower()
    if fam not in FAMILY_TABLES:
        raise ValueError("FAMILY_INVALID")
    if not isinstance(cfg, dict):
        raise ValueError("CONFIG_INVALID")
    cols = _col_index(FAMILY_TABLES[fam])
    out: Dict[str, Any] = {}

    detail = []
    seen_detail: set = set()
    for d in cfg.get("detail_columns") or []:
        if not isinstance(d, dict):
            raise ValueError("DETAIL_INVALID")
        col = _clean_text(d.get("columna"), max_len=63).lower()
        if col not in cols:
            raise ValueError(f"COLUMN_NOT_FOUND:{col or '?'}")
        if col in seen_detail:
            continue
        seen_detail.add(col)
        detail.append({"columna": col, "etiqueta": _clean_text(d.get("etiqueta")) or col})
    if len(detail) > MAX_DETAIL_COLUMNS:
        raise ValueError("DETAIL_TOO_MANY")
    if detail:
        out["detail_columns"] = detail

    campos = _validate_fields(cfg.get("conteo_campos") or [], cols, where="conteo", seen=set())
    from spatial_analysis import _RESERVED_RESULT_COLUMNS

    for c in campos:
        if c["columna"] in _RESERVED_RESULT_COLUMNS:
            raise ValueError(f"COLUMN_RESERVED:{c['columna']}")
    if campos:
        out["conteo_campos"] = campos

    bd = cfg.get("breakdown")
    if isinstance(bd, dict) and _clean_text(bd.get("columna")):
        col = _clean_text(bd.get("columna"), max_len=63).lower()
        if col not in cols:
            raise ValueError(f"COLUMN_NOT_FOUND:{col}")
        label_col = _clean_text(bd.get("columna_etiqueta"), max_len=63).lower()
        if label_col and label_col not in cols:
            raise ValueError(f"COLUMN_NOT_FOUND:{label_col}")
        try:
            max_items = int(bd.get("max_items") or 20)
        except (TypeError, ValueError):
            max_items = 20
        from spatial_analysis import BREAKDOWN_MAX_ITEMS

        entry = {
            "columna": col,
            "etiqueta": _clean_text(bd.get("etiqueta")) or col,
            "max_items": max(1, min(BREAKDOWN_MAX_ITEMS, max_items)),
        }
        if label_col:
            entry["columna_etiqueta"] = label_col
        out["breakdown"] = entry
    return out


# ---------------------------------------------------------------- escritura ---

def save_censal(layer_id: str, sections: Any, ui: Any) -> Dict[str, Any]:
    key = (layer_id or "").strip().lower()
    clean = validate_censal(key, sections, ui)
    data = _raw_copy()
    entry = (data.get("layers") or {}).get(key)
    if not isinstance(entry, dict):
        raise ValueError("ANALYSIS_SOURCE_NOT_FOUND")
    entry["sections"] = clean["sections"]
    if clean["ui"]:
        entry["ui"] = clean["ui"]
    else:
        entry.pop("ui", None)
    _save(data)
    n = sum(len(s["campos"]) for s in clean["sections"])
    return {"ok": True, "id": key, "sections": len(clean["sections"]), "fields": n}


def save_shared(family: str, cfg: Any) -> Dict[str, Any]:
    fam = (family or "").strip().lower()
    clean = validate_shared(fam, cfg)
    data = _raw_copy()
    shared = data.setdefault("shared", {})
    if clean:
        shared[fam] = clean
    else:
        shared.pop(fam, None)
    _save(data)
    return {"ok": True, "family": fam, "config": clean}


def set_layer_enabled(layer_id: str, enabled: bool) -> Dict[str, Any]:
    from visor_catalog_writer import load_catalog_mutable, save_catalog

    key = (layer_id or "").strip()
    catalog = load_catalog_mutable()
    entry = (catalog.get("layers") or {}).get(key)
    if not isinstance(entry, dict):
        raise ValueError("LAYER_NOT_FOUND")
    table = str((entry.get("data") or {}).get("table") or "").lower()
    if table not in FAMILY_TABLES.values():
        raise ValueError("LAYER_NOT_IN_FAMILY")
    entry.setdefault("capabilities", {})["spatial_analysis"] = bool(enabled)
    save_catalog(catalog)
    _refresh_engine()
    return {"ok": True, "id": key, "enabled": bool(enabled)}


# ----------------------------------------------------- elementos por reglas ---

MAX_ELEMENTS = 200
_ELEMENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,39}$")
_SAMPLE_COLUMNS = {"denue": ("codigo_act", "nombre_act")}


def _slug(text: str) -> str:
    norm = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", norm.lower()).strip("_")[:40]


def _element_summary(key: str, el: Dict[str, Any]) -> Dict[str, Any]:
    from analysis_rule_filter import describe_rule_filter
    from visor_analysis_loader import ELEMENT_ID_PREFIX

    filt = el.get("filter") if isinstance(el.get("filter"), dict) else {"groups": []}
    return {
        "id": key,
        "capa_id": f"{ELEMENT_ID_PREFIX}{key}",
        "etiqueta": el.get("etiqueta") or key,
        "descripcion": el.get("descripcion") or "",
        "familia": el.get("familia") or "denue",
        "enabled": el.get("enabled") is not False,
        "filter": filt,
        "resumen": describe_rule_filter(filt),
    }


def list_elements() -> List[Dict[str, Any]]:
    from visor_analysis_loader import analysis_elements_raw

    items = [_element_summary(k, v) for k, v in analysis_elements_raw().items()]
    items.sort(key=lambda x: str(x["etiqueta"]).lower())
    return items


def validate_element(body: Any) -> Dict[str, Any]:
    from analysis_rule_filter import validate_rule_filter

    if not isinstance(body, dict):
        raise ValueError("ELEMENT_INVALID")
    fam = _clean_text(body.get("familia"), max_len=20).lower() or "denue"
    if fam not in FAMILY_TABLES:
        raise ValueError("FAMILY_INVALID")
    etiqueta = _clean_text(body.get("etiqueta"), max_len=120)
    if not etiqueta:
        raise ValueError("ELEMENT_LABEL_EMPTY")
    filt = validate_rule_filter(body.get("filter"), _col_index(FAMILY_TABLES[fam]))
    return {
        "etiqueta": etiqueta,
        "descripcion": _clean_text(body.get("descripcion"), max_len=400),
        "familia": fam,
        "enabled": body.get("enabled") is not False,
        "filter": filt,
    }


def save_element(element_id: Optional[str], body: Any) -> Dict[str, Any]:
    clean = validate_element(body)
    data = _raw_copy()
    elements = data.setdefault("elements", {})
    if element_id:
        key = (element_id or "").strip().lower()
        if key not in elements:
            raise ValueError("ELEMENT_NOT_FOUND")
    else:
        base = _slug(_clean_text((body or {}).get("id")) or clean["etiqueta"]) or "elemento"
        if not base[0].isalnum():
            base = f"e{base}"
        key, n = base, 2
        while key in elements:
            suffix = f"_{n}"
            key = f"{base[: 40 - len(suffix)]}{suffix}"
            n += 1
        if len(elements) >= MAX_ELEMENTS:
            raise ValueError("ELEMENTS_TOO_MANY")
    if not _ELEMENT_ID_RE.match(key):
        raise ValueError("ELEMENT_ID_INVALID")
    elements[key] = clean
    _save(data)
    return {"ok": True, "element": _element_summary(key, clean)}


def delete_element(element_id: str) -> Dict[str, Any]:
    key = (element_id or "").strip().lower()
    data = _raw_copy()
    elements = data.get("elements") or {}
    if key not in elements:
        raise ValueError("ELEMENT_NOT_FOUND")
    elements.pop(key)
    data["elements"] = elements
    _save(data)
    return {"ok": True, "id": key}


def preview_element(body: Any) -> Dict[str, Any]:
    """Cuenta registros que cumplen las reglas en toda la tabla (sin polígono)."""
    from analysis_rule_filter import rule_filter_where_sql
    from tables import qualified_geo

    clean = validate_element({**(body or {}), "etiqueta": (body or {}).get("etiqueta") or "preview"})
    fam = clean["familia"]
    where_sql, params = rule_filter_where_sql(clean["filter"], alias="t", param_prefix="pv")
    q_tbl = qualified_geo(FAMILY_TABLES[fam])
    muestra: List[Dict[str, Any]] = []
    with get_geo_db() as conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout = '20s'")
        cur.execute(f"SELECT COUNT(*) AS n FROM {q_tbl} t WHERE {where_sql}", params)
        total = int((cur.fetchone() or {}).get("n") or 0)
        sample = _SAMPLE_COLUMNS.get(fam)
        if total and sample:
            from utils import quote_ident

            code_col, label_col = (quote_ident(c) for c in sample)
            cur.execute(
                f"""
                SELECT TRIM(t.{code_col}::text) AS valor,
                       MIN(TRIM(t.{label_col}::text)) AS etiqueta,
                       COUNT(*) AS total
                  FROM {q_tbl} t
                 WHERE {where_sql}
                 GROUP BY 1
                 ORDER BY 3 DESC
                 LIMIT 15
                """,
                params,
            )
            muestra = [
                {"valor": r.get("valor"), "etiqueta": r.get("etiqueta"), "total": int(r.get("total") or 0)}
                for r in cur.fetchall() or []
            ]
    return {"ok": True, "familia": fam, "total": total, "muestra": muestra}


def search_values(
    family: str, column: str, *, q: str = "", label_column: str = "", limit: int = 50
) -> Dict[str, Any]:
    """Valores distintos (con etiqueta opcional y conteo) para armar reglas «es alguno de»."""
    from tables import qualified_geo
    from utils import quote_ident

    fam = (family or "").strip().lower()
    if fam not in FAMILY_TABLES:
        raise ValueError("FAMILY_INVALID")
    cols = _col_index(FAMILY_TABLES[fam])
    col = (column or "").strip().lower()
    if col not in cols:
        raise ValueError(f"COLUMN_NOT_FOUND:{col or '?'}")
    lbl = (label_column or "").strip().lower()
    if lbl and lbl not in cols:
        raise ValueError(f"COLUMN_NOT_FOUND:{lbl}")
    lim = max(1, min(int(limit or 50), 200))
    q_tbl = qualified_geo(FAMILY_TABLES[fam])
    raw_col = f"TRIM(t.{quote_ident(col)}::text)"
    val_expr = (
        f"regexp_replace({raw_col}, '[^0-9]', '', 'g')" if col == "codigo_act" else raw_col
    )
    lbl_expr = f"TRIM(t.{quote_ident(lbl)}::text)" if lbl else "NULL::text"
    params: Dict[str, Any] = {"lim": lim}
    search_sql = ""
    text = _clean_text(q, max_len=80)
    if text:
        params["q"] = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        search_sql = f" AND ({raw_col} ILIKE %(q)s" + (f" OR {lbl_expr} ILIKE %(q)s)" if lbl else ")")
    with get_geo_db() as conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout = '20s'")
        cur.execute(
            f"""
            SELECT {val_expr} AS valor, MIN({lbl_expr}) AS etiqueta, COUNT(*) AS total
              FROM {q_tbl} t
             WHERE t.{quote_ident(col)} IS NOT NULL AND {raw_col} <> ''{search_sql}
             GROUP BY 1
             ORDER BY 3 DESC, 1
             LIMIT %(lim)s
            """,
            params,
        )
        rows = cur.fetchall() or []
    return {
        "ok": True,
        "familia": fam,
        "column": col,
        "label_column": lbl or None,
        "values": [
            {"valor": r.get("valor"), "etiqueta": r.get("etiqueta"), "total": int(r.get("total") or 0)}
            for r in rows
            if r.get("valor")
        ],
    }


def restore_previous() -> Dict[str, Any]:
    path = _catalog_file()
    stamped = list_stamped_backups(path)
    if not stamped:
        raise ValueError("NO_BACKUPS")
    prev = stamped[-1]
    data = json.loads(prev.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "layers" not in data:
        raise ValueError("BACKUP_INVALID")
    _save(data)
    return {"ok": True, "restored_from": prev.name}
