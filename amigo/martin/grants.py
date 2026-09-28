"""Rol PostgreSQL grosig_martin — SELECT sobre allow-list."""

from __future__ import annotations

import logging
from typing import Iterable, Tuple

import psycopg
from psycopg import sql

from amigo.martin.settings import (
    admin_connect_kwargs,
    martin_connect_kwargs,
    martin_db_password,
    martin_db_user,
    publication_schema,
)

logger = logging.getLogger("amigo.martin.grants")


def _grant_targets(requested: Iterable[str], existing: Iterable[str]) -> list[str]:
    """Vistas a GRANT: allow-list ∪ views ya creadas (Studio SHP no está en allow-list)."""
    req = {(r or "").strip().lower() for r in requested if (r or "").strip()}
    ex = {(e or "").strip().lower() for e in existing if (e or "").strip()}
    return sorted(req | ex)


def _ensure_martin_role(cur) -> None:
    user = martin_db_user()
    password = martin_db_password()
    if not password:
        raise ValueError("MARTIN_DB_PASSWORD_REQUIRED")
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user,))
    exists = cur.fetchone() is not None
    stmt = (
        sql.SQL("ALTER ROLE {} PASSWORD {}")
        if exists
        else sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}")
    )
    # CREATE/ALTER ROLE no aceptan bind params ($1) en PASSWORD — usar sql.Literal.
    cur.execute(stmt.format(sql.Identifier(user), sql.Literal(password)))


def _grant_schema(cur, schema: str) -> None:
    user = martin_db_user()
    cur.execute(f'GRANT USAGE ON SCHEMA "{schema}" TO "{user}"')


def _grant_relation(cur, schema: str, relation: str) -> None:
    user = martin_db_user()
    cur.execute(f'GRANT SELECT ON TABLE "{schema}"."{relation}" TO "{user}"')


def _grant_default_select(cur, schema: str) -> None:
    """Vistas/tablas nuevas en el schema heredan SELECT para grosig_martin."""
    user = martin_db_user()
    cur.execute(
        sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} GRANT SELECT ON TABLES TO {}").format(
            sql.Identifier(schema),
            sql.Identifier(user),
        )
    )


def apply_grants_for_database(
    kind: str,
    relations: Iterable[str],
    *,
    schema: str = "geo",
) -> int:
    from amigo.martin.publication_view_builder import (
        ensure_publication_schema,
        list_publication_view_ids,
    )

    kwargs = admin_connect_kwargs(kind)
    db_name = kwargs["dbname"]
    user = martin_db_user()
    count = 0
    with psycopg.connect(**kwargs, autocommit=True) as conn:
        with conn.cursor() as cur:
            _ensure_martin_role(cur)
            cur.execute(f'GRANT CONNECT ON DATABASE "{db_name}" TO "{user}"')
        ensure_publication_schema(conn)
        existing = list_publication_view_ids(conn) if schema != "geo" else set()
        targets = _grant_targets(relations, existing)
        with conn.cursor() as cur:
            try:
                _grant_schema(cur, schema)
            except Exception as exc:
                logger.warning("GRANT schema omitido %s: %s", schema, exc)
            try:
                _grant_default_select(cur, schema)
            except Exception as exc:
                logger.warning("DEFAULT PRIVILEGES omitido %s: %s", schema, exc)
            for rel in targets:
                try:
                    _grant_relation(cur, schema, rel)
                    count += 1
                except Exception as exc:
                    logger.warning("GRANT omitido %s.%s: %s", schema, rel, exc)
    return count


def apply_all_grants(gro_ids: Iterable[str], core_ids: Iterable[str]) -> dict:
    tiles_schema = publication_schema()
    gro_views = {sid for sid in gro_ids}
    core_views = {(sid or "").strip().lower() for sid in core_ids}

    n_gro = apply_grants_for_database("impl", gro_views, schema=tiles_schema)
    n_core = apply_grants_for_database("core", core_views, schema=tiles_schema)
    impl = admin_connect_kwargs("impl")
    core = admin_connect_kwargs("core")
    return {
        "gro_grants": n_gro,
        "core_grants": n_core,
        "grant_schema": tiles_schema,
        "martin_user": martin_db_user(),
        "impl_db": impl["dbname"],
        "core_db": core["dbname"],
    }


def apply_grants_for_named_database(db_name: str, relations: Iterable[str] | None = None) -> int:
    """GRANT grosig_martin sobre una AMIGO-NN (provisioning / repair). No usa impl/core."""
    from amigo.martin.publication_view_builder import (
        ensure_publication_schema,
        list_publication_view_ids,
    )
    from amigo.settings import provisioner_dsn_for_database

    name = (db_name or "").strip()
    if not name:
        raise ValueError("DATABASE_NAME_REQUIRED")
    tiles_schema = publication_schema()
    user = martin_db_user()
    count = 0
    dsn = provisioner_dsn_for_database(name)
    with psycopg.connect(dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            _ensure_martin_role(cur)
            cur.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(name),
                    sql.Identifier(user),
                )
            )
        ensure_publication_schema(conn)
        existing = list_publication_view_ids(conn)
        targets = _grant_targets(relations or [], existing)
        with conn.cursor() as cur:
            try:
                _grant_schema(cur, tiles_schema)
            except Exception as exc:
                logger.warning("GRANT schema omitido %s.%s: %s", name, tiles_schema, exc)
            try:
                _grant_default_select(cur, tiles_schema)
            except Exception as exc:
                logger.warning("DEFAULT PRIVILEGES omitido %s.%s: %s", name, tiles_schema, exc)
            for rel in targets:
                try:
                    _grant_relation(cur, tiles_schema, rel)
                    count += 1
                except Exception as exc:
                    logger.warning("GRANT omitido %s.%s.%s: %s", name, tiles_schema, rel, exc)
    return count


def verify_martin_urls_connect() -> Tuple[bool, str]:
    try:
        with psycopg.connect(**martin_connect_kwargs("impl")):
            pass
        with psycopg.connect(**martin_connect_kwargs("core")):
            pass
        return True, "ok"
    except Exception as exc:
        return False, str(exc)
