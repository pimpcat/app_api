"""Construcción de DSN Postgres (nunca exponer al frontend)."""

from __future__ import annotations

from urllib.parse import quote


def build_postgres_dsn(
    *,
    user: str,
    password: str,
    host: str,
    port: str | int,
    database: str,
) -> str:
    u = quote(user or "", safe="")
    p = quote(password or "", safe="")
    db = quote(database or "", safe="")
    return f"postgresql://{u}:{p}@{host}:{port}/{db}"
