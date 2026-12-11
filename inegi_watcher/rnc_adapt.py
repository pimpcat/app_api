"""RNC: GPKG/SHP nacional (red_vial) → clip PostGIS con geo.c_mun → c_rnc.zip.

Clip por municipios (no manzanas): conserva toda la red dentro de la entidad.
Staging espacial en atlas_staging.iw_rnc_* (se elimina al terminar).
No escribe geo.c_rnc (eso es el apply).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from data_refresh.names import STAGING_SCHEMA
from inegi_watcher.context import get_source_id
from inegi_watcher.download import staging_root
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.rnc_fetch import latest_rnc_artifact_path
from inegi_watcher.sources import package_prefix
from inegi_watcher.sources.red_nacional_caminos import AMIGO_KEY, GPKG_LAYER
from inegi_watcher.territory import require_territory

_SHP_SIDECARS = (".shp", ".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx")

# Columnas del raw que no se reexportan (geom / fid de ogr).
_SKIP_RAW_COLS = frozenset(
    {
        "gid",
        "ogc_fid",
        "the_geom",
        "geom",
        "wkb_geometry",
        "shape",
    }
)
# Las pone el clip territorial (ganan sobre homónimas del origen).
_TERRITORY_COLS = frozenset({"cve_ent", "cve_mun", "cvegeo", "nomgeo"})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cell(row: Any, idx: int = 0, *keys: str) -> Any:
    """psycopg dict_row → dict; no admite row[0]."""
    if row is None:
        return None
    if isinstance(row, dict):
        for k in keys:
            if k in row:
                return row[k]
        return next(iter(row.values()), None)
    return row[idx]


def packages_root() -> Path:
    return staging_root() / "packages"


def _safe_package_id(edition: Optional[str], cve_ent: str, upc: str) -> str:
    prefix = package_prefix(get_source_id()) or "rnc"
    ed = re.sub(r"[^0-9A-Za-z]+", "", str(edition or "na"))[:12] or "na"
    ent = re.sub(r"\D", "", str(cve_ent or "")).zfill(2)[-2:]
    u = re.sub(r"[^0-9A-Za-z]+", "", str(upc or "rnc"))[:24] or "rnc"
    return f"{prefix}-{ed}-{ent}-{u}"


def _geo_dsn() -> str:
    from visor_shp_import import _geo_dsn_for_ogr

    dsn = _geo_dsn_for_ogr()
    if not dsn:
        raise RuntimeError("GEO_DATABASE_URL / DATABASE_URL ausente para clip RNC")
    return dsn


def _pg_ogr() -> Tuple[str, Dict[str, str]]:
    from visor_shp_import import _pg_connection_for_ogr

    return _pg_connection_for_ogr(database_url=_geo_dsn())


def _core_dsn() -> str:
    from amigo.connection_manager import get_connection_manager

    return get_connection_manager().core_dsn()


def _pg_ogr_core() -> Tuple[str, Dict[str, str]]:
    from visor_shp_import import _pg_connection_for_ogr

    return _pg_connection_for_ogr(database_url=_core_dsn())


def _geo_schema() -> str:
    try:
        from config import get_settings

        return (get_settings().get("geo_schema") or "geo").strip() or "geo"
    except Exception:  # noqa: BLE001
        return "geo"


def _stage_c_mun_from_core(
    *,
    table_name: str,
    cve_ent: str,
    pg_geo: str,
    env_geo: Dict[str, str],
) -> Dict[str, Any]:
    """
    c_mun vive en AMIGO-00-CORE (marco nacional), no en la BD geo de instancia.
    Exporta municipios del cve_ent a GPKG temporal y los carga en
    atlas_staging.{table} (EPSG:3857). Dos pasos = PGPASSWORD distinto CORE/geo OK.
    """
    ogr = shutil.which("ogr2ogr")
    if not ogr:
        raise RuntimeError("ogr2ogr no está en PATH (requerido para RNC)")
    ent = cve_ent.zfill(2)[-2:]
    pg_core, env_core = _pg_ogr_core()
    sql = (
        "SELECT * FROM geo.c_mun "
        f"WHERE trim(cve_ent::text) = '{ent}'"
    )
    with tempfile.TemporaryDirectory(prefix="rnc_mun_") as tmp:
        gpkg = Path(tmp) / "c_mun.gpkg"
        cmd_out = [
            ogr,
            "-overwrite",
            "-f",
            "GPKG",
            str(gpkg),
            "-nln",
            "c_mun",
            "-nlt",
            "PROMOTE_TO_MULTI",
            "-t_srs",
            "EPSG:3857",
            pg_core,
            "-sql",
            sql,
        ]
        _run_cmd_with_heartbeat(
            cmd_out,
            env=env_core,
            timeout=1800,
            fail_prefix="ogr2ogr c_mun (CORE→GPKG) falló",
            phase="mun",
            percent=12,
            message_base="Copiando geo.c_mun desde CORE → GPKG",
        )
        if not gpkg.is_file() or gpkg.stat().st_size < 64:
            raise RuntimeError(
                f"GPKG vacío al exportar CORE.geo.c_mun (cve_ent={ent})"
            )
        cmd_in = [
            ogr,
            "-overwrite",
            "-f",
            "PostgreSQL",
            pg_geo,
            "-lco",
            f"SCHEMA={STAGING_SCHEMA}",
            "-lco",
            "GEOMETRY_NAME=the_geom",
            "-lco",
            "FID=gid",
            "-lco",
            "PRECISION=NO",
            "-nlt",
            "PROMOTE_TO_MULTI",
            "-nln",
            table_name,
            str(gpkg),
            "c_mun",
        ]
        _run_cmd_with_heartbeat(
            cmd_in,
            env=env_geo,
            timeout=1800,
            fail_prefix="ogr2ogr c_mun (GPKG→staging) falló",
            phase="mun",
            percent=14,
            message_base="Cargando municipios CORE en staging",
        )
    return {"source": "AMIGO-00-CORE.geo.c_mun", "table": table_name, "cve_ent": ent}


def _run_id() -> str:
    return f"iw_rnc_{int(time.time())}_{os_getpid()}"


def os_getpid() -> int:
    import os

    return os.getpid() % 100000


def _cleanup_rnc_staging_tables(conn, *, run_id: Optional[str] = None) -> List[str]:
    """
    Limpia staging RNC.
    - Sin run_id: todas las iw_rnc_* (solo al INICIO con candado exclusivo).
    - Con run_id: solo tablas de esa corrida (al FINAL; no tumba otra corrida).
    """
    dropped: List[str] = []
    with conn.cursor() as cur:
        if run_id:
            names = [f"{run_id}_raw", f"{run_id}_mun", f"{run_id}_clip"]
        else:
            cur.execute(
                """
                SELECT tablename
                  FROM pg_tables
                 WHERE schemaname = %s
                   AND tablename LIKE 'iw_rnc_%%'
                """,
                (STAGING_SCHEMA,),
            )
            names = [str(n) for n in (_cell(r, 0, "tablename") for r in cur.fetchall()) if n]
        for name in names:
            cur.execute(
                f'DROP TABLE IF EXISTS "{STAGING_SCHEMA}"."{name}" CASCADE'
            )
            dropped.append(str(name))
    conn.commit()
    return dropped


def _run_cmd_with_heartbeat(
    cmd: List[str],
    *,
    env: Dict[str, str],
    timeout: int,
    fail_prefix: str,
    phase: str,
    percent: int,
    message_base: str,
    package_id: Optional[str] = None,
) -> None:
    """subprocess con heartbeat cada 15s (evita parecer atorado en Studio)."""
    # Archivos (no PIPE): evita deadlock si ogr2ogr escribe mucho a stdout/stderr.
    with tempfile.TemporaryDirectory(prefix="rnc_ogr_") as tmp:
        out_path = Path(tmp) / "out.txt"
        err_path = Path(tmp) / "err.txt"
        with out_path.open("w", encoding="utf-8", errors="replace") as out_f, err_path.open(
            "w", encoding="utf-8", errors="replace"
        ) as err_f:
            proc = subprocess.Popen(cmd, stdout=out_f, stderr=err_f, env=env)
            started = time.time()
            timed_out = False
            while True:
                try:
                    proc.wait(timeout=15)
                    break
                except subprocess.TimeoutExpired:
                    elapsed = int(time.time() - started)
                    mins, secs = divmod(elapsed, 60)
                    _pkg_progress(
                        status="packaging",
                        phase=phase,
                        percent=percent,
                        message=f"{message_base} ({mins}m {secs:02d}s)…",
                        package_id=package_id,
                        elapsed_sec=elapsed,
                    )
                    if elapsed >= timeout:
                        timed_out = True
                        proc.kill()
                        try:
                            proc.wait(timeout=30)
                        except Exception:  # noqa: BLE001
                            pass
                        break
        err_txt = ""
        out_txt = ""
        try:
            err_txt = err_path.read_text(encoding="utf-8", errors="replace")
            out_txt = out_path.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
        if timed_out:
            raise TimeoutError(f"{fail_prefix}: timeout {timeout}s")
        if proc.returncode != 0:
            raise RuntimeError(
                f"{fail_prefix}: {(err_txt or out_txt or '')[:800]}"
            )


def _ensure_staging_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {STAGING_SCHEMA}")
    conn.commit()


def _count_c_mun(conn, *, cve_ent: str, schema: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT COUNT(*) AS n FROM "{schema}"."c_mun"
             WHERE trim(cve_ent::text) = %s
            """,
            (cve_ent.zfill(2)[-2:],),
        )
        row = cur.fetchone()
        val = _cell(row, 0, "n", "count")
        return int(val or 0) if row else 0


def _extent_c_mun(
    conn, *, cve_ent: str, schema: str
) -> Optional[Tuple[float, float, float, float]]:
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT ST_XMin(e) AS xmin, ST_YMin(e) AS ymin,
                   ST_XMax(e) AS xmax, ST_YMax(e) AS ymax
              FROM (
                SELECT ST_Extent(the_geom) AS e
                  FROM "{schema}"."c_mun"
                 WHERE trim(cve_ent::text) = %s
              ) q
            """,
            (cve_ent.zfill(2)[-2:],),
        )
        row = cur.fetchone()
        if not row:
            return None
        if isinstance(row, dict):
            xmin, ymin = row.get("xmin"), row.get("ymin")
            xmax, ymax = row.get("xmax"), row.get("ymax")
        else:
            xmin, ymin, xmax, ymax = row[0], row[1], row[2], row[3]
        if xmin is None:
            return None
        return float(xmin), float(ymin), float(xmax), float(ymax)


def resolve_red_vial_source(
    artifact: Path,
    *,
    extract_dir: Path,
    layer_hint: str = GPKG_LAYER,
) -> Tuple[str, str]:
    """
    Devuelve (ogr_datasource, layer_name).
    Soporta .gpkg directo o .zip con gpkg/shp red_vial.
    """
    suf = artifact.suffix.lower()
    if suf == ".gpkg":
        return str(artifact), layer_hint

    if suf == ".zip":
        with zipfile.ZipFile(artifact, "r") as zf:
            zf.extractall(extract_dir)
        gpkgs = list(extract_dir.rglob("*.gpkg")) + list(extract_dir.rglob("*.GPKG"))
        if gpkgs:
            return str(gpkgs[0]), layer_hint
        shps = list(extract_dir.rglob("*.shp")) + list(extract_dir.rglob("*.SHP"))
        # Preferir stem que contenga red_vial
        preferred = [
            p
            for p in shps
            if "red_vial" in p.stem.lower() or "redvial" in p.stem.lower()
        ]
        pick = preferred[0] if preferred else (shps[0] if shps else None)
        if pick is None:
            raise ValueError("RNC_ZIP_SIN_GPKG_NI_SHP")
        return str(pick), pick.stem

    raise ValueError(f"RNC_FORMATO_NO_SOPORTADO:{suf}")


def _ogr_import_red_vial(
    *,
    datasource: str,
    layer: str,
    table_name: str,
    extent: Optional[Tuple[float, float, float, float]],
    env: Dict[str, str],
    pg_conn: str,
) -> None:
    ogr = shutil.which("ogr2ogr")
    if not ogr:
        raise RuntimeError("ogr2ogr no está en PATH (requerido para RNC)")
    # -nln = solo nombre de tabla; el schema va en -lco SCHEMA=
    cmd = [
        ogr,
        "-overwrite",
        "-f",
        "PostgreSQL",
        pg_conn,
        "-lco",
        f"SCHEMA={STAGING_SCHEMA}",
        "-lco",
        "GEOMETRY_NAME=the_geom",
        "-lco",
        "FID=gid",
        "-lco",
        "PRECISION=NO",
        "-nlt",
        "PROMOTE_TO_MULTI",
        "-t_srs",
        "EPSG:3857",
        "-nln",
        table_name,
    ]
    if extent:
        xmin, ymin, xmax, ymax = extent
        pad = 500.0
        cmd.extend(
            [
                "-spat",
                str(xmin - pad),
                str(ymin - pad),
                str(xmax + pad),
                str(ymax + pad),
                "-spat_srs",
                "EPSG:3857",
            ]
        )
    cmd.extend([datasource, layer])
    _run_cmd_with_heartbeat(
        cmd,
        env=env,
        timeout=7200,
        fail_prefix="ogr2ogr import red_vial falló",
        phase="import",
        percent=30,
        message_base="Importando red_vial a PostGIS (ogr2ogr; puede tardar)",
    )


def _list_raw_columns(conn, table: str) -> List[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT column_name
              FROM information_schema.columns
             WHERE table_schema = %s AND table_name = %s
             ORDER BY ordinal_position
            """,
            (STAGING_SCHEMA, table),
        )
        return [str(_cell(r, 0, "column_name")) for r in cur.fetchall()]


def _table_columns(conn, schema: str, table: str) -> List[str]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT column_name
              FROM information_schema.columns
             WHERE table_schema = %s AND table_name = %s
            """,
            (schema, table),
        )
        return [str(_cell(r, 0, "column_name")).lower() for r in cur.fetchall()]


def _table_exists(conn, schema: str, table: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT 1 AS ok
              FROM information_schema.tables
             WHERE table_schema = %s AND table_name = %s
             LIMIT 1
            """,
            (schema, table),
        )
        return cur.fetchone() is not None


def _pkg_progress(
    *,
    status: str,
    phase: str,
    percent: int,
    message: str,
    **extra: Any,
) -> None:
    try:
        from inegi_watcher.package_progress import write_package_progress

        write_package_progress(
            {
                "status": status,
                "phase": phase,
                "percent": max(0, min(100, int(percent))),
                "progress": max(0, min(100, int(percent))),
                "message": message,
                "label": message,
                "source_id": get_source_id(),
                **extra,
            }
        )
    except Exception:  # noqa: BLE001
        pass


def _name_coalesce_expr(alias: str, cols: List[str], candidates: Tuple[str, ...]) -> Optional[str]:
    bits: List[str] = []
    colset = set(cols)
    for cand in candidates:
        if cand in colset:
            bits.append(f"nullif(trim({alias}.{cand}::text), '')")
    if not bits:
        return None
    return "coalesce(" + ", ".join(bits) + ")"


def _clip_sql(
    *,
    raw_table: str,
    clip_table: str,
    mun_table: str,
    cve_ent: str,
    raw_cols: List[str],
    mun_cols: List[str],
) -> str:
    """
    Conserva **todos** los atributos de red_vial (salvo geom/fid).
    Clip con municipios en atlas_staging.{mun_table} (copiados de CORE.geo.c_mun).
    No usar c_m/manzanas — perdería carreteras fuera del amanzanamiento.
    """
    ent = cve_ent.zfill(2)[-2:]
    kept: List[str] = []
    select_attrs: List[str] = []
    used_aliases: set[str] = set()
    for src in raw_cols:
        low = src.lower()
        if low in _SKIP_RAW_COLS or low in _TERRITORY_COLS:
            continue
        # Alias único (SHP/DBF truncará a 10; PostGIS/export conserva lo posible)
        alias = re.sub(r"[^a-z0-9_]", "_", low)[:60] or "attr"
        base = alias
        n = 2
        while alias in used_aliases:
            alias = f"{base[:56]}_{n}"
            n += 1
        used_aliases.add(alias)
        kept.append(alias)
        select_attrs.append(f'r."{src}" AS "{alias}"')

    attr_sql = ",\n        ".join(select_attrs)
    if attr_sql:
        attr_sql = attr_sql + ",\n        "

    mun_expr = _name_coalesce_expr(
        "m", mun_cols, ("nomgeo", "nom_mun", "nombre", "nombre_mun")
    )
    nomgeo_expr = f"coalesce({mun_expr}, '')" if mun_expr else "''::text"

    hits_attrs = ", ".join(f'hits."{c}"' for c in kept)
    if hits_attrs:
        hits_attrs = hits_attrs + ",\n      "

    return f"""
    DROP TABLE IF EXISTS "{STAGING_SCHEMA}"."{clip_table}" CASCADE;
    CREATE TABLE "{STAGING_SCHEMA}"."{clip_table}" AS
    WITH hits AS (
      SELECT
        {attr_sql}
        trim(m.cve_ent::text) AS cve_ent,
        lpad(regexp_replace(coalesce(trim(m.cve_mun::text), ''), '\\D', '', 'g'), 3, '0') AS cve_mun,
        {nomgeo_expr} AS nomgeo,
        ST_Intersection(r.the_geom, m.the_geom) AS geom
      FROM "{STAGING_SCHEMA}"."{raw_table}" r
      JOIN "{STAGING_SCHEMA}"."{mun_table}" m
        ON trim(m.cve_ent::text) = '{ent}'
       AND ST_Intersects(r.the_geom, m.the_geom)
    )
    SELECT
      row_number() OVER ()::bigint AS gid,
      {hits_attrs}
      hits.cve_ent,
      hits.cve_mun,
      hits.nomgeo,
      (trim(hits.cve_ent) || trim(hits.cve_mun)) AS cvegeo,
      ST_Multi(ST_CollectionExtract(hits.geom, 2)) AS the_geom
    FROM hits
    WHERE hits.geom IS NOT NULL
      AND NOT ST_IsEmpty(hits.geom)
      AND ST_Dimension(hits.geom) = 1;
    """


def _ogr_export_shp(
    *,
    clip_table: str,
    out_shp: Path,
    env: Dict[str, str],
    pg_conn: str,
) -> None:
    ogr = shutil.which("ogr2ogr")
    if not ogr:
        raise RuntimeError("ogr2ogr no está en PATH")
    out_shp.parent.mkdir(parents=True, exist_ok=True)
    sql = f'SELECT * FROM "{STAGING_SCHEMA}"."{clip_table}"'
    cmd = [
        ogr,
        "-overwrite",
        "-f",
        "ESRI Shapefile",
        str(out_shp),
        pg_conn,
        "-sql",
        sql,
        "-lco",
        "ENCODING=UTF-8",
        "-nlt",
        "MULTILINESTRING",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, env=env)
    if proc.returncode != 0 or not out_shp.is_file():
        raise RuntimeError(
            f"ogr2ogr export SHP falló: {(proc.stderr or proc.stdout or '')[:800]}"
        )


def _zip_shp(shp: Path, dest_zip: Path) -> None:
    stem = shp.with_suffix("")
    dest_zip.parent.mkdir(parents=True, exist_ok=True)
    if dest_zip.is_file():
        dest_zip.unlink()
    with zipfile.ZipFile(dest_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for ext in _SHP_SIDECARS:
            p = Path(str(stem) + ext)
            if p.is_file():
                zf.write(p, arcname=f"{AMIGO_KEY}{ext}")


def package_rnc_c_rnc(
    *,
    force: bool = False,
    zip_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Empaqueta:
      staging/packages/rnc-…/manifest.json + c_rnc.zip
    Clip con geo.c_mun (municipios); limpia atlas_staging.iw_rnc_*.
    Conserva todos los atributos de red_vial (SHP puede truncar nombres a 10).
    """
    from database import get_geo_db
    from inegi_watcher.package_progress import read_package_progress

    profile = load_profile()
    try:
        terr = require_territory(profile)
    except ValueError as exc:
        return {
            "ok": False,
            "status": "territory_missing",
            "message": str(exc),
            "progress": read_package_progress(),
            "ran_at": _utc_now_iso(),
        }

    path: Optional[Path] = Path(zip_path) if zip_path else latest_rnc_artifact_path(profile)
    if not path or not path.is_file():
        ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
        if ld.get("path") and Path(str(ld["path"])).is_file():
            path = Path(str(ld["path"]))
    if not path or not path.is_file():
        return {
            "ok": False,
            "status": "artifact_not_found",
            "message": (
                "No hay GPKG/ZIP RNC en staging. Ejecute descarga (UPC) "
                "o suba el artefacto nacional (GPKG o ZIP con red_vial)."
            ),
            "progress": read_package_progress(),
            "ran_at": _utc_now_iso(),
        }

    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    upc = str(ld.get("upc") or latest.get("upc") or "rnc").strip()
    edition = str(
        ld.get("edition") or latest.get("edition") or latest.get("corte") or ""
    ).strip() or None

    package_id = _safe_package_id(edition, terr["cve_ent"], upc)
    pkg_dir = packages_root() / package_id
    out_zip = pkg_dir / f"{AMIGO_KEY}.zip"
    if out_zip.is_file() and not force:
        _pkg_progress(
            status="already_packaged",
            phase="done",
            percent=100,
            message=f"Paquete ya existe: {package_id}",
            package_id=package_id,
        )
        return {
            "ok": True,
            "status": "already_packaged",
            "message": f"Paquete ya existe: {package_id}",
            "package_id": package_id,
            "package_dir": str(pkg_dir),
            "progress": read_package_progress(),
            "ran_at": _utc_now_iso(),
        }

    geo_schema = _geo_schema()
    run = _run_id()
    raw_table = f"{run}_raw"
    mun_table = f"{run}_mun"
    clip_table = f"{run}_clip"
    layer_hint = str(profile.get("rnc_gpkg_layer") or GPKG_LAYER).strip() or GPKG_LAYER

    stats: Dict[str, Any] = {
        "source_path": str(path),
        "cve_ent": terr["cve_ent"],
        "geo_schema": geo_schema,
        "staging_schema": STAGING_SCHEMA,
        "run_id": run,
        "attrs_mode": "all_source_fields",
        "mun_source": "AMIGO-00-CORE.geo.c_mun",
    }
    dropped_before: List[str] = []
    dropped_after: List[str] = []
    extent: Optional[Tuple[float, float, float, float]] = None
    mun_cols: List[str] = []

    _pkg_progress(
        status="packaging",
        phase="prepare",
        percent=5,
        message="Preparando clip RNC (municipios desde CORE)…",
        package_id=package_id,
        upc=upc,
    )

    try:
        pg_conn, env = _pg_ogr()
        with get_geo_db() as conn:
            _ensure_staging_schema(conn)
            dropped_before = _cleanup_rnc_staging_tables(conn)

        _pkg_progress(
            status="packaging",
            phase="mun",
            percent=12,
            message="Copiando geo.c_mun desde CORE → staging…",
            package_id=package_id,
        )
        stats["mun_copy"] = _stage_c_mun_from_core(
            table_name=mun_table,
            cve_ent=terr["cve_ent"],
            pg_geo=pg_conn,
            env_geo=env,
        )

        with get_geo_db() as conn:
            if not _table_exists(conn, STAGING_SCHEMA, mun_table):
                _pkg_progress(
                    status="error",
                    phase="error",
                    percent=100,
                    message="No se pudo materializar c_mun en staging",
                    package_id=package_id,
                )
                return {
                    "ok": False,
                    "status": "missing_c_mun",
                    "message": (
                        "No se copió c_mun desde CORE. Verifique AMIGO_CORE_DATABASE_URL "
                        "y que exista geo.c_mun en AMIGO-00-CORE."
                    ),
                    "stats": stats,
                    "progress": read_package_progress(),
                    "ran_at": _utc_now_iso(),
                }
            with conn.cursor() as cur:
                cur.execute(
                    f'SELECT COUNT(*) AS n FROM "{STAGING_SCHEMA}"."{mun_table}"'
                )
                n_mun = int(_cell(cur.fetchone(), 0, "n", "count") or 0)
            stats["c_mun_count"] = n_mun
            if n_mun <= 0:
                _pkg_progress(
                    status="error",
                    phase="error",
                    percent=100,
                    message=f"CORE.c_mun sin filas para cve_ent={terr['cve_ent']}",
                    package_id=package_id,
                )
                return {
                    "ok": False,
                    "status": "missing_c_mun",
                    "message": (
                        f"No hay municipios en CORE.geo.c_mun para cve_ent={terr['cve_ent']}."
                    ),
                    "stats": stats,
                    "progress": read_package_progress(),
                    "ran_at": _utc_now_iso(),
                }
            # extent desde staging mun
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT ST_XMin(e) AS xmin, ST_YMin(e) AS ymin,
                           ST_XMax(e) AS xmax, ST_YMax(e) AS ymax
                      FROM (
                        SELECT ST_Extent(the_geom) AS e
                          FROM "{STAGING_SCHEMA}"."{mun_table}"
                      ) q
                    """
                )
                row = cur.fetchone()
                if row and (
                    (isinstance(row, dict) and row.get("xmin") is not None)
                    or (not isinstance(row, dict) and row[0] is not None)
                ):
                    if isinstance(row, dict):
                        extent = (
                            float(row["xmin"]),
                            float(row["ymin"]),
                            float(row["xmax"]),
                            float(row["ymax"]),
                        )
                    else:
                        extent = (
                            float(row[0]),
                            float(row[1]),
                            float(row[2]),
                            float(row[3]),
                        )
            stats["extent_3857"] = list(extent) if extent else None
            mun_cols = _table_columns(conn, STAGING_SCHEMA, mun_table)
            stats["c_mun_columns"] = mun_cols

        with tempfile.TemporaryDirectory(prefix="rnc_pkg_") as tmp:
            tmp_p = Path(tmp)
            _pkg_progress(
                status="packaging",
                phase="extract",
                percent=18,
                message="Extrayendo GPKG/SHP del ZIP nacional…",
                package_id=package_id,
            )
            ds, layer = resolve_red_vial_source(
                path, extract_dir=tmp_p / "extract", layer_hint=layer_hint
            )
            stats["ogr_datasource"] = ds
            stats["ogr_layer"] = layer

            _pkg_progress(
                status="packaging",
                phase="import",
                percent=30,
                message="Importando red_vial a PostGIS (ogr2ogr)…",
                package_id=package_id,
            )
            _ogr_import_red_vial(
                datasource=ds,
                layer=layer,
                table_name=raw_table,
                extent=extent,
                env=env,
                pg_conn=pg_conn,
            )

            with get_geo_db() as conn:
                raw_cols = _list_raw_columns(conn, raw_table)
                stats["raw_columns"] = raw_cols
                with conn.cursor() as cur:
                    cur.execute(
                        f'SELECT COUNT(*) AS n FROM "{STAGING_SCHEMA}"."{raw_table}"'
                    )
                    stats["raw_count"] = int(
                        _cell(cur.fetchone(), 0, "n", "count") or 0
                    )

            _pkg_progress(
                status="packaging",
                phase="clip",
                percent=55,
                message=(
                    f"Clip espacial (mun={n_mun}, raw={stats['raw_count']}); "
                    "puede tardar 10–30 min…"
                ),
                package_id=package_id,
                raw_count=stats["raw_count"],
            )
            sql = _clip_sql(
                raw_table=raw_table,
                clip_table=clip_table,
                mun_table=mun_table,
                cve_ent=terr["cve_ent"],
                raw_cols=raw_cols,
                mun_cols=mun_cols,
            )
            clip_err: List[BaseException] = []

            def _clip_worker() -> None:
                try:
                    with get_geo_db() as c2:
                        with c2.cursor() as cur2:
                            cur2.execute(sql)
                            cur2.execute(
                                f'SELECT COUNT(*) AS n FROM "{STAGING_SCHEMA}"."{clip_table}"'
                            )
                            stats["clip_count"] = int(
                                _cell(cur2.fetchone(), 0, "n", "count") or 0
                            )
                        c2.commit()
                except BaseException as exc:  # noqa: BLE001
                    clip_err.append(exc)

            from inegi_watcher.context import context_thread

            clip_thread = context_thread(
                _clip_worker, name=f"rnc-clip-{run}", daemon=True
            )
            clip_thread.start()
            clip_started = time.time()
            while clip_thread.is_alive():
                clip_thread.join(timeout=15)
                if not clip_thread.is_alive():
                    break
                elapsed = int(time.time() - clip_started)
                mins, secs = divmod(elapsed, 60)
                _pkg_progress(
                    status="packaging",
                    phase="clip",
                    percent=55,
                    message=(
                        f"Clip espacial en curso ({mins}m {secs:02d}s; "
                        f"raw={stats['raw_count']})…"
                    ),
                    package_id=package_id,
                    elapsed_sec=elapsed,
                    raw_count=stats["raw_count"],
                )
            if clip_err:
                raise clip_err[0]

            if not stats.get("clip_count"):
                with get_geo_db() as conn:
                    dropped_after = _cleanup_rnc_staging_tables(conn, run_id=run)
                _pkg_progress(
                    status="error",
                    phase="error",
                    percent=100,
                    message="Clip sin geometrías de línea",
                    package_id=package_id,
                )
                return {
                    "ok": False,
                    "status": "empty_after_clip",
                    "message": (
                        f"Clip sin geometrías de línea para cve_ent={terr['cve_ent']}. "
                        f"raw={stats.get('raw_count')}"
                    ),
                    "stats": {**stats, "dropped_staging": dropped_before + dropped_after},
                    "progress": read_package_progress(),
                    "ran_at": _utc_now_iso(),
                }

            _pkg_progress(
                status="packaging",
                phase="export",
                percent=75,
                message=f"Exportando SHP ({stats['clip_count']} tramos)…",
                package_id=package_id,
                clip_count=stats["clip_count"],
            )
            shp_dir = tmp_p / "shp"
            shp_path = shp_dir / f"{AMIGO_KEY}.shp"
            _ogr_export_shp(
                clip_table=clip_table, out_shp=shp_path, env=env, pg_conn=pg_conn
            )
            _pkg_progress(
                status="packaging",
                phase="zip",
                percent=90,
                message="Comprimiendo c_rnc.zip…",
                package_id=package_id,
            )
            pkg_dir.mkdir(parents=True, exist_ok=True)
            _zip_shp(shp_path, out_zip)

        with get_geo_db() as conn:
            dropped_after = _cleanup_rnc_staging_tables(conn, run_id=run)

    except Exception as exc:  # noqa: BLE001
        try:
            from database import get_geo_db as _gg

            with _gg() as conn:
                dropped_after = _cleanup_rnc_staging_tables(conn, run_id=run)
        except Exception:  # noqa: BLE001
            pass
        detail = str(exc).strip() or repr(exc)
        msg = f"{type(exc).__name__}: {detail}"[:1200]
        _pkg_progress(
            status="error",
            phase="error",
            percent=100,
            message=msg,
            package_id=package_id,
            error_type=type(exc).__name__,
        )
        return {
            "ok": False,
            "status": "package_failed",
            "message": msg,
            "error_type": type(exc).__name__,
            "stats": {**stats, "dropped_staging": dropped_before + dropped_after},
            "progress": read_package_progress(),
            "ran_at": _utc_now_iso(),
        }

    stats["dropped_staging"] = sorted(set(dropped_before + dropped_after))

    manifest = {
        "package_id": package_id,
        "source_id": get_source_id(),
        "cve_ent": terr["cve_ent"],
        "slug": terr["slug"],
        "edition": edition,
        "upc": upc,
        "created_at": _utc_now_iso(),
        "items": [
            {
                "amigo_key": AMIGO_KEY,
                "file": f"{AMIGO_KEY}.zip",
                "label": "Red Nacional de Caminos",
            }
        ],
        "feature_count": stats.get("clip_count"),
        "notes": (
            "red_vial → clip municipios desde AMIGO-00-CORE.geo.c_mun "
            "(no manzanas c_m); todos los attrs origen; "
            "cve_ent/cve_mun/cvegeo/nomgeo. "
            "Staging atlas_staging.iw_rnc_* eliminado tras export."
        ),
        "clip_stats": stats,
    }
    (pkg_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    last_pkg = {
        "status": "packaged",
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "upc": upc,
        "edition": edition,
        "amigo_keys": [AMIGO_KEY],
        "features": stats.get("clip_count"),
        "finished_at": _utc_now_iso(),
        "source_artifact": str(path),
        "clip_stats": stats,
    }
    profile["last_package"] = last_pkg
    save_profile(profile)

    msg = (
        f"Paquete RNC listo: {package_id}/{AMIGO_KEY}.zip "
        f"({stats.get('clip_count')} tramos, cve_ent={terr['cve_ent']})"
    )
    _pkg_progress(
        status="packaged",
        phase="done",
        percent=100,
        message=msg,
        package_id=package_id,
        clip_count=stats.get("clip_count"),
    )

    return {
        "ok": True,
        "status": "packaged",
        "message": msg,
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "manifest": manifest,
        "last_package": last_pkg,
        "stats": stats,
        "progress": read_package_progress(),
        "ran_at": _utc_now_iso(),
    }
