"""
Cartography Data Ops (P9 / P9b) — ciclo de datos propio del Studio cartográfico.

Independiente de Data Refresh Studio (portal).
Opera solo sobre GroSIG_Cartography: catálogo aux.layer_catalog,
rematerialización desde AMIGO CORE/IMPL schema geo (FDW), y reemplazo SHP/ZIP (GDB).

Flag: CARTOGRAPHY_DATA_OPS_ENABLED (default true si el engine está activo).
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from config import env_flag, get_settings
from cartography_engine.config import is_cartography_enabled
from cartography_engine.models import CartographyError

_SAFE_IDENT = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
STAGING_SCHEMA = "carto_ops"
MAX_UPLOAD_BYTES = 250 * 1024 * 1024  # 250 MiB


def is_data_ops_enabled() -> bool:
    if not is_cartography_enabled():
        return False
    raw = os.getenv("CARTOGRAPHY_DATA_OPS_ENABLED", "").strip().lower()
    if raw == "":
        return True
    return env_flag("CARTOGRAPHY_DATA_OPS_ENABLED", True)


def _require_ops() -> None:
    if not is_data_ops_enabled():
        raise CartographyError(
            "DATA_OPS_DISABLED",
            "Operaciones de datos cartográficos deshabilitadas "
            "(CARTOGRAPHY_DATA_OPS_ENABLED=false o engine off)",
        )


def _safe_name(value: str, *, field: str) -> str:
    s = str(value or "").strip().lower()
    if not _SAFE_IDENT.match(s):
        raise CartographyError("INVALID_TABLE", f"{field} inválido: {value}")
    return s


def _uploadable_schemas() -> frozenset[str]:
    try:
        from cartography_engine.managed_datasources import REGISTERABLE_SCHEMAS

        return frozenset(REGISTERABLE_SCHEMAS)
    except Exception:
        return frozenset({"mgn", "info50k", "marco", "aux", "public", "custom"})


def data_ops_snapshot() -> dict[str, Any]:
    """Estado del ciclo de datos cartográficos (solo lectura)."""
    enabled = is_data_ops_enabled()
    out: dict[str, Any] = {
        "ok": True,
        "enabled": enabled,
        "scope": "cartography",
        "independent_of": "data_refresh_studio",
        "note": (
            "Actualiza capas en GroSIG_Cartography: rematerializar desde "
            "AMIGO CORE/IMPL (schema geo) o subir SHP/ZIP (GDB). "
            "No usa la BD atlas deprecada ni Data Refresh del portal."
        ),
        "cartography_db": None,
        "fdw": {
            "ready": False,
            "backend": "amigo_geo",
            "materialize_fn": False,
            "atlas_fdw_schema": False,
        },
        "catalog": {"ok": False, "layers": [], "error": None},
        "registry": {"sources_count": 0, "discover_tables": 0},
    }
    if not enabled:
        out["ok"] = True
        out["note"] = "Pestaña Datos deshabilitada por configuración."
        return out

    try:
        from database import cartography_db_status

        out["cartography_db"] = cartography_db_status()
    except Exception as exc:
        out["cartography_db"] = {"ok": False, "error": str(exc)[:200]}

    try:
        from cartography_engine.data_source_registry import registry_public_payload
        from cartography_engine.managed_datasources import discover_registerable_tables

        reg = registry_public_payload()
        out["registry"]["sources_count"] = int(reg.get("sources_count") or 0)
        disc = discover_registerable_tables()
        out["registry"]["discover_tables"] = len(disc.get("tables") or [])
        out["registry"]["discover_ok"] = bool(disc.get("ok", True))
    except Exception as exc:
        out["registry"]["error"] = str(exc)[:200]

    try:
        from database import get_cartography_db
        from cartography_engine.cartography_fdw import (
            probe_amigo_fdw,
            source_role_for_table,
        )

        with get_cartography_db() as conn:
            fdw = probe_amigo_fdw(conn)
            out["fdw"] = {
                "ready": bool(fdw.get("ready")),
                "backend": fdw.get("backend") or "amigo_geo",
                "postgres_fdw": fdw.get("postgres_fdw"),
                "servers": fdw.get("servers"),
                "schemas": fdw.get("schemas"),
                "core_dbname": fdw.get("core_dbname"),
                "impl_dbname": fdw.get("impl_dbname"),
                "geo_schema": fdw.get("geo_schema") or "geo",
                "legacy_atlas_fdw": fdw.get("legacy_atlas_fdw"),
                "materialize_fn": fdw.get("materialize_fn_legacy"),
                "atlas_fdw_schema": bool(fdw.get("legacy_atlas_fdw")),
                "error": fdw.get("error"),
            }

            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT EXISTS (
                      SELECT 1 FROM information_schema.tables
                      WHERE table_schema = 'aux' AND table_name = 'layer_catalog'
                    ) AS ok
                    """
                )
                row = cur.fetchone() or {}
                if not row.get("ok"):
                    out["catalog"]["error"] = "aux.layer_catalog no existe"
                else:
                    cur.execute(
                        """
                        SELECT column_name
                          FROM information_schema.columns
                         WHERE table_schema = 'aux'
                           AND table_name = 'layer_catalog'
                        """
                    )
                    cols = {
                        str(r.get("column_name") or "").lower()
                        for r in (cur.fetchall() or [])
                    }
                    select_bits = []
                    for col, alias in (
                        ("schema_name", "schema_name"),
                        ("table_name", "table_name"),
                        ("source_kind", "source_kind"),
                        ("atlas_table", "atlas_table"),
                        ("status", "status"),
                        ("source_fc", "source_fc"),
                        ("notes", "notes"),
                    ):
                        if col in cols:
                            if col == "notes":
                                select_bits.append(
                                    "left(coalesce(notes,''), 120) AS notes"
                                )
                            else:
                                select_bits.append(col)
                        else:
                            select_bits.append(f"NULL::text AS {alias}")

                    if "schema_name" not in cols or "table_name" not in cols:
                        out["catalog"]["error"] = (
                            "aux.layer_catalog sin schema_name/table_name"
                        )
                    else:
                        cur.execute(
                            f"""
                            SELECT {", ".join(select_bits)}
                              FROM aux.layer_catalog
                             ORDER BY schema_name, table_name
                            """
                        )
                        layers = []
                        upload_schemas = _uploadable_schemas()
                        for r in cur.fetchall() or []:
                            sch = str(r.get("schema_name") or "")
                            tbl = str(r.get("table_name") or "")
                            atlas_t = r.get("atlas_table")
                            kind = str(r.get("source_kind") or "").strip().lower()
                            if not kind and atlas_t:
                                kind = "atlas"
                            can_refresh = (
                                out["fdw"]["ready"]
                                and bool(atlas_t)
                                and kind == "atlas"
                            )
                            src_role = None
                            if atlas_t:
                                try:
                                    src_role = source_role_for_table(str(atlas_t))
                                except Exception:
                                    src_role = None
                            can_upload = (
                                bool(sch) and bool(tbl) and sch in upload_schemas
                            )
                            layers.append(
                                {
                                    "schema": sch,
                                    "table": tbl,
                                    "source_id": f"{sch}.{tbl}",
                                    "source_kind": kind or "—",
                                    "atlas_table": atlas_t,
                                    "amigo_source_role": src_role,
                                    "amigo_source_db": (
                                        out["fdw"].get("core_dbname")
                                        if src_role == "core"
                                        else out["fdw"].get("impl_dbname")
                                        if src_role == "impl"
                                        else None
                                    ),
                                    "status": r.get("status"),
                                    "source_fc": r.get("source_fc"),
                                    "notes": r.get("notes"),
                                    "can_refresh": can_refresh,
                                    "can_upload": can_upload,
                                }
                            )
                        if layers:
                            want = {
                                (L["schema"], L["table"])
                                for L in layers
                                if L.get("can_upload") or L.get("can_refresh")
                            }
                            schemas = sorted({s for s, _ in want})
                            if schemas:
                                cur.execute(
                                    """
                                    SELECT table_schema, table_name, table_type
                                      FROM information_schema.tables
                                     WHERE table_schema = ANY(%s)
                                    """,
                                    (schemas,),
                                )
                                by_key = {
                                    (
                                        str(r.get("table_schema") or ""),
                                        str(r.get("table_name") or ""),
                                    ): str(r.get("table_type") or "").upper()
                                    for r in (cur.fetchall() or [])
                                }
                                for L in layers:
                                    key = (L["schema"], L["table"])
                                    ttype = by_key.get(key)
                                    if L.get("can_upload") and ttype and ttype != "BASE TABLE":
                                        L["can_upload"] = False
                                        L["upload_blocked"] = "view_or_other"
                                    if L.get("can_refresh") and ttype == "VIEW":
                                        L["can_refresh"] = False
                                        L["refresh_blocked"] = "view"
                        out["catalog"] = {
                            "ok": True,
                            "layers": layers,
                            "error": None,
                        }
    except Exception as exc:
        out["catalog"]["error"] = str(exc)[:240]
        out["ok"] = False

    return out


def refresh_atlas_layer(schema: str, table: str) -> dict[str, Any]:
    """
    Rematerializa capa catalogada (source_kind=atlas) desde AMIGO geo (CORE/IMPL).
    Independiente del Data Refresh del portal. No usa BD atlas.
    """
    _require_ops()
    sch = _safe_name(schema, field="schema")
    tbl = _safe_name(table, field="table")

    try:
        from database import get_cartography_db
        from cartography_engine.cartography_fdw import (
            ensure_amigo_fdw,
            materialize_layer,
            source_role_for_table,
        )
    except Exception as exc:
        raise CartographyError("CARTOGRAPHY_DB", str(exc)) from exc

    with get_cartography_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name
                  FROM information_schema.columns
                 WHERE table_schema = 'aux' AND table_name = 'layer_catalog'
                """
            )
            cols = {
                str(r.get("column_name") or "").lower()
                for r in (cur.fetchall() or [])
            }
            want = ["source_kind", "atlas_table", "status"]
            select_list = ", ".join(
                (c if c in cols else f"NULL::text AS {c}") for c in want
            )
            cur.execute(
                f"""
                SELECT {select_list}
                  FROM aux.layer_catalog
                 WHERE schema_name = %s AND table_name = %s
                """,
                (sch, tbl),
            )
            meta = cur.fetchone()
            if not meta:
                raise CartographyError(
                    "LAYER_NOT_IN_CATALOG",
                    f"No está en aux.layer_catalog: {sch}.{tbl}",
                )
            kind = str(meta.get("source_kind") or "").strip().lower()
            atlas_table = str(meta.get("atlas_table") or "").strip().lower()
            if not kind and atlas_table:
                kind = "atlas"
            if kind != "atlas" or not atlas_table:
                raise CartographyError(
                    "NOT_ATLAS_LAYER",
                    f"{sch}.{tbl} no es capa rematerializable desde AMIGO "
                    f"(kind={kind or '—'}, fuente={atlas_table or '—'}). "
                    f"Capas GDB: use Subir SHP.",
                )
            if not _SAFE_IDENT.match(atlas_table):
                raise CartographyError(
                    "INVALID_TABLE", f"atlas_table inválida: {atlas_table}"
                )

        try:
            ensure_amigo_fdw(conn)
        except CartographyError:
            raise
        except Exception as exc:
            raise CartographyError(
                "FDW_NOT_READY",
                f"No se pudo configurar FDW AMIGO: {exc}",
            ) from exc

        with conn.cursor() as cur:
            try:
                result = materialize_layer(
                    cur,
                    target_schema=sch,
                    target_table=tbl,
                    source_table=atlas_table,
                )
            except CartographyError:
                raise
            except Exception as exc:
                raise CartographyError(
                    "MATERIALIZE_FAILED",
                    str(exc)[:500],
                ) from exc

        row_count = result.get("row_count")
        role = result.get("role") or source_role_for_table(atlas_table)
        source_db = result.get("source_db") or "?"

    return {
        "ok": True,
        "schema": sch,
        "table": tbl,
        "atlas_table": atlas_table,
        "amigo_source_role": role,
        "amigo_source_db": source_db,
        "row_count": row_count,
        "indexes_ok": result.get("indexes_ok"),
        "message": (
            f"Rematerializado {sch}.{tbl} <= "
            f"{source_db}.geo.{atlas_table} ({role})"
        ),
    }


def _cartography_database_url() -> str:
    settings = get_settings()
    url = (settings.get("cartography_database_url") or "").strip()
    if not url:
        raise CartographyError(
            "CARTOGRAPHY_DB",
            "CARTOGRAPHY_DATABASE_URL no configurada",
            status_code=503,
        )
    return url


def _ensure_spatial_index(cur, schema: str, table: str) -> tuple[bool, str]:
    idx = f"{table}_the_geom_gist"[:63]
    try:
        cur.execute(
            f"""
            CREATE INDEX IF NOT EXISTS "{idx}"
              ON "{schema}"."{table}"
              USING GIST ("the_geom")
            """
        )
        return True, f"GIST {idx}"
    except Exception as exc:
        return False, str(exc)[:160]


def upload_replace_layer(
    schema: str,
    table: str,
    *,
    content: bytes,
    filename: str,
    dbf_encoding: Optional[str] = None,
) -> dict[str, Any]:
    """
    Importa SHP/ZIP a GroSIG_Cartography y reemplaza (o crea) schema.table.

    Independiente de Data Refresh / Visor. Usa ogr2ogr + swap de staging.
    """
    _require_ops()
    sch = _safe_name(schema, field="schema")
    tbl = _safe_name(table, field="table")
    if sch not in _uploadable_schemas():
        raise CartographyError(
            "SCHEMA_NOT_ALLOWED",
            f"Schema no permitido para upload: {sch}",
        )
    if not content:
        raise CartographyError("EMPTY_UPLOAD", "Archivo vacío")
    if len(content) > MAX_UPLOAD_BYTES:
        raise CartographyError(
            "UPLOAD_TOO_LARGE",
            f"Archivo supera {MAX_UPLOAD_BYTES // (1024 * 1024)} MiB",
        )

    raw_name = Path(str(filename or "upload.zip")).name
    suffix = Path(raw_name).suffix.lower()
    if suffix not in (".zip", ".shp"):
        raise CartographyError(
            "UNSUPPORTED_FORMAT",
            "Use .zip (recomendado, con .shp+.shx+.dbf) o .shp con sidecars",
        )

    try:
        from database import get_cartography_db
        from visor_shp_import import (
            _extract_shp_dir,
            _find_shp_file,
            _ogr2ogr_import,
            _sidecar_status,
        )
    except Exception as exc:
        raise CartographyError("CARTOGRAPHY_DB", str(exc)) from exc

    carto_url = _cartography_database_url()
    stg = f"stg_{uuid.uuid4().hex[:12]}"
    t0 = time.monotonic()
    enc_meta: dict[str, Any] = {}
    created_new = False
    indexes_ok = False
    indexes_note = ""

    with get_cartography_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT EXISTS (
                  SELECT 1 FROM information_schema.tables
                  WHERE table_schema = 'aux' AND table_name = 'layer_catalog'
                ) AS ok
                """
            )
            if not (cur.fetchone() or {}).get("ok"):
                raise CartographyError(
                    "NO_CATALOG",
                    "aux.layer_catalog no existe",
                )
            cur.execute(
                """
                SELECT 1 FROM aux.layer_catalog
                 WHERE schema_name = %s AND table_name = %s
                """,
                (sch, tbl),
            )
            if not cur.fetchone():
                raise CartographyError(
                    "LAYER_NOT_IN_CATALOG",
                    f"No está en aux.layer_catalog: {sch}.{tbl}",
                )

            cur.execute(
                """
                SELECT table_type
                  FROM information_schema.tables
                 WHERE table_schema = %s AND table_name = %s
                """,
                (sch, tbl),
            )
            existing = cur.fetchone()
            if existing:
                ttype = str(existing.get("table_type") or "").upper()
                if ttype != "BASE TABLE":
                    raise CartographyError(
                        "NOT_BASE_TABLE",
                        f"{sch}.{tbl} no es tabla base (es {ttype or 'objeto'})",
                    )
            else:
                created_new = True

            cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{STAGING_SCHEMA}"')
            cur.execute(
                f'DROP TABLE IF EXISTS "{STAGING_SCHEMA}"."{stg}" CASCADE'
            )
        conn.commit()

    tmp_root = Path(tempfile.mkdtemp(prefix="carto_ops_shp_"))
    try:
        archive = tmp_root / raw_name
        archive.write_bytes(content)
        try:
            shp_dir = _extract_shp_dir(archive)
            shp_path = _find_shp_file(shp_dir)
        except ValueError as exc:
            code = str(exc)
            raise CartographyError(
                code if code.isidentifier() else "SHP_EXTRACT_FAILED",
                f"No se pudo leer el shapefile: {exc}",
            ) from exc

        ok_sc, missing_sc = _sidecar_status(shp_path)
        if not ok_sc:
            raise CartographyError(
                "MISSING_SIDECARS",
                "Faltan archivos del shapefile: "
                + ", ".join(missing_sc)
                + ". Suba un ZIP con .shp+.shx+.dbf",
            )

        try:
            enc_meta = _ogr2ogr_import(
                shp_path,
                stg,
                STAGING_SCHEMA,
                nlt="PROMOTE_TO_MULTI",
                database_url=carto_url,
                dbf_encoding=dbf_encoding,
            ) or {}
        except RuntimeError as exc:
            msg = str(exc)
            if msg.startswith("OGR2OGR:"):
                msg = msg[8:]
            raise CartographyError("OGR2OGR_FAILED", msg[:500]) from exc

        with get_cartography_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT EXISTS (
                      SELECT 1 FROM information_schema.tables
                       WHERE table_schema = %s AND table_name = %s
                    ) AS ok
                    """,
                    (STAGING_SCHEMA, stg),
                )
                if not (cur.fetchone() or {}).get("ok"):
                    raise CartographyError(
                        "STAGING_MISSING",
                        "ogr2ogr no creó la tabla temporal",
                    )
                cur.execute(
                    f'SELECT count(*) AS n FROM "{STAGING_SCHEMA}"."{stg}"'
                )
                stg_count = int((cur.fetchone() or {}).get("n") or 0)
                if stg_count <= 0:
                    cur.execute(
                        f'DROP TABLE IF EXISTS "{STAGING_SCHEMA}"."{stg}" CASCADE'
                    )
                    conn.commit()
                    raise CartographyError(
                        "EMPTY_LAYER",
                        "El shapefile no tiene entidades",
                    )

                cur.execute("SET LOCAL lock_timeout = '60s'")
                cur.execute("SET LOCAL statement_timeout = '300s'")

                bak = f"{tbl}__carto_bak"[:63]
                if not created_new:
                    cur.execute(
                        f'DROP TABLE IF EXISTS "{sch}"."{bak}" CASCADE'
                    )
                    cur.execute(
                        f'ALTER TABLE "{sch}"."{tbl}" RENAME TO "{bak}"'
                    )
                else:
                    cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{sch}"')

                cur.execute(
                    f'ALTER TABLE "{STAGING_SCHEMA}"."{stg}" '
                    f'SET SCHEMA "{sch}"'
                )
                cur.execute(
                    f'ALTER TABLE "{sch}"."{stg}" RENAME TO "{tbl}"'
                )
                indexes_ok, indexes_note = _ensure_spatial_index(cur, sch, tbl)
                cur.execute(f'ANALYZE "{sch}"."{tbl}"')
                if not created_new:
                    cur.execute(
                        f'DROP TABLE IF EXISTS "{sch}"."{bak}" CASCADE'
                    )

                cur.execute(
                    """
                    SELECT column_name
                      FROM information_schema.columns
                     WHERE table_schema = 'aux' AND table_name = 'layer_catalog'
                    """
                )
                cols = {
                    str(r.get("column_name") or "").lower()
                    for r in (cur.fetchall() or [])
                }
                sets = []
                params: list[Any] = []
                if "status" in cols:
                    sets.append("status = %s")
                    params.append("ready")
                if "notes" in cols:
                    sets.append("notes = left(%s::text, 200)")
                    params.append(
                        f"Actualizado por SHP Studio ({raw_name})"
                    )
                if sets:
                    params.extend([sch, tbl])
                    cur.execute(
                        f"""
                        UPDATE aux.layer_catalog
                           SET {", ".join(sets)}
                         WHERE schema_name = %s AND table_name = %s
                        """,
                        tuple(params),
                    )

                cur.execute(f'SELECT count(*) AS n FROM "{sch}"."{tbl}"')
                row_count = int((cur.fetchone() or {}).get("n") or 0)
            conn.commit()
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    elapsed = round(time.monotonic() - t0, 1)
    action = "creada" if created_new else "reemplazada"
    return {
        "ok": True,
        "schema": sch,
        "table": tbl,
        "source_id": f"{sch}.{tbl}",
        "row_count": row_count,
        "created": created_new,
        "indexes_ok": indexes_ok,
        "indexes_note": indexes_note,
        "encoding": enc_meta.get("encoding") if isinstance(enc_meta, dict) else None,
        "elapsed_seconds": elapsed,
        "message": f"Capa {sch}.{tbl} {action} desde SHP · {row_count} filas",
    }


def data_ops_public_capability() -> bool:
    return is_data_ops_enabled()
