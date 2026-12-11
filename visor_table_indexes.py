"""Índices sugeridos y aplicación segura para tablas PostGIS del visor."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set, Tuple

from psycopg import sql

from config import get_settings
from database import get_geo_db

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$", re.I)

BY_ATTRIBUTE_PRESETS = frozenset(
    {
        "point_by_attribute",
        "line_by_attribute",
        "polygon_by_attribute",
        "point_symbol_by_attribute",
    }
)


def _validate_table(table: str) -> str:
    name = (table or "").strip()
    if not name or not name.replace("_", "").isalnum():
        raise ValueError("INVALID_TABLE")
    return name


def _validate_ident(name: str) -> str:
    ident = (name or "").strip()
    if not ident or not _IDENT_RE.match(ident):
        raise ValueError("INVALID_IDENTIFIER")
    return ident


def _schema() -> str:
    return get_settings().get("geo_schema") or "geo"


def _assert_publishable_table(table: str) -> None:
    from visor_catalog_admin_service import catalog_table_names, fetch_martin_table_ids

    name = table.lower()
    try:
        martin_ids = {t.lower() for t in fetch_martin_table_ids()}
    except RuntimeError:
        martin_ids = set()
    in_catalog = name in catalog_table_names()
    if name not in martin_ids and not in_catalog:
        raise ValueError("TABLE_NOT_PUBLISHABLE")


def _table_has_column(table: str, column: str) -> bool:
    schema = _schema()
    col = (column or "").strip()
    if not col:
        return False
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1
                  FROM information_schema.columns
                 WHERE table_schema = %s
                   AND table_name = %s
                   AND column_name = %s
                 LIMIT 1
                """,
                (schema, table, col),
            )
            return cur.fetchone() is not None


def suggested_index_name(
    table: str, column: str, *, gist: bool = False, method: Optional[str] = None
) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", f"{table}_{column}", flags=re.I)[:48]
    method_l = (method or ("gist" if gist else "btree")).lower()
    if method_l == "gist" or gist:
        return f"idx_{slug}_gist"[:63]
    if method_l in ("gin_trgm", "gin"):
        return f"idx_{slug}_trgm"[:63]
    return f"idx_{slug}"[:63]


def _parse_indexdef(index_def: Optional[str]) -> Tuple[str, List[str]]:
    """Extrae método (gist/btree/…) y columnas desde pg_indexes.indexdef."""
    if not index_def:
        return "btree", []
    text = index_def.strip()
    method_m = re.search(r"USING\s+(\w+)", text, re.I)
    method = (method_m.group(1) if method_m else "btree").lower()

    inner: Optional[str] = None
    using_m = re.search(r"USING\s+\w+\s*\(([^)]+)\)", text, re.I)
    if using_m:
        inner = using_m.group(1)
    else:
        plain_m = re.search(r'ON\s+[\w."`]+\s*\(([^)]+)\)\s*$', text, re.I)
        if plain_m:
            inner = plain_m.group(1)

    cols: List[str] = []
    if inner:
        for part in inner.split(","):
            token = part.strip().strip('"')
            if re.match(r"^[a-z_][a-z0-9_]*$", token, re.I):
                cols.append(token)
            else:
                col_m = re.search(r"\b([a-z_][a-z0-9_]*)\s*$", token, re.I)
                if col_m:
                    cols.append(col_m.group(1))
    return method, cols


def _column_in_indexdef(index_def: str, column: str) -> bool:
    if not index_def or not column:
        return False
    col = column.strip()
    if not col:
        return False
    return bool(re.search(rf'["\']?{re.escape(col)}["\']?', index_def, re.I))


def _index_coverage(table: str) -> List[Dict[str, Any]]:
    """Índices reales de la tabla (pg_indexes); no depende del nombre sugerido por el wizard."""
    schema = _schema()
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT indexname AS index_name, indexdef AS index_def
                  FROM pg_indexes
                 WHERE schemaname = %s AND tablename = %s
                 ORDER BY indexname
                """,
                (schema, table),
            )
            rows = cur.fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        index_def = str(row.get("index_def") or "")
        method, cols = _parse_indexdef(index_def)
        out.append(
            {
                "index_name": row.get("index_name"),
                "method": method,
                "columns": cols,
                "index_def": index_def,
            }
        )
    return out


def list_table_indexes(table: str) -> Dict[str, Any]:
    name = _validate_table(table)
    _assert_publishable_table(name)
    schema = _schema()
    existing = [
        {
            "index_name": item.get("index_name"),
            "method": item.get("method"),
            "columns": item.get("columns") or [],
            "index_def": item.get("index_def"),
        }
        for item in _index_coverage(name)
    ]
    return {"table": name, "schema": schema, "existing_indexes": existing}


def _find_covering_index(
    coverage: List[Dict[str, Any]],
    column: str,
    method: str,
) -> Optional[Dict[str, Any]]:
    """True si ya hay un índice compatible en la columna (cualquier nombre)."""
    col_l = column.lower()
    method_l = (method or "btree").lower()
    for item in coverage:
        cols = [str(c).lower() for c in (item.get("columns") or [])]
        index_def = str(item.get("index_def") or "")
        idx_method = str(item.get("method") or "btree").lower()

        col_match = col_l in cols or _column_in_indexdef(index_def, col_l)
        if not col_match:
            continue

        if method_l == "gist":
            if idx_method == "gist" or re.search(r"USING\s+gist", index_def, re.I):
                return item
            continue

        if method_l in ("gin_trgm", "gin"):
            if idx_method == "gin" and (
                "gin_trgm_ops" in index_def.lower()
                or "trgm" in index_def.lower()
            ):
                return item
            continue

        if idx_method in ("gist", "spgist", "gin"):
            continue
        return item
    return None


def _build_sql(schema: str, table: str, column: str, index_name: str, method: str) -> str:
    sch = _validate_ident(schema)
    tbl = _validate_ident(table)
    idx = _validate_ident(index_name)
    col = _validate_ident(column)
    fq = f"{sch}.{tbl}"
    method_l = (method or "btree").lower()
    if method_l == "gist":
        return f"CREATE INDEX IF NOT EXISTS {idx} ON {fq} USING GIST ({col});"
    if method_l in ("gin_trgm", "gin"):
        return (
            f"CREATE EXTENSION IF NOT EXISTS pg_trgm;\n"
            f"CREATE INDEX IF NOT EXISTS {idx} ON {fq} USING GIN ({col} gin_trgm_ops);"
        )
    return f"CREATE INDEX IF NOT EXISTS {idx} ON {fq} ({col});"


ALLOWED_INDEX_METHODS = frozenset({"gist", "btree", "gin_trgm"})


def suggest_indexes(table: str, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    name = _validate_table(table)
    schema = _schema()
    entries: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str]] = set()

    def add(
        column: Optional[str],
        reason: str,
        *,
        gist: bool = False,
        method: Optional[str] = None,
    ) -> None:
        col = (column or "").strip()
        if not col:
            return
        try:
            _validate_ident(col)
        except ValueError:
            return
        method_l = (method or ("gist" if gist else "btree")).lower()
        if method_l not in ALLOWED_INDEX_METHODS:
            return
        key = (col.lower(), method_l)
        if key in seen:
            return
        seen.add(key)
        idx_name = suggested_index_name(name, col, gist=gist, method=method_l)
        entries.append(
            {
                "column": col,
                "method": method_l,
                "reason": reason,
                "index_name": idx_name,
                "sql": _build_sql(schema, name, col, idx_name, method_l),
            }
        )

    add("the_geom", "Intersección espacial (análisis, identify, exportación)", gist=True)

    data = payload.get("data") or {}
    if data.get("mun_filter") is not False:
        add("cve_mun", "Filtro municipal del visor (mun_filter: cve_mun)")

    filt = data.get("filter") or {}
    if isinstance(filt, dict) and filt.get("field"):
        add(str(filt["field"]), "Filtro de atributo en catálogo")
    if isinstance(filt, dict) and filt.get("codigo_act") is not None:
        add("codigo_act", "Filtro por actividad económica (codigo_act) en catálogo")

    style = payload.get("style") or {}
    preset = str(payload.get("style_preset") or "")
    if preset in BY_ATTRIBUTE_PRESETS and style.get("field"):
        add(str(style["field"]), "Estilo por atributo")

    # Buscador: btree en id; GIN trigram en columnas de texto (ILIKE '%…%').
    # Se deriva del bloque search del payload — no hardcodea DENUE ni tablas.
    search = payload.get("search") or {}
    if isinstance(search, dict) and search.get("enabled"):
        if search.get("id_column"):
            add(str(search["id_column"]), "Buscador (columna id / lookup)")
        text_cols: List[str] = []
        if search.get("name_column"):
            text_cols.append(str(search["name_column"]))
        for col in search.get("search_columns") or []:
            text_cols.append(str(col))
        for col in text_cols:
            add(
                col,
                "Buscador ILIKE (pg_trgm / gin_trgm_ops)",
                method="gin_trgm",
            )

    labels = payload.get("labels") or {}
    if isinstance(labels, dict):
        try:
            from visor_catalog_validate import collect_label_field_columns

            for col in collect_label_field_columns(labels):
                add(col, "Etiquetas en mapa")
        except Exception:
            if labels.get("field"):
                add(str(labels["field"]), "Etiquetas en mapa")

    hover = payload.get("hover") or {}
    if isinstance(hover, dict):
        for item in hover.get("fields") or []:
            if isinstance(item, str):
                add(item, "Hover (tooltip)")
            elif isinstance(item, dict):
                add(item.get("column") or item.get("field"), "Hover (tooltip)")

    caps = payload.get("capabilities") or {}
    spatial = payload.get("spatial_analysis") or {}
    if caps.get("spatial_analysis") and isinstance(spatial, dict):
        if spatial.get("modo") == "agregacion":
            for sec in spatial.get("sections") or []:
                if not isinstance(sec, dict):
                    continue
                for field in sec.get("campos") or []:
                    if isinstance(field, dict):
                        add(field.get("columna") or field.get("column"), "Análisis espacial (agregación)")
        if spatial.get("detail_table"):
            for field in spatial.get("detail_columns") or []:
                if isinstance(field, dict):
                    add(field.get("columna") or field.get("column"), "Análisis espacial (tabla detalle)")

    for col in data.get("export_columns") or []:
        add(str(col), "Exportación tabular")

    return entries


def build_index_plan(table: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    name = _validate_table(table)
    _assert_publishable_table(name)
    coverage = _index_coverage(name)
    suggestions = suggest_indexes(name, payload)
    for item in suggestions:
        match = _find_covering_index(coverage, item["column"], item["method"])
        item["exists"] = match is not None
        item["existing_index"] = match.get("index_name") if match else None
    base = list_table_indexes(name)
    base["suggestions"] = suggestions
    base["missing_count"] = sum(1 for s in suggestions if not s.get("exists"))
    return base


def apply_table_indexes(
    table: str,
    items: List[Dict[str, Any]],
    *,
    only_missing: bool = True,
) -> Dict[str, Any]:
    name = _validate_table(table)
    _assert_publishable_table(name)
    schema = _schema()
    coverage = _index_coverage(name)

    created: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []

    for raw in items or []:
        col = (raw.get("column") or "").strip()
        method = str(raw.get("method") or "btree").lower()
        reason = str(raw.get("reason") or "")
        idx_name = (raw.get("index_name") or "").strip() or suggested_index_name(
            name, col, method=method
        )
        try:
            _validate_ident(col)
            _validate_ident(idx_name)
        except ValueError:
            errors.append({"column": col, "message": "Identificador inválido"})
            continue
        if method not in ALLOWED_INDEX_METHODS:
            errors.append({"column": col, "message": f"Método no permitido: {method}"})
            continue
        if not _table_has_column(name, col):
            # El catálogo pide una columna que la tabla no trae (p. ej. export_columns
            # heredadas): no hay índice que crear; se reporta aparte, no como fallo.
            skipped.append(
                {
                    "column": col,
                    "method": method,
                    "reason": reason,
                    "missing_column": True,
                    "message": "Columna no existe en la tabla (revisar catálogo)",
                }
            )
            continue

        if only_missing and _find_covering_index(coverage, col, method):
            skipped.append(
                {
                    "column": col,
                    "method": method,
                    "index_name": idx_name,
                    "reason": reason,
                    "message": "Ya existe un índice compatible",
                }
            )
            continue

        try:
            with get_geo_db() as conn:
                with conn.cursor() as cur:
                    # Los nombres de índice son únicos por esquema: si otra tabla (p. ej. una
                    # versión __dr_ver_) ya usa el nombre, IF NOT EXISTS no crearía nada.
                    base_name = idx_name
                    for n in range(2, 10):
                        cur.execute(
                            "SELECT tablename FROM pg_indexes WHERE schemaname = %s AND indexname = %s",
                            (schema, idx_name),
                        )
                        row = cur.fetchone()
                        owner = (row.get("tablename") if isinstance(row, dict) else row[0]) if row else None
                        if owner is None or str(owner).lower() == name.lower():
                            break
                        idx_name = f"{base_name[:60]}_{n}"
                    if method in ("gin_trgm", "gin"):
                        cur.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
                        stmt = sql.SQL(
                            "CREATE INDEX IF NOT EXISTS {} ON {}.{} USING GIN ({} gin_trgm_ops)"
                        ).format(
                            sql.Identifier(idx_name),
                            sql.Identifier(schema),
                            sql.Identifier(name),
                            sql.Identifier(col),
                        )
                    elif method == "gist":
                        stmt = sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {}.{} USING GIST ({})").format(
                            sql.Identifier(idx_name),
                            sql.Identifier(schema),
                            sql.Identifier(name),
                            sql.Identifier(col),
                        )
                    else:
                        stmt = sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {}.{} ({})").format(
                            sql.Identifier(idx_name),
                            sql.Identifier(schema),
                            sql.Identifier(name),
                            sql.Identifier(col),
                        )
                    cur.execute(stmt)
        except Exception as exc:  # noqa: BLE001 — devolver detalle al admin
            errors.append({"column": col, "index_name": idx_name, "message": str(exc)})
            continue

        created.append(
            {
                "column": col,
                "method": method,
                "index_name": idx_name,
                "reason": reason,
                "sql": _build_sql(schema, name, col, idx_name, method),
            }
        )
        coverage = _index_coverage(name)

    return {
        "table": name,
        "schema": schema,
        "created": created,
        "skipped": skipped,
        "errors": errors,
    }


REPAIR_RELATION_MISSING = (
    "Cargar o importar la tabla en esta instancia AMIGO, "
    "o desactivar search en la capa del catálogo (Studio → Editar capa)."
)
REPAIR_TRGM_MISSING = (
    "Studio → Editar/Publicar capa → panel Índices PostgreSQL → "
    "crear índices gin_trgm faltantes (Buscador ILIKE)."
)


def diagnose_search_sources() -> Dict[str, Any]:
    """Estado analizable de fuentes del buscador (catálogo × geo de la instancia).

    No hardcodea tablas: itera ``search_index_from_catalog()``.
    Códigos: ``ok`` | ``relation_missing`` | ``trgm_index_missing``.
    """
    from amigo.session_instance import get_instance_key
    from visor_catalog_admin_service import geo_relations_exist
    from visor_search_loader import search_index_from_catalog

    index = search_index_from_catalog()
    tables = sorted({str(e.get("table") or "").strip().lower() for e in index if e.get("table")})
    exists_map = geo_relations_exist(tables)

    # Una sola lectura de cobertura por tabla física (varias capas DENUE → misma tabla).
    coverage_by_table: Dict[str, List[Dict[str, Any]]] = {}
    sources: List[Dict[str, Any]] = []
    summary = {"ok": 0, "relation_missing": 0, "trgm_index_missing": 0}

    for entry in index:
        layer_id = str(entry.get("layer_id") or "")
        table = str(entry.get("table") or "").strip().lower()
        text_cols: List[str] = []
        for col in entry.get("search_columns") or []:
            c = str(col).strip()
            if c and c not in text_cols:
                text_cols.append(c)
        name_col = str(entry.get("name_column") or "").strip()
        if name_col and name_col not in text_cols:
            text_cols.insert(0, name_col)

        table_ok = bool(exists_map.get(table))
        missing_trgm: List[str] = []
        if table_ok and text_cols:
            if table not in coverage_by_table:
                try:
                    coverage_by_table[table] = _index_coverage(table)
                except Exception:
                    coverage_by_table[table] = []
            cov = coverage_by_table[table]
            for col in text_cols:
                if not _find_covering_index(cov, col, "gin_trgm"):
                    missing_trgm.append(col)

        if not table_ok:
            code = "relation_missing"
            repair = REPAIR_RELATION_MISSING
            issue = f'relation "geo.{table}" does not exist'
        elif missing_trgm:
            code = "trgm_index_missing"
            repair = REPAIR_TRGM_MISSING
            issue = f"Faltan índices gin_trgm en: {', '.join(missing_trgm)}"
        else:
            code = "ok"
            repair = None
            issue = None

        summary[code] = summary.get(code, 0) + 1
        sources.append(
            {
                "layer_id": layer_id,
                "table": table,
                "tipo": entry.get("tipo"),
                "search_columns": text_cols,
                "table_exists": table_ok,
                "missing_trgm_columns": missing_trgm,
                "code": code,
                "issue": issue,
                "repair": repair,
            }
        )

    return {
        "instance_key": (get_instance_key() or "").strip() or None,
        "schema": _schema(),
        "sources": sources,
        "summary": summary,
        "ok": summary.get("relation_missing", 0) == 0
        and summary.get("trgm_index_missing", 0) == 0,
    }


def ensure_search_trgm_indexes(*, only_missing: bool = True) -> Dict[str, Any]:
    """Crea gin_trgm faltantes para todas las fuentes search con tabla presente.

    Deriva columnas de ``diagnose_search_sources()`` (catálogo × instancia).
    No hardcodea DENUE ni tablas: reparable desde Studio → Buscador.
    """
    before = diagnose_search_sources()
    by_table: Dict[str, List[str]] = {}
    for src in before.get("sources") or []:
        if not src.get("table_exists"):
            continue
        table = str(src.get("table") or "").strip().lower()
        if not table:
            continue
        for col in src.get("missing_trgm_columns") or []:
            c = str(col).strip()
            if not c:
                continue
            bucket = by_table.setdefault(table, [])
            if c not in bucket:
                bucket.append(c)

    table_results: List[Dict[str, Any]] = []
    created_total = 0
    skipped_total = 0
    error_total = 0

    for table, cols in sorted(by_table.items()):
        items = [
            {
                "column": col,
                "method": "gin_trgm",
                "reason": "Buscador ILIKE (ensure search health)",
                "index_name": suggested_index_name(table, col, method="gin_trgm"),
            }
            for col in cols
        ]
        try:
            result = apply_table_indexes(table, items, only_missing=only_missing)
        except ValueError as exc:
            table_results.append(
                {
                    "table": table,
                    "created": [],
                    "skipped": [],
                    "errors": [{"column": "*", "message": str(exc)}],
                }
            )
            error_total += 1
            continue
        created_total += len(result.get("created") or [])
        skipped_total += len(result.get("skipped") or [])
        error_total += len(result.get("errors") or [])
        table_results.append(result)

    after = diagnose_search_sources()
    return {
        "instance_key": after.get("instance_key"),
        "schema": after.get("schema"),
        "created_total": created_total,
        "skipped_total": skipped_total,
        "error_total": error_total,
        "tables": table_results,
        "before_summary": before.get("summary"),
        "after_summary": after.get("summary"),
        "sources": after.get("sources"),
        "ok": bool(after.get("ok")) and error_total == 0,
    }
