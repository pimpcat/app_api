"""Retención de versiones Data Refresh (últimas N copias restaurables)."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from auth.users import ADMIN_SCHEMA
from database import get_db
from tables import GEO_SCHEMA, SCHEMA

logger = logging.getLogger(__name__)

VERSION_KEEP = 3
KIND_SPATIAL = "spatial"
KIND_ATLAS_INDICATOR = "indicator"
KIND_AMIGO_VALOR = "amigo_valor"
VALOR_SCHEMA = "indicadores"
VALOR_TABLE = "valor"
_ENSURED = False
_IDENT = re.compile(r"^[a-z][a-z0-9_]{0,62}$", re.I)


def backup_schema_for(
    kind: Optional[str], schema_name: Optional[str] = None
) -> str:
    raw = (schema_name or "").strip()
    if raw and _IDENT.match(raw):
        return raw
    k = (kind or "").strip().lower()
    if k == KIND_AMIGO_VALOR:
        return VALOR_SCHEMA
    if k == KIND_SPATIAL:
        return GEO_SCHEMA
    return SCHEMA


def ensure_versions_schema() -> None:
    global _ENSURED
    if _ENSURED:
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
                """
                SELECT column_name FROM information_schema.columns
                 WHERE table_schema = %s AND table_name = 'data_refresh_versions'
                """,
                (ADMIN_SCHEMA,),
            )
            cols = {str(r["column_name"]) for r in (cur.fetchall() or [])}
            if "target_table" in cols and "table_name" in cols:
                cur.execute(
                    f"""
                    UPDATE {ADMIN_SCHEMA}.data_refresh_versions
                       SET table_name = target_table
                     WHERE (table_name IS NULL OR BTRIM(table_name) = '')
                       AND target_table IS NOT NULL
                    """
                )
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
                CREATE INDEX IF NOT EXISTS idx_dr_versions_table_created
                  ON {ADMIN_SCHEMA}.data_refresh_versions (table_name, created_at DESC)
                """
            )
        conn.commit()
    _ENSURED = True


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


def _table_exists(schema: str, table: str) -> bool:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM information_schema.tables
                 WHERE table_schema = %s AND table_name = %s
                """,
                (schema, table),
            )
            return cur.fetchone() is not None


def _count_rows(schema: str, table: str) -> Optional[int]:
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(f'SELECT COUNT(*) AS n FROM "{schema}"."{table}"')
                row = cur.fetchone()
                return int(row["n"]) if row else None
    except Exception:
        return None


def register_version(
    *,
    table_name: str,
    backup_table: str,
    job_id: Optional[str],
    kind: str = "spatial",
    row_count: Optional[int] = None,
    schema_name: Optional[str] = None,
    prune: bool = True,
) -> Dict[str, Any]:
    ensure_versions_schema()
    sch = backup_schema_for(kind, schema_name)
    if row_count is None:
        row_count = _count_rows(sch, backup_table)
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO {ADMIN_SCHEMA}.data_refresh_versions
                  (table_name, backup_table, job_id, kind, schema_name, row_count)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, table_name, backup_table, job_id, kind, schema_name,
                          row_count, created_at
                """,
                (table_name, backup_table, job_id, kind, sch, row_count),
            )
            row = cur.fetchone()
        conn.commit()
    if prune:
        prune_old_versions(table_name, keep=VERSION_KEEP)
    return _row_out(row)


def prune_old_versions(table_name: str, keep: int = VERSION_KEEP) -> List[str]:
    """DROP backups más allá de `keep`. Retorna nombres eliminados."""
    ensure_versions_schema()
    dropped: List[str] = []
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT id, backup_table, kind, schema_name
                  FROM {ADMIN_SCHEMA}.data_refresh_versions
                 WHERE table_name = %s
                 ORDER BY created_at DESC
                """,
                (table_name,),
            )
            rows = cur.fetchall() or []
            excess = rows[keep:]
            for r in excess:
                bak = r["backup_table"]
                sch = backup_schema_for(r.get("kind"), r.get("schema_name"))
                try:
                    cur.execute(
                        f'DROP TABLE IF EXISTS "{_qident(sch)}"."{_qident(bak)}" CASCADE'
                    )
                except Exception as exc:
                    logger.warning("No se pudo DROP versión %s: %s", bak, exc)
                cur.execute(
                    f"DELETE FROM {ADMIN_SCHEMA}.data_refresh_versions WHERE id = %s",
                    (r["id"],),
                )
                dropped.append(bak)
        conn.commit()
    return dropped


def list_versions(table_name: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    ensure_versions_schema()
    lim = max(1, min(int(limit or 50), 100))
    with get_db() as conn:
        with conn.cursor() as cur:
            if table_name:
                cur.execute(
                    f"""
                    SELECT id, table_name, backup_table, job_id, kind, schema_name,
                           row_count, created_at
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
                           row_count, created_at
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
                       row_count, created_at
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
    if not _table_exists(sch, bak):
        raise ValueError(f"BACKUP_MISSING:{sch}.{bak}")
    if not _table_exists(sch, table):
        raise ValueError(f"TARGET_NOT_FOUND:{sch}.{table}")

    tmp = f"{table}__dr_swap_{new_job_id()[:8]}"[:63]
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '60s'")
            cur.execute("SET LOCAL statement_timeout = '300s'")
            cur.execute(f'DROP TABLE IF EXISTS "{sch}"."{tmp}" CASCADE')
            cur.execute(f'ALTER TABLE "{sch}"."{table}" RENAME TO "{tmp}"')
            cur.execute(f'ALTER TABLE "{sch}"."{bak}" RENAME TO "{table}"')
            cur.execute(
                f"DELETE FROM {ADMIN_SCHEMA}.data_refresh_versions WHERE id = %s",
                (int(ver["id"]),),
            )
            new_bak = version_backup_name(table, new_job_id())
            cur.execute(f'ALTER TABLE "{sch}"."{tmp}" RENAME TO "{new_bak}"')
            cur.execute(f'ANALYZE "{sch}"."{table}"')
        conn.commit()

    row_count = _count_rows(sch, new_bak)
    registered = register_version(
        table_name=table,
        backup_table=new_bak,
        job_id=ver.get("job_id"),
        kind=kind,
        schema_name=sch,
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
        "martin": martin,
    }


def _restore_amigo_valor(
    ver: Dict[str, Any], *, user_id: Optional[int] = None
) -> Dict[str, Any]:
    """TRUNCATE + INSERT: conserva PK/índices de indicadores.valor."""
    from data_refresh.jobs_store import new_job_id

    bak = _qident(ver["backup_table"])
    sch = backup_schema_for(KIND_AMIGO_VALOR, ver.get("schema_name"))
    if not _table_exists(sch, bak):
        raise ValueError(f"BACKUP_MISSING:{sch}.{bak}")
    if not _table_exists(sch, VALOR_TABLE):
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
                  FROM "{sch}"."{bak}"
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
    """CREATE TABLE copia de producción (atlas tab_* o geo)."""
    table = _qident(table_name)
    sch = backup_schema_for(kind, schema_name)
    bak = version_backup_name(table, job_id)
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(f'DROP TABLE IF EXISTS "{sch}"."{bak}" CASCADE')
            cur.execute(f'CREATE TABLE "{sch}"."{bak}" AS TABLE "{sch}"."{table}"')
        conn.commit()
    return register_version(
        table_name=table,
        backup_table=bak,
        job_id=job_id,
        kind=kind,
        schema_name=sch,
        row_count=_count_rows(sch, bak),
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
        "row_count": row.get("row_count"),
        "created_at": created_s,
    }
