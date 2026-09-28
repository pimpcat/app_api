"""Resolución de nombres de columnas vía information_schema (caché por tabla)."""

from typing import Dict, List, Optional, Sequence

_cache: Dict[str, Dict[str, str]] = {}


def _database_name(conn) -> str:
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database() AS db")
            row = cur.fetchone()
        if isinstance(row, dict):
            return str(row.get("db") or "")
        if row:
            return str(row[0] or "")
    except Exception:
        pass
    return f"conn{id(conn)}"


def clear_column_cache(schema: str, table: Optional[str] = None) -> None:
    """Invalida caché de columnas (p. ej. tras ALTER TABLE en runtime)."""
    if table is None:
        for key in list(_cache):
            parts = key.split(".")
            if len(parts) >= 2 and parts[-2] == schema:
                del _cache[key]
            elif key.startswith(f"{schema}."):
                del _cache[key]
        return
    for key in list(_cache):
        if key.endswith(f".{schema}.{table}") or key == f"{schema}.{table}":
            del _cache[key]


def columns_for_table(conn, schema: str, table: str) -> Dict[str, str]:
    """column_name lowercase → nombre real en PostgreSQL."""
    resolve_column(conn, schema, table, ())
    key = f"{_database_name(conn)}.{schema}.{table}"
    return dict(_cache.get(key) or {})


def resolve_column(
    conn,
    schema: str,
    table: str,
    candidates: Sequence[str],
) -> Optional[str]:
    key = f"{_database_name(conn)}.{schema}.{table}"
    if key not in _cache:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name
                  FROM information_schema.columns
                 WHERE table_schema = %s AND table_name = %s
                """,
                (schema, table),
            )
            cols = {}
            for row in cur.fetchall():
                cn = row["column_name"] if isinstance(row, dict) else row[0]
                if cn:
                    cols[str(cn).lower()] = str(cn)
            _cache[key] = cols
    cols = _cache[key]
    for c in candidates:
        lc = c.lower()
        if lc in cols:
            return cols[lc]
    return None
