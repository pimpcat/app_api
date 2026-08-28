"""Catálogo de indicadores desde AMIGO-00-CORE."""

from __future__ import annotations

from typing import Any, Optional

from amigo.connection_manager import get_connection_manager


class CatalogRepository:
    """Solo definiciones (CORE). Sin valores."""

    def __init__(self, manager=None) -> None:
        self._mgr = manager or get_connection_manager()

    def get_indicator(self, clave: str) -> Optional[dict[str, Any]]:
        key = (clave or "").strip()
        if not key:
            return None
        sql = """
            SELECT indicador_id, clave, nombre, tema, descripcion,
                   nota_general, activo
              FROM indicadores.indicador
             WHERE clave = %s
             LIMIT 1
        """
        with self._mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (key,))
                row = cur.fetchone()
                return dict(row) if row else None

    def get_indicator_metrics(self, indicador_clave: str) -> list[dict[str, Any]]:
        """Métricas del indicador con orden, principal y niveles."""
        sql = """
            SELECT m.clave AS metrica_clave,
                   m.nombre AS metrica_nombre,
                   im.principal,
                   im.orden,
                   COALESCE(
                     (SELECT array_agg(mn.nivel ORDER BY mn.nivel)
                        FROM indicadores.metrica_nivel mn
                       WHERE mn.metrica_id = m.metrica_id),
                     ARRAY[]::text[]
                   ) AS niveles
              FROM indicadores.indicador i
              JOIN indicadores.indicador_metrica im ON im.indicador_id = i.indicador_id
              JOIN indicadores.metrica m ON m.metrica_id = im.metrica_id
             WHERE i.clave = %s
             ORDER BY im.orden NULLS LAST, m.clave
        """
        with self._mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, ((indicador_clave or "").strip(),))
                rows = cur.fetchall() or []
        out = []
        for r in rows:
            d = dict(r)
            niveles = d.get("niveles") or []
            if hasattr(niveles, "tolist"):
                niveles = list(niveles)
            d["niveles"] = list(niveles)
            out.append(d)
        return out
