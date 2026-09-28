"""Conexión geo PostGIS acotada por instancia AMIGO (cve_ent o JWT admin)."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator, Optional

from amigo.session_instance import get_instance_key, instance_scope


def norm_cve_ent(cve_ent: Optional[str] = None) -> str:
    digits = "".join(ch for ch in str(cve_ent or "") if ch.isdigit())
    return digits[-2:].zfill(2) if len(digits) >= 2 else ""


def connection_key_for_ent(cve_ent: Optional[str] = None) -> Optional[str]:
    """
    connection_key AMIGO-NN según cve_ent explícito (TerritoryResolver).
    Sin cve_ent: JWT admin (instance_key). No usa default_ent del .env.
    Si JWT y cve_ent coinciden, reutiliza el key de la sesión (evita drift).
    """
    ent = norm_cve_ent(cve_ent)
    try:
        session_key = (get_instance_key() or "").strip()
    except Exception:
        session_key = ""

    if session_key:
        from amigo.session_instance import ent_from_connection_key

        session_ent = ent_from_connection_key(session_key)
        if not ent or not session_ent or session_ent == ent:
            return session_key

    if ent:
        try:
            from amigo.territory_resolver import TerritoryResolver

            ctx = TerritoryResolver().resolve_strict(cve_ent=ent)
            key = (ctx.connection_key or "").strip()
            if key:
                return key
        except Exception:
            return session_key or None

    return session_key or None


def dsn_for_current_instance() -> Optional[str]:
    """DSN PostGIS de la instancia activa (JWT o cve_ent ya resuelto en ContextVar)."""
    key = (get_instance_key() or "").strip()
    if not key:
        return None
    try:
        from amigo.connection_manager import get_connection_manager

        return get_connection_manager().dsn_for_key(key)
    except Exception:
        return None


@contextmanager
def geo_instance_scope(cve_ent: Optional[str] = None) -> Iterator[None]:
    """Activa instance_scope para connect_geo() en el bloque."""
    key = connection_key_for_ent(cve_ent)
    if key:
        with instance_scope(key):
            yield
    else:
        yield


@contextmanager
def get_geo_db_for_ent(cve_ent: Optional[str] = None) -> Iterator[Any]:
    """get_geo_db() en la BD geo de la instancia resuelta por cve_ent."""
    from database import get_geo_db

    with geo_instance_scope(cve_ent):
        with get_geo_db() as conn:
            yield conn
