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
    # Password: percent-encode (p. ej. * → %2A). DB name: guiones AMIGO-17-MOR
    # deben quedar literales; ogr2ogr/libpq no siempre deshacen %2D en dbname=.
    u = quote(user or "", safe="")
    p = quote(password or "", safe="")
    db = quote(database or "", safe="-_.")
    return f"postgresql://{u}:{p}@{host}:{port}/{db}"
