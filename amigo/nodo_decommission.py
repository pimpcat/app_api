"""Baja de instancias AMIGO-NN (reverso de ``nodo_provision.provision_instance``).

CLI:
    python -m amigo.nodo_decommission --cve-ent 17                      # inventario (no borra)
    python -m amigo.nodo_decommission --cve-ent 17 --confirm AMIGO-17-MOR

Borra: BD de la instancia, fila ``sistema.instancia``, paquete ``config/packages/<key>``
y override de cartografía. Respaldo del paquete en ``/data/backups/instances``.
Nunca toca la BD impl (GRO) ni CORE. El volcado de la BD lo hace el BAT antes.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from amigo.connection_manager import get_connection_manager, reset_connection_manager
from amigo.martin.instances import impl_database_name
from amigo.nodo_provision import (
    DB_NAME_RE,
    KEY_RE,
    ProvisionError,
    _audit,
    _norm_ent,
    _reconcile_martin_safe,
    list_instancias,
)
from amigo.package_writer import packages_root
from amigo.settings import provisioner_dsn_for_database

logger = logging.getLogger("amigo.nodo_decommission")

_ALLOWED_ESTADOS = {"PILOTO", "INACTIVA", "ERROR"}


def _backups_root() -> Path:
    raw = (os.getenv("AMIGO_INSTANCE_BACKUP_DIR") or "").strip()
    return Path(raw) if raw else Path("/data/backups/instances")


def _find_instance(ent: str) -> dict[str, Any]:
    rows = [r for r in list_instancias() if str(r.get("cve_ent") or "").zfill(2)[-2:] == ent]
    if not rows:
        raise ProvisionError("NOT_FOUND", f"No hay instancia registrada para cve_ent={ent}")
    return dict(rows[0])


def _db_info(db_name: str) -> dict[str, Any]:
    conn = psycopg.connect(provisioner_dsn_for_database("postgres"), row_factory=dict_row, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT pg_size_pretty(pg_database_size(datname)) AS size,
                       (SELECT count(*) FROM pg_stat_activity a WHERE a.datname = d.datname) AS sessions
                  FROM pg_database d WHERE datname = %s
                """,
                (db_name,),
            )
            row = cur.fetchone()
        return {"exists": bool(row), **(dict(row) if row else {})}
    finally:
        conn.close()


def _override_present(ent: str) -> bool:
    try:
        from cartography_engine.instance_overrides import load_overrides_doc

        return ent in ((load_overrides_doc(force=True) or {}).get("instances") or {})
    except Exception:
        return False


def inventory(cve_ent: str) -> dict[str, Any]:
    ent = _norm_ent(cve_ent)
    row = _find_instance(ent)
    db_name = str(row.get("database_name") or "").strip()
    key = str(row.get("connection_key") or "").strip()
    pkg = packages_root() / key if key else None
    impl_db = impl_database_name()
    conn_map = (get_connection_manager()._settings.get("connection_map") or {})  # noqa: SLF001
    blockers: list[str] = []
    if not DB_NAME_RE.match(db_name):
        blockers.append(f"database_name no tiene forma AMIGO-NN-XXX: {db_name!r}")
    if not KEY_RE.match(key):
        blockers.append(f"connection_key no tiene forma amigo_nn_xxx: {key!r}")
    if impl_db and db_name == impl_db:
        blockers.append(f"{db_name} es la BD impl de este nodo; no se da de baja")
    estado = str(row.get("estado") or "").strip().upper()
    return {
        "cve_ent": ent,
        "instancia": {k: (str(v) if v is not None else None) for k, v in row.items()},
        "database": {"name": db_name, **_db_info(db_name)} if db_name else {"exists": False},
        "package_dir": str(pkg) if pkg else None,
        "package_exists": bool(pkg and pkg.is_dir()),
        "cartography_override": _override_present(ent),
        "env_connection_map": key in conn_map,
        "estado": estado,
        "requires_force": estado not in _ALLOWED_ESTADOS,
        "blockers": blockers,
    }


def _drop_database(db_name: str) -> None:
    conn = psycopg.connect(provisioner_dsn_for_database("postgres"), autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db_name))
            )
    finally:
        conn.close()


def _delete_instancia_row(ent: str) -> int:
    with get_connection_manager().core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM sistema.instancia WHERE TRIM(cve_ent::text) = %s", (ent,))
            return cur.rowcount or 0


def _mark_inactive(ent: str) -> None:
    with get_connection_manager().core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE sistema.instancia
                   SET estado = 'INACTIVA', activa = FALSE, provision_status = 'BAJA'
                 WHERE TRIM(cve_ent::text) = %s
                """,
                (ent,),
            )


def decommission_instance(
    cve_ent: str,
    *,
    confirm: str,
    force: bool = False,
    admin_id: int | None = None,
) -> dict[str, Any]:
    inv = inventory(cve_ent)
    ent = inv["cve_ent"]
    db_name = inv["database"].get("name") or ""
    key = str(inv["instancia"].get("connection_key") or "")
    if inv["blockers"]:
        raise ProvisionError("BLOCKED", "; ".join(inv["blockers"]))
    if (confirm or "").strip() != db_name:
        raise ProvisionError("CONFIRM_MISMATCH", f"Para confirmar escriba exactamente {db_name}")
    if inv["requires_force"] and not force:
        raise ProvisionError(
            "ESTADO_ACTIVA",
            f"La instancia está {inv['estado']}; solo PILOTO/INACTIVA/ERROR sin --force",
        )

    steps: dict[str, Any] = {}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    # Martin deja de federar la BD antes del DROP.
    _mark_inactive(ent)
    steps["martin_unfederate"] = _reconcile_martin_safe()

    if inv["database"].get("exists"):
        _drop_database(db_name)
    steps["database_dropped"] = db_name if inv["database"].get("exists") else None

    steps["instancia_rows_deleted"] = _delete_instancia_row(ent)

    if inv["package_exists"]:
        src = Path(inv["package_dir"])
        dest = _backups_root() / f"{key}_{stamp}" / "package"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dest)
        shutil.rmtree(src)
        steps["package"] = {"removed": str(src), "backup": str(dest)}

    if inv["cartography_override"]:
        try:
            from cartography_engine.instance_overrides import delete_instance_override

            delete_instance_override(ent)
            steps["cartography_override"] = "deleted"
        except Exception as exc:  # noqa: BLE001
            steps["cartography_override"] = f"error: {str(exc)[:160]}"

    reset_connection_manager()
    steps["martin"] = _reconcile_martin_safe()
    if inv["env_connection_map"]:
        steps["env_note"] = (
            f"Queda AMIGO_CONN_{key} en .env: comentarla si no se vuelve a provisionar {db_name}"
        )

    _audit(admin_id, "decommission_ok", ent, key, {"steps": steps, "database": db_name})
    return {"ok": True, "cve_ent": ent, "database": db_name, "connection_key": key, "steps": steps}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Baja de instancia AMIGO-NN (piloto)")
    parser.add_argument("--cve-ent", required=True, help="Clave de entidad, p. ej. 17")
    parser.add_argument("--confirm", default="", help="Nombre exacto de la BD (sin esto solo inventario)")
    parser.add_argument("--force", action="store_true", help="Permitir baja de instancia ACTIVA")
    args = parser.parse_args(argv)
    try:
        if not args.confirm:
            print(json.dumps(inventory(args.cve_ent), indent=2, ensure_ascii=False, default=str))
            return 0
        out = decommission_instance(args.cve_ent, confirm=args.confirm, force=args.force)
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
        return 0
    except ProvisionError as exc:
        print(f"ERROR {exc.code}: {exc.message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
