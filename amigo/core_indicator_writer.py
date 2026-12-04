"""Escritura de contratos de indicador en AMIGO-00-CORE (P5 / H5).

No inventa UI completa: API admin delgada para upsert
indicador + métricas + niveles. La presentación sigue en catalog.json (Studio).
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional, Sequence

from amigo.connection_manager import get_connection_manager

logger = logging.getLogger("amigo.core_indicator_writer")

CLAVE_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
NIVELES_OK = frozenset({"NACIONAL", "ENTIDAD", "MUNICIPIO", "LOCALIDAD"})


def _norm_clave(raw: str) -> str:
    s = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not CLAVE_RE.match(s):
        raise ValueError(f"CLAVE_INVALIDA:{raw!r}")
    return s


def _norm_nivel(raw: str) -> str:
    n = (raw or "").strip().upper()
    if n not in NIVELES_OK:
        raise ValueError(f"NIVEL_INVALIDO:{raw!r}")
    return n


def list_core_indicators() -> list[dict[str, Any]]:
    """Lista indicadores CORE con conteo de métricas (para Studio)."""
    sql = """
        SELECT i.indicador_id,
               i.clave,
               i.nombre,
               i.tema,
               i.descripcion,
               i.activo,
               COUNT(im.metrica_id)::int AS n_metricas
          FROM indicadores.indicador i
          LEFT JOIN indicadores.indicador_metrica im
            ON im.indicador_id = i.indicador_id
         GROUP BY i.indicador_id, i.clave, i.nombre, i.tema, i.descripcion, i.activo
         ORDER BY i.clave
    """
    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            rows = cur.fetchall() or []
    return [dict(r) for r in rows]


def upsert_core_indicator(payload: dict[str, Any]) -> dict[str, Any]:
    """
    Upsert contrato en CORE.

    payload:
      clave, nombre, tema?, descripcion?, activo?
      metrics: [{ clave, nombre?, principal?, orden?, niveles: ["MUNICIPIO", ...] }]
      replace_metrics?: bool (default True) — desvincula métricas no listadas
    """
    clave = _norm_clave(str(payload.get("clave") or ""))
    nombre = (payload.get("nombre") or clave).strip() or clave
    tema = (payload.get("tema") or "").strip() or None
    descripcion = (payload.get("descripcion") or "").strip() or None
    activo = bool(payload.get("activo", True))
    replace_metrics = bool(payload.get("replace_metrics", True))
    metrics = list(payload.get("metrics") or [])
    if not metrics:
        raise ValueError("METRICS_REQUIRED: al menos una métrica")

    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT indicador_id FROM indicadores.indicador WHERE clave = %s LIMIT 1
                """,
                (clave,),
            )
            row = cur.fetchone()
            if row:
                indicador_id = int(row["indicador_id"])
                cur.execute(
                    """
                    UPDATE indicadores.indicador
                       SET nombre = %s,
                           tema = COALESCE(%s, tema),
                           descripcion = COALESCE(%s, descripcion),
                           activo = %s
                     WHERE indicador_id = %s
                    """,
                    (nombre, tema, descripcion, activo, indicador_id),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO indicadores.indicador
                      (clave, nombre, tema, descripcion, activo)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING indicador_id
                    """,
                    (clave, nombre, tema, descripcion, activo),
                )
                indicador_id = int((cur.fetchone() or {})["indicador_id"])

            linked: list[dict[str, Any]] = []
            linked_ids: list[int] = []
            for i, m in enumerate(metrics):
                m_clave = _norm_clave(str(m.get("clave") or m.get("metrica_clave") or ""))
                m_nombre = (m.get("nombre") or m_clave).strip() or m_clave
                principal = bool(m.get("principal", i == 0))
                orden = int(m.get("orden") if m.get("orden") is not None else i + 1)
                niveles_raw = m.get("niveles") or ["MUNICIPIO"]
                if isinstance(niveles_raw, str):
                    niveles_raw = [niveles_raw]
                niveles = [_norm_nivel(x) for x in niveles_raw]

                cur.execute(
                    "SELECT metrica_id FROM indicadores.metrica WHERE clave = %s LIMIT 1",
                    (m_clave,),
                )
                mr = cur.fetchone()
                if mr:
                    metrica_id = int(mr["metrica_id"])
                    cur.execute(
                        """
                        UPDATE indicadores.metrica
                           SET nombre = %s
                         WHERE metrica_id = %s
                        """,
                        (m_nombre, metrica_id),
                    )
                else:
                    # tipo_dato es NOT NULL en CORE: clonar de métrica plantilla.
                    cur.execute(
                        """
                        INSERT INTO indicadores.metrica (clave, nombre, tipo_dato)
                        SELECT %s, %s, COALESCE(
                          (
                            SELECT tipo_dato FROM indicadores.metrica
                             WHERE clave = %s LIMIT 1
                          ),
                          (
                            SELECT tipo_dato FROM indicadores.metrica
                             WHERE clave IN (
                               'creci_00_10', 'creci_10_20', 'part_por_vivh',
                               'dist_porc', 'pob_tot'
                             )
                               AND tipo_dato IS NOT NULL
                             ORDER BY CASE clave
                               WHEN 'creci_00_10' THEN 1
                               WHEN 'creci_10_20' THEN 2
                               WHEN 'part_por_vivh' THEN 3
                               WHEN 'dist_porc' THEN 4
                               ELSE 5
                             END
                             LIMIT 1
                          ),
                          'numeric'
                        )
                        RETURNING metrica_id
                        """,
                        (m_clave, m_nombre, m_clave),
                    )
                    metrica_id = int((cur.fetchone() or {})["metrica_id"])

                cur.execute(
                    """
                    SELECT 1 FROM indicadores.indicador_metrica
                     WHERE indicador_id = %s AND metrica_id = %s
                    """,
                    (indicador_id, metrica_id),
                )
                if cur.fetchone():
                    cur.execute(
                        """
                        UPDATE indicadores.indicador_metrica
                           SET principal = %s, orden = %s
                         WHERE indicador_id = %s AND metrica_id = %s
                        """,
                        (principal, orden, indicador_id, metrica_id),
                    )
                else:
                    cur.execute(
                        """
                        INSERT INTO indicadores.indicador_metrica
                          (indicador_id, metrica_id, principal, orden)
                        VALUES (%s, %s, %s, %s)
                        """,
                        (indicador_id, metrica_id, principal, orden),
                    )

                for niv in niveles:
                    cur.execute(
                        """
                        SELECT 1 FROM indicadores.metrica_nivel
                         WHERE metrica_id = %s AND nivel = %s
                        """,
                        (metrica_id, niv),
                    )
                    if not cur.fetchone():
                        cur.execute(
                            """
                            INSERT INTO indicadores.metrica_nivel (metrica_id, nivel)
                            VALUES (%s, %s)
                            """,
                            (metrica_id, niv),
                        )

                linked_ids.append(metrica_id)
                linked.append(
                    {
                        "metrica_clave": m_clave,
                        "metrica_id": metrica_id,
                        "niveles": niveles,
                        "principal": principal,
                        "orden": orden,
                        "periodo": str(m.get("periodo") or ""),
                    }
                )

            if replace_metrics and linked_ids:
                cur.execute(
                    """
                    DELETE FROM indicadores.indicador_metrica
                     WHERE indicador_id = %s
                       AND NOT (metrica_id = ANY(%s::int[]))
                    """,
                    (indicador_id, linked_ids),
                )

        conn.commit()

    return {
        "ok": True,
        "indicador_id": indicador_id,
        "clave": clave,
        "nombre": nombre,
        "metrics": linked,
    }


def get_core_indicator_bundle(clave: str) -> Optional[dict[str, Any]]:
    from amigo.catalog_repository import CatalogRepository

    repo = CatalogRepository()
    ind = repo.get_indicator(clave)
    if not ind:
        return None
    return {
        "ok": True,
        "indicator": ind,
        "metrics": repo.get_indicator_metrics(clave),
    }
