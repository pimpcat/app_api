"""Retención de versiones Data Refresh (últimas N copias restaurables)."""

from __future__ import annotations

import logging
import re
import secrets
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from auth.users import ADMIN_SCHEMA
from database import get_db, get_geo_db
from tables import GEO_SCHEMA, SCHEMA

logger = logging.getLogger(__name__)

VERSION_KEEP = 3
KIND_SPATIAL = "spatial"
KIND_ATLAS_INDICATOR = "indicator"
KIND_AMIGO_VALOR = "amigo_valor"
VALOR_SCHEMA = "indicadores"
VALOR_TABLE = "valor"
# Copias restaurables fuera de geo/indicadores/atlas: los Studios y Martin solo ven
# tablas productivas. Martin no tiene USAGE sobre este esquema.
VERSIONS_SCHEMA = "dr_versiones"
# Por instancia (connection_key; "" = impl): cada BD AMIGO-NN tiene su catálogo.
_ENSURED: set = set()
_IDENT = re.compile(r"^[a-z][a-z0-9_]{0,62}$", re.I)


def backup_schema_for(
    kind: Optional[str], schema_name: Optional[str] = None
) -> str:
    """Esquema productivo de la tabla versionada (geo, indicadores o atlas)."""
    raw = (schema_name or "").strip()
    if raw and _IDENT.match(raw):
        return raw
    k = (kind or "").strip().lower()
    if k == KIND_AMIGO_VALOR:
        return VALOR_SCHEMA
    if k == KIND_SPATIAL:
        return GEO_SCHEMA
    return SCHEMA


def store_schema_of(row: Optional[Dict[str, Any]]) -> str:
    """Esquema donde vive físicamente la copia (legacy: el mismo que la tabla)."""
    r = row or {}
    raw = str(r.get("backup_schema") or "").strip()
    if raw and _IDENT.match(raw):
        return raw
    return backup_schema_for(r.get("kind"), r.get("schema_name"))


def ensure_versions_store(cur) -> None:
    cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{VERSIONS_SCHEMA}"')


def _relation_exists(cur, schema: str, name: str) -> bool:
    cur.execute(
        """
        SELECT 1 FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = %s AND c.relname = %s
        """,
        (schema, name),
    )
    return cur.fetchone() is not None


def move_table_to_schema(cur, from_schema: str, table: str, to_schema: str) -> None:
    """
    ALTER TABLE … SET SCHEMA (solo metadatos). Índices y secuencias propias viajan
    con la tabla y sus nombres son únicos por esquema: los que chocarían en destino
    se renombran antes con sufijo aleatorio.
    """
    fs, t, ts = _qident(from_schema), _qident(table), _qident(to_schema)
    if fs == ts:
        return
    if _relation_exists(cur, ts, t):
        raise ValueError(f"MOVE_TARGET_EXISTS:{ts}.{t}")
    cur.execute(
        """
        SELECT ci.relname AS relname, ci.relkind AS relkind
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
          JOIN pg_index i ON i.indrelid = c.oid
          JOIN pg_class ci ON ci.oid = i.indexrelid
         WHERE n.nspname = %s AND c.relname = %s
        UNION ALL
        SELECT s.relname, s.relkind
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
          JOIN pg_depend d ON d.refobjid = c.oid
                          AND d.refclassid = 'pg_class'::regclass
                          AND d.classid = 'pg_class'::regclass
                          AND d.deptype IN ('a', 'i')
          JOIN pg_class s ON s.oid = d.objid AND s.relkind = 'S'
         WHERE n.nspname = %s AND c.relname = %s
        """,
        (fs, t, fs, t),
    )
    deps = [
        (str(_row_get(r, "relname", 0) or ""), str(_row_get(r, "relkind", 1) or ""))
        for r in (cur.fetchall() or [])
    ]
    for name, relkind in deps:
        if not name or not _relation_exists(cur, ts, name):
            continue
        new_name = f"{name[:52]}_{secrets.token_hex(4)}"[:63]
        obj = "SEQUENCE" if relkind == "S" else "INDEX"
        cur.execute(f'ALTER {obj} "{fs}"."{name}" RENAME TO "{new_name}"')
    cur.execute(f'ALTER TABLE "{fs}"."{t}" SET SCHEMA "{ts}"')


def repoint_dependent_views(
    cur,
    from_schema: str,
    from_table: str,
    to_schema: str,
    to_table: str,
) -> Dict[str, List[str]]:
    """
    Las vistas siguen a la tabla por OID: tras un swap, tiles.* leería la versión
    retenida. CREATE OR REPLACE (conserva GRANT a Martin) apuntando a la tabla
    vigente. Cada vista en SAVEPOINT; si cambió la forma, queda en ``failed`` y
    requiere reconcile.
    """
    fs, ft = _qident(from_schema), _qident(from_table)
    ts, tt = _qident(to_schema), _qident(to_table)
    out: Dict[str, List[str]] = {"repointed": [], "failed": []}
    cur.execute(
        """
        SELECT DISTINCT v.oid AS oid, vn.nspname AS view_schema,
               v.relname AS view_name, v.relkind AS relkind
          FROM pg_depend d
          JOIN pg_rewrite r ON r.oid = d.objid
          JOIN pg_class v ON v.oid = r.ev_class
          JOIN pg_namespace vn ON vn.oid = v.relnamespace
         WHERE d.classid = 'pg_rewrite'::regclass
           AND d.refclassid = 'pg_class'::regclass
           AND d.refobjid = to_regclass(%s)
           AND v.oid <> d.refobjid
        """,
        (f'"{fs}"."{ft}"',),
    )
    views = list(cur.fetchall() or [])
    for row in views:
        vs = str(_row_get(row, "view_schema", 1) or "")
        vn = str(_row_get(row, "view_name", 2) or "")
        label = f"{vs}.{vn}"
        if str(_row_get(row, "relkind", 3) or "") != "v":
            out["failed"].append(f"{label}:no_es_vista_simple")
            continue
        cur.execute("SELECT pg_get_viewdef(%s::oid, false) AS def", (_row_get(row, "oid", 0),))
        defn = str(_row_get(cur.fetchone(), "def", 0) or "").strip().rstrip(";")
        new_def = (
            defn.replace(f'"{fs}"."{ft}"', f'"{ts}"."{tt}"')
            .replace(f"{fs}.{ft}", f'"{ts}"."{tt}"')
            .replace(ft, tt)
        )
        cur.execute("SAVEPOINT dr_repoint_view")
        try:
            cur.execute(f'CREATE OR REPLACE VIEW "{vs}"."{vn}" AS {new_def}')
            cur.execute("RELEASE SAVEPOINT dr_repoint_view")
            out["repointed"].append(label)
        except Exception as exc:  # noqa: BLE001
            cur.execute("ROLLBACK TO SAVEPOINT dr_repoint_view")
            out["failed"].append(f"{label}:{exc}"[:200])
            logger.warning("repoint view %s → %s.%s: %s", label, ts, tt, exc)
    return out


def _ensure_key() -> str:
    try:
        from amigo.session_instance import get_instance_key

        return get_instance_key() or ""
    except Exception:
        return ""


def ensure_versions_schema(*, force: bool = False) -> None:
    key = _ensure_key()
    if key in _ENSURED and not force:
        return
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {ADMIN_SCHEMA}")
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {ADMIN_SCHEMA}.data_refresh_versions (
                  id            BIGSERIAL PRIMARY KEY,
                  table_name    TEXT NOT NULL,
                  backup_table  TEXT NOT NULL UNIQUE,
                  job_id        TEXT,
                  kind          TEXT NOT NULL DEFAULT 'spatial',
                  schema_name   TEXT NOT NULL DEFAULT 'atlas',
                  row_count     BIGINT,
                  created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            cur.execute(
                f"""
                ALTER TABLE {ADMIN_SCHEMA}.data_refresh_versions
                  ADD COLUMN IF NOT EXISTS schema_name TEXT
                """
            )
            cur.execute(
                f"""
                ALTER TABLE {ADMIN_SCHEMA}.data_refresh_versions
                  ADD COLUMN IF NOT EXISTS kind TEXT
                """
            )
            cur.execute(
                f"""
                ALTER TABLE {ADMIN_SCHEMA}.data_refresh_versions
                  ADD COLUMN IF NOT EXISTS row_count BIGINT
                """
            )
            cur.execute(
                f"""
                ALTER TABLE {ADMIN_SCHEMA}.data_refresh_versions
                  ADD COLUMN IF NOT EXISTS table_name TEXT
                """
            )
            cur.execute(
                f"""
                ALTER TABLE {ADMIN_SCHEMA}.data_refresh_versions
                  ADD COLUMN IF NOT EXISTS backup_table TEXT
                """
            )
            cur.execute(
                f"""
                ALTER TABLE {ADMIN_SCHEMA}.data_refresh_versions
                  ADD COLUMN IF NOT EXISTS backup_schema TEXT
                """
            )
            ensure_versions_store(cur)
            cur.execute(
                """
                SELECT column_name FROM information_schema.columns
                 WHERE table_schema = %s AND table_name = 'data_refresh_versions'
                """,
                (ADMIN_SCHEMA,),
            )
            cols = {str(r["column_name"]) for r in (cur.fetchall() or [])}
            # Esquema legacy: target_table / bak_table (a menudo NOT NULL)
            if "target_table" in cols and "table_name" in cols:
                cur.execute(
                    f"""
                    UPDATE {ADMIN_SCHEMA}.data_refresh_versions
                       SET table_name = target_table
                     WHERE (table_name IS NULL OR BTRIM(table_name) = '')
                       AND target_table IS NOT NULL
                    """
                )
                cur.execute(
                    f"""
                    UPDATE {ADMIN_SCHEMA}.data_refresh_versions
                       SET target_table = table_name
                     WHERE (target_table IS NULL OR BTRIM(target_table) = '')
                       AND table_name IS NOT NULL
                    """
                )
                try:
                    cur.execute(
                        f"""
                        ALTER TABLE {ADMIN_SCHEMA}.data_refresh_versions
                          ALTER COLUMN target_table DROP NOT NULL
                        """
                    )
                except Exception:
                    pass
            if "bak_table" in cols and "backup_table" in cols:
                cur.execute(
                    f"""
                    UPDATE {ADMIN_SCHEMA}.data_refresh_versions
                       SET backup_table = bak_table
                     WHERE (backup_table IS NULL OR BTRIM(backup_table) = '')
                       AND bak_table IS NOT NULL
                    """
                )
                cur.execute(
                    f"""
                    UPDATE {ADMIN_SCHEMA}.data_refresh_versions
                       SET bak_table = backup_table
                     WHERE (bak_table IS NULL OR BTRIM(bak_table) = '')
                       AND backup_table IS NOT NULL
                    """
                )
                try:
                    cur.execute(
                        f"""
                        ALTER TABLE {ADMIN_SCHEMA}.data_refresh_versions
                          ALTER COLUMN bak_table DROP NOT NULL
                        """
                    )
                except Exception:
                    pass
            cur.execute(
                f"""
                CREATE INDEX IF NOT EXISTS idx_dr_versions_table_created
                  ON {ADMIN_SCHEMA}.data_refresh_versions (table_name, created_at DESC)
                """
            )
            # Necesario para ON CONFLICT (backup_table) en sync de huérfanos
            try:
                cur.execute(
                    f"""
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_dr_versions_backup_table
                      ON {ADMIN_SCHEMA}.data_refresh_versions (backup_table)
                    """
                )
            except Exception as uq_exc:  # noqa: BLE001
                logger.warning(
                    "uq_dr_versions_backup_table no creado: %s", uq_exc
                )
        conn.commit()
    _ENSURED.add(key)


def version_backup_name(table_name: str, job_id: str) -> str:
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    j8 = re.sub(r"[^a-zA-Z0-9]", "", job_id)[:8] or "job"
    base = f"{table_name}__dr_ver_{day}_{j8}"
    return base[:63]


def _qident(name: str) -> str:
    n = (name or "").strip()
    if not _IDENT.match(n):
        raise ValueError(f"Identificador inválido: {name!r}")
    return n


def _conn_for_kind(kind: Optional[str]):
    """Capas espaciales viven en get_geo_db(); catálogo de versiones en get_db()."""
    k = (kind or "").strip().lower()
    if k == KIND_SPATIAL or k == "":
        return get_geo_db()
    return get_db()


def _table_exists(schema: str, table: str, *, kind: Optional[str] = None) -> bool:
    with _conn_for_kind(kind) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM information_schema.tables
                 WHERE table_schema = %s AND table_name = %s
                """,
                (schema, table),
            )
            return cur.fetchone() is not None


def _count_rows(
    schema: str, table: str, *, kind: Optional[str] = None
) -> Optional[int]:
    try:
        with _conn_for_kind(kind) as conn:
            with conn.cursor() as cur:
                cur.execute(f'SELECT COUNT(*) AS n FROM "{schema}"."{table}"')
                row = cur.fetchone()
                return int(row["n"]) if row else None
    except Exception:
        return None


def _versions_columns(cur) -> set[str]:
    cur.execute(
        """
        SELECT column_name FROM information_schema.columns
         WHERE table_schema = %s AND table_name = 'data_refresh_versions'
        """,
        (ADMIN_SCHEMA,),
    )
    return {str(r["column_name"]) for r in (cur.fetchall() or [])}


def _insert_version_row(
    cur,
    *,
    table_name: str,
    backup_table: str,
    job_id: Optional[str],
    kind: str,
    schema_name: str,
    row_count: Optional[int],
    backup_schema: Optional[str] = None,
    on_conflict_backup: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    INSERT compatible con esquema actual y legacy (target_table / bak_table NOT NULL).
    """
    cols = _versions_columns(cur)
    fields = ["table_name", "backup_table", "job_id", "kind", "schema_name", "row_count"]
    values: List[Any] = [table_name, backup_table, job_id, kind, schema_name, row_count]
    if "backup_schema" in cols:
        fields.append("backup_schema")
        values.append(backup_schema or schema_name)
    if "target_table" in cols:
        fields.append("target_table")
        values.append(table_name)
    if "bak_table" in cols:
        fields.append("bak_table")
        values.append(backup_table)
    placeholders = ", ".join(["%s"] * len(fields))
    col_sql = ", ".join(fields)
    conflict = ""
    if on_conflict_backup and "backup_table" in cols:
        conflict = " ON CONFLICT (backup_table) DO NOTHING"
    cur.execute(
        f"""
        INSERT INTO {ADMIN_SCHEMA}.data_refresh_versions
          ({col_sql})
        VALUES ({placeholders})
        {conflict}
        RETURNING *
        """,
        values,
    )
    return cur.fetchone()


def register_version(
    *,
    table_name: str,
    backup_table: str,
    job_id: Optional[str],
    kind: str = "spatial",
    row_count: Optional[int] = None,
    schema_name: Optional[str] = None,
    backup_schema: Optional[str] = None,
    prune: bool = True,
) -> Dict[str, Any]:
    """``schema_name``: esquema productivo; ``backup_schema``: dónde vive la copia."""
    ensure_versions_schema()
    sch = backup_schema_for(kind, schema_name)
    bsch = _qident(backup_schema) if backup_schema else sch
    if row_count is None:
        row_count = _count_rows(bsch, backup_table, kind=kind)
    with get_db() as conn:
        with conn.cursor() as cur:
            row = _insert_version_row(
                cur,
                table_name=table_name,
                backup_table=backup_table,
                job_id=job_id,
                kind=kind,
                schema_name=sch,
                backup_schema=bsch,
                row_count=row_count,
            )
        conn.commit()
    if prune:
        try:
            prune_old_versions(table_name, keep=VERSION_KEEP)
        except Exception as prune_exc:  # noqa: BLE001
            logger.warning(
                "prune_old_versions(%s) falló tras registrar %s: %s",
                table_name,
                backup_table,
                prune_exc,
            )
    return _row_out(row)


def prune_old_versions(table_name: str, keep: int = VERSION_KEEP) -> List[str]:
    """DROP backups más allá de `keep`. Retorna nombres eliminados."""
    ensure_versions_schema()
    dropped: List[str] = []
    keep_n = max(1, int(keep or VERSION_KEEP))
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT id, backup_table, kind, schema_name, backup_schema
                  FROM {ADMIN_SCHEMA}.data_refresh_versions
                 WHERE table_name = %s
                 ORDER BY created_at DESC, id DESC
                """,
                (table_name,),
            )
            rows = list(cur.fetchall() or [])
        conn.commit()

    excess = rows[keep_n:]
    for r in excess:
        bak = r["backup_table"]
        kind = r.get("kind")
        sch = store_schema_of(r)
        try:
            with _conn_for_kind(kind) as gconn:
                with gconn.cursor() as gcur:
                    # Sin CASCADE: si una vista aún depende de la versión, se conserva.
                    gcur.execute(
                        f'DROP TABLE IF EXISTS "{_qident(sch)}"."{_qident(bak)}"'
                    )
                gconn.commit()
        except Exception as exc:
            logger.warning("Versión %s conservada (¿vista dependiente?): %s", bak, exc)
            continue
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM {ADMIN_SCHEMA}.data_refresh_versions WHERE id = %s",
                    (r["id"],),
                )
            conn.commit()
        dropped.append(bak)
    return dropped


def prune_all_versions(*, keep: int = VERSION_KEEP) -> Dict[str, Any]:
    """Aplica retención (máx. N) a todas las tablas del catálogo."""
    ensure_versions_schema()
    keep_n = max(1, int(keep or VERSION_KEEP))
    dropped: List[str] = []
    tables: List[str] = []
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT DISTINCT table_name
                  FROM {ADMIN_SCHEMA}.data_refresh_versions
                 WHERE table_name IS NOT NULL AND BTRIM(table_name) <> ''
                 ORDER BY 1
                """
            )
            tables = [
                str(_row_get(r, "table_name", 0) or "").strip()
                for r in (cur.fetchall() or [])
                if _row_get(r, "table_name", 0)
            ]
    for tname in tables:
        try:
            dropped.extend(prune_old_versions(tname, keep=keep_n))
        except Exception as exc:  # noqa: BLE001
            logger.warning("prune_all %s: %s", tname, exc)
    return {
        "ok": True,
        "keep": keep_n,
        "tables": len(tables),
        "dropped": len(dropped),
        "dropped_tables": dropped[:40],
    }


def _scan_dr_ver_tables(
    schemas: tuple, *, limit: int = 1000
) -> List[tuple]:
    """(esquema, tabla) de copias ``*__dr_ver_*`` en la BD geo de la instancia."""
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT n.nspname AS schema_name, c.relname AS table_name
                  FROM pg_class c
                  JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname = ANY(%s)
                   AND c.relkind = 'r'
                   AND c.relname LIKE '%%\\_\\_dr\\_ver\\_%%'
                 ORDER BY c.relname
                 LIMIT %s
                """,
                (list(schemas), max(1, int(limit))),
            )
            return [
                (
                    str(_row_get(r, "schema_name", 0) or "").strip(),
                    str(_row_get(r, "table_name", 1) or "").strip(),
                )
                for r in (cur.fetchall() or [])
                if _row_get(r, "table_name", 1)
            ]


def prune_uncataloged_geo_backups() -> Dict[str, Any]:
    """
    DROP *__dr_ver_* (geo legacy o dr_versiones) que no estén en el catálogo.
    No toca las que sí están registradas (las recorta prune_all_versions).
    """
    ensure_versions_schema()
    dropped: List[str] = []
    errors: List[str] = []
    known: set[str] = set()
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT backup_table
                      FROM {ADMIN_SCHEMA}.data_refresh_versions
                     WHERE backup_table IS NOT NULL
                    """
                )
                known = {
                    str(_row_get(r, "backup_table", 0) or "").strip()
                    for r in (cur.fetchall() or [])
                    if _row_get(r, "backup_table", 0)
                }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "dropped": 0, "error": str(exc)[:300]}

    try:
        geo_baks = _scan_dr_ver_tables((GEO_SCHEMA, VERSIONS_SCHEMA))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "dropped": 0, "error": str(exc)[:300]}

    for bak_sch, bak in geo_baks:
        if bak in known:
            continue
        if not _IDENT.match(bak):
            errors.append(f"{bak}:ident_invalido")
            continue
        try:
            with get_geo_db() as gconn:
                with gconn.cursor() as gcur:
                    gcur.execute(
                        f'DROP TABLE IF EXISTS "{_qident(bak_sch)}"."{_qident(bak)}"'
                    )
                gconn.commit()
            dropped.append(bak)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{bak}:{exc}"[:120])
            logger.warning("prune_uncataloged %s: %s", bak, exc)
    return {
        "ok": True,
        "scanned": len(geo_baks),
        "dropped": len(dropped),
        "dropped_tables": dropped[:40],
        "errors": errors[:10],
    }


def _row_get(row: Any, key: str, idx: int = 0) -> Any:
    if row is None:
        return None
    if isinstance(row, dict):
        return row.get(key)
    try:
        return row[key]  # type: ignore[index]
    except Exception:
        try:
            return row[idx]
        except Exception:
            return None


def _backup_candidates_from_jobs(*, limit: int = 80) -> List[Dict[str, str]]:
    """Extrae backup_table de reports de jobs applied (por si el catálogo quedó vacío)."""
    out: List[Dict[str, str]] = []
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT id, target_table, report
                      FROM {ADMIN_SCHEMA}.data_refresh_jobs
                     WHERE status = 'applied'
                     ORDER BY created_at DESC
                     LIMIT %s
                    """,
                    (max(1, min(int(limit), 200)),),
                )
                rows = cur.fetchall() or []
    except Exception as exc:  # noqa: BLE001
        logger.warning("sync jobs scan: %s", exc)
        return out

    seen: set[str] = set()
    for r in rows:
        report = _row_get(r, "report", 2) or {}
        if isinstance(report, str):
            try:
                import json

                report = json.loads(report)
            except Exception:
                report = {}
        if not isinstance(report, dict):
            report = {}
        bak = report.get("backup_table")
        if not bak:
            summary = report.get("apply_summary")
            if isinstance(summary, dict):
                bak = summary.get("backup_table")
        bak = str(bak or "").strip()
        if not bak or bak in seen:
            continue
        seen.add(bak)
        target = str(
            _row_get(r, "target_table", 1) or report.get("target_table") or ""
        ).strip()
        if not target:
            m = re.match(r"^(.+?)__dr_ver_", bak, re.I)
            target = m.group(1) if m else ""
        job_id = str(_row_get(r, "id", 0) or "").strip()
        if target and _IDENT.match(target) and _IDENT.match(bak):
            out.append(
                {
                    "table_name": target,
                    "backup_table": bak,
                    "job_id": job_id,
                }
            )
    return out


def sync_orphan_spatial_versions(
    *,
    limit_scan: int = 300,
    prune: bool = True,
    keep: int = VERSION_KEEP,
) -> Dict[str, Any]:
    """
    Registra en atlas_admin.data_refresh_versions las copias espaciales
    ``*__dr_ver_*`` (dr_versiones o geo legacy, y las citadas en jobs applied)
    que quedaron sin fila.

    Luego, si prune=True, retiene solo `keep` versiones por tabla y elimina
    backups geo no catalogados.
    """
    ensure_versions_schema()
    registered = 0
    skipped_known = 0
    skipped_jobs_other = 0
    skipped_invalid = 0
    errors: List[str] = []
    skip_reasons: List[str] = []
    samples: List[str] = []
    tables: List[str] = []
    located: Dict[str, str] = {}
    try:
        for sch_found, tname in _scan_dr_ver_tables(
            (GEO_SCHEMA, VERSIONS_SCHEMA), limit=max(1, min(int(limit_scan), 500))
        ):
            base_m = re.match(r"^(.+?)__dr_ver_", tname, re.I)
            base_n = base_m.group(1) if base_m else ""
            # dr_versiones también guarda copias de indicadores (valor, tab_*)
            if base_n.startswith("tab_") or base_n == VALOR_TABLE:
                continue
            tables.append(tname)
            located[tname] = sch_found
    except Exception as exc:  # noqa: BLE001
        logger.warning("sync_orphan_spatial_versions scan: %s", exc)
        return {
            "ok": False,
            "found": 0,
            "registered": 0,
            "error": str(exc)[:300],
        }

    found = len(tables)
    samples = tables[:8]

    known: set[str] = set()
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT backup_table
                      FROM {ADMIN_SCHEMA}.data_refresh_versions
                     WHERE backup_table IS NOT NULL
                    """
                )
                for r in cur.fetchall() or []:
                    bak_k = str(_row_get(r, "backup_table", 0) or "").strip()
                    if bak_k:
                        known.add(bak_k)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"catalog_read:{exc}"[:160])

    candidates: List[Dict[str, Optional[str]]] = []
    for bak in tables:
        m = re.match(r"^(.+?)__dr_ver_", bak, re.I)
        if not m:
            skipped_invalid += 1
            skip_reasons.append(f"{bak}:sin_patron_dr_ver")
            continue
        base = m.group(1)
        if not base or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", base):
            skipped_invalid += 1
            skip_reasons.append(f"{bak}:base_invalida:{base!r}")
            continue
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", bak) or len(bak) > 63:
            skipped_invalid += 1
            skip_reasons.append(f"{bak}:backup_invalido_len={len(bak)}")
            continue
        candidates.append(
            {
                "table_name": base,
                "backup_table": bak,
                "job_id": None,
            }
        )

    for item in _backup_candidates_from_jobs():
        bak = item["backup_table"]
        base = str(item.get("table_name") or "")
        if any(c.get("backup_table") == bak for c in candidates):
            continue
        # Solo espaciales en geo (ignorar tab_*, valor, etc. sin alarmar)
        if base.startswith("tab_") or base in (VALOR_TABLE, "valor"):
            skipped_jobs_other += 1
            continue
        if _table_exists(VERSIONS_SCHEMA, bak, kind=KIND_SPATIAL):
            located[bak] = VERSIONS_SCHEMA
        elif _table_exists(GEO_SCHEMA, bak, kind=KIND_SPATIAL):
            located[bak] = GEO_SCHEMA
        else:
            skipped_jobs_other += 1
            continue
        candidates.append(
            {
                "table_name": base,
                "backup_table": bak,
                "job_id": item.get("job_id") or None,
            }
        )

    to_insert: List[tuple] = []
    for item in candidates:
        bak = str(item.get("backup_table") or "")
        base = str(item.get("table_name") or "")
        if bak in known:
            skipped_known += 1
            continue
        to_insert.append(
            (
                base,
                bak,
                item.get("job_id"),
                KIND_SPATIAL,
                GEO_SCHEMA,
                None,
            )
        )

    if to_insert:
        for base, bak, jid, kind, sch, _rc in to_insert:
            try:
                with get_db() as conn:
                    with conn.cursor() as cur:
                        row = _insert_version_row(
                            cur,
                            table_name=base,
                            backup_table=bak,
                            job_id=jid,
                            kind=kind,
                            schema_name=sch,
                            backup_schema=located.get(bak, sch),
                            row_count=None,
                            on_conflict_backup=True,
                        )
                    conn.commit()
                if row:
                    registered += 1
                else:
                    skipped_known += 1
            except Exception as one_exc:  # noqa: BLE001
                try:
                    register_version(
                        table_name=base,
                        backup_table=bak,
                        job_id=jid,
                        kind=kind,
                        schema_name=sch,
                        backup_schema=located.get(bak, sch),
                        prune=False,
                        row_count=0,
                    )
                    registered += 1
                except Exception as plain_exc:  # noqa: BLE001
                    errors.append(f"{bak}:{plain_exc}"[:160])
                    logger.warning(
                        "sync_orphan insert %s: %s / %s", bak, one_exc, plain_exc
                    )

        if registered == 0 and to_insert and not errors:
            errors.append(
                f"insert_sin_efecto: intentados={len(to_insert)} "
                f"(¿ya estaban en catálogo o falta UNIQUE en backup_table?)"
            )

    cataloged = 0
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                if tables:
                    cur.execute(
                        f"""
                        SELECT COUNT(*) AS n
                          FROM {ADMIN_SCHEMA}.data_refresh_versions
                         WHERE backup_table = ANY(%s)
                        """,
                        (tables,),
                    )
                    cataloged = int(_row_get(cur.fetchone(), "n", 0) or 0)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"catalog_verify:{exc}"[:160])

    prune_meta: Optional[Dict[str, Any]] = None
    uncataloged_meta: Optional[Dict[str, Any]] = None
    if prune:
        try:
            prune_meta = prune_all_versions(keep=keep)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"prune_all:{exc}"[:160])
        try:
            uncataloged_meta = prune_uncataloged_geo_backups()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"prune_uncataloged:{exc}"[:160])
        # Recalcular cataloged tras prune
        try:
            with get_db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        f"""
                        SELECT COUNT(*) AS n
                          FROM {ADMIN_SCHEMA}.data_refresh_versions
                         WHERE COALESCE(kind, 'spatial') = 'spatial'
                        """
                    )
                    cataloged = int(_row_get(cur.fetchone(), "n", 0) or 0)
        except Exception:
            pass

    return {
        "ok": not errors or registered > 0 or cataloged > 0,
        "found": found,
        "candidates": len(candidates),
        "to_insert": len(to_insert),
        "registered": registered,
        "cataloged": cataloged,
        "already_in_catalog": skipped_known,
        "jobs_non_geo": skipped_jobs_other,
        "skipped_invalid": skipped_invalid,
        "keep": max(1, int(keep or VERSION_KEEP)),
        "prune": prune_meta,
        "prune_uncataloged": uncataloged_meta,
        "errors": errors[:12],
        "skip_reasons": skip_reasons[:12],
        "samples": samples,
    }


def list_versions(
    table_name: Optional[str] = None,
    limit: int = 50,
    *,
    sync_orphans: bool = True,
) -> List[Dict[str, Any]]:
    ensure_versions_schema()
    if sync_orphans:
        try:
            sync_orphan_spatial_versions()
        except Exception as exc:  # noqa: BLE001
            logger.warning("list_versions sync_orphans: %s", exc)
    lim = max(1, min(int(limit or 50), 100))
    with get_db() as conn:
        with conn.cursor() as cur:
            if table_name:
                cur.execute(
                    f"""
                    SELECT id, table_name, backup_table, job_id, kind, schema_name,
                           backup_schema, row_count, created_at
                      FROM {ADMIN_SCHEMA}.data_refresh_versions
                     WHERE table_name = %s
                     ORDER BY created_at DESC
                     LIMIT %s
                    """,
                    (table_name, lim),
                )
            else:
                cur.execute(
                    f"""
                    SELECT id, table_name, backup_table, job_id, kind, schema_name,
                           backup_schema, row_count, created_at
                      FROM {ADMIN_SCHEMA}.data_refresh_versions
                     ORDER BY created_at DESC
                     LIMIT %s
                    """,
                    (lim,),
                )
            rows = cur.fetchall() or []
    return [_row_out(r) for r in rows]


def get_version(version_id: int) -> Optional[Dict[str, Any]]:
    ensure_versions_schema()
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT id, table_name, backup_table, job_id, kind, schema_name,
                       backup_schema, row_count, created_at
                  FROM {ADMIN_SCHEMA}.data_refresh_versions
                 WHERE id = %s
                """,
                (int(version_id),),
            )
            row = cur.fetchone()
    return _row_out(row) if row else None


def restore_version(
    version_id: int,
    *,
    user_id: Optional[int] = None,
    user: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Restaura una versión. El estado actual se conserva como nueva versión."""
    from data_refresh.jobs_store import new_job_id
    from data_refresh.session_ent import assert_refresh_write_scope

    assert_refresh_write_scope(user=user)

    ver = get_version(version_id)
    if not ver:
        raise ValueError("VERSION_NOT_FOUND")

    kind = ver.get("kind") or KIND_SPATIAL
    if kind == KIND_AMIGO_VALOR:
        return _restore_amigo_valor(ver, user_id=user_id)

    table = _qident(ver["table_name"])
    bak = _qident(ver["backup_table"])
    sch = backup_schema_for(kind, ver.get("schema_name"))
    bsch = store_schema_of(ver)
    if not _table_exists(bsch, bak, kind=kind):
        raise ValueError(f"BACKUP_MISSING:{bsch}.{bak}")
    if not _table_exists(sch, table, kind=kind):
        raise ValueError(f"TARGET_NOT_FOUND:{sch}.{table}")

    tmp = f"{table}__dr_swap_{new_job_id()[:8]}"[:63]
    new_bak = version_backup_name(table, new_job_id())
    with _conn_for_kind(kind) as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '60s'")
            cur.execute("SET LOCAL statement_timeout = '300s'")
            ensure_versions_store(cur)
            cur.execute(f'DROP TABLE IF EXISTS "{sch}"."{tmp}" CASCADE')
            cur.execute(f'DROP TABLE IF EXISTS "{VERSIONS_SCHEMA}"."{tmp}" CASCADE')
            cur.execute(f'ALTER TABLE "{sch}"."{table}" RENAME TO "{tmp}"')
            move_table_to_schema(cur, sch, tmp, VERSIONS_SCHEMA)
            cur.execute(f'ALTER TABLE "{VERSIONS_SCHEMA}"."{tmp}" RENAME TO "{new_bak}"')
            move_table_to_schema(cur, bsch, bak, sch)
            cur.execute(f'ALTER TABLE "{sch}"."{bak}" RENAME TO "{table}"')
            views = repoint_dependent_views(cur, VERSIONS_SCHEMA, new_bak, sch, table)
            cur.execute(f'ANALYZE "{sch}"."{table}"')
        conn.commit()

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM {ADMIN_SCHEMA}.data_refresh_versions WHERE id = %s",
                (int(ver["id"]),),
            )
        conn.commit()

    row_count = _count_rows(VERSIONS_SCHEMA, new_bak, kind=kind)
    registered = register_version(
        table_name=table,
        backup_table=new_bak,
        job_id=ver.get("job_id"),
        kind=kind,
        schema_name=sch,
        backup_schema=VERSIONS_SCHEMA,
        row_count=row_count,
    )

    martin = None
    if kind == KIND_SPATIAL:
        try:
            from data_refresh.service import _wait_martin_soft

            martin = _wait_martin_soft(table, timeout_s=20)
        except Exception as exc:
            martin = {"ok": False, "error": str(exc)[:200]}

    _audit_restore(user_id, table, ver["id"], bak, new_bak)
    return {
        "ok": True,
        "table_name": table,
        "schema_name": sch,
        "kind": kind,
        "restored_from": bak,
        "new_version": registered,
        "views": views,
        "needs_reconcile": bool(views.get("failed")),
        "martin": martin,
    }


def _restore_amigo_valor(
    ver: Dict[str, Any], *, user_id: Optional[int] = None
) -> Dict[str, Any]:
    """TRUNCATE + INSERT: conserva PK/índices de indicadores.valor."""
    from data_refresh.jobs_store import new_job_id

    bak = _qident(ver["backup_table"])
    sch = backup_schema_for(KIND_AMIGO_VALOR, ver.get("schema_name"))
    bsch = store_schema_of({**ver, "kind": KIND_AMIGO_VALOR})
    if not _table_exists(bsch, bak, kind=KIND_AMIGO_VALOR):
        raise ValueError(f"BACKUP_MISSING:{bsch}.{bak}")
    if not _table_exists(sch, VALOR_TABLE, kind=KIND_AMIGO_VALOR):
        raise ValueError(f"TARGET_NOT_FOUND:{sch}.{VALOR_TABLE}")

    current = snapshot_valor_as_version(job_id=new_job_id(), prune=False)
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '60s'")
            cur.execute("SET LOCAL statement_timeout = '180s'")
            cur.execute(f'TRUNCATE TABLE "{sch}"."{VALOR_TABLE}" RESTART IDENTITY')
            cur.execute(
                f"""
                INSERT INTO "{sch}"."{VALOR_TABLE}"
                    (metrica_clave, nivel, cve_ent, cve_mun, periodo, valor, carga_id)
                SELECT metrica_clave, nivel, cve_ent, cve_mun, periodo, valor, carga_id
                  FROM "{bsch}"."{bak}"
                """
            )
            cur.execute(f'ANALYZE "{sch}"."{VALOR_TABLE}"')
        conn.commit()

    prune_old_versions(VALOR_TABLE, keep=VERSION_KEEP)
    _audit_restore(user_id, VALOR_TABLE, ver["id"], bak, current.get("backup_table"))
    try:
        from amigo.explorador_slice import invalidate_explorador_amigo_caches

        invalidate_explorador_amigo_caches()
    except Exception:
        pass
    return {
        "ok": True,
        "table_name": VALOR_TABLE,
        "schema_name": sch,
        "kind": KIND_AMIGO_VALOR,
        "restored_from": bak,
        "new_version": current,
        "martin": None,
    }


def _audit_restore(
    user_id: Optional[int],
    table: str,
    version_id: Any,
    bak: Optional[str],
    new_bak: Optional[str],
) -> None:
    if user_id is None:
        return
    try:
        from visor_catalog_admin_service import record_audit

        record_audit(
            int(user_id),
            "data_refresh_restore",
            table,
            {"version_id": version_id, "from_backup": bak},
            {"restored_table": table, "new_backup": new_bak},
        )
    except Exception:
        pass


def snapshot_table_as_version(
    *,
    table_name: str,
    job_id: str,
    kind: str = "indicator",
    schema_name: Optional[str] = None,
    prune: bool = True,
) -> Dict[str, Any]:
    """CREATE TABLE copia de producción (atlas tab_*, indicadores.valor o geo) en dr_versiones."""
    table = _qident(table_name)
    sch = backup_schema_for(kind, schema_name)
    bak = version_backup_name(table, job_id)
    with _conn_for_kind(kind) as conn:
        with conn.cursor() as cur:
            ensure_versions_store(cur)
            cur.execute(f'DROP TABLE IF EXISTS "{VERSIONS_SCHEMA}"."{bak}" CASCADE')
            cur.execute(
                f'CREATE TABLE "{VERSIONS_SCHEMA}"."{bak}" AS TABLE "{sch}"."{table}"'
            )
        conn.commit()
    return register_version(
        table_name=table,
        backup_table=bak,
        job_id=job_id,
        kind=kind,
        schema_name=sch,
        backup_schema=VERSIONS_SCHEMA,
        row_count=_count_rows(VERSIONS_SCHEMA, bak, kind=kind),
        prune=prune,
    )


def snapshot_valor_as_version(*, job_id: str, prune: bool = True) -> Dict[str, Any]:
    """Copia indicadores.valor en la instancia activa (antes de un apply AMIGO)."""
    return snapshot_table_as_version(
        table_name=VALOR_TABLE,
        job_id=job_id,
        kind=KIND_AMIGO_VALOR,
        schema_name=VALOR_SCHEMA,
        prune=prune,
    )


def _row_out(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not row:
        return {}
    created = row.get("created_at")
    if isinstance(created, datetime):
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        created_s = created.isoformat()
    else:
        created_s = str(created) if created else None
    kind = row.get("kind") or KIND_SPATIAL
    sch = backup_schema_for(kind, row.get("schema_name"))
    return {
        "id": row["id"],
        "table_name": row["table_name"],
        "backup_table": row["backup_table"],
        "job_id": row.get("job_id"),
        "kind": kind,
        "schema_name": sch,
        "backup_schema": store_schema_of({**row, "kind": kind}),
        "row_count": row.get("row_count"),
        "created_at": created_s,
    }


def migrate_versions_to_store() -> Dict[str, Any]:
    """
    Idempotente: mueve a dr_versiones las copias registradas que aún viven en
    geo / indicadores / atlas (legacy) y actualiza backup_schema. Antes registra
    huérfanas espaciales de geo para no perderlas en la retención. Las vistas que
    aún dependan de una versión se redirigen a la tabla vigente.
    """
    ensure_versions_schema(force=True)
    out: Dict[str, Any] = {
        "ok": True,
        "moved": [],
        "already": 0,
        "missing": [],
        "views_repointed": [],
        "views_failed": [],
        "errors": [],
    }
    try:
        out["sync"] = sync_orphan_spatial_versions(prune=False)
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"sync:{exc}"[:200])

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT id, table_name, backup_table, kind, schema_name, backup_schema
                  FROM {ADMIN_SCHEMA}.data_refresh_versions
                 WHERE backup_table IS NOT NULL
                 ORDER BY id
                """
            )
            rows = list(cur.fetchall() or [])

    for r in rows:
        bak = str(r.get("backup_table") or "").strip()
        kind = r.get("kind") or KIND_SPATIAL
        cur_sch = store_schema_of(r)
        if not _IDENT.match(bak):
            out["errors"].append(f"{bak}:ident_invalido")
            continue
        prod_sch = backup_schema_for(kind, r.get("schema_name"))
        prod_table = str(r.get("table_name") or "").strip()
        try:
            with _conn_for_kind(kind) as conn:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL lock_timeout = '30s'")
                    ensure_versions_store(cur)
                    if cur_sch == VERSIONS_SCHEMA:
                        out["already"] += 1
                    elif _relation_exists(cur, cur_sch, bak):
                        move_table_to_schema(cur, cur_sch, bak, VERSIONS_SCHEMA)
                        out["moved"].append(f"{cur_sch}.{bak}")
                    elif not _relation_exists(cur, VERSIONS_SCHEMA, bak):
                        out["missing"].append(f"{cur_sch}.{bak}")
                        continue
                    if (
                        _IDENT.match(prod_table)
                        and _relation_exists(cur, VERSIONS_SCHEMA, bak)
                        and _relation_exists(cur, prod_sch, prod_table)
                    ):
                        healed = repoint_dependent_views(
                            cur, VERSIONS_SCHEMA, bak, prod_sch, prod_table
                        )
                        out["views_repointed"].extend(healed["repointed"])
                        out["views_failed"].extend(healed["failed"])
                conn.commit()
            if cur_sch == VERSIONS_SCHEMA:
                continue
            with get_db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        f"""
                        UPDATE {ADMIN_SCHEMA}.data_refresh_versions
                           SET backup_schema = %s
                         WHERE id = %s
                        """,
                        (VERSIONS_SCHEMA, r["id"]),
                    )
                conn.commit()
        except Exception as exc:  # noqa: BLE001
            out["errors"].append(f"{cur_sch}.{bak}:{exc}"[:200])
            logger.warning("migrate_versions_to_store %s.%s: %s", cur_sch, bak, exc)

    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT to_regclass(%s) AS t",
                    (f"{ADMIN_SCHEMA}.geo_layer_lifecycle",),
                )
                if _row_get(cur.fetchone(), "t", 0):
                    cur.execute(
                        f"""
                        DELETE FROM {ADMIN_SCHEMA}.geo_layer_lifecycle
                         WHERE table_name LIKE '%%\\_\\_dr\\_%%' ESCAPE '\\'
                        """
                    )
                    out["lifecycle_rows_removed"] = cur.rowcount
            conn.commit()
    except Exception as exc:  # noqa: BLE001
        out["errors"].append(f"lifecycle:{exc}"[:200])

    out["ok"] = not out["errors"] and not out["views_failed"]
    out["moved_count"] = len(out["moved"])
    return out


def _main(argv: Optional[List[str]] = None) -> int:
    import argparse
    import json

    p = argparse.ArgumentParser(description="Versiones Data Refresh (dr_versiones)")
    p.add_argument("command", choices=["migrate"])
    p.add_argument(
        "--instance-key",
        help="Solo esta instancia (connection_key). Omitido: impl + federadas.",
    )
    args = p.parse_args(argv)

    from amigo.session_instance import instance_scope

    keys: List[Optional[str]]
    if args.instance_key:
        keys = [args.instance_key]
    else:
        keys = [None]
        try:
            from amigo.martin.instances import list_federated_martin_targets

            keys += [t["connection_key"] for t in list_federated_martin_targets()]
        except Exception as exc:  # noqa: BLE001
            logger.warning("instancias federadas no listadas: %s", exc)

    results: Dict[str, Any] = {}
    ok = True
    for key in keys:
        label = key or "impl"
        try:
            with instance_scope(key):
                res = migrate_versions_to_store()
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "errors": [str(exc)[:300]]}
        ok = ok and bool(res.get("ok"))
        results[label] = res
    print(json.dumps({"ok": ok, "instances": results}, ensure_ascii=False, indent=2, default=str))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(_main())
