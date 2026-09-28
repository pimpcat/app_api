"""Settings AMIGO desde .env (mismo contenedor Postgres que atlas)."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Any
from urllib.parse import urlparse

from amigo.dsn import build_postgres_dsn
from config import database_name_from_url


def _infra_host() -> str:
    return (os.getenv("POSTGRES_HOST") or os.getenv("DB_HOST") or "db_mapas").strip()


def _infra_port() -> str:
    return (os.getenv("POSTGRES_PORT") or os.getenv("DB_PORT") or "5432").strip()


def _runtime_user() -> str:
    return (
        os.getenv("POSTGRES_RUNTIME_USER")
        or os.getenv("DB_USER")
        or "postgres"
    ).strip()


def _runtime_password() -> str:
    return os.getenv("POSTGRES_RUNTIME_SECRET") or os.getenv("DB_PASSWORD") or ""


def _provisioner_user() -> str:
    return (
        os.getenv("POSTGRES_ADMIN_USER")
        or os.getenv("DB_USER")
        or "postgres"
    ).strip()


def _provisioner_password() -> str:
    return os.getenv("POSTGRES_ADMIN_SECRET") or os.getenv("DB_PASSWORD") or ""


def _build_url(db_name: str) -> str:
    return build_postgres_dsn(
        user=_runtime_user(),
        password=_runtime_password(),
        host=_infra_host(),
        port=_infra_port(),
        database=db_name,
    )


def runtime_dsn_for_database(db_name: str) -> str:
    return _build_url((db_name or "").strip())


def provisioner_dsn_for_database(db_name: str) -> str:
    return build_postgres_dsn(
        user=_provisioner_user(),
        password=_provisioner_password(),
        host=_infra_host(),
        port=_infra_port(),
        database=(db_name or "postgres").strip() or "postgres",
    )


@lru_cache
def get_amigo_settings() -> dict[str, Any]:
    """
    Configuración AMIGO.

    INDICATORS_DATA_SOURCE=legacy|amigo|dual (default legacy).
    AMIGO_DEPLOYMENT_MODE=estatal|nacional (default estatal).
    """
    core_name = (os.getenv("AMIGO_CORE_DB_NAME") or "AMIGO-00-CORE").strip()
    core_url = (os.getenv("AMIGO_CORE_DATABASE_URL") or "").strip()
    if not core_url:
        core_url = _build_url(core_name)

    impl_name = (os.getenv("AMIGO_IMPL_DB_NAME") or "AMIGO-12-GRO").strip()
    impl_url = (os.getenv("AMIGO_IMPL_DATABASE_URL") or "").strip()
    if not impl_url:
        impl_url = _build_url(impl_name)

    # connection_key → DSN (nunca al frontend)
    conn_map: dict[str, str] = {}
    prefix = "AMIGO_CONN_"
    for key, val in os.environ.items():
        if key.startswith(prefix) and (val or "").strip():
            logical = key[len(prefix) :].strip()
            if logical:
                conn_map[logical] = val.strip()

    # Alias explícito del default Guerrero
    default_key = "amigo_12_gro"
    if default_key not in conn_map and impl_url:
        conn_map[default_key] = impl_url

    mode = (os.getenv("AMIGO_DEPLOYMENT_MODE") or "estatal").strip().lower()
    if mode not in ("estatal", "nacional"):
        mode = "estatal"

    source = (os.getenv("INDICATORS_DATA_SOURCE") or "legacy").strip().lower()
    if source not in ("legacy", "amigo", "dual"):
        source = "legacy"

    # Vacío permitido en modo nacional (sin home territorial implícito).
    # En estatal es obligatorio; TerritoryResolver falla si falta.
    raw_default = (os.getenv("AMIGO_DEFAULT_ENT") or "").strip()
    digits = "".join(ch for ch in raw_default if ch.isdigit())
    default_ent = digits.zfill(2)[-2:] if digits else ""

    # off | dual | amigo_only — escritura Refresh Studio → indicadores.valor
    # P3b lab: preferir amigo_only vía .env (DATA_REFRESH_AMIGO_WRITE=amigo_only);
    # no hardcodear aquí para respetar el valor efectivo del entorno.
    refresh_write = (os.getenv("DATA_REFRESH_AMIGO_WRITE") or "off").strip().lower()
    if refresh_write not in ("off", "dual", "amigo_only"):
        refresh_write = "off"

    return {
        "core_database_url": core_url,
        "core_database_name": core_name or database_name_from_url(core_url),
        "impl_database_url": impl_url,
        "impl_database_name": impl_name or database_name_from_url(impl_url),
        "connection_map": conn_map,
        "deployment_mode": mode,
        "default_ent": default_ent,
        "indicators_data_source": source,
        "data_refresh_amigo_write": refresh_write,
        "configured": bool(core_url and conn_map),
        "postgres_host": _infra_host(),
        "postgres_port": _infra_port(),
        "runtime_user": _runtime_user(),
        "provisioner_user": _provisioner_user(),
    }


def clear_amigo_settings_cache() -> None:
    get_amigo_settings.cache_clear()


def amigo_enabled() -> bool:
    """True si hay CORE URL y al menos un connection_key (aunque data source sea legacy)."""
    s = get_amigo_settings()
    return bool(s.get("configured"))
