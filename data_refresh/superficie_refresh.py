"""Superficie municipal (km²) desde CORE → explorador.municipio_resumen.

La geometría municipal vive en AMIGO-00-CORE.geo.c_mun. El panel del Explorador
lee sup_km2 de la BD de cada instancia y calcula la densidad al vuelo.

Regla: solo se llena sup_km2 (nunca región, marginación ni rezago) y por defecto
solo si está vacío: una carga oficial por XLSX (resumen_refresh) gana siempre.
"""

from __future__ import annotations

import argparse
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from amigo.instance_geo import get_geo_db_for_ent
from data_refresh.resumen_refresh import ensure_resumen_table
from database import get_core_db

logger = logging.getLogger(__name__)

CORE_AREA_SQL = """
    SELECT TRIM(cve_mun::text) AS cve_mun,
           ROUND((ST_Area(ST_Transform(the_geom, 4326)::geography) / 1e6)::numeric, 2) AS km2
      FROM geo.c_mun
     WHERE TRIM(cve_ent::text) = %s
       AND the_geom IS NOT NULL
"""

UPSERT_SQL = """
    INSERT INTO explorador.municipio_resumen (cve_ent, cve_mun, sup_km2, updated_at)
    VALUES (%s, %s, %s, NOW())
    ON CONFLICT (cve_ent, cve_mun) DO UPDATE
       SET sup_km2 = EXCLUDED.sup_km2, updated_at = NOW()
"""

UPSERT_ONLY_NULL_WHERE = "\n       WHERE explorador.municipio_resumen.sup_km2 IS NULL"


def upsert_sql(only_null: bool = True) -> str:
    """UPSERT que, con ``only_null``, no pisa un valor existente (XLSX oficial)."""
    return UPSERT_SQL + (UPSERT_ONLY_NULL_WHERE if only_null else "")


def normalize_area_rows(
    rows: List[Dict[str, Any]],
) -> Tuple[List[Tuple[str, float]], int]:
    """(cve_mun, km2) válidos; cuenta los descartados (sin municipio o sin área)."""
    out: List[Tuple[str, float]] = []
    skipped = 0
    for r in rows or []:
        mun = "".join(ch for ch in str((r or {}).get("cve_mun") or "") if ch.isdigit())
        mun = mun[-3:].zfill(3) if mun else ""
        raw = (r or {}).get("km2")
        try:
            km2 = float(raw) if raw is not None else None
        except (TypeError, ValueError):
            km2 = None
        if not mun or mun == "000" or km2 is None or km2 <= 0:
            skipped += 1
            continue
        out.append((mun, round(km2, 2)))
    return out, skipped


def refresh_superficie_municipal(
    cve_ent: str,
    *,
    connection_key: Optional[str] = None,
    only_null: bool = True,
) -> Dict[str, Any]:
    """
    Calcula la superficie municipal desde CORE y la escribe en la instancia.

    ``only_null=True`` (default) no pisa valores existentes; ``False`` recalcula.
    """
    from contextlib import nullcontext

    from amigo.explorador_slice import invalidate_explorador_amigo_caches
    from amigo.session_instance import instance_scope

    ent = str(cve_ent or "").strip().zfill(2)[-2:]

    with get_core_db() as conn:
        with conn.cursor() as cur:
            cur.execute(CORE_AREA_SQL, (ent,))
            rows = cur.fetchall() or []

    areas, skipped = normalize_area_rows(rows)
    if not areas:
        return {
            "ok": False,
            "status": "core_empty",
            "cve_ent": ent,
            "message": f"CORE no tiene geometrías municipales para la entidad {ent}.",
            "sin_geometria": skipped,
        }

    sql = upsert_sql(only_null)
    written = 0
    kept = 0
    scope = instance_scope(connection_key) if connection_key else nullcontext()
    with scope:
        ensure_resumen_table(ent)
        with get_geo_db_for_ent(ent) as conn:
            with conn.cursor() as cur:
                for mun, km2 in areas:
                    cur.execute(sql, (ent, mun, km2))
                    if int(cur.rowcount or 0) > 0:
                        written += 1
                    else:
                        kept += 1
            conn.commit()
        try:
            invalidate_explorador_amigo_caches(ent)
        except Exception:  # noqa: BLE001
            logger.warning("no se pudo invalidar cache del explorador (%s)", ent)

    return {
        "ok": True,
        "status": "refreshed",
        "cve_ent": ent,
        "connection_key": connection_key,
        "only_null": only_null,
        "municipios": len(areas),
        "escritos": written,
        "conservados": kept,
        "sin_geometria": skipped,
    }


def _main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m data_refresh.superficie_refresh",
        description="Superficie municipal desde CORE (km²) → municipio_resumen",
    )
    ap.add_argument("--cve-ent", required=True, help="Entidad, p. ej. 12")
    ap.add_argument("--instance-key", default="", help="connection_key (p. ej. amigo_12_gro)")
    ap.add_argument(
        "--force",
        action="store_true",
        help="Recalcula y pisa valores existentes (default: solo llena NULL)",
    )
    args = ap.parse_args(argv)
    res = refresh_superficie_municipal(
        args.cve_ent,
        connection_key=args.instance_key or None,
        only_null=not args.force,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(_main())
