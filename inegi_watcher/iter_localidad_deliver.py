"""Aplica el paquete ITER a geo.iter y deja copia para rollback."""

from __future__ import annotations

import csv
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from psycopg import sql

from data_refresh.jobs_store import new_job_id
from data_refresh.versions import KIND_SPATIAL, snapshot_table_as_version
from database import get_geo_db
from inegi_watcher.adapt import packages_root
from inegi_watcher.deliver import write_deliver_progress
from inegi_watcher.profile import load_profile, save_profile
from tables import GEO_SCHEMA, T_ITER

logger = logging.getLogger(__name__)

_NUMERIC = frozenset(
    {
        "smallint",
        "integer",
        "bigint",
        "numeric",
        "real",
        "double precision",
        "decimal",
    }
)
_KEY_WIDTH = {"cve_ent": 2, "entidad": 2, "ent": 2, "cve_mun": 3, "mun": 3, "cve_loc": 4, "loc": 4, "cvegeo": 9}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_package(package_id: Optional[str]) -> tuple[Path, Dict[str, Any]]:
    root = packages_root()
    if package_id:
        out = root / package_id
    else:
        profile = load_profile()
        last = profile.get("last_package") if isinstance(profile.get("last_package"), dict) else {}
        out = Path(str(last.get("package_dir") or ""))
        if not out.is_dir() and last.get("package_id"):
            out = root / str(last["package_id"])
    manifest_path = out / "manifest.json"
    csv_path = out / "iter_localidades.csv"
    if not manifest_path.is_file() or not csv_path.is_file():
        raise ValueError(f"ITER_PACKAGE_MISSING:{out}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return csv_path, manifest


def _read_csv(path: Path) -> tuple[List[str], List[Dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        columns = list(reader.fieldnames or [])
        rows = [dict(row) for row in reader]
    if not columns or not rows:
        raise ValueError("ITER_PACKAGE_EMPTY")
    return columns, rows


def _table_columns(cur, schema: str) -> Dict[str, Dict[str, Any]]:
    cur.execute(
        """
        SELECT column_name, data_type, is_nullable, column_default
          FROM information_schema.columns
         WHERE table_schema = %s AND table_name = %s
        """,
        (schema, T_ITER),
    )
    out: Dict[str, Dict[str, Any]] = {}
    for row in cur.fetchall() or []:
        out[str(row["column_name"])] = {
            "data_type": str(row["data_type"] or ""),
            "nullable": str(row["is_nullable"] or "").upper() == "YES",
            "default": row["column_default"],
        }
    return out


def _ensure_text_column(cur, schema: str, name: str, existing: Dict[str, Dict[str, Any]]) -> None:
    meta = existing.get(name)
    ident_schema = sql.Identifier(schema)
    ident_table = sql.Identifier(T_ITER)
    ident_col = sql.Identifier(name)
    if meta is None:
        cur.execute(
            sql.SQL("ALTER TABLE {}.{} ADD COLUMN {} text").format(
                ident_schema, ident_table, ident_col
            )
        )
        existing[name] = {"data_type": "text", "nullable": True, "default": None}
        return
    if meta["data_type"] in _NUMERIC and name in _KEY_WIDTH:
        width = _KEY_WIDTH[name]
        cur.execute(
            sql.SQL(
                "ALTER TABLE {}.{} ALTER COLUMN {} TYPE text USING lpad(trim({}::text), {}, '0')"
            ).format(
                ident_schema,
                ident_table,
                ident_col,
                ident_col,
                sql.Literal(width),
            )
        )
        meta["data_type"] = "text"


def _coerce(value: str, data_type: str) -> Any:
    raw = (value or "").strip()
    if raw == "":
        return None
    if data_type in _NUMERIC:
        try:
            if data_type in ("real", "double precision", "numeric", "decimal"):
                return float(raw)
            return int(float(raw))
        except ValueError:
            return None
    return raw


def deliver_iter_localidades(
    *,
    package_id: Optional[str] = None,
    confirm: bool = False,
    cleanup: bool = False,
    user: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    del cleanup
    if not confirm:
        return {
            "ok": False,
            "status": "confirm_required",
            "message": "Falta confirm=true para escribir geo.iter.",
        }
    csv_path, manifest = _load_package(package_id)
    columns, rows = _read_csv(csv_path)
    cve = str(manifest.get("cve_ent") or "").zfill(2)[-2:]
    if len(cve) != 2 or not cve.isdigit():
        raise ValueError("ITER_PACKAGE_SIN_CVE")
    from data_refresh.target_skeleton import ensure_geo_target
    from inegi_watcher.deliver import assert_package_matches_instance

    assert_package_matches_instance(manifest, user=user)
    ensure_geo_target(T_ITER)

    write_deliver_progress(
        {
            "status": "applying",
            "phase": "snapshot",
            "progress": 20,
            "label": "Copiando geo.iter para poder deshacer…",
            "package_id": manifest.get("package_id"),
        }
    )
    schema = GEO_SCHEMA
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM information_schema.tables
                 WHERE table_schema = %s AND table_name = %s
                """,
                (schema, T_ITER),
            )
            if cur.fetchone() is None:
                raise ValueError(f"ITER_TABLE_MISSING:{schema}.{T_ITER}")

    job_id = new_job_id()
    version = snapshot_table_as_version(
        table_name=T_ITER,
        job_id=job_id,
        kind=KIND_SPATIAL,
        schema_name=schema,
    )

    write_deliver_progress(
        {
            "status": "applying",
            "phase": "replace",
            "progress": 55,
            "label": f"Reemplazando localidades de la entidad {cve} en geo.iter…",
            "package_id": manifest.get("package_id"),
        }
    )
    inserted = 0
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '60s'")
            cur.execute("SET LOCAL statement_timeout = '300s'")
            before = _table_columns(cur, schema)
            for name in columns:
                _ensure_text_column(cur, schema, name, before)
            existing = _table_columns(cur, schema)
            where_parts = []
            params: List[str] = []
            for key in ("cve_ent", "entidad", "ent"):
                if key in before:
                    where_parts.append(
                        sql.SQL("lpad(trim({}::text), 2, '0') = %s").format(sql.Identifier(key))
                    )
                    params.append(cve)
            if "cvegeo" in before:
                where_parts.append(
                    sql.SQL("left(lpad(trim({}::text), 9, '0'), 2) = %s").format(
                        sql.Identifier("cvegeo")
                    )
                )
                params.append(cve)
            if where_parts:
                cur.execute(
                    sql.SQL("DELETE FROM {}.{} WHERE ").format(
                        sql.Identifier(schema), sql.Identifier(T_ITER)
                    )
                    + sql.SQL(" OR ").join(where_parts),
                    params,
                )
            else:
                cur.execute(
                    sql.SQL("DELETE FROM {}.{}").format(
                        sql.Identifier(schema), sql.Identifier(T_ITER)
                    )
                )
            deleted = cur.rowcount
            col_sql = sql.SQL(", ").join(sql.Identifier(c) for c in columns)
            values_sql = sql.SQL(", ").join(sql.Placeholder() for _ in columns)
            insert = sql.SQL("INSERT INTO {}.{} ({}) VALUES ({})").format(
                sql.Identifier(schema),
                sql.Identifier(T_ITER),
                col_sql,
                values_sql,
            )
            payload: List[Sequence[Any]] = []
            for row in rows:
                payload.append(
                    tuple(_coerce(row.get(col) or "", existing[col]["data_type"]) for col in columns)
                )
            cur.executemany(insert, payload)
            inserted = len(payload)
            if "cvegeo" in existing or "cvegeo" in columns:
                cur.execute(
                    sql.SQL(
                        "CREATE INDEX IF NOT EXISTS iter_cvegeo_idx ON {}.{} (cvegeo)"
                    ).format(sql.Identifier(schema), sql.Identifier(T_ITER))
                )
            cur.execute(
                sql.SQL("ANALYZE {}.{}").format(sql.Identifier(schema), sql.Identifier(T_ITER))
            )

    backup = version.get("backup_table")
    backup_schema = version.get("backup_schema") or schema
    version_id = version.get("id")
    message = (
        f"geo.iter actualizado · entidad {cve} · {inserted} localidades "
        f"(se retiraron {deleted} filas previas de esa entidad). "
        f"Rollback: versión {version_id} en {backup_schema}.{backup}."
    )
    summary = {
        "ok": True,
        "status": "delivered",
        "message": message,
        "package_id": manifest.get("package_id"),
        "cve_ent": cve,
        "edition": manifest.get("edition"),
        "upc": f"iter_{cve}_{manifest.get('program_year')}",
        "rows": inserted,
        "deleted": deleted,
        "stats": manifest.get("stats"),
        "job_id": job_id,
        "version_id": version_id,
        "backup_table": backup,
        "backup_schema": backup_schema,
        "schema": schema,
        "target_table": T_ITER,
        "applied_at": _utc_now_iso(),
    }
    profile = load_profile()
    profile["last_deliver"] = summary
    profile["last_known"] = {
        "title": f"ITER {manifest.get('program_year')} localidad",
        "edition": manifest.get("edition") or manifest.get("program_year"),
        "upc": summary["upc"],
        "corte": manifest.get("program_year"),
        "cve_ent": cve,
    }
    save_profile(profile)
    write_deliver_progress(
        {
            "status": "delivered",
            "phase": "done",
            "progress": 100,
            "label": message,
            "package_id": manifest.get("package_id"),
            "result": summary,
        }
    )
    return summary
