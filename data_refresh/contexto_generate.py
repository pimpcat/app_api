"""Genera textos de Datos Geográficos (geo.c_contexto) desde datos ya cargados.

Fase 1: Superficie y Ubicación. Por defecto solo llena columnas vacías:
un texto capturado a mano gana (`--force` regenera).

Fases 2-3 (clima, uso de suelo, relieve, hidrografía completa) requieren capas
físicas que hoy no están en el stack; el generador las ignora si faltan.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from amigo.instance_geo import get_geo_db_for_ent
from data_refresh.contexto_refresh import CONTEXTO_FIELDS, ensure_contexto_table
from database import get_core_db

logger = logging.getLogger(__name__)

TEMPLATES_ENV = "GEOGRAPHY_TEXT_TEMPLATES"
DEFAULT_TABS = ("superficie", "ubicacion")

DEFAULT_TEMPLATES: Dict[str, Any] = {
    "ubicacion": {
        "template": (
            "El municipio de {nom_mun} se ubica entre los paralelos {lat_min} y {lat_max} "
            "de latitud norte; los meridianos {lon_min} y {lon_max} de longitud oeste"
            "{altitud}.{colindancias}"
        ),
        "altitud": "; altitud entre {alt_min} y {alt_max} m",
        "colindancia": "al {dir} con {municipios}",
        "municipio_uno": "el municipio de {nombres}",
        "municipio_varios": "los municipios de {nombres}",
        "direcciones": {"n": "norte", "e": "este", "s": "sur", "o": "oeste"},
    },
    "superficie": {
        "template": (
            "La extensión del municipio representa el {pct}% del territorio estatal, "
            "{lugar}.{extra}"
        ),
        "lugar_primero": "que por su tamaño es el más extenso del estado",
        "lugar_ultimo": (
            "que por su tamaño lo ubica en el lugar {rank} del estado, después de {mayor}"
        ),
        "lugar_medio": (
            "que por su tamaño lo ubica en el lugar {rank} del estado, "
            "después de {mayor} y antes de {menor}"
        ),
        "lugar_unico": "el único municipio del estado",
        "localidades": "Cuenta con {nloc} localidades habitadas",
        "densidad": "una densidad de población de {dens} hab./km²",
    },
}


# --------------------------------------------------------------------------- #
# Formato es-MX (estilo de los textos de GRO)
# --------------------------------------------------------------------------- #
def _fmt_int(v: Any) -> str:
    return f"{int(round(float(v))):,}".replace(",", " ")


def _fmt_dec(v: Any, nd: int = 1) -> str:
    return f"{float(v):,.{nd}f}".replace(",", " ")


def _deg_min(v: Any) -> str:
    """17.1667 → 17° 10' (grados y minutos, redondeo estable)."""
    av = abs(float(v))
    deg = int(av)
    minutes = int(round((av - deg) * 60))
    if minutes == 60:
        deg += 1
        minutes = 0
    return f"{deg}° {minutes:02d}'"


def _join_es(items: Sequence[str]) -> str:
    vals = [str(x) for x in items if str(x or "").strip()]
    if not vals:
        return ""
    if len(vals) == 1:
        return vals[0]
    return ", ".join(vals[:-1]) + " y " + vals[-1]


def _dir_of(dx: float, dy: float) -> str:
    """Dirección dominante del vecino respecto al centroide del municipio."""
    if abs(float(dy)) >= abs(float(dx)):
        return "n" if float(dy) >= 0 else "s"
    return "e" if float(dx) >= 0 else "o"


# --------------------------------------------------------------------------- #
# Plantillas
# --------------------------------------------------------------------------- #
def _templates_path() -> Optional[Path]:
    raw = (os.getenv(TEMPLATES_ENV) or "").strip()
    if raw:
        return Path(raw)
    for c in (
        Path("/config/geography/text_templates.json"),
        Path(__file__).resolve().parents[2] / "config" / "geography" / "text_templates.json",
    ):
        if c.is_file():
            return c
    return None


def load_templates() -> Dict[str, Any]:
    """Defaults + override del archivo (si existe), fusionado por pestaña."""
    out = json.loads(json.dumps(DEFAULT_TEMPLATES))
    path = _templates_path()
    if path and path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("plantillas de contexto ilegibles (%s): %s", path, exc)
            return out
        for tab, val in ((raw or {}).get("tabs") or {}).items():
            if isinstance(val, dict):
                out.setdefault(tab, {}).update(val)
    return out


# --------------------------------------------------------------------------- #
# Textos
# --------------------------------------------------------------------------- #
def build_ubicacion_text(
    *,
    nom_mun: str,
    lat_min: float,
    lat_max: float,
    lon_min: float,
    lon_max: float,
    alt_min: Optional[float] = None,
    alt_max: Optional[float] = None,
    vecinos: Sequence[Dict[str, Any]] = (),
    templates: Optional[Dict[str, Any]] = None,
) -> str:
    t = (templates or DEFAULT_TEMPLATES)["ubicacion"]
    altitud = ""
    if alt_min is not None and alt_max is not None:
        altitud = t["altitud"].format(
            alt_min=_fmt_int(min(alt_min, alt_max)), alt_max=_fmt_int(max(alt_min, alt_max))
        )
    frases: List[str] = []
    for d in ("n", "e", "s", "o"):
        nombres = []
        for v in vecinos:
            if str(v.get("dir")) != d:
                continue
            nom = str(v.get("nombre") or "").strip()
            if not nom:
                continue
            if v.get("entidad"):
                nom = f"{nom} ({v['entidad']})"
            if nom not in nombres:
                nombres.append(nom)
        if not nombres:
            continue
        clave = "municipio_uno" if len(nombres) == 1 else "municipio_varios"
        frases.append(
            t["colindancia"].format(
                dir=t["direcciones"][d],
                municipios=t[clave].format(nombres=_join_es(nombres)),
            )
        )
    colindancias = " " + "; ".join(frases) + "." if frases else ""
    return t["template"].format(
        nom_mun=nom_mun,
        lat_min=_deg_min(min(lat_min, lat_max)),
        lat_max=_deg_min(max(lat_min, lat_max)),
        lon_min=_deg_min(min(lon_min, lon_max)),
        lon_max=_deg_min(max(lon_min, lon_max)),
        altitud=altitud,
        colindancias=colindancias,
    )


def build_superficie_text(
    *,
    sup_km2: float,
    total_km2: float,
    rank: int,
    total_mun: int,
    mayor: str = "",
    menor: str = "",
    nloc: Optional[int] = None,
    densidad: Optional[float] = None,
    templates: Optional[Dict[str, Any]] = None,
) -> str:
    t = (templates or DEFAULT_TEMPLATES)["superficie"]
    pct = (100.0 * float(sup_km2) / float(total_km2)) if total_km2 else None
    if total_mun <= 1:
        lugar = t["lugar_unico"]
    elif rank <= 1:
        lugar = t["lugar_primero"]
    elif rank >= total_mun:
        lugar = t["lugar_ultimo"].format(rank=rank, mayor=mayor)
    else:
        lugar = t["lugar_medio"].format(rank=rank, mayor=mayor, menor=menor)
    partes: List[str] = []
    if nloc is not None:
        partes.append(t["localidades"].format(nloc=_fmt_int(nloc)))
    if densidad is not None:
        partes.append(t["densidad"].format(dens=_fmt_dec(densidad)))
    extra = " " + " y ".join(partes) + "." if partes else ""
    return t["template"].format(
        pct=_fmt_dec(pct) if pct is not None else "—",
        lugar=lugar,
        extra=extra,
    )


# --------------------------------------------------------------------------- #
# Insumos
# --------------------------------------------------------------------------- #
CORE_BOUNDS_SQL = """
    SELECT TRIM(cve_mun::text) AS cve_mun,
           TRIM(nomgeo)        AS nom_mun,
           ST_XMin(g) AS lon_min, ST_XMax(g) AS lon_max,
           ST_YMin(g) AS lat_min, ST_YMax(g) AS lat_max
      FROM (SELECT cve_mun, nomgeo, ST_Transform(the_geom, 4326) AS g
              FROM geo.c_mun
             WHERE TRIM(cve_ent::text) = %s AND the_geom IS NOT NULL) q
"""

CORE_NEIGHBORS_SQL = """
    SELECT TRIM(a.cve_mun::text) AS cve_mun,
           TRIM(b.nomgeo)        AS nom_vecino,
           TRIM(b.cve_ent::text) AS ent_vecino,
           TRIM(e.nomgeo)        AS nom_ent_vecina,
           ST_X(ST_Centroid(b.the_geom)) - ST_X(ST_Centroid(a.the_geom)) AS dx,
           ST_Y(ST_Centroid(b.the_geom)) - ST_Y(ST_Centroid(a.the_geom)) AS dy
      FROM geo.c_mun a
      JOIN geo.c_mun b
        ON ST_Touches(a.the_geom, b.the_geom)
       AND NOT (
             TRIM(a.cve_ent::text) = TRIM(b.cve_ent::text)
         AND TRIM(a.cve_mun::text) = TRIM(b.cve_mun::text)
       )
      LEFT JOIN geo.c_ent e ON TRIM(e.cve_ent::text) = TRIM(b.cve_ent::text)
     WHERE TRIM(a.cve_ent::text) = %s
"""

INSTANCE_QUERIES = {
    "sup": (
        "explorador.municipio_resumen",
        "SELECT TRIM(cve_mun::text) AS cve_mun, sup_km2 AS val "
        "FROM explorador.municipio_resumen "
        "WHERE TRIM(cve_ent::text) = %s AND sup_km2 IS NOT NULL",
    ),
    "nloc": (
        "explorador.municipio_conteos",
        "SELECT TRIM(cve_mun::text) AS cve_mun, n_localidades AS val "
        "FROM explorador.municipio_conteos WHERE TRIM(cve_ent::text) = %s",
    ),
    "pob": (
        "indicadores.valor",
        "SELECT TRIM(cve_mun::text) AS cve_mun, valor AS val "
        "FROM indicadores.valor "
        "WHERE nivel = 'MUNICIPIO' AND TRIM(cve_ent::text) = %s "
        "  AND metrica_clave = 'pob_tot' AND cve_mun IS NOT NULL "
        "  AND TRIM(cve_mun::text) <> ''",
    ),
}


def _core_bounds(cve_ent: str) -> Dict[str, Dict[str, Any]]:
    with get_core_db() as conn:
        with conn.cursor() as cur:
            cur.execute(CORE_BOUNDS_SQL, (cve_ent,))
            return {str(r["cve_mun"]): dict(r) for r in (cur.fetchall() or [])}


def _core_neighbors(cve_ent: str) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    with get_core_db() as conn:
        with conn.cursor() as cur:
            cur.execute(CORE_NEIGHBORS_SQL, (cve_ent,))
            for r in cur.fetchall() or []:
                out.setdefault(str(r["cve_mun"]), []).append(
                    {
                        "nombre": str(r.get("nom_vecino") or "").strip(),
                        "entidad": (
                            str(r.get("nom_ent_vecina") or "").strip()
                            if str(r.get("ent_vecino") or "").zfill(2) != cve_ent
                            else ""
                        ),
                        "dir": _dir_of(float(r.get("dx") or 0), float(r.get("dy") or 0)),
                    }
                )
    return out


def _instance_data(cve_ent: str) -> Dict[str, Dict[str, Any]]:
    """{sup|nloc|pob: {cve_mun: valor}} solo de tablas que existan en la instancia."""
    out: Dict[str, Dict[str, Any]] = {k: {} for k in INSTANCE_QUERIES}
    with get_geo_db_for_ent(cve_ent) as conn:
        with conn.cursor() as cur:
            for key, (table, sql) in INSTANCE_QUERIES.items():
                cur.execute("SELECT to_regclass(%s) AS t", (table,))
                if not (cur.fetchone() or {}).get("t"):
                    continue
                cur.execute(sql, (cve_ent,))
                for r in cur.fetchall() or []:
                    raw = r.get("val")
                    try:
                        out[key][str(r["cve_mun"])] = float(raw) if raw is not None else None
                    except (TypeError, ValueError):
                        out[key][str(r["cve_mun"])] = None
    return out


# --------------------------------------------------------------------------- #
# Escritura
# --------------------------------------------------------------------------- #
def _upsert_sql(col: str, only_null: bool) -> str:
    where = f"\n       WHERE geo.c_contexto.{col} IS NULL" if only_null else ""
    return (
        f"INSERT INTO geo.c_contexto (ent, cve_mun, {col}) VALUES (%s, %s, %s)\n"
        f"ON CONFLICT (ent, cve_mun) DO UPDATE SET {col} = EXCLUDED.{col}{where}"
    )


def generate_contexto(
    cve_ent: str,
    *,
    connection_key: Optional[str] = None,
    tabs: Sequence[str] = DEFAULT_TABS,
    only_null: bool = True,
) -> Dict[str, Any]:
    """Genera y escribe los textos pedidos; devuelve contadores por pestaña."""
    from amigo.explorador_slice import invalidate_explorador_amigo_caches
    from amigo.session_instance import instance_scope

    ent = str(cve_ent or "").strip().zfill(2)[-2:]
    tabs = [t for t in tabs if t in CONTEXTO_FIELDS]
    templates = load_templates()
    bounds = _core_bounds(ent)
    if not bounds:
        return {"ok": False, "status": "core_empty", "cve_ent": ent}
    vecinos = _core_neighbors(ent) if "ubicacion" in tabs else {}
    inst = _instance_data(ent)

    textos: Dict[str, Dict[str, str]] = {t: {} for t in tabs}

    if "superficie" in tabs:
        sups = {m: v for m, v in inst["sup"].items() if v}
        total = sum(sups.values())
        ordered = sorted(sups.items(), key=lambda kv: kv[1], reverse=True)
        rank_of = {m: i + 1 for i, (m, _) in enumerate(ordered)}
        for mun, sup in sups.items():
            rank = rank_of[mun]
            pob = inst["pob"].get(mun)
            dens = (pob / sup) if (pob is not None and sup > 0) else None
            nloc = inst["nloc"].get(mun)
            textos["superficie"][mun] = build_superficie_text(
                sup_km2=sup,
                total_km2=total,
                rank=rank,
                total_mun=len(ordered),
                mayor=str((bounds.get(ordered[rank - 2][0]) or {}).get("nom_mun") or "")
                if rank > 1
                else "",
                menor=str((bounds.get(ordered[rank][0]) or {}).get("nom_mun") or "")
                if rank < len(ordered)
                else "",
                nloc=int(nloc) if nloc is not None else None,
                densidad=dens,
                templates=templates,
            )

    if "ubicacion" in tabs:
        for mun, row in bounds.items():
            textos["ubicacion"][mun] = build_ubicacion_text(
                nom_mun=str(row.get("nom_mun") or mun),
                lat_min=float(row["lat_min"]),
                lat_max=float(row["lat_max"]),
                lon_min=float(row["lon_min"]),
                lon_max=float(row["lon_max"]),
                vecinos=vecinos.get(mun) or [],
                templates=templates,
            )

    counters: Dict[str, Dict[str, int]] = {}
    scope = instance_scope(connection_key) if connection_key else nullcontext()
    with scope:
        ensure_contexto_table(ent)
        with get_geo_db_for_ent(ent) as conn:
            with conn.cursor() as cur:
                for tab in tabs:
                    written = kept = 0
                    sql = _upsert_sql(tab, only_null)
                    for mun, texto in textos[tab].items():
                        cur.execute(sql, (ent, mun, texto))
                        if int(cur.rowcount or 0) > 0:
                            written += 1
                        else:
                            kept += 1
                    counters[tab] = {"escritos": written, "conservados": kept}
            conn.commit()
        try:
            invalidate_explorador_amigo_caches(ent)
        except Exception:  # noqa: BLE001
            logger.warning("no se pudo invalidar cache del explorador (%s)", ent)

    return {
        "ok": True,
        "status": "generated",
        "cve_ent": ent,
        "connection_key": connection_key,
        "only_null": only_null,
        "municipios": len(bounds),
        "tabs": counters,
    }


def _main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m data_refresh.contexto_generate",
        description="Genera textos de Datos Geográficos (c_contexto) desde datos cargados",
    )
    ap.add_argument("--cve-ent", required=True, help="Entidad, p. ej. 15")
    ap.add_argument("--instance-key", default="", help="connection_key (p. ej. amigo_15_mex)")
    ap.add_argument(
        "--tabs",
        default=",".join(DEFAULT_TABS),
        help=f"Pestañas separadas por coma (default {','.join(DEFAULT_TABS)}; válidas: {', '.join(CONTEXTO_FIELDS)})",
    )
    ap.add_argument("--force", action="store_true", help="Regenera y pisa textos existentes")
    args = ap.parse_args(argv)
    tabs = [t.strip() for t in str(args.tabs).split(",") if t.strip()]
    res = generate_contexto(
        args.cve_ent,
        connection_key=args.instance_key or None,
        tabs=tabs,
        only_null=not args.force,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(_main())
