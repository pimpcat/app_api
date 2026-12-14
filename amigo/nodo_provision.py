"""Provisioning de instancias AMIGO-NN (CREATE DATABASE + esquema + registro CORE)."""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from amigo.connection_manager import get_connection_manager
from amigo.core_repository import CoreRepository
from amigo.settings import (
    get_amigo_settings,
    provisioner_dsn_for_database,
    runtime_dsn_for_database,
)
from auth.passwords import hash_password

logger = logging.getLogger("amigo.nodo_provision")

DB_NAME_RE = re.compile(r"^AMIGO-\d{2}-[A-Z]{2,5}$")
KEY_RE = re.compile(r"^amigo_\d{2}_[a-z]{2,5}$")
CLAVE_RE = re.compile(r"^[A-Z]{2,5}$")
ROLE_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")

ENT_CLAVE = {
    "01": "AGU", "02": "BCN", "03": "BCS", "04": "CAM", "05": "COA", "06": "COL",
    "07": "CHP", "08": "CHH", "09": "CMX", "10": "DUR", "11": "GUA", "12": "GRO",
    "13": "HID", "14": "JAL", "15": "MEX", "16": "MIC", "17": "MOR", "18": "NAY",
    "19": "NLE", "20": "OAX", "21": "PUE", "22": "QUE", "23": "ROO", "24": "SLP",
    "25": "SIN", "26": "SON", "27": "TAB", "28": "TAM", "29": "TLA", "30": "VER",
    "31": "YUC", "32": "ZAC",
}


class ProvisionError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def suggested_identity(cve_ent: str, nomgeo: str = "") -> dict[str, str]:
    ent = (cve_ent or "").strip().zfill(2)[-2:]
    clave = ENT_CLAVE.get(ent) or "ENT"
    slug = clave.lower()
    return {
        "cve_ent": ent,
        "clave": clave,
        "nombre": (nomgeo or "").strip() or clave,
        "database_name": f"AMIGO-{ent}-{clave}",
        "connection_key": f"amigo_{ent}_{slug}",
        "modo": "FEDERADA",
        "estado": "PILOTO",
    }


def _norm_ent(cve_ent: str) -> str:
    return (cve_ent or "").strip().zfill(2)[-2:]


def _validate_identity(body: dict[str, Any]) -> dict[str, str]:
    ent = _norm_ent(str(body.get("cve_ent") or ""))
    if not re.match(r"^\d{2}$", ent):
        raise ProvisionError("INVALID_ENT", "cve_ent inválido")
    clave = str(body.get("clave") or "").strip().upper()
    db_name = str(body.get("database_name") or "").strip()
    key = str(body.get("connection_key") or "").strip().lower()
    modo = str(body.get("modo") or "FEDERADA").strip().upper() or "FEDERADA"
    nombre = str(body.get("nombre") or "").strip()
    if not CLAVE_RE.match(clave):
        raise ProvisionError("INVALID_CLAVE", "clave debe ser 2–5 letras A-Z")
    if db_name and not DB_NAME_RE.match(db_name):
        raise ProvisionError("INVALID_DB", "database_name debe verse como AMIGO-17-MOR")
    if key and not KEY_RE.match(key):
        raise ProvisionError("INVALID_KEY", "connection_key debe verse como amigo_17_mor")
    if modo not in ("FEDERADA", "ESTATAL"):
        raise ProvisionError("INVALID_MODO", "modo no permitido")

    # database_name y connection_key se derivan de (cve_ent, clave): los del body solo valen
    # si coinciden. Así una instancia no puede quedar con nombres de otra entidad.
    expected_db = f"AMIGO-{ent}-{clave}"
    expected_key = f"amigo_{ent}_{clave.lower()}"
    for field, value, expected in (
        ("database_name", db_name, expected_db),
        ("connection_key", key, expected_key),
    ):
        if value and value != expected:
            raise ProvisionError(
                "IDENTITY_MISMATCH",
                f"{field}={value} no corresponde a la entidad {ent} con clave {clave}; "
                f"valor esperado: {expected}",
            )

    oficial = ENT_CLAVE.get(ent)
    if oficial and clave != oficial and body.get("allow_custom_clave") is not True:
        raise ProvisionError(
            "IDENTITY_MISMATCH",
            f"clave={clave} no corresponde a la entidad {ent} (clave oficial: {oficial}). "
            "Use la clave que sugiere el wizard, o allow_custom_clave=true solo para "
            "claves históricas.",
        )

    return {
        "cve_ent": ent,
        "clave": clave,
        "nombre": nombre or clave,
        "database_name": db_name or expected_db,
        "connection_key": key or expected_key,
        "modo": modo,
    }


def _audit_custom_clave(
    admin_id: int | None, ident: dict[str, str], body: dict[str, Any]
) -> None:
    """Una clave distinta a la oficial solo entra con allow_custom_clave=true; queda en nodo_audit."""
    oficial = ENT_CLAVE.get(ident["cve_ent"])
    if oficial and ident["clave"] != oficial and body.get("allow_custom_clave") is True:
        _audit(
            admin_id,
            "provision_custom_clave",
            ident["cve_ent"],
            ident["connection_key"],
            {"clave": ident["clave"], "clave_oficial": oficial},
        )


_SEED_COLUMNS = (
    "watchers_seeded_at",
    "watchers_seeded_count",
    "watchers_seed_error",
    "kit_base_seeded_at",
)


def _present_seed_columns(cur) -> set:
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'sistema' AND table_name = 'instancia' "
        "AND column_name = ANY(%s)",
        (list(_SEED_COLUMNS),),
    )
    return {str(r["column_name"]) for r in (cur.fetchall() or [])}


def list_instancias() -> list[dict[str, Any]]:
    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            # Si el semáforo aún no se aplicó (04 SQL), la lista sigue funcionando con NULL.
            have = _present_seed_columns(cur)
            extra = "".join(
                f", {c}" if c in have else f", NULL AS {c}" for c in _SEED_COLUMNS
            )
            cur.execute(
                f"""
                SELECT instancia_id, TRIM(cve_ent::text) AS cve_ent, clave, nombre,
                       database_name, connection_key, modo, estado, activa,
                       provision_status, last_error, provisioned_at{extra}
                  FROM sistema.instancia
                 ORDER BY cve_ent
                """
            )
            return [dict(r) for r in (cur.fetchall() or [])]


def list_entidades_wizard() -> list[dict[str, Any]]:
    taken = {str(r.get("cve_ent") or "").zfill(2)[-2:] for r in list_instancias()}
    out: list[dict[str, Any]] = []
    for row in CoreRepository().list_entities():
        ent = str(row.get("cve_ent") or "").zfill(2)[-2:]
        out.append(
            {
                **row,
                "cve_ent": ent,
                "has_instance": ent in taken,
                "suggested": suggested_identity(ent, str(row.get("nomgeo") or "")),
            }
        )
    return out


def _audit(admin_id: int | None, action: str, cve_ent: str, key: str, detail: dict) -> None:
    mgr = get_connection_manager()
    try:
        with mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO sistema.nodo_audit (admin_id, action, cve_ent, connection_key, detail)
                    VALUES (%s, %s, %s, %s, %s::jsonb)
                    """,
                    (admin_id, action, cve_ent, key, json.dumps(detail)),
                )
    except Exception as exc:
        logger.warning("nodo_audit: %s", exc)


def _reconcile_martin_safe() -> dict[str, Any]:
    """Regenera YAML (impl+CORE+federadas) y reinicia martin_thematic si cambió estructura."""
    try:
        from amigo.martin.control import reconcile_martin_after_provision

        return reconcile_martin_after_provision()
    except Exception as exc:
        logger.warning("martin reconcile: %s", exc)
        return {"ok": False, "error": str(exc)[:200]}


def _db_exists(admin_dsn: str, db_name: str) -> bool:
    conn = psycopg.connect(admin_dsn, row_factory=dict_row, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,))
            return cur.fetchone() is not None
    finally:
        conn.close()


def _create_database(admin_dsn: str, db_name: str) -> None:
    conn = psycopg.connect(admin_dsn, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    finally:
        conn.close()


def _bootstrap_tables_check(dsn: str) -> dict[str, Any]:
    """Tablas base que el bootstrap debe dejar creadas en la BD de la instancia."""
    base = [
        "atlas_admin.watcher_profile",
        "atlas_admin.layer_publications",
        "atlas_admin.data_refresh_jobs",
    ]
    conn = psycopg.connect(dsn, row_factory=dict_row)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT t, to_regclass(t) IS NOT NULL AS present "
                "FROM unnest(%s::text[]) AS t",
                (base,),
            )
            rows = cur.fetchall() or []
    finally:
        conn.close()
    missing = [str(r["t"]) for r in rows if not r.get("present")]
    return {"ok": not missing, "missing": missing, "checked": base}


def _grant_connect(admin_dsn: str, db_name: str, role: str) -> None:
    if not ROLE_RE.match(role) or role == "postgres":
        return
    conn = psycopg.connect(admin_dsn, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(db_name), sql.Identifier(role)
                )
            )
    finally:
        conn.close()


def _apply_bootstrap(dsn: str) -> None:
    sql_path = Path(__file__).with_name("nodo_nn_bootstrap.sql")
    text = sql_path.read_text(encoding="utf-8")
    conn = psycopg.connect(dsn, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(text)
            settings = get_amigo_settings()
            runtime = str(settings.get("runtime_user") or "postgres")
            provisioner = str(settings.get("provisioner_user") or "postgres")
            if runtime != provisioner and ROLE_RE.match(runtime):
                for sch in (
                    "geo",
                    "indicadores",
                    "explorador",
                    "atlas_admin",
                    "atlas_staging",
                    "sistema",
                    "tiles",
                    "dr_versiones",
                ):
                    cur.execute(
                        sql.SQL("GRANT USAGE, CREATE ON SCHEMA {} TO {}").format(
                            sql.Identifier(sch), sql.Identifier(runtime)
                        )
                    )
                    cur.execute(
                        sql.SQL("GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA {} TO {}").format(
                            sql.Identifier(sch), sql.Identifier(runtime)
                        )
                    )
                    cur.execute(
                        sql.SQL("GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA {} TO {}").format(
                            sql.Identifier(sch), sql.Identifier(runtime)
                        )
                    )
    finally:
        conn.close()


def _write_package(ident: dict[str, str]) -> str:
    from amigo.package_writer import write_instance_package

    out = write_instance_package(ident)
    return out["package_dir"]


def _insert_instancia(ident: dict[str, str]) -> int:
    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sistema.instancia (
                    cve_ent, clave, nombre, database_name, connection_key,
                    modo, estado, activa, provision_status, last_error, provisioned_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, 'PILOTO', TRUE, 'PILOTO', NULL, NOW()
                )
                RETURNING instancia_id
                """,
                (
                    ident["cve_ent"],
                    ident["clave"],
                    ident["nombre"],
                    ident["database_name"],
                    ident["connection_key"],
                    ident["modo"],
                ),
            )
            row = cur.fetchone() or {}
    return int(row["instancia_id"])


def _mark_error(cve_ent: str, message: str) -> None:
    mgr = get_connection_manager()
    try:
        with mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE sistema.instancia
                       SET estado = 'ERROR',
                           provision_status = 'ERROR',
                           last_error = %s
                     WHERE TRIM(cve_ent::text) = %s
                    """,
                    (message[:2000], cve_ent),
                )
    except Exception:
        logger.exception("no se pudo marcar ERROR en instancia")


def _create_state_admin(ident: dict[str, str], username: str, password: str, display: str) -> None:
    dsn = runtime_dsn_for_database(ident["database_name"])
    conn = psycopg.connect(dsn, row_factory=dict_row)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO atlas_admin.users (username, password_hash, display_name, role, active)
                VALUES (%s, %s, %s, 'visor_admin', TRUE)
                """,
                (username.strip(), hash_password(password), display.strip() or username.strip()),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _smoke_resolver(cve_ent: str) -> dict[str, Any]:
    from amigo.territory_resolver import TerritoryResolver

    ctx = TerritoryResolver().resolve(cve_ent, None)
    return ctx.public_dict()


def _seed_kit_base_safe(ident: dict[str, str]) -> dict[str, Any]:
    """Kit Base: catálogos canónicos del nodo al paquete P4 (sin datos PostGIS)."""
    try:
        from amigo.package_seed_gro import seed_package_from_gro

        out = seed_package_from_gro(ident, overwrite=True)
        return {
            "ok": bool(out.get("written_domains")),
            "domains": list(out.get("written_domains") or []),
            "errors": out.get("errors") or None,
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("kit base %s: %s", ident.get("connection_key"), exc)
        return {"ok": False, "error": str(exc)[:200]}


def _seed_watchers_safe(ident: dict[str, str]) -> dict[str, Any]:
    """Vigilancia INEGI de la entidad (programación apagada). No tumba el alta si falla."""
    try:
        from inegi_watcher.profile_store import seed_instance

        ent_row = CoreRepository().get_entity(ident["cve_ent"]) or {}
        nombre = str(ent_row.get("nomgeo") or ident.get("nombre") or "")
        res = seed_instance(ident["connection_key"], ident["cve_ent"], nombre)
        return {
            "ok": True,
            "seeded": len(res["seeded"]),
            "kept": len(res["kept"]),
            "count": len(res["seeded"]) + len(res["kept"]),
            "slug": res["slug"],
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("seed watchers %s: %s", ident.get("connection_key"), exc)
        return {"ok": False, "error": str(exc)[:200]}


_SEED_COLUMNS_READY = False


def _ensure_seed_columns(cur) -> None:
    """Columnas del semáforo de siembra en sistema.instancia (idempotente; una vez por proceso)."""
    global _SEED_COLUMNS_READY
    if _SEED_COLUMNS_READY:
        return
    cur.execute(
        """
        ALTER TABLE sistema.instancia
          ADD COLUMN IF NOT EXISTS watchers_seeded_at TIMESTAMPTZ,
          ADD COLUMN IF NOT EXISTS watchers_seeded_count INT,
          ADD COLUMN IF NOT EXISTS watchers_seed_error TEXT,
          ADD COLUMN IF NOT EXISTS kit_base_seeded_at TIMESTAMPTZ
        """
    )
    _SEED_COLUMNS_READY = True


def _strict_seed_failures(checks: dict[str, Any]) -> list[str]:
    """Siembras pedidas que fallaron (para strict_seed)."""
    return [
        name
        for name in ("kit_base", "watchers")
        if isinstance(checks.get(name), dict) and not checks[name].get("ok")
    ]


def save_seed_status(
    cve_ent: str,
    *,
    watchers: dict[str, Any] | None = None,
    kit_base: dict[str, Any] | None = None,
) -> None:
    """Persiste el resultado de la siembra en sistema.instancia (semáforo del wizard/lista)."""
    ent = _norm_ent(cve_ent)
    fields: list[str] = []
    params: list[Any] = []
    if watchers is not None:
        if watchers.get("ok"):
            fields += ["watchers_seeded_at = NOW()", "watchers_seed_error = NULL"]
            fields.append("watchers_seeded_count = %s")
            params.append(int(watchers.get("count") or 0))
        else:
            fields.append("watchers_seed_error = %s")
            params.append(str(watchers.get("error") or "siembra falló")[:2000])
    if kit_base is not None:
        fields.append(
            "kit_base_seeded_at = NOW()" if kit_base.get("ok") else "kit_base_seeded_at = NULL"
        )
    if not fields:
        return
    params.append(ent)
    try:
        mgr = get_connection_manager()
        with mgr.core_connection() as conn:
            with conn.cursor() as cur:
                _ensure_seed_columns(cur)
                cur.execute(
                    f"UPDATE sistema.instancia SET {', '.join(fields)} "
                    "WHERE TRIM(cve_ent::text) = %s",
                    params,
                )
    except Exception as exc:  # noqa: BLE001
        logger.warning("seed status %s: %s", ent, exc)


def provision_instance(body: dict[str, Any], *, admin_id: int | None = None) -> dict[str, Any]:
    ident = _validate_identity(body)
    _audit_custom_clave(admin_id, ident, body)
    admin_user = str(body.get("admin_username") or "").strip()
    admin_pass = str(body.get("admin_password") or "")
    admin_display = str(body.get("admin_display_name") or admin_user)
    if len(admin_user) < 2 or len(admin_pass) < 8:
        raise ProvisionError("INVALID_ADMIN", "Admin estatal: usuario ≥2 y contraseña ≥8")

    if not CoreRepository().get_entity(ident["cve_ent"]):
        raise ProvisionError("UNKNOWN_ENT", "Entidad no existe en geo.c_ent (CORE)")

    dup = [
        r
        for r in list_instancias()
        if str(r.get("cve_ent") or "").zfill(2)[-2:] == ident["cve_ent"]
        or r.get("connection_key") == ident["connection_key"]
        or r.get("database_name") == ident["database_name"]
    ]
    if dup:
        raise ProvisionError("DUPLICATE", "Ya existe instancia, connection_key o base con esos datos")

    checks: dict[str, Any] = {
        "database": False,
        "schema": False,
        "instancia": False,
        "package": False,
        "admin": False,
        "resolver": False,
        "martin": None,
    }
    settings = get_amigo_settings()
    admin_dsn = provisioner_dsn_for_database("postgres")
    runtime_role = str(settings.get("runtime_user") or "postgres")

    try:
        if _db_exists(admin_dsn, ident["database_name"]):
            raise ProvisionError("DB_EXISTS", f"La base {ident['database_name']} ya existe")
        _create_database(admin_dsn, ident["database_name"])
        _grant_connect(admin_dsn, ident["database_name"], runtime_role)
        checks["database"] = True

        _apply_bootstrap(provisioner_dsn_for_database(ident["database_name"]))
        checks["schema"] = True
        try:
            checks["base_tables"] = _bootstrap_tables_check(
                provisioner_dsn_for_database(ident["database_name"])
            )
        except Exception as texc:  # noqa: BLE001
            logger.warning("base tables check %s: %s", ident["database_name"], texc)
            checks["base_tables"] = {"ok": False, "error": str(texc)[:200]}
        try:
            from amigo.martin.grants import apply_grants_for_named_database

            checks["martin_grants"] = apply_grants_for_named_database(ident["database_name"])
        except Exception as gexc:
            logger.warning("martin grants instancia: %s", gexc)
            checks["martin_grants_error"] = str(gexc)[:200]

        inst_id = _insert_instancia(ident)
        checks["instancia"] = True
        checks["instancia_id"] = inst_id

        try:
            checks["package_path"] = _write_package(ident)
            checks["package"] = True
        except Exception as pkg_exc:
            logger.warning("package: %s", pkg_exc)
            checks["package_error"] = str(pkg_exc)[:200]

        _create_state_admin(ident, admin_user, admin_pass, admin_display)
        checks["admin"] = True

        if body.get("seed_kit_base", True) is not False and checks.get("package"):
            checks["kit_base"] = _seed_kit_base_safe(ident)
            save_seed_status(ident["cve_ent"], kit_base=checks["kit_base"])
        if body.get("seed_watchers", True) is not False:
            checks["watchers"] = _seed_watchers_safe(ident)
            save_seed_status(ident["cve_ent"], watchers=checks["watchers"])
        try:
            from data_refresh.superficie_refresh import refresh_superficie_municipal

            checks["superficie"] = refresh_superficie_municipal(
                ident["cve_ent"], connection_key=ident["connection_key"]
            )
        except Exception as sexc:  # noqa: BLE001
            logger.warning("superficie municipal %s: %s", ident["cve_ent"], sexc)
            checks["superficie"] = {"ok": False, "error": str(sexc)[:200]}
        if body.get("strict_seed") is True:
            failed = _strict_seed_failures(checks)
            if failed:
                raise ProvisionError(
                    "SEED_FAILED",
                    "Siembra incompleta (strict_seed=true): " + ", ".join(failed),
                )

        smoke = _smoke_resolver(ident["cve_ent"])
        checks["resolver"] = bool(smoke.get("has_instance"))
        checks["resolver_payload"] = smoke

        checks["martin"] = _reconcile_martin_safe()
    except ProvisionError as exc:
        _mark_error(ident["cve_ent"], exc.message)
        _audit(admin_id, "provision_error", ident["cve_ent"], ident["connection_key"], {"error": exc.message})
        raise
    except Exception as exc:
        msg = str(exc)[:500]
        _mark_error(ident["cve_ent"], msg)
        _audit(admin_id, "provision_error", ident["cve_ent"], ident["connection_key"], {"error": msg})
        raise ProvisionError("PROVISION_FAILED", msg) from exc

    try:
        from amigo.explorador_slice import invalidate_explorador_amigo_caches

        invalidate_explorador_amigo_caches(ident["cve_ent"])
    except Exception:  # noqa: BLE001
        logger.warning("no se pudo invalidar el cache del explorador (%s)", ident["cve_ent"])

    _audit(admin_id, "provision_ok", ident["cve_ent"], ident["connection_key"], {"checks": checks})
    return {"ok": True, "identity": ident, "checks": checks}


def set_instancia_estado(cve_ent: str, estado: str) -> dict[str, Any]:
    ent = _norm_ent(cve_ent)
    estado = (estado or "").strip().upper()
    if estado not in ("ACTIVA", "PILOTO", "INACTIVA"):
        raise ProvisionError("INVALID_ESTADO", "estado debe ser ACTIVA, PILOTO o INACTIVA")
    activa = estado != "INACTIVA"
    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE sistema.instancia
                   SET estado = %s,
                       activa = %s,
                       provision_status = %s,
                       last_error = CASE WHEN %s = 'INACTIVA' THEN last_error ELSE NULL END
                 WHERE TRIM(cve_ent::text) = %s
                RETURNING instancia_id, TRIM(cve_ent::text) AS cve_ent, clave, estado, activa
                """,
                (estado, activa, estado, estado, ent),
            )
            row = cur.fetchone()
    if not row:
        raise ProvisionError("NOT_FOUND", "Instancia no encontrada")
    out = dict(row)
    out["martin"] = _reconcile_martin_safe()
    return out


def repair_instance_privileges(cve_ent: str) -> dict[str, Any]:
    """Idempotente: reaplica bootstrap (incl. data_refresh_versions) + GRANT. No borra datos."""
    ent = _norm_ent(cve_ent)
    rows = [
        r
        for r in list_instancias()
        if str(r.get("cve_ent") or "").zfill(2)[-2:] == ent
    ]
    if not rows:
        raise ProvisionError("NOT_FOUND", "Instancia no encontrada")
    db_name = str(rows[0].get("database_name") or "").strip()
    if not db_name:
        raise ProvisionError("NO_DB", "La instancia no tiene database_name")
    settings = get_amigo_settings()
    runtime_role = str(settings.get("runtime_user") or "postgres")
    admin_dsn = provisioner_dsn_for_database("postgres")
    _grant_connect(admin_dsn, db_name, runtime_role)
    _apply_bootstrap(provisioner_dsn_for_database(db_name))
    from amigo.martin.grants import apply_grants_for_named_database

    n_grants = apply_grants_for_named_database(db_name)
    ident = {
        "connection_key": str(rows[0].get("connection_key") or "").strip(),
        "cve_ent": ent,
        "clave": str(rows[0].get("clave") or rows[0].get("instancia_clave") or "").strip(),
    }
    package = None
    if ident["connection_key"]:
        from amigo.package_writer import package_uses_global_domains, write_instance_package

        package = write_instance_package(
            {
                **ident,
                "database_name": db_name,
                "nombre": str(rows[0].get("nombre") or ""),
                "modo": str(rows[0].get("modo") or "FEDERADO"),
            },
            overwrite_manifest=True,
            overwrite_catalogs=package_uses_global_domains(ident["connection_key"]),
        )
    return {
        "ok": True,
        "cve_ent": ent,
        "database_name": db_name,
        "schema": True,
        "martin_grants": n_grants,
        "martin": _reconcile_martin_safe(),
        "package": package,
    }
