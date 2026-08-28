"""
AMIGO 2.0 — capa de resolución territorial e instancias.

Etapa 1: ConnectionManager, TerritoryResolver, catálogo territorial CORE.
El frontend solo conoce cve_ent / cve_mun; nunca DSN ni connection_key.
"""

from amigo.connection_manager import ConnectionManager, get_connection_manager
from amigo.territory_resolver import TerritoryContext, TerritoryResolver

__all__ = [
    "ConnectionManager",
    "TerritoryContext",
    "TerritoryResolver",
    "get_connection_manager",
]
