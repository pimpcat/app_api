"""Lecturas canónicas desde AMIGO-00-CORE (territorio + catálogo ligero)."""

from __future__ import annotations

from typing import Any, Optional

from amigo.connection_manager import get_connection_manager


def _norm_ent(cve_ent: str) -> str:
    return (cve_ent or "").strip().zfill(2)[-2:]


def _norm_mun(cve_mun: str) -> str:
    digits = "".join(ch for ch in str(cve_mun or "") if ch.isdigit())
    return digits.zfill(3)[-3:] if digits else ""


def _bbox_row(row: Optional[dict[str, Any]]) -> Optional[dict[str, float]]:
    if not row or row.get("west") is None:
        return None
    west, south = float(row["west"]), float(row["south"])
    east, north = float(row["east"]), float(row["north"])
    if west >= east or south >= north:
        return None
    return {"west": west, "south": south, "east": east, "north": north}


class CoreRepository:
    """Solo AMIGO-00-CORE. Sin valores de indicadores."""

    def __init__(self, manager=None) -> None:
        self._mgr = manager or get_connection_manager()

    def list_entities(self) -> list[dict[str, Any]]:
        sql = """
            SELECT TRIM(cve_ent::text) AS cve_ent,
                   TRIM(nomgeo::text) AS nomgeo
              FROM geo.c_ent
             WHERE TRIM(cve_ent::text) ~ '^[0-9]{2}$'
             ORDER BY cve_ent
        """
        with self._mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                return [dict(r) for r in (cur.fetchall() or [])]

    def list_municipalities(self, cve_ent: str) -> list[dict[str, Any]]:
        ent = _norm_ent(cve_ent)
        sql = """
            SELECT TRIM(cve_mun::text) AS cve_mun,
                   TRIM(nomgeo::text) AS nomgeo,
                   TRIM(cve_ent::text) AS cve_ent
              FROM geo.c_mun
             WHERE TRIM(cve_ent::text) = %s
             ORDER BY CASE WHEN TRIM(cve_mun::text) ~ '^[0-9]+$'
                      THEN CAST(TRIM(cve_mun::text) AS INTEGER) ELSE 99999 END,
                      nomgeo
        """
        with self._mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (ent,))
                return [dict(r) for r in (cur.fetchall() or [])]

    def get_entity(self, cve_ent: str) -> Optional[dict[str, Any]]:
        ent = _norm_ent(cve_ent)
        sql = """
            SELECT TRIM(cve_ent::text) AS cve_ent,
                   TRIM(nomgeo::text) AS nomgeo
              FROM geo.c_ent
             WHERE TRIM(cve_ent::text) = %s
             LIMIT 1
        """
        with self._mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (ent,))
                row = cur.fetchone()
                return dict(row) if row else None

    def entity_bbox(self, cve_ent: str) -> Optional[dict[str, float]]:
        """BBox WGS84 de una entidad (geo.c_ent.the_geom)."""
        ent = _norm_ent(cve_ent)
        sql = """
            SELECT ST_XMin(env) AS west, ST_YMin(env) AS south,
                   ST_XMax(env) AS east, ST_YMax(env) AS north
              FROM (
                SELECT ST_Envelope(ST_Transform(the_geom, 4326)) AS env
                  FROM geo.c_ent
                 WHERE TRIM(cve_ent::text) = %s
                   AND the_geom IS NOT NULL
                 LIMIT 1
              ) AS q
        """
        with self._mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (ent,))
                return _bbox_row(cur.fetchone())

    def municipality_bbox(self, cve_ent: str, cve_mun: str) -> Optional[dict[str, float]]:
        """BBox WGS84 municipal (requiere cve_ent + cve_mun; capa nacional)."""
        ent = _norm_ent(cve_ent)
        mun = _norm_mun(cve_mun)
        if not mun:
            return None
        sql = """
            SELECT ST_XMin(env) AS west, ST_YMin(env) AS south,
                   ST_XMax(env) AS east, ST_YMax(env) AS north
              FROM (
                SELECT ST_Envelope(ST_Transform(the_geom, 4326)) AS env
                  FROM geo.c_mun
                 WHERE TRIM(cve_ent::text) = %s
                   AND TRIM(BOTH FROM cve_mun::text) = %s
                   AND the_geom IS NOT NULL
                 LIMIT 1
              ) AS q
        """
        with self._mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (ent, mun))
                return _bbox_row(cur.fetchone())

    def country_bbox(self) -> Optional[dict[str, float]]:
        """Extent de todas las entidades (WGS84)."""
        sql = """
            SELECT ST_XMin(env) AS west, ST_YMin(env) AS south,
                   ST_XMax(env) AS east, ST_YMax(env) AS north
              FROM (
                SELECT ST_Extent(ST_Transform(the_geom, 4326))::geometry AS env
                  FROM geo.c_ent
                 WHERE the_geom IS NOT NULL
              ) AS q
        """
        with self._mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                return _bbox_row(cur.fetchone())

    def ping(self) -> dict[str, Any]:
        with self._mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database() AS db")
                db = (cur.fetchone() or {}).get("db")
                cur.execute("SELECT COUNT(*)::int AS n FROM geo.c_ent")
                n_ent = (cur.fetchone() or {}).get("n")
                cur.execute("SELECT COUNT(*)::int AS n FROM geo.c_mun")
                n_mun = (cur.fetchone() or {}).get("n")
                cur.execute(
                    """
                    SELECT Find_SRID('geo','c_ent','the_geom') AS srid_ent,
                           Find_SRID('geo','c_mun','the_geom') AS srid_mun
                    """
                )
                srid = cur.fetchone() or {}
                cur.execute(
                    "SELECT COUNT(*)::int AS n FROM sistema.instancia WHERE activa IS TRUE"
                )
                n_inst = (cur.fetchone() or {}).get("n")
        return {
            "ok": True,
            "database": db,
            "entities": n_ent,
            "municipalities": n_mun,
            "srid_ent": srid.get("srid_ent"),
            "srid_mun": srid.get("srid_mun"),
            "active_instances": n_inst,
            "has_geom": True,
        }
