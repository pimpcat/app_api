"""
Buscador geográfico offline — consulta multitabla PostGIS (Atlas Guerrero).

Las fuentes indexadas se declaran en ``config/visor/catalog.json`` (bloque ``search``
por capa y opcional ``search_extras``). Ver ``visor_search_loader.py``.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from database import get_geo_db
from tables import GEO_SCHEMA, qualified_geo
from utils import is_mun_cve3, norm_cve_mun, quote_ident
from visor_search_loader import (
    _entry_in_scope,
    build_search_sql_for_entry,
    geom_lookup_for_table,
    search_index_from_catalog,
    search_limit_per_source,
    with_name_column_fallbacks,
)

logger = logging.getLogger(__name__)


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def search_timings_enabled() -> bool:
    """Detalle por fuente en JSON (también vía ?timings=1 en /api/buscar)."""
    return _env_flag("GROSIG_SEARCH_TIMINGS", False)


def _ms_since(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000.0, 2)


def _row_to_payload(row: Dict[str, Any]) -> Dict[str, Any] | None:
    lng = row.get("lng")
    lat = row.get("lat")
    if lng is None or lat is None:
        return None
    try:
        lng_f = float(lng)
        lat_f = float(lat)
    except (TypeError, ValueError):
        return None
    if not (-180.0 <= lng_f <= 180.0 and -90.0 <= lat_f <= 90.0):
        return None

    nombre = (row.get("nombre_busqueda") or "").strip()
    if not nombre:
        return None

    tabla = (row.get("tabla_origen") or "").strip().lower()
    geom_tipo = (row.get("geom_tipo") or "point").strip().lower()
    if geom_tipo not in ("point", "centroid", "polygon"):
        geom_tipo = "point"
    if geom_tipo == "centroid":
        geom_tipo = "polygon"

    return {
        "nombre_busqueda": nombre,
        "tipo": row.get("tipo") or "",
        "tabla_origen": tabla,
        "id_origen": row.get("id_origen") or "",
        "geom_tipo": geom_tipo,
        "lng": lng_f,
        "lat": lat_f,
    }


def fetch_lugar_geometria(tabla: str, cvegeo: str) -> Dict[str, Any]:
    """Devuelve un GeoJSON Feature (WGS84) para resaltar un resultado del buscador."""
    tabla_lc = (tabla or "").strip().lower()
    lookup = geom_lookup_for_table(tabla_lc)
    if not lookup:
        raise ValueError("TABLA_NO_SOPORTADA")

    if not lookup.get("highlight", True):
        raise ValueError("TABLA_NO_SOPORTADA")

    clave = (cvegeo or "").strip()
    if not clave:
        raise ValueError("CVEGEO_INVALIDO")

    q_tabla = qualified_geo(lookup["table"])
    q_geom = quote_ident("the_geom")

    with get_geo_db() as conn:
        from amigo.martin.attribute_contract import field_candidates
        from column_resolver import resolve_column

        id_phys = resolve_column(
            conn,
            GEO_SCHEMA,
            tabla_lc,
            field_candidates(tabla_lc, lookup["id_column"]),
        )
        if not id_phys:
            id_phys = resolve_column(
                conn, GEO_SCHEMA, tabla_lc, ("cvegeo", "gid", lookup["id_column"])
            )
        if not id_phys:
            raise ValueError("TABLA_NO_SOPORTADA")
        id_col = quote_ident(id_phys)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT ST_AsGeoJSON(
                           ST_Force2D(
                               ST_Transform(ST_MakeValid({q_geom}), 4326)
                           )
                       ) AS geom
                  FROM {q_tabla}
                 WHERE TRIM({id_col}::text) = TRIM(%(cvegeo)s)
                   AND {q_geom} IS NOT NULL
                 LIMIT 1
                """,
                {"cvegeo": clave},
            )
            row = cur.fetchone()

    if not row or not row.get("geom"):
        raise ValueError("GEOMETRIA_NO_ENCONTRADA")

    geometry = json.loads(row["geom"])
    return {
        "type": "Feature",
        "properties": {
            "cvegeo": clave,
            "tabla_origen": tabla_lc,
        },
        "geometry": geometry,
    }


def _is_undefined_column(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "undefinedcolumn" in type(exc).__name__.lower() or (
        "column" in msg and ("does not exist" in msg or "no existe" in msg)
    )


def _fetch_rows_for_entry(
    entry: Dict[str, Any],
    params: Dict[str, Any],
    scoped: bool,
    limit_per_source: int,
    *,
    apply_ent_sql: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Consulta una fuente. Prueba alias de nombre (nom_loc ↔ nomgeo) si falta la columna.

    Devuelve (rows, meta) con elapsed_ms, name_column usada y si hubo fallback.
    """
    t0 = time.perf_counter()
    last_exc: Exception | None = None
    name_declared = str(entry.get("name_column") or "")
    attempts = 0
    with get_geo_db() as conn:
        for variant in with_name_column_fallbacks(entry):
            attempts += 1
            sql, extra = build_search_sql_for_entry(
                variant,
                scoped=scoped,
                limit_per_source=limit_per_source,
                filter_ent=bool(apply_ent_sql),
                as_subquery=False,
            )
            bind = {**params, **extra}
            try:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL statement_timeout = '8s'")
                    cur.execute(sql, bind)
                    rows: List[Dict[str, Any]] = []
                    for raw in cur.fetchall():
                        item = _row_to_payload(raw)
                        if item:
                            rows.append(item)
                    name_used = str(variant.get("name_column") or name_declared)
                    return rows, {
                        "elapsed_ms": _ms_since(t0),
                        "count": len(rows),
                        "name_column": name_used,
                        "search_columns": list(variant.get("search_columns") or []),
                        "fallback": name_used != name_declared or attempts > 1,
                        "attempts": attempts,
                    }
            except Exception as exc:
                if _is_undefined_column(exc):
                    last_exc = exc
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    continue
                raise
    if last_exc:
        raise last_exc
    return [], {
        "elapsed_ms": _ms_since(t0),
        "count": 0,
        "name_column": name_declared,
        "search_columns": list(entry.get("search_columns") or []),
        "fallback": attempts > 1,
        "attempts": attempts,
    }


def _search_concurrency() -> int:
    """Workers para consultas por fuente. 1 = secuencial. No reduce resultados."""
    raw = (os.getenv("GROSIG_SEARCH_CONCURRENCY") or "4").strip()
    try:
        n = int(raw)
    except ValueError:
        n = 4
    return max(1, min(n, 8))


def _interleave_search_results(
    rows: List[Dict[str, Any]], max_total: int = 30
) -> List[Dict[str, Any]]:
    """Mezcla resultados por fuente para que capas distintas aparezcan en las primeras sugerencias."""
    if not rows or max_total <= 0:
        return []
    by_table: Dict[str, List[Dict[str, Any]]] = {}
    order: List[str] = []
    for row in rows:
        tabla = str(row.get("tabla_origen") or "").strip().lower() or "_"
        if tabla not in by_table:
            by_table[tabla] = []
            order.append(tabla)
        by_table[tabla].append(row)
    out: List[Dict[str, Any]] = []
    idx = 0
    while len(out) < max_total:
        added = False
        for tabla in order:
            bucket = by_table.get(tabla) or []
            if idx < len(bucket):
                out.append(bucket[idx])
                added = True
                if len(out) >= max_total:
                    break
        if not added:
            break
        idx += 1
    return out


def buscar_lugares(
    q: str,
    cve_mun: Optional[str] = None,
    limit_per_table: Optional[int] = None,
    cve_ent: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Busca lugares cuyo nombre coincida con ``q`` según el catálogo del visor.

    Cada fuente del catálogo se consulta por separado para que un error en una
    capa (p. ej. columna inexistente) no anule el resto.
    """
    payload = buscar_lugares_detailed(
        q, cve_mun=cve_mun, limit_per_table=limit_per_table, cve_ent=cve_ent
    )
    return payload["rows"]


def buscar_lugares_detailed(
    q: str,
    cve_mun: Optional[str] = None,
    limit_per_table: Optional[int] = None,
    cve_ent: Optional[str] = None,
) -> Dict[str, Any]:
    t_total = time.perf_counter()
    term = (q or "").strip()
    empty_perf = {
        "resolver_ms": 0.0,
        "catalog_ms": 0.0,
        "search_ms": 0.0,
        "merge_ms": 0.0,
        "total_ms": 0.0,
    }
    empty = {
        "rows": [],
        "sources": 0,
        "instance_key": None,
        "omitted": [],
        "timings": [],
        "performance": empty_perf,
    }
    if len(term) < 2:
        return empty

    from contextlib import nullcontext
    from amigo.instance_geo import connection_key_for_ent, norm_cve_ent
    from amigo.session_instance import get_instance_key, instance_scope

    t_res = time.perf_counter()
    ent = norm_cve_ent(cve_ent)
    instance_key = (connection_key_for_ent(ent or None) or get_instance_key() or "").strip()
    resolver_ms = _ms_since(t_res)

    omitted: List[Dict[str, str]] = []
    timings: List[Dict[str, Any]] = []

    with instance_scope(instance_key) if instance_key else nullcontext():
        t_cat = time.perf_counter()
        index = search_index_from_catalog()
        catalog_ms = _ms_since(t_cat)
        if not index:
            logger.warning("buscar_lugares: índice de búsqueda vacío (revisar catalog.json)")
            perf = {
                "resolver_ms": resolver_ms,
                "catalog_ms": catalog_ms,
                "search_ms": 0.0,
                "merge_ms": 0.0,
                "total_ms": _ms_since(t_total),
            }
            return {
                **empty,
                "instance_key": instance_key or None,
                "performance": perf,
            }

        cve = norm_cve_mun(cve_mun or "")
        scoped = bool(cve and is_mun_cve3(cve))

        pattern = f"%{term}%"
        lim = limit_per_table if limit_per_table is not None else search_limit_per_source()
        params: Dict[str, Any] = {"query": pattern}
        if scoped:
            params["cve"] = cve
        if ent:
            params["ent"] = ent

        scoped_entries = [entry for entry in index if _entry_in_scope(entry, scoped)]

        # Con instancia resuelta la BD ya es AMIGO-NN: no filtrar cve_ent en SQL.
        apply_ent_sql = bool(ent) and not instance_key

        # Omisiones deterministas: tablas ausentes en esta instancia (sin hardcode).
        # Si mañana existen, pasan el check y se consultan.
        from concurrent.futures import ThreadPoolExecutor, as_completed

        from visor_catalog_admin_service import geo_relations_exist
        from visor_table_indexes import REPAIR_RELATION_MISSING

        exist_map = geo_relations_exist(
            [str(e.get("table") or "") for e in scoped_entries]
        )

        def _run(entry: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
            # ContextVar no viaja solo a threads: reponer instancia en cada worker.
            if instance_key:
                with instance_scope(instance_key):
                    return _fetch_rows_for_entry(
                        entry, params, scoped, lim, apply_ent_sql=apply_ent_sql
                    )
            return _fetch_rows_for_entry(
                entry, params, scoped, lim, apply_ent_sql=apply_ent_sql
            )

        def _one_source(
            entry: Dict[str, Any],
        ) -> Tuple[str, Dict[str, Any], List[Dict[str, Any]], Optional[Dict[str, Any]]]:
            """Devuelve (kind, timing_row, rows, omitted_or_none). kind=ok|omitted|error."""
            layer_id = str(entry.get("layer_id") or "")
            table = str(entry.get("table") or "")
            table_lc = table.strip().lower()
            if table_lc and not exist_map.get(table_lc):
                omit = {
                    "layer_id": layer_id,
                    "table": table,
                    "code": "relation_missing",
                    "error": f'relation "geo.{table_lc}" does not exist',
                    "repair": REPAIR_RELATION_MISSING,
                }
                timing = {
                    "layer_id": layer_id,
                    "table": table,
                    "status": "omitted",
                    "code": "relation_missing",
                    "elapsed_ms": 0.0,
                    "count": 0,
                    "error": f'relation "geo.{table_lc}" does not exist',
                }
                return "omitted", timing, [], omit

            t_src = time.perf_counter()
            try:
                got, meta = _run(entry)
                timing = {
                    "layer_id": layer_id,
                    "table": table,
                    "status": "ok",
                    "elapsed_ms": meta.get("elapsed_ms"),
                    "count": meta.get("count"),
                    "name_column": meta.get("name_column"),
                    "search_columns": meta.get("search_columns"),
                    "fallback": bool(meta.get("fallback")),
                    "attempts": meta.get("attempts"),
                }
                return "ok", timing, got, None
            except Exception as exc:
                err_txt = str(exc)[:240]
                code = (
                    "relation_missing"
                    if "does not exist" in err_txt.lower()
                    and ("relation" in err_txt.lower() or "tabla" in err_txt.lower())
                    else "query_error"
                )
                omit = {
                    "layer_id": layer_id,
                    "table": table,
                    "code": code,
                    "error": err_txt,
                    "repair": REPAIR_RELATION_MISSING
                    if code == "relation_missing"
                    else "Revisar columnas search del catálogo o logs de la API.",
                }
                timing = {
                    "layer_id": layer_id,
                    "table": table,
                    "status": "error",
                    "code": code,
                    "elapsed_ms": _ms_since(t_src),
                    "count": 0,
                    "error": err_txt,
                }
                logger.warning(
                    "buscar_lugares: fuente %s (%s) omitida: %s",
                    layer_id,
                    table,
                    exc,
                )
                return "error", timing, [], omit

        workers = _search_concurrency()
        t_search = time.perf_counter()
        # Resultados indexados por orden del catálogo → mismo interleave / mismos hits.
        ordered: List[
            Tuple[str, Dict[str, Any], List[Dict[str, Any]], Optional[Dict[str, Any]]]
        ] = [("", {}, [], None)] * len(scoped_entries)

        if workers <= 1 or len(scoped_entries) <= 1:
            for i, entry in enumerate(scoped_entries):
                ordered[i] = _one_source(entry)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {
                    pool.submit(_one_source, entry): i
                    for i, entry in enumerate(scoped_entries)
                }
                for fut in as_completed(futures):
                    i = futures[fut]
                    try:
                        ordered[i] = fut.result()
                    except Exception as exc:
                        entry = scoped_entries[i]
                        layer_id = str(entry.get("layer_id") or "")
                        table = str(entry.get("table") or "")
                        err_txt = str(exc)[:240]
                        omit = {
                            "layer_id": layer_id,
                            "table": table,
                            "code": "query_error",
                            "error": err_txt,
                            "repair": "Revisar logs de la API.",
                        }
                        timing = {
                            "layer_id": layer_id,
                            "table": table,
                            "status": "error",
                            "code": "query_error",
                            "elapsed_ms": None,
                            "count": 0,
                            "error": err_txt,
                        }
                        ordered[i] = ("error", timing, [], omit)

        rows = []
        for kind, timing, got, omit in ordered:
            if not timing:
                continue
            timings.append(timing)
            if omit:
                omitted.append(omit)
            if kind == "ok" and got:
                rows.extend(got)
        search_ms = _ms_since(t_search)

        t_merge = time.perf_counter()
        merged = _interleave_search_results(rows)
        merge_ms = _ms_since(t_merge)

        total_ms = _ms_since(t_total)
        performance = {
            "resolver_ms": resolver_ms,
            "catalog_ms": catalog_ms,
            "search_ms": search_ms,
            "merge_ms": merge_ms,
            "total_ms": total_ms,
            "concurrency": workers,
        }

        # Resumen operativo (siempre en log; detalle por fuente si hay lentas).
        slow = sorted(
            (t for t in timings if isinstance(t.get("elapsed_ms"), (int, float))),
            key=lambda t: float(t["elapsed_ms"]),
            reverse=True,
        )[:3]
        slow_txt = ", ".join(
            f"{t.get('table')}={t.get('elapsed_ms')}ms" for t in slow
        ) or "—"
        logger.info(
            "buscar_lugares q=%r ent=%s mun=%s key=%s total_ms=%.1f search_ms=%.1f "
            "workers=%d sources=%d omitted=%d top=[%s]",
            term,
            ent or "-",
            cve if scoped else "-",
            instance_key or "-",
            total_ms,
            search_ms,
            workers,
            len(scoped_entries),
            len(omitted),
            slow_txt,
        )

        return {
            "rows": merged,
            "sources": len(scoped_entries),
            "instance_key": instance_key or None,
            "omitted": omitted,
            "timings": timings,
            "performance": performance,
        }
