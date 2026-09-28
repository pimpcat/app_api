"""Dos planos de datos AMIGO. No mezclar DSN.

CORE (AMIGO-00-CORE)
  Marco nacional: geo.c_ent, geo.c_mun, sistema.resolver_territorio,
  catálogos de instancia, telemetría de nodo.
  ``cve_ent`` aquí es un FILTRO SQL (WHERE cve_ent = '17'), nunca un cambio de BD.
  Acceso: ``core_db()`` / ``get_core_db()`` / ``ConnectionManager.core_connection()``.

INSTANCE (AMIGO-NN-XXX)
  Datos de la entidad: geo.c_contexto, capas visor, INV, indicadores.valor,
  staging Data Refresh.
  ``cve_ent`` (o JWT) selecciona la instancia vía TerritoryResolver.
  Acceso: ``instance_geo_db()`` / ``get_geo_db()`` / ``get_db()`` (respetan instance_key).

El middleware de instancia solo afecta INSTANCE. CORE no lee instance_key.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator, Optional

from database import get_core_db, get_db, get_geo_db


def core_db() -> Iterator[Any]:
    """Siempre AMIGO-00-CORE. Inmune a JWT / cve_ent de la petición."""
    return get_core_db()


def instance_geo_db() -> Iterator[Any]:
    """AMIGO-NN.geo de la instancia ya resuelta en el request (instance_key)."""
    return get_geo_db()


def instance_operational_db() -> Iterator[Any]:
    """AMIGO-NN operativa (admin, staging, indicadores, explorador)."""
    return get_db()


@contextmanager
def require_instance_or_core(*, need_instance: bool) -> Iterator[None]:
    """
    need_instance=False → el caller debe usar core_db().
    need_instance=True → debe existir instance_key (si no, el caller cae a GRO/nodo).
    """
    if not need_instance:
        yield
        return
    from amigo.session_instance import get_instance_key

    if not (get_instance_key() or "").strip():
        raise RuntimeError(
            "INSTANCE_REQUIRED: este endpoint necesita AMIGO-NN; "
            "pase cve_ent o inicie sesión admin de la instancia."
        )
    yield
