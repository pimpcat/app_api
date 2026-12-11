"""Views tiles.* — contrato de publicación PostgreSQL (Martin → MVT → MapLibre)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable

from psycopg import sql

from amigo.martin.attribute_contract import (
    MUN_FILTER_SOFT_FIELDS,
    buckets_for_table,
    field_candidates,
    relax_mun_filter_missing,
    split_critical_optional,
    _geo_schema,
)
from amigo.martin.constants import (
    CORE_SOURCE_PHYSICAL,
    CORE_TABLE_OVERRIDES,
    INV_TILE_RESOURCES,
)
from amigo.martin.settings import admin_connect_kwargs, martin_db_user, publication_schema

logger = logging.getLogger("amigo.martin.publication_view_builder")

PUBLICATION_SCHEMA = publication_schema()
DEFAULT_GEOMETRY_COLUMN = "the_geom"
DEFAULT_ID_COLUMN = "gid"

# SHP INEGI: nom_loc. Kit GRO: nomgeo. La VIEW debe exponer ambos lógicos.
_NAME_PAIRS_BY_TABLE: dict[str, tuple[str, ...]] = {
    "c_loc_punto": ("nom_loc", "nomgeo"),
}


@dataclass
class PublicationViewSpec:
    resource_id: str
    source_schema: str
    source_table: str
    field_map: dict[str, str]  # logical → physical
    geometry_column: str = DEFAULT_GEOMETRY_COLUMN
    sql: str = ""
    errors: list[str] = field(default_factory=list)
    where_sql: str | None = None
    where_params: dict[str, Any] = field(default_factory=dict)
    tile_strategy: str = "shared"
    filter_mode: str = ""
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "resource_id": self.resource_id,
            "source_schema": self.source_schema,
            "source_table": self.source_table,
            "field_map": self.field_map,
            "geometry_column": self.geometry_column,
            "sql": self.sql,
            "errors": self.errors,
            "where_sql": self.where_sql,
            "tile_strategy": self.tile_strategy,
            "filter_mode": self.filter_mode,
            "warnings": self.warnings,
        }


def ensure_publication_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(
                sql.Identifier(PUBLICATION_SCHEMA)
            )
        )


def physical_relation_exists(conn, schema: str, relation: str) -> bool:
    """Tabla o vista física en geo (u otro schema fuente)."""
    sch = (schema or "geo").strip()
    rel = (relation or "").strip().lower()
    if not rel:
        return False
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = %s AND table_name = %s
            """,
            (sch, rel),
        )
        return cur.fetchone() is not None


def list_publication_view_ids(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.views
            WHERE table_schema = %s
            """,
            (PUBLICATION_SCHEMA,),
        )
        return {(row[0] or "").lower() for row in cur.fetchall()}


def _core_field_map(resource_id: str) -> dict[str, str]:
    rid = (resource_id or "").strip().lower()
    ov = CORE_TABLE_OVERRIDES.get(rid) or {}
    props = ov.get("properties") or {}
    if props:
        return {str(k).lower(): str(k).lower() for k in props.keys()}
    if rid in ("c_mun", "amigo_c_mun"):
        return {
            "gid": "gid",
            "cvegeo": "cvegeo",
            "cve_ent": "cve_ent",
            "cve_mun": "cve_mun",
            "nomgeo": "nomgeo",
        }
    return {"gid": "gid", "cvegeo": "cvegeo", "cve_ent": "cve_ent", "nomgeo": "nomgeo"}


def _relation_columns(conn, schema: str, table: str) -> dict[str, str]:
    """Columnas físicas de esta conexión (sin caché entre BD). lower → nombre real."""
    cols: dict[str, str] = {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT column_name
              FROM information_schema.columns
             WHERE table_schema = %s AND table_name = %s
            """,
            (schema, table),
        )
        for row in cur.fetchall():
            cn = row["column_name"] if isinstance(row, dict) else row[0]
            if cn:
                cols[str(cn).lower()] = str(cn)
    return cols


def resolve_publication_field_map(
    conn,
    source_schema: str,
    source_table: str,
    extra_fields: set[str] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """
    Mapeo lógico → físico para la VIEW.
    extra_fields: columnas del wizard (hover/identify) que deben ir aunque
    el contrato cacheado aún no las liste.
    """
    tn = (source_table or "").strip().lower()
    physical_cols = _relation_columns(conn, source_schema, tn)
    buckets = buckets_for_table(tn)
    extra = {str(x).strip().lower() for x in (extra_fields or []) if str(x).strip()}
    required = set(buckets.required or {DEFAULT_ID_COLUMN}) | extra
    critical, _optional = split_critical_optional(buckets)

    def _pick(logical: str) -> str | None:
        for cand in field_candidates(tn, logical):
            hit = physical_cols.get(str(cand).lower())
            if hit:
                return hit
        return None

    resolved: dict[str, str] = {}
    for logical in required:
        hit = _pick(logical)
        if hit:
            resolved[logical] = hit

    missing_critical = {c for c in critical if c not in resolved}
    missing_critical = relax_mun_filter_missing(buckets, missing_critical, resolved)

    warnings: list[str] = []
    if missing_critical:
        warnings.append(
            f"Campos críticos sin resolver en {source_schema}.{tn}: "
            f"{', '.join(sorted(missing_critical))}"
        )

    field_map: dict[str, str] = {}
    for logical in sorted(required):
        if logical in resolved:
            field_map[logical] = resolved[logical]
        elif logical in MUN_FILTER_SOFT_FIELDS and "cve_mun" in resolved:
            continue

    if DEFAULT_ID_COLUMN not in field_map:
        field_map[DEFAULT_ID_COLUMN] = physical_cols.get(DEFAULT_ID_COLUMN) or DEFAULT_ID_COLUMN

    _mirror_name_pair_fields(physical_cols, tn, field_map)

    return field_map, warnings


def _mirror_name_pair_fields(
    physical_cols: dict[str, str], table: str, field_map: dict[str, str]
) -> None:
    """Si existe nom_loc o nomgeo en geo, la vista tiles expone los dos nombres."""
    pair = _NAME_PAIRS_BY_TABLE.get(table)
    if not pair:
        return
    physical = None
    for name in pair:
        physical = physical_cols.get(name.lower())
        if physical:
            break
    if not physical:
        return
    for logical in pair:
        field_map.setdefault(logical, physical)


def render_view_query(spec: PublicationViewSpec):
    selects: list[sql.Composed] = []
    for logical in sorted(spec.field_map.keys()):
        physical = spec.field_map[logical]
        if physical.lower() == logical.lower():
            selects.append(sql.SQL("{}").format(sql.Identifier(physical)))
        else:
            selects.append(
                sql.SQL("{} AS {}").format(
                    sql.Identifier(physical),
                    sql.Identifier(logical),
                )
            )
    selects.append(sql.SQL("{}").format(sql.Identifier(spec.geometry_column)))
    base = sql.SQL(
        "CREATE VIEW {pub}.{res} AS SELECT {cols} FROM {src_sch}.{src_tbl}"
    ).format(
        pub=sql.Identifier(PUBLICATION_SCHEMA),
        res=sql.Identifier(spec.resource_id),
        cols=sql.SQL(", ").join(selects),
        src_sch=sql.Identifier(spec.source_schema),
        src_tbl=sql.Identifier(spec.source_table),
    )
    where_sql = (spec.where_sql or "").strip()
    if where_sql:
        # Predicado ya validado por tile_filter_compiler (sin SQL libre).
        return sql.SQL("{} WHERE {}").format(base, sql.SQL(where_sql))
    return base


def render_view_sql(spec: PublicationViewSpec) -> str:
    """Genera CREATE VIEW tiles.<resource> AS SELECT … (el caller hace DROP previo)."""
    return render_view_query(spec).as_string(None)


def build_publication_view_spec(
    conn,
    *,
    resource_id: str,
    source_schema: str,
    source_table: str,
    field_map: dict[str, str] | None = None,
    geometry_column: str = DEFAULT_GEOMETRY_COLUMN,
    extra_fields: set[str] | None = None,
    where_sql: str | None = None,
    where_params: dict[str, Any] | None = None,
    tile_strategy: str = "shared",
) -> PublicationViewSpec:
    rid = (resource_id or "").strip().lower()
    physical = (source_table or rid).strip().lower()
    geo_schema = (source_schema or _geo_schema()).strip() or "geo"

    if field_map is None:
        fmap, errors = resolve_publication_field_map(
            conn, geo_schema, physical, extra_fields=extra_fields
        )
    else:
        fmap = dict(field_map)
        errors = []

    spec = PublicationViewSpec(
        resource_id=rid,
        source_schema=geo_schema,
        source_table=physical,
        field_map=fmap,
        geometry_column=geometry_column,
        errors=errors,
        where_sql=(where_sql or None),
        where_params=dict(where_params or {}),
        tile_strategy=(tile_strategy or "shared").strip().lower() or "shared",
    )
    spec.sql = render_view_sql(spec)
    return spec


def create_publication_view(conn, spec: PublicationViewSpec) -> None:
    """DROP + CREATE: CREATE OR REPLACE no puede cambiar nombres/orden de columnas."""
    drop_publication_view(conn, spec.resource_id)
    query = render_view_query(spec)
    try:
        spec.sql = query.as_string(conn)
    except Exception:
        spec.sql = render_view_sql(spec)
    with conn.cursor() as cur:
        if spec.where_params:
            cur.execute(query, spec.where_params)
        else:
            cur.execute(query)
    _grant_select_on_view(conn, spec.resource_id)


def _grant_select_on_view(conn, resource_id: str) -> None:
    """Martin (grosig_martin) debe poder SELECT la vista; si no, auto_publish no la olfatea."""
    rid = (resource_id or "").strip().lower()
    if not rid:
        return
    user = martin_db_user()
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("GRANT SELECT ON TABLE {}.{} TO {}").format(
                    sql.Identifier(PUBLICATION_SCHEMA),
                    sql.Identifier(rid),
                    sql.Identifier(user),
                )
            )
    except Exception as exc:
        logger.warning("GRANT SELECT tiles.%s a %s omitido: %s", rid, user, exc)


def drop_publication_view(conn, resource_id: str) -> None:
    rid = (resource_id or "").strip().lower()
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("DROP VIEW IF EXISTS {}.{} CASCADE").format(
                sql.Identifier(PUBLICATION_SCHEMA),
                sql.Identifier(rid),
            )
        )


def publication_logical_fields_for_table(
    table: str,
    *,
    schema: str | None = None,
) -> set[str]:
    """Nombres lógicos que expone tiles.<table> (para MVT smoke / contrato)."""
    tn = (table or "").strip().lower()
    if not tn:
        return {DEFAULT_ID_COLUMN}
    sch = schema or _geo_schema()
    try:
        from database import get_geo_db

        with get_geo_db() as conn:
            fmap, _errors = resolve_publication_field_map(conn, sch, tn)
            return set(fmap.keys())
    except Exception:
        buckets = buckets_for_table(tn)
        return buckets.required or {DEFAULT_ID_COLUMN}


def publication_view_exists(conn, resource_id: str) -> bool:
    rid = (resource_id or "").strip().lower()
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT 1
            FROM information_schema.views
            WHERE table_schema = %s AND table_name = %s
            """,
            (PUBLICATION_SCHEMA, rid),
        )
        return cur.fetchone() is not None


def rebuild_publication_view(
    resource_id: str,
    *,
    kind: str = "impl",
    source_table: str | None = None,
    extra_fields: set[str] | None = None,
) -> dict[str, Any]:
    """CREATE OR REPLACE VIEW tiles.<resource_id> en CORE, impl o instancia de la sesión."""
    rid = (resource_id or "").strip().lower()
    kwargs = admin_connect_kwargs(kind)
    if kind != "core":
        try:
            from amigo.session_instance import get_instance_key
            from amigo.martin.instances import admin_connect_kwargs_for_instance_key

            inst_kw = admin_connect_kwargs_for_instance_key(get_instance_key() or "")
            if inst_kw:
                kwargs = inst_kw
        except Exception:
            pass
    geo_schema = _geo_schema()
    physical = (source_table or CORE_SOURCE_PHYSICAL.get(rid, rid)).strip().lower()

    with psycopg_connect(**kwargs) as conn:
        ensure_publication_schema(conn)
        if kind == "core":
            fmap = _core_field_map(rid)
            spec = build_publication_view_spec(
                conn,
                resource_id=rid,
                source_schema=geo_schema,
                source_table=physical,
                field_map=fmap,
            )
        else:
            spec = build_publication_view_spec(
                conn,
                resource_id=rid,
                source_schema=geo_schema,
                source_table=physical,
                extra_fields=extra_fields,
            )
        if spec.errors:
            logger.warning("View tiles.%s con avisos: %s", rid, spec.errors)
        create_publication_view(conn, spec)
        conn.commit()
        return {
            "ok": True,
            "resource_id": rid,
            "field_map": spec.field_map,
            "warnings": spec.errors,
        }


def rebuild_all_publication_views(
    gro_ids: Iterable[str],
    core_ids: Iterable[str],
) -> dict[str, Any]:
    """Regenera todas las views tiles.* en GRO + CORE."""
    gro_list = sorted({(x or "").strip().lower() for x in gro_ids if x})
    core_list = sorted({(x or "").strip().lower() for x in core_ids if x})

    created_gro: list[str] = []
    failed_gro: list[dict[str, Any]] = []
    created_core: list[str] = []
    failed_core: list[dict[str, Any]] = []

    kwargs_impl = admin_connect_kwargs("impl")
    with psycopg_connect(**kwargs_impl) as conn:
        ensure_publication_schema(conn)
        conn.commit()
        for rid in gro_list:
            # INV: vistas con geometría derivada (ST_PointOnSurface); ver inv_tile_publication.
            if rid in INV_TILE_RESOURCES:
                continue
            try:
                spec = build_publication_view_spec(
                    conn,
                    resource_id=rid,
                    source_schema=_geo_schema(),
                    source_table=rid,
                )
                if spec.errors:
                    failed_gro.append({"resource_id": rid, "errors": spec.errors})
                    continue
                create_publication_view(conn, spec)
                conn.commit()
                created_gro.append(rid)
            except Exception as exc:
                conn.rollback()
                ensure_publication_schema(conn)
                logger.warning("View GRO omitida tiles.%s: %s", rid, exc)
                failed_gro.append({"resource_id": rid, "errors": [str(exc)]})

    kwargs_core = admin_connect_kwargs("core")
    geo_schema = _geo_schema()
    with psycopg_connect(**kwargs_core) as conn:
        ensure_publication_schema(conn)
        conn.commit()
        for rid in core_list:
            physical = CORE_SOURCE_PHYSICAL.get(rid, rid)
            if not physical_relation_exists(conn, geo_schema, physical):
                logger.warning(
                    "View CORE omitida tiles.%s: no existe %s.%s",
                    rid,
                    geo_schema,
                    physical,
                )
                failed_core.append(
                    {
                        "resource_id": rid,
                        "errors": [f"relation {geo_schema}.{physical} does not exist"],
                        "skipped": True,
                    }
                )
                continue
            try:
                fmap = _core_field_map(rid)
                spec = build_publication_view_spec(
                    conn,
                    resource_id=rid,
                    source_schema=geo_schema,
                    source_table=physical,
                    field_map=fmap,
                )
                create_publication_view(conn, spec)
                conn.commit()
                created_core.append(rid)
            except Exception as exc:
                conn.rollback()
                ensure_publication_schema(conn)
                logger.warning("View CORE omitida tiles.%s: %s", rid, exc)
                failed_core.append({"resource_id": rid, "errors": [str(exc)]})

    return {
        "schema": PUBLICATION_SCHEMA,
        "gro_created": len(created_gro),
        "gro_failed": len(failed_gro),
        "core_created": len(created_core),
        "core_failed": len(failed_core),
        "created_gro": created_gro,
        "created_core": created_core,
        "failed_gro": failed_gro,
        "failed_core": failed_core,
        "ok": len(failed_gro) == 0 and all(not f.get("skipped") for f in failed_core),
    }


def psycopg_connect(**kwargs):
    import psycopg

    return psycopg.connect(**kwargs, autocommit=False)


def _first_value(row: Any) -> Any:
    if row is None:
        return None
    if isinstance(row, dict):
        return next(iter(row.values()), None)
    return row[0]


def codigo_act_profile(
    conn,
    schema: str,
    table: str,
    cache: dict | None = None,
) -> dict[str, bool]:
    """¿``codigo_act`` tiene solo dígitos y btree en esta BD?

    ``digits_only`` habilita el predicado directo (equivalente al normalizado).
    Cualquier duda → False (camino normalizado, mismo resultado que antes).
    """
    sch = (schema or "geo").strip()
    tn = (table or "").strip().lower()
    key: tuple | None = None
    if cache is not None:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database()")
                db = _first_value(cur.fetchone())
        except Exception:
            db = ""
        key = (db, sch, tn)
        if key in cache:
            return cache[key]

    out = {"digits_only": False, "has_index": False}
    if "codigo_act" in _relation_columns(conn, sch, tn):
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT tf_codigo_act")
            try:
                cur.execute(
                    sql.SQL(
                        "SELECT NOT EXISTS (SELECT 1 FROM {}.{} "
                        "WHERE codigo_act IS NOT NULL AND codigo_act::text !~ '^[0-9]+$')"
                    ).format(sql.Identifier(sch), sql.Identifier(tn))
                )
                out["digits_only"] = bool(_first_value(cur.fetchone()))
                cur.execute(
                    """
                    SELECT EXISTS (
                      SELECT 1 FROM pg_indexes
                       WHERE schemaname = %s AND tablename = %s
                         AND indexdef ILIKE '%%USING btree (codigo_act)%%'
                    )
                    """,
                    (sch, tn),
                )
                out["has_index"] = bool(_first_value(cur.fetchone()))
                cur.execute("RELEASE SAVEPOINT tf_codigo_act")
            except Exception as exc:
                cur.execute("ROLLBACK TO SAVEPOINT tf_codigo_act")
                logger.warning("Censo codigo_act %s.%s omitido: %s", sch, tn, exc)
                out = {"digits_only": False, "has_index": False}
    if cache is not None and key is not None:
        cache[key] = out
    return out


def build_spec_for_catalog_layer(
    conn,
    layer_id: str,
    entry: Dict[str, Any],
    *,
    extra_fields: set[str] | None = None,
    census_cache: dict | None = None,
) -> PublicationViewSpec:
    """Compila vista tiles.* según ``publication.tile_strategy`` del catálogo.

    - shared → resource = tabla geo (comportamiento histórico)
    - filtered → resource = published_id/layer_id + WHERE del Filter Contract
    """
    from amigo.martin.tile_filter_compiler import (
        compile_catalog_filter,
        materialize_where_for_view,
        publication_ids_from_layer,
    )

    meta = publication_ids_from_layer(layer_id, entry or {})
    source_table = meta["source_table"]
    if not source_table:
        raise ValueError("data.table requerido para publicar tiles")
    rid = meta["published_id"]
    strategy = meta["tile_strategy"]
    where_sql = None
    where_params: dict[str, Any] = {}
    errors: list[str] = []
    warnings: list[str] = []
    filter_mode = ""
    filt = meta.get("filter") if isinstance(meta.get("filter"), dict) else {}

    if strategy == "filtered":
        direct = False
        if filt.get("codigo_act") is not None:
            prof = codigo_act_profile(conn, _geo_schema(), source_table, census_cache)
            direct = prof["digits_only"]
            filter_mode = "direct" if direct else "normalized"
            if not direct:
                warnings.append(
                    f"{source_table}.codigo_act con valores no numéricos o sin verificar: "
                    "filtro normalizado (más lento)"
                )
            elif not prof["has_index"]:
                warnings.append(
                    f"filtro sin índice: {source_table}.codigo_act (crear btree desde Studio → Índices)"
                )
        try:
            where_sql, where_params = compile_catalog_filter(
                meta.get("filter"), codigo_act_direct=direct
            )
            where_sql, where_params = materialize_where_for_view(where_sql, where_params)
        except ValueError as exc:
            errors.append(str(exc))
        if not where_sql:
            errors.append(
                "tile_strategy=filtered requiere data.filter (codigo_act o field+values)"
            )

    extra = set(extra_fields or set())
    # Incluir columnas del filtro en el SELECT
    if filt.get("codigo_act") is not None:
        extra.add("codigo_act")
    if filt.get("field"):
        extra.add(str(filt["field"]).strip().lower())

    spec = build_publication_view_spec(
        conn,
        resource_id=rid,
        source_schema=_geo_schema(),
        source_table=source_table,
        extra_fields=extra,
        where_sql=where_sql,
        where_params=where_params,
        tile_strategy=strategy,
    )
    spec.errors = list(spec.errors or []) + errors
    spec.filter_mode = filter_mode
    spec.warnings = warnings
    return spec


def rebuild_publication_views_from_catalog_layers(
    layers: Dict[str, Any],
    *,
    connect_kwargs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Regenera vistas shared (por tabla) + filtered (por capa).

    ``connect_kwargs``: BD destino (p. ej. MOR federada). Si None, sesión JWT o impl GRO.
    """
    from amigo.session_instance import get_instance_key
    from amigo.martin.instances import admin_connect_kwargs_for_instance_key
    from amigo.martin.tile_filter_compiler import publication_ids_from_layer

    created: list[str] = []
    failed: list[dict[str, Any]] = []
    shared_done: set[str] = set()
    filter_modes: dict[str, str] = {}
    warnings: list[str] = []
    census_cache: dict = {}

    if connect_kwargs:
        kwargs = connect_kwargs
    else:
        kwargs = admin_connect_kwargs("impl")
        try:
            inst_kw = admin_connect_kwargs_for_instance_key(get_instance_key() or "")
            if inst_kw:
                kwargs = inst_kw
        except Exception:
            pass

    with psycopg_connect(**kwargs) as conn:
        ensure_publication_schema(conn)
        conn.commit()
        for layer_id, entry in (layers or {}).items():
            if not isinstance(entry, dict):
                continue
            try:
                meta = publication_ids_from_layer(str(layer_id), entry)
                if not meta["source_table"]:
                    continue
                if meta["tile_strategy"] == "shared":
                    st = meta["source_table"]
                    if st in shared_done:
                        continue
                    shared_done.add(st)
                spec = build_spec_for_catalog_layer(
                    conn, str(layer_id), entry, census_cache=census_cache
                )
                if spec.errors and meta["tile_strategy"] == "filtered":
                    failed.append(
                        {"resource_id": spec.resource_id, "errors": spec.errors}
                    )
                    continue
                create_publication_view(conn, spec)
                conn.commit()
                created.append(spec.resource_id)
                if spec.filter_mode:
                    filter_modes[spec.resource_id] = spec.filter_mode
                for w in spec.warnings:
                    if w not in warnings:
                        warnings.append(w)
            except Exception as exc:
                conn.rollback()
                ensure_publication_schema(conn)
                failed.append(
                    {
                        "resource_id": str(layer_id),
                        "errors": [str(exc)],
                    }
                )

    if warnings:
        logger.warning("Vistas filtradas con avisos: %s", warnings)
    return {
        "ok": len(failed) == 0,
        "created": created,
        "failed": failed,
        "schema": PUBLICATION_SCHEMA,
        "filter_modes": filter_modes,
        "warnings": warnings,
    }
