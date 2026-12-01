"""Bandeja de actualización AMIGO (Supabase inbox).

Observabilidad + apply + worker auto (drop ZIP → prepare|apply).
El Atlas sigue consumiendo solo AMIGO operativo.
"""

from amigo_inbox.health import inbox_health_payload

__all__ = ["inbox_health_payload"]
