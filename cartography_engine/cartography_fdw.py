"""
FDW AMIGO → GroSIG_Cartography (Data Ops).

Fuente de rematerialización (deprecado: BD `atlas`):
  - CORE  geo.c_ent / geo.c_mun  → amigo_core_srv → geo_fdw_core
  - IMPL  geo.* resto            → amigo_impl_srv → geo_fdw_impl

DSN desde env (AMIGO_CORE_*, AMIGO_IMPL_* / GEO_DATABASE_URL), sin hardcodear estado.
Una instalación = un CARTOGRAPHY_DATABASE_URL + un IMPL activo; multi-entidad futuro
solo cambia esos DSN, no el mapeo atlas_table → destino carto.
"""

from __future__ import annotations

import re
from typing import Any, Literal, Optional
from urllib.parse import unquote, urlparse

from cartography_engine.models import CartographyError

# Alineado con cartography_engine.datasource._CORE_GEO_TABLES
CORE_SOURCE_TABLES = frozenset({"c_ent", "c_mun"})

FDW_ROLE = Literal["core", "impl"]

SERVER_CORE = "amigo_core_srv"
SERVER_IMPL = "amigo_impl_srv"
SCHEMA_CORE = "geo_fdw_core"
SCHEMA_IMPL = "geo_fdw_impl"

_SAFE_IDENT = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_SAFE_DBNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
_SAFE_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,253}$")


def source_role_for_table(source_table: str) -> FDW_ROLE:
    """c_ent / c_mun → CORE; cualquier otra tabla fuente → IMPL."""
    t = str(source_table or "").strip().lower()
    if t in CORE_SOURCE_TABLES:
        return "core"
    return "impl"


def fdw_schema_for_role(role: FDW_ROLE) -> str:
    return SCHEMA_CORE if role == "core" else SCHEMA_IMPL


def fdw_server_for_role(role: FDW_ROLE) -> str:
    return SERVER_CORE if role == "core" else SERVER_IMPL


def _quote_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _parse_pg_url(url: str) -> dict[str, str]:
    raw = (url or "").strip()
    if not raw:
        raise CartographyError("FDW_DSN", "DSN vacío para FDW AMIGO")
    parsed = urlparse(raw.replace("postgresql://", "postgres://", 1))
    host = parsed.hostname or "db_mapas"
    port = str(parsed.port or 5432)
    user = unquote(parsed.username or "") or "postgres"
    password = unquote(parsed.password or "")
    dbname = unquote((parsed.path or "").lstrip("/") or "")
    if not dbname:
        raise CartographyError("FDW_DSN", f"DSN sin dbname: {raw[:40]}…")
    if not _SAFE_HOST.match(host):
        raise CartographyError("FDW_DSN", f"host inválido: {host}")
    if not port.isdigit():
        raise CartographyError("FDW_DSN", f"port inválido: {port}")
    if not _SAFE_DBNAME.match(dbname):
        raise CartographyError("FDW_DSN", f"dbname inválido: {dbname}")
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": password,
        "dbname": dbname,
    }


def resolve_amigo_fdw_targets() -> dict[str, Any]:
    """
    Resuelve DSN CORE + IMPL desde settings (sin hardcodear AMIGO-12-GRO).
    Multi-estado futuro: cambiar AMIGO_IMPL_* / GEO_DATABASE_URL basta.
    """
    from config import get_settings

    settings = get_settings()
    geo_schema = (settings.get("geo_schema") or "geo").strip() or "geo"
    if not _SAFE_IDENT.match(geo_schema):
        raise CartographyError("FDW_DSN", f"GEO_SCHEMA inválido: {geo_schema}")

    core_url = ""
    core_name = ""
    try:
        from amigo.settings import get_amigo_settings

        amigo = get_amigo_settings()
        core_url = (amigo.get("core_database_url") or "").strip()
        core_name = (amigo.get("core_database_name") or "").strip()
    except Exception:
        pass
    if not core_url:
        import os

        core_url = (os.getenv("AMIGO_CORE_DATABASE_URL") or "").strip()
        core_name = (os.getenv("AMIGO_CORE_DB_NAME") or "AMIGO-00-CORE").strip()
        if not core_url:
            user = os.getenv("DB_USER", "postgres")
            password = os.getenv("DB_PASSWORD", "")
            host = os.getenv("DB_HOST", "db_mapas")
            port = os.getenv("DB_PORT", "5432")
            core_url = f"postgresql://{user}:{password}@{host}:{port}/{core_name}"

    impl_url = (settings.get("geo_database_url") or "").strip()
    if not impl_url:
        impl_url = (settings.get("database_url") or "").strip()

    core = _parse_pg_url(core_url)
    impl = _parse_pg_url(impl_url)
    if core_name and not core.get("dbname"):
        core["dbname"] = core_name

    return {
        "geo_schema": geo_schema,
        "core": core,
        "impl": impl,
        "core_dbname": core["dbname"],
        "impl_dbname": impl["dbname"],
    }


def _ensure_server_and_mapping(
    cur,
    *,
    server: str,
    host: str,
    port: str,
    dbname: str,
    user: str,
    password: str,
) -> None:
    cur.execute(
        "SELECT 1 FROM pg_foreign_server WHERE srvname = %s",
        (server,),
    )
    exists = bool(cur.fetchone())
    opts = (
        f"host {_quote_literal(host)}, "
        f"port {_quote_literal(port)}, "
        f"dbname {_quote_literal(dbname)}"
    )
    if not exists:
        cur.execute(
            f"CREATE SERVER {server} FOREIGN DATA WRAPPER postgres_fdw "
            f"OPTIONS ({opts})"
        )
    else:
        # Actualizar opciones (cambio de IMPL / host sin DROP CASCADE)
        for key, val in (
            ("host", host),
            ("port", port),
            ("dbname", dbname),
        ):
            cur.execute(
                """
                SELECT 1
                  FROM pg_foreign_server s
                  JOIN pg_options_to_table(s.srvoptions) o ON true
                 WHERE s.srvname = %s AND o.option_name = %s
                """,
                (server, key),
            )
            if cur.fetchone():
                cur.execute(
                    f"ALTER SERVER {server} OPTIONS (SET {key} {_quote_literal(val)})"
                )
            else:
                cur.execute(
                    f"ALTER SERVER {server} OPTIONS (ADD {key} {_quote_literal(val)})"
                )

    cur.execute(
        """
        SELECT 1
          FROM pg_user_mappings
         WHERE srvname = %s AND usename = current_user
        """,
        (server,),
    )
    um_opts = (
        f"user {_quote_literal(user)}, password {_quote_literal(password)}"
    )
    if not cur.fetchone():
        cur.execute(
            f"CREATE USER MAPPING FOR CURRENT_USER SERVER {server} "
            f"OPTIONS ({um_opts})"
        )
    else:
        cur.execute(
            f"ALTER USER MAPPING FOR CURRENT_USER SERVER {server} "
            f"OPTIONS (SET user {_quote_literal(user)}, "
            f"SET password {_quote_literal(password)})"
        )


def ensure_amigo_fdw(conn) -> dict[str, Any]:
    """
    Idempotente: extension + 2 servers + schemas staging.
    No importa tablas todavía (eso es por capa al refrescar).
    """
    targets = resolve_amigo_fdw_targets()
    with conn.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS postgres_fdw")
        for role, key in (("core", "core"), ("impl", "impl")):
            dsn = targets[key]
            _ensure_server_and_mapping(
                cur,
                server=fdw_server_for_role(role),  # type: ignore[arg-type]
                host=dsn["host"],
                port=dsn["port"],
                dbname=dsn["dbname"],
                user=dsn["user"],
                password=dsn["password"],
            )
        for sch in (SCHEMA_CORE, SCHEMA_IMPL):
            cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{sch}"')
    return {
        "ok": True,
        "core_dbname": targets["core_dbname"],
        "impl_dbname": targets["impl_dbname"],
        "geo_schema": targets["geo_schema"],
        "schemas": [SCHEMA_CORE, SCHEMA_IMPL],
        "servers": [SERVER_CORE, SERVER_IMPL],
    }


def import_source_table(cur, source_table: str) -> dict[str, str]:
    """IMPORT FOREIGN SCHEMA geo LIMIT TO (tabla) en el schema FDW correcto."""
    src = str(source_table or "").strip().lower()
    if not _SAFE_IDENT.match(src):
        raise CartographyError("INVALID_TABLE", f"tabla fuente inválida: {source_table}")
    role = source_role_for_table(src)
    fdw_sch = fdw_schema_for_role(role)
    server = fdw_server_for_role(role)
    targets = resolve_amigo_fdw_targets()
    geo_schema = targets["geo_schema"]

    cur.execute(
        f'DROP FOREIGN TABLE IF EXISTS "{fdw_sch}"."{src}" CASCADE'
    )
    # IMPORT FOREIGN SCHEMA no admite placeholders en LIMIT TO
    cur.execute(
        f'IMPORT FOREIGN SCHEMA "{geo_schema}" '
        f"LIMIT TO ({src}) "
        f"FROM SERVER {server} INTO \"{fdw_sch}\""
    )
    cur.execute(
        """
        SELECT EXISTS (
          SELECT 1 FROM information_schema.tables
           WHERE table_schema = %s AND table_name = %s
        ) AS ok
        """,
        (fdw_sch, src),
    )
    if not (cur.fetchone() or {}).get("ok"):
        raise CartographyError(
            "FDW_IMPORT_FAILED",
            f"No se importó {geo_schema}.{src} vía {server} → {fdw_sch}",
        )
    return {
        "role": role,
        "fdw_schema": fdw_sch,
        "server": server,
        "source_table": src,
        "source_db": targets["core_dbname"] if role == "core" else targets["impl_dbname"],
    }


def materialize_layer(
    cur,
    *,
    target_schema: str,
    target_table: str,
    source_table: str,
) -> dict[str, Any]:
    """
    DROP + CREATE TABLE dest AS TABLE fdw.fuente + GIST + ANALYZE.
    Equivalente Python a aux.materialize_from_fdw (ya no depende de atlas_fdw).
    """
    sch = str(target_schema or "").strip().lower()
    tbl = str(target_table or "").strip().lower()
    src = str(source_table or "").strip().lower()
    if not _SAFE_IDENT.match(sch) or not _SAFE_IDENT.match(tbl):
        raise CartographyError("INVALID_TABLE", "destino inválido")
    if not _SAFE_IDENT.match(src):
        raise CartographyError("INVALID_TABLE", f"tabla fuente inválida: {source_table}")

    meta = import_source_table(cur, src)
    fdw_sch = meta["fdw_schema"]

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
        if ttype == "VIEW":
            raise CartographyError(
                "NOT_BASE_TABLE",
                f"{sch}.{tbl} es VIEW (p. ej. marco sobre mgn). "
                f"Rematerialice la tabla base (mgn.*), no la vista.",
            )

    cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{sch}"')
    cur.execute(f'DROP TABLE IF EXISTS "{sch}"."{tbl}" CASCADE')
    cur.execute(
        f'CREATE TABLE "{sch}"."{tbl}" AS TABLE "{fdw_sch}"."{src}"'
    )

    cur.execute(
        """
        SELECT EXISTS (
          SELECT 1 FROM information_schema.columns
           WHERE table_schema = %s AND table_name = %s
             AND column_name = 'the_geom'
        ) AS ok
        """,
        (sch, tbl),
    )
    indexes_ok = False
    indexes_note = "sin the_geom"
    if (cur.fetchone() or {}).get("ok"):
        idx = f"{tbl}_the_geom_gist"[:63]
        try:
            cur.execute(
                f'CREATE INDEX IF NOT EXISTS "{idx}" '
                f'ON "{sch}"."{tbl}" USING GIST ("the_geom")'
            )
            indexes_ok = True
            indexes_note = f"GIST {idx}"
        except Exception as exc:
            indexes_note = str(exc)[:160]

    cur.execute(f'ANALYZE "{sch}"."{tbl}"')
    cur.execute(f'SELECT count(*) AS n FROM "{sch}"."{tbl}"')
    row_count = int((cur.fetchone() or {}).get("n") or 0)

    # Catálogo: status ready si existe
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
            f"Rematerializado desde {meta['source_db']}.geo.{src} ({meta['role']})"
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

    return {
        "row_count": row_count,
        "indexes_ok": indexes_ok,
        "indexes_note": indexes_note,
        **meta,
    }


def probe_amigo_fdw(conn) -> dict[str, Any]:
    """Estado FDW AMIGO (lectura; no crea servers)."""
    out: dict[str, Any] = {
        "ready": False,
        "backend": "amigo_geo",
        "legacy_atlas_fdw": False,
        "materialize_fn_legacy": False,
        "servers": {"core": False, "impl": False},
        "schemas": {"core": False, "impl": False},
        "core_dbname": None,
        "impl_dbname": None,
        "error": None,
    }
    try:
        targets = resolve_amigo_fdw_targets()
        out["core_dbname"] = targets["core_dbname"]
        out["impl_dbname"] = targets["impl_dbname"]
        out["geo_schema"] = targets["geo_schema"]
    except Exception as exc:
        out["error"] = str(exc)[:200]
        return out

    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT srvname FROM pg_foreign_server WHERE srvname = ANY(%s)",
                ([SERVER_CORE, SERVER_IMPL],),
            )
            found = {str(r.get("srvname") or "") for r in (cur.fetchall() or [])}
            out["servers"]["core"] = SERVER_CORE in found
            out["servers"]["impl"] = SERVER_IMPL in found

            cur.execute(
                "SELECT nspname FROM pg_namespace WHERE nspname = ANY(%s)",
                ([SCHEMA_CORE, SCHEMA_IMPL, "atlas_fdw"],),
            )
            ns = {str(r.get("nspname") or "") for r in (cur.fetchall() or [])}
            out["schemas"]["core"] = SCHEMA_CORE in ns
            out["schemas"]["impl"] = SCHEMA_IMPL in ns
            out["legacy_atlas_fdw"] = "atlas_fdw" in ns

            cur.execute(
                """
                SELECT EXISTS (
                  SELECT 1 FROM pg_proc p
                  JOIN pg_namespace n ON n.oid = p.pronamespace
                  WHERE n.nspname = 'aux' AND p.proname = 'materialize_from_fdw'
                ) AS ok
                """
            )
            out["materialize_fn_legacy"] = bool((cur.fetchone() or {}).get("ok"))

            # Listo si hay extension y podemos asegurar servers (credenciales ok se
            # validan al refrescar). Para UI: servers+schemas O se pueden crear.
            cur.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'postgres_fdw') AS ok"
            )
            has_ext = bool((cur.fetchone() or {}).get("ok"))
            out["postgres_fdw"] = has_ext
            # ready = extension presente y DSN resueltos; ensure corre al refrescar
            out["ready"] = bool(
                has_ext and out["core_dbname"] and out["impl_dbname"]
            )
    except Exception as exc:
        out["error"] = str(exc)[:200]
        out["ready"] = False
    return out
