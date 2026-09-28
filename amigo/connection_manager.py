"""Traduce connection_key → conexión PostgreSQL (sin exponer al frontend)."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row

from amigo.settings import get_amigo_settings


class AmigoConnectionError(RuntimeError):
    """Error al resolver o abrir una conexión AMIGO."""


class ConnectionManager:
    """
    Resuelve connection_key (p. ej. amigo_12_gro) a DSN y abre conexiones.

    Etapa 1: connect-on-demand (mismo patrón que cartography).
    Pools lazy pueden añadirse después sin cambiar la API pública.
    """

    def __init__(self) -> None:
        self._settings = get_amigo_settings()

    def refresh(self) -> None:
        self._settings = get_amigo_settings()

    def dsn_for_key(self, connection_key: str) -> str:
        key = (connection_key or "").strip()
        if not key:
            raise AmigoConnectionError("connection_key vacío")
        url = (self._settings.get("connection_map") or {}).get(key)
        if url:
            return url
        db_name = self.database_name_for_key(key)
        if not db_name:
            raise AmigoConnectionError(
                f"connection_key desconocido (sin AMIGO_CONN_* ni sistema.instancia): {key}"
            )
        from amigo.settings import runtime_dsn_for_database

        return runtime_dsn_for_database(db_name)

    def database_name_for_key(self, connection_key: str) -> str:
        return self._database_name_for_key(connection_key)

    def _database_name_for_key(self, connection_key: str) -> str:
        try:
            conn = psycopg.connect(
                self.core_dsn(),
                row_factory=dict_row,
                options="-c search_path=sistema,public",
            )
        except Exception as exc:
            raise AmigoConnectionError(
                f"No se pudo leer instancia para {connection_key}: {exc}"
            ) from exc
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT database_name
                      FROM sistema.instancia
                     WHERE connection_key = %s
                     LIMIT 1
                    """,
                    (connection_key,),
                )
                row = cur.fetchone() or {}
            return str(row.get("database_name") or "").strip()
        finally:
            conn.close()

    def core_dsn(self) -> str:
        url = (self._settings.get("core_database_url") or "").strip()
        if not url:
            raise AmigoConnectionError("AMIGO_CORE_DATABASE_URL no configurada")
        return url

    @contextmanager
    def core_connection(self) -> Iterator[Any]:
        conn = psycopg.connect(
            self.core_dsn(),
            row_factory=dict_row,
            options="-c search_path=geo,indicadores,sistema,public",
        )
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def instance_connection(self, connection_key: str) -> Iterator[Any]:
        conn = psycopg.connect(
            self.dsn_for_key(connection_key),
            row_factory=dict_row,
            options="-c search_path=geo,indicadores,explorador,public",
        )
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


_manager: ConnectionManager | None = None


def get_connection_manager() -> ConnectionManager:
    global _manager
    if _manager is None:
        _manager = ConnectionManager()
    return _manager


def reset_connection_manager() -> None:
    global _manager
    _manager = None
