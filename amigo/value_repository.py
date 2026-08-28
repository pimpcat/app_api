"""Valores de indicadores desde la instancia AMIGO-NN (p. ej. AMIGO-12-GRO)."""

from __future__ import annotations

from typing import Any, Optional, Sequence

from amigo.connection_manager import get_connection_manager
from amigo.territory_resolver import TerritoryResolver


def _parse_valor(raw: Any) -> Optional[float]:
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


class ValueRepository:
    """Lee indicadores.valor de la instancia resuelta por territorio."""

    def __init__(self, manager=None) -> None:
        self._mgr = manager or get_connection_manager()
        self._resolver = TerritoryResolver(self._mgr)

    def _connection_key_for_ent(self, cve_ent: str) -> str:
        ctx = self._resolver.resolve(cve_ent, None)
        if not ctx.connection_key:
            raise LookupError(f"Sin connection_key para entidad {cve_ent}")
        return ctx.connection_key

    def get_municipal_metric_map(
        self,
        cve_ent: str,
        metricas: Sequence[str],
        *,
        connection_key: Optional[str] = None,
    ) -> dict[str, dict[str, Optional[float]]]:
        """
        { cve_mun: { metrica_clave: valor_float, ... }, ... }

        Solo nivel MUNICIPIO. No inventa ceros si falta observación.
        """
        ent = (cve_ent or "").strip().zfill(2)[-2:]
        keys = [m.strip() for m in metricas if (m or "").strip()]
        if not keys:
            return {}
        ck = connection_key or self._connection_key_for_ent(ent)
        sql = """
            SELECT TRIM(metrica_clave::text) AS metrica_clave,
                   TRIM(cve_mun::text) AS cve_mun,
                   valor
              FROM indicadores.valor
             WHERE nivel = 'MUNICIPIO'
               AND TRIM(cve_ent::text) = %s
               AND metrica_clave = ANY(%s)
               AND cve_mun IS NOT NULL
               AND TRIM(cve_mun::text) <> ''
        """
        with self._mgr.instance_connection(ck) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (ent, keys))
                rows = cur.fetchall() or []

        out: dict[str, dict[str, Optional[float]]] = {}
        for r in rows:
            mun = (r.get("cve_mun") or "").strip().zfill(3)[-3:]
            mk = (r.get("metrica_clave") or "").strip()
            if not mun or not mk:
                continue
            out.setdefault(mun, {})[mk] = _parse_valor(r.get("valor"))
        return out

    def get_entity_metrics(
        self,
        cve_ent: str,
        metricas: Sequence[str],
        *,
        connection_key: Optional[str] = None,
    ) -> dict[str, Optional[float]]:
        ent = (cve_ent or "").strip().zfill(2)[-2:]
        keys = [m.strip() for m in metricas if (m or "").strip()]
        if not keys:
            return {}
        ck = connection_key or self._connection_key_for_ent(ent)
        sql = """
            SELECT TRIM(metrica_clave::text) AS metrica_clave,
                   valor
              FROM indicadores.valor
             WHERE nivel = 'ENTIDAD'
               AND TRIM(cve_ent::text) = %s
               AND metrica_clave = ANY(%s)
               AND (cve_mun IS NULL OR TRIM(cve_mun::text) = '')
        """
        with self._mgr.instance_connection(ck) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (ent, keys))
                rows = cur.fetchall() or []
        return {
            (r.get("metrica_clave") or "").strip(): _parse_valor(r.get("valor"))
            for r in rows
            if (r.get("metrica_clave") or "").strip()
        }

    def get_national_metrics(
        self,
        metricas: Sequence[str],
        *,
        connection_key: str,
    ) -> dict[str, Optional[float]]:
        """Nivel NACIONAL (cve_ent=00) en la instancia estatal."""
        keys = [m.strip() for m in metricas if (m or "").strip()]
        if not keys:
            return {}
        sql = """
            SELECT TRIM(metrica_clave::text) AS metrica_clave,
                   valor
              FROM indicadores.valor
             WHERE nivel = 'NACIONAL'
               AND TRIM(cve_ent::text) = '00'
               AND metrica_clave = ANY(%s)
               AND (cve_mun IS NULL OR TRIM(cve_mun::text) = '')
        """
        with self._mgr.instance_connection(connection_key) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (keys,))
                rows = cur.fetchall() or []
        return {
            (r.get("metrica_clave") or "").strip(): _parse_valor(r.get("valor"))
            for r in rows
            if (r.get("metrica_clave") or "").strip()
        }

    def get_all_entity_metrics(
        self,
        metricas: Sequence[str],
        *,
        connection_key: str,
    ) -> dict[str, dict[str, Optional[float]]]:
        """
        Barras estatales: { cve_ent: { metrica_clave: valor } } para ENTIDAD 01–32.

        En despliegue estatal, el kit GRO suele cargar el tablero nacional
        (32 entidades) en la misma instancia.
        """
        keys = [m.strip() for m in metricas if (m or "").strip()]
        if not keys:
            return {}
        sql = """
            SELECT TRIM(cve_ent::text) AS cve_ent,
                   TRIM(metrica_clave::text) AS metrica_clave,
                   valor
              FROM indicadores.valor
             WHERE nivel = 'ENTIDAD'
               AND metrica_clave = ANY(%s)
               AND (cve_mun IS NULL OR TRIM(cve_mun::text) = '')
               AND TRIM(cve_ent::text) ~ '^[0-9]{2}$'
               AND TRIM(cve_ent::text) <> '00'
        """
        with self._mgr.instance_connection(connection_key) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (keys,))
                rows = cur.fetchall() or []
        out: dict[str, dict[str, Optional[float]]] = {}
        for r in rows:
            ent = (r.get("cve_ent") or "").strip().zfill(2)[-2:]
            mk = (r.get("metrica_clave") or "").strip()
            if not ent or not mk:
                continue
            try:
                if int(ent) < 1 or int(ent) > 32:
                    continue
            except ValueError:
                continue
            out.setdefault(ent, {})[mk] = _parse_valor(r.get("valor"))
        return out
