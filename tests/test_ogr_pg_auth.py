"""ogr2ogr usa PGPASSWORD; DSN AMIGO con * y guiones no debe romper auth."""

from __future__ import annotations

import sys
from pathlib import Path

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_pg_connection_for_ogr_uses_pgpassword_and_unquotes():
    from visor_shp_import import _pg_connection_for_ogr

    url = "postgresql://postgres:Clave2099%2A@db_mapas:5432/AMIGO-17-MOR"
    conn, env = _pg_connection_for_ogr(database_url=url)
    assert conn.startswith("PG:")
    assert "password=" not in conn.lower()
    assert "dbname=AMIGO-17-MOR" in conn
    assert "user=postgres" in conn
    assert env.get("PGPASSWORD") == "Clave2099*"


def test_build_postgres_dsn_keeps_hyphen_in_db_name():
    from amigo.dsn import build_postgres_dsn

    dsn = build_postgres_dsn(
        user="postgres",
        password="Clave2099*",
        host="db_mapas",
        port=5432,
        database="AMIGO-17-MOR",
    )
    assert "/AMIGO-17-MOR" in dsn
    assert "%2D" not in dsn
    assert "Clave2099%2A" in dsn
