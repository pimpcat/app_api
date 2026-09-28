"""Instancias AMIGO-NN para Martin (sin if cve_ent). Impl = DSN AMIGO_IMPL_*; el resto se declara aparte."""

from __future__ import annotations

import logging
import os
import re
from typing import Any
from urllib.parse import unquote, urlparse, urlunparse

logger = logging.getLogger("amigo.martin.instances")

_KEY_SAFE = re.compile(r"[^a-z0-9_]+")


def impl_database_name() -> str:
    url = (
        os.getenv("AMIGO_IMPL_MARTIN_DATABASE_URL")
        or os.getenv("AMIGO_IMPL_DATABASE_URL")
        or os.getenv("GEO_DATABASE_URL")
        or ""
    ).strip()
    if not url:
        return ""
    return unquote((urlparse(url).path or "").lstrip("/") or "")


def martin_source_prefix(connection_key: str) -> str:
    key = _KEY_SAFE.sub("_", (connection_key or "").strip().lower()).strip("_")
    return key


def martin_yaml_connection(kind: str = "impl") -> str:
    """DSN que Martin puede parsear. Resuelve el env al generar YAML (no deja ${VAR} literal)."""
    key = (
        "AMIGO_CORE_MARTIN_DATABASE_URL"
        if kind == "core"
        else "AMIGO_IMPL_MARTIN_DATABASE_URL"
    )
    val = (os.getenv(key) or "").strip()
    if val:
        return val
    return f"${{{key}}}"


def martin_connection_string_for_database(db_name: str) -> str:
    """DSN Martin de una AMIGO-NN: mismo usuario/host que IMPL, otra base."""
    name = (db_name or "").strip()
    impl = (os.getenv("AMIGO_IMPL_MARTIN_DATABASE_URL") or "").strip()
    if impl and name:
        parsed = urlparse(impl)
        return urlunparse(
            (parsed.scheme or "postgresql", parsed.netloc, f"/{name}", "", "", "")
        )
    from amigo.martin.settings import build_martin_database_url, pg_connect_kwargs

    kwargs = pg_connect_kwargs(build_martin_database_url("impl"))
    kwargs["dbname"] = name or kwargs.get("dbname") or "postgres"
    from amigo.martin.settings import normalize_pg_url

    user = kwargs.get("user") or "grosig_martin"
    password = kwargs.get("password") or ""
    host = kwargs.get("host") or "db_mapas"
    port = kwargs.get("port") or 5432
    return normalize_pg_url(
        f"postgresql://{user}:{password}@{host}:{port}/{kwargs['dbname']}"
    )


def list_federated_martin_targets() -> list[dict[str, str]]:
    """Instancias activas cuya BD no es la impl (GRO). Vacío si CORE no responde."""
    impl_db = impl_database_name()
    try:
        from amigo.nodo_provision import list_instancias

        rows = list_instancias()
    except Exception as exc:
        logger.debug("list_federated_martin_targets: %s", exc)
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows or []:
        estado = str(row.get("estado") or "").strip().upper()
        if estado == "INACTIVA":
            continue
        db_name = str(row.get("database_name") or "").strip()
        key = str(row.get("connection_key") or "").strip()
        ent = str(row.get("cve_ent") or "").strip().zfill(2)[-2:]
        if not db_name or not key or not ent:
            continue
        if impl_db and db_name == impl_db:
            continue
        if db_name in seen:
            continue
        seen.add(db_name)
        out.append(
            {
                "cve_ent": ent,
                "connection_key": key,
                "database_name": db_name,
                "source_prefix": martin_source_prefix(key),
            }
        )
    out.sort(key=lambda r: r["cve_ent"])
    return out


def martin_source_prefix_by_ent() -> dict[str, str]:
    return {t["cve_ent"]: t["source_prefix"] for t in list_federated_martin_targets()}


def admin_connect_kwargs_for_instance_key(connection_key: str) -> dict[str, Any] | None:
    """kwargs psycopg (provisioner) a la BD de la instancia; None = usar impl."""
    key = (connection_key or "").strip()
    if not key:
        return None
    try:
        from amigo.connection_manager import get_connection_manager
        from amigo.martin.settings import pg_connect_kwargs
        from amigo.settings import provisioner_dsn_for_database

        db_name = get_connection_manager().database_name_for_key(key)
    except Exception:
        return None
    if not db_name:
        return None
    if impl_database_name() and db_name == impl_database_name():
        return None
    return pg_connect_kwargs(provisioner_dsn_for_database(db_name))
