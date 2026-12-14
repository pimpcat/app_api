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


def _run_history_plan(key: str) -> dict[str, list[str]]:
    """{index.json: [run_id...]} de las corridas guardadas por la instancia ``key``."""
    from inegi_watcher.run_history import run_history_dir
    from inegi_watcher.sources import list_source_ids

    plan: dict[str, list[str]] = {}
    for sid in list_source_ids():
        idx = run_history_dir(sid) / "index.json"
        if not idx.is_file():
            continue
        try:
            data = json.loads(idx.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        runs = data.get("runs") if isinstance(data, dict) else data
        ids = [
            str(x.get("run_id") or "")
            for x in (runs or [])
            if isinstance(x, dict) and str(x.get("instance_key") or "") == key
        ]
        ids = [i for i in ids if i]
        if ids:
            plan[str(idx)] = ids
    return plan


def _watcher_artifacts(ent: str, key: str) -> dict[str, Any]:
    """Artefactos en disco de los watchers de una instancia (sin borrar nada)."""
    from inegi_watcher.download import data_root

    root = data_root()
    prefix = f"{ent}_"
    staging: list[Path] = []
    if root.is_dir():
        for src in sorted(root.iterdir()):
            if not src.is_dir() or src.name == "run_all":
                continue
            st = src / "staging"
            if not st.is_dir():
                continue
            for child in sorted(st.iterdir()):
                if child.name == "run_history":
                    continue
                if child.is_dir() and child.name == key:
                    # Layout B7: toda la carpeta de la instancia es suya.
                    staging.append(child)
                    continue
                if child.name.startswith(prefix):
                    # Carpeta o archivo de la entidad (p. ej. inv_manzanas/06_Manzanas…zip).
                    staging.append(child)
                    continue
                if not child.is_dir():
                    continue
                for sub in sorted(child.iterdir()):
                    if sub.name.startswith(prefix):
                        staging.append(sub)
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in key)
    run_all = root / "run_all" / f"{safe}.json"
    history = _run_history_plan(key)
    return {
        "staging_dirs": staging,
        "run_all_file": run_all if run_all.is_file() else None,
        "run_history": history,
    }


def _clean_watcher_artifacts(plan: dict[str, Any]) -> dict[str, Any]:
    """Borra staging/run-all/historial de la instancia. Nunca toca otras entidades."""
    out: dict[str, Any] = {"staging_dirs": [], "run_all_file": None, "run_history_runs": 0}
    errors: list[str] = []
    for d in plan.get("staging_dirs") or []:
        try:
            if Path(d).is_dir():
                shutil.rmtree(d)
            else:
                Path(d).unlink()
            out["staging_dirs"].append(str(d))
        except OSError as exc:
            errors.append(f"{d}: {exc}")
    raf = plan.get("run_all_file")
    if raf:
        try:
            Path(raf).unlink()
            out["run_all_file"] = str(raf)
        except OSError as exc:
            errors.append(f"{raf}: {exc}")
    for idx_s, ids in (plan.get("run_history") or {}).items():
        idx = Path(idx_s)
        try:
            data = json.loads(idx.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            errors.append(f"{idx}: índice ilegible")
            continue
        runs = data.get("runs") if isinstance(data, dict) else data
        keep = []
        for item in runs or []:
            rid = str((item or {}).get("run_id") or "")
            if rid in ids:
                p = Path(str(item.get("path") or ""))
                if p.is_file():
                    p.unlink(missing_ok=True)
                out["run_history_runs"] += 1
            else:
                keep.append(item)
        if isinstance(data, dict):
            data["runs"] = keep
            data["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            data = keep
        idx.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if errors:
        out["errors"] = errors
    return out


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
    artifacts = _watcher_artifacts(ent, key) if key else {
        "staging_dirs": [],
        "run_all_file": None,
        "run_history": {},
    }
    return {
        "cve_ent": ent,
        "instancia": {k: (str(v) if v is not None else None) for k, v in row.items()},
        "database": {"name": db_name, **_db_info(db_name)} if db_name else {"exists": False},
        "package_dir": str(pkg) if pkg else None,
        "package_exists": bool(pkg and pkg.is_dir()),
        "watcher_artifacts": {
            "staging_dirs": [str(p) for p in artifacts["staging_dirs"]],
            "run_all_file": str(artifacts["run_all_file"]) if artifacts["run_all_file"] else None,
            "run_history_runs": sum(len(v) for v in artifacts["run_history"].values()),
        },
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


def _pg_dump_database(db_name: str, dest_dir: Path) -> dict[str, Any]:
    """Respaldo ``pg_dump -Fc`` de la BD antes de borrarla (pg_dump del contenedor API)."""
    import subprocess

    from psycopg.conninfo import conninfo_to_dict

    info = conninfo_to_dict(provisioner_dsn_for_database(db_name))
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{db_name}.backup"
    env = dict(os.environ)
    if info.get("password"):
        env["PGPASSWORD"] = str(info["password"])
    cmd = [
        "pg_dump",
        "-Fc",
        "-Z9",
        "-h",
        str(info.get("host") or "localhost"),
        "-p",
        str(info.get("port") or "5432"),
        "-U",
        str(info.get("user") or "postgres"),
        "-d",
        db_name,
        "-f",
        str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        raise ProvisionError(
            "BACKUP_FAILED", (proc.stderr or "pg_dump falló")[:400]
        )
    return {"path": str(dest), "bytes": dest.stat().st_size}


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
    backup_database: bool = False,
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

    # Respaldo ANTES de tocar nada (si falla, no se borra ni se despublica).
    if backup_database and inv["database"].get("exists"):
        steps["database_backup"] = _pg_dump_database(
            db_name, _backups_root() / f"{key}_{stamp}"
        )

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

    # Staging de la entidad, estado de «Correr todo» e historial de la instancia.
    steps["watcher_artifacts"] = _clean_watcher_artifacts(
        _watcher_artifacts(ent, key) if key else {}
    )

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
