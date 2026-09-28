"""Conexión PostgreSQL/PostGIS (psycopg 3)."""

from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row

from config import get_settings


def _operational_dsn() -> str:
    """DSN de la instancia de la sesión admin, o AMIGO_IMPL (GRO) si no hay JWT."""
    try:
        from amigo.session_instance import get_instance_key

        key = get_instance_key()
    except Exception:
        key = None
    if key:
        from amigo.connection_manager import get_connection_manager

        return get_connection_manager().dsn_for_key(key)
    settings = get_settings()
    return settings["database_url"]


def connect():
    """
    BD operativa GroSIG 2.0 (AMIGO-NN): admin, staging, geo, indicadores, explorador.
    Con JWT de Studio usa la instancia del token; si no, DATABASE_URL / AMIGO_IMPL.
    """
    return psycopg.connect(
        _operational_dsn(),
        row_factory=dict_row,
        options=(
            "-c search_path=atlas_admin,atlas_staging,geo,"
            "indicadores,explorador,public"
        ),
    )


def connect_legacy_atlas():
    """BD atlas (GroSIG 1.0 / dual tab_*). Opcional."""
    settings = get_settings()
    url = (settings.get("legacy_atlas_database_url") or "").strip()
    if not url:
        raise RuntimeError(
            "LEGACY_ATLAS_DATABASE_URL no configurada (freeze 1.0 / dual tab_*)"
        )
    schema = (settings.get("schema") or "atlas").strip() or "atlas"
    return psycopg.connect(
        url,
        row_factory=dict_row,
        options=f"-c search_path={schema},atlas_admin,public",
    )


def connect_geo():
    """AMIGO-NN.geo: capas Visor / Geography / INV / análisis espacial."""
    try:
        from amigo.session_instance import get_instance_key

        key = get_instance_key()
    except Exception:
        key = None
    if key:
        from amigo.connection_manager import get_connection_manager

        url = get_connection_manager().dsn_for_key(key)
        schema = (get_settings().get("geo_schema") or "geo").strip() or "geo"
        return psycopg.connect(
            url,
            row_factory=dict_row,
            options=f"-c search_path={schema},public",
        )
    settings = get_settings()
    url = (settings.get("geo_database_url") or "").strip()
    if not url:
        # Misma BD impl tras P3b
        url = (settings.get("database_url") or "").strip()
    if not url:
        raise RuntimeError(
            "GEO_DATABASE_URL / AMIGO_IMPL_DATABASE_URL no configurada (capas geo)"
        )
    schema = (settings.get("geo_schema") or "geo").strip() or "geo"
    return psycopg.connect(
        url,
        row_factory=dict_row,
        options=f"-c search_path={schema},public",
    )


def connect_core():
    """AMIGO-00-CORE: marco c_ent / c_mun / sistema.*.

    Nunca usa ``instance_key``. ``cve_ent`` en estos queries es filtro, no DSN.
    """
    from amigo.connection_manager import get_connection_manager

    return psycopg.connect(
        get_connection_manager().core_dsn(),
        row_factory=dict_row,
        options="-c search_path=geo,indicadores,sistema,public",
    )


def connect_cartography():
    """Conexión a GroSIG_Cartography (schemas mgn/info50k/marco/aux)."""
    settings = get_settings()
    url = (settings.get("cartography_database_url") or "").strip()
    if not url:
        raise RuntimeError(
            "CARTOGRAPHY_DATABASE_URL no configurada (base GroSIG_Cartography)"
        )
    return psycopg.connect(
        url,
        row_factory=dict_row,
        options="-c search_path=mgn,info50k,marco,aux,public",
    )


@contextmanager
def get_db() -> Iterator[Any]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def get_legacy_atlas_db() -> Iterator[Any]:
    conn = connect_legacy_atlas()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def get_geo_db() -> Iterator[Any]:
    conn = connect_geo()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def get_core_db() -> Iterator[Any]:
    conn = connect_core()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def get_cartography_db() -> Iterator[Any]:
    conn = connect_cartography()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def cartography_db_status() -> dict[str, Any]:
    """Ping + schemas presentes (para /health). Nunca lanza."""
    settings = get_settings()
    url = (settings.get("cartography_database_url") or "").strip()
    if not url:
        return {"ok": False, "configured": False, "error": "CARTOGRAPHY_DATABASE_URL vacía"}
    try:
        with get_cartography_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT nspname
                      FROM pg_namespace
                     WHERE nspname = ANY(%s)
                     ORDER BY 1
                    """,
                    (["mgn", "info50k", "marco", "aux"],),
                )
                schemas = [r["nspname"] for r in (cur.fetchall() or [])]
        return {
            "ok": True,
            "configured": True,
            "database": settings.get("cartography_database_name") or "GroSIG_Cartography",
            "schemas": schemas,
        }
    except Exception as exc:
        return {
            "ok": False,
            "configured": True,
            "error": str(exc)[:240],
        }
