"""Estado por instancia de cada watcher (BD AMIGO-NN, atlas_admin.watcher_profile).

La receta de la fuente (URLs, regex, plantillas) vive en config/visor/watchers/*.json
(Git, sin entidad). El estado operativo — territorio, programación, habilitado y
todo ``last_*`` — vive en la BD de la instancia de la sesión: cada AMIGO-NN tiene el
suyo, no viaja por Git y desaparece con la baja de la instancia.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

STORE_ENV = "INEGI_WATCHER_PROFILE_STORE"
TABLE = "atlas_admin.watcher_profile"

INSTANCE_KEYS = frozenset(
    {
        "cve_ent",
        "slug",
        "enabled",
        "auto_pipeline_on_new",
        "cleanup_after_deliver",
        "cleanup_include_packages",
    }
)

_ENSURED: set = set()


def store_enabled() -> bool:
    """``file`` = solo JSON (tests / modo legacy); por defecto BD de la instancia."""
    return (os.getenv(STORE_ENV) or "db").strip().lower() != "file"


def is_instance_key(key: str) -> bool:
    k = str(key or "")
    return k in INSTANCE_KEYS or k.startswith("last_") or k.startswith("schedule_")


def split_profile(profile: Dict[str, Any]) -> tuple[Dict[str, Any], Dict[str, Any]]:
    """(receta, estado_instancia)."""
    recipe: Dict[str, Any] = {}
    state: Dict[str, Any] = {}
    for k, v in (profile or {}).items():
        (state if is_instance_key(k) else recipe)[k] = v
    return recipe, state


def blank_state(recipe_defaults: Dict[str, Any]) -> Dict[str, Any]:
    """Estado inicial de una instancia sin fila: sin territorio, sin historial, sin programación."""
    out: Dict[str, Any] = {}
    for k, v in (recipe_defaults or {}).items():
        if not is_instance_key(k):
            continue
        if k.startswith("last_"):
            out[k] = {} if k == "last_known" else None
        else:
            out[k] = v
    out["cve_ent"] = ""
    out["slug"] = ""
    out["schedule_enabled"] = False
    return out


def _instance_key() -> str:
    try:
        from amigo.session_instance import get_instance_key

        return get_instance_key() or ""
    except Exception:
        return ""


def _ensure(cur) -> None:
    key = _instance_key()
    if key in _ENSURED:
        return
    cur.execute("CREATE SCHEMA IF NOT EXISTS atlas_admin")
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
          source_id   TEXT PRIMARY KEY,
          state       JSONB NOT NULL DEFAULT '{{}}'::jsonb,
          updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    _ENSURED.add(key)


def is_impl_database(cur) -> bool:
    """La BD de la sesión es la impl (GRO): única que hereda el estado legacy del JSON."""
    try:
        from amigo.martin.instances import impl_database_name

        impl = impl_database_name()
    except Exception:
        impl = ""
    if impl:
        cur.execute("SELECT current_database() AS db")
        row = cur.fetchone() or {}
        current = row.get("db") if isinstance(row, dict) else row[0]
        return str(current) == impl
    key = _instance_key()
    if not key:
        return True
    try:
        from amigo.session_instance import ent_from_connection_key
        from amigo.territory_resolver import normalize_cve_ent

        default_ent = str(normalize_cve_ent(None) or "").zfill(2)
        return bool(default_ent) and ent_from_connection_key(key) == default_ent
    except Exception:
        return False


class _Missing:
    def __init__(self, is_impl: bool) -> None:
        self.is_impl = is_impl


def load_state(source_id: str) -> Optional[Any]:
    """
    dict = estado guardado · _Missing = sin fila (con is_impl) · None = BD no disponible.
    """
    if not store_enabled():
        return None
    try:
        from database import get_db

        with get_db() as conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    f"SELECT state FROM {TABLE} WHERE source_id = %s", (source_id,)
                )
                row = cur.fetchone()
                if row is None:
                    missing = _Missing(is_impl_database(cur))
                    conn.commit()
                    return missing
            conn.commit()
        state = row.get("state") if isinstance(row, dict) else row[0]
        if isinstance(state, str):
            state = json.loads(state)
        return state if isinstance(state, dict) else {}
    except Exception as exc:  # noqa: BLE001
        logger.debug("watcher_profile no disponible (%s): %s", source_id, exc)
        return None


def save_state(source_id: str, state: Dict[str, Any]) -> bool:
    if not store_enabled():
        return False
    try:
        from database import get_db

        payload = json.dumps(state, ensure_ascii=False, default=str)
        with get_db() as conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    f"""
                    INSERT INTO {TABLE} (source_id, state, updated_at)
                    VALUES (%s, %s::jsonb, NOW())
                    ON CONFLICT (source_id)
                    DO UPDATE SET state = EXCLUDED.state, updated_at = NOW()
                    """,
                    (source_id, payload),
                )
            conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("watcher_profile no guardado (%s): %s", source_id, exc)
        return False


def seed_instance(
    connection_key: str, cve_ent: str, entidad_nombre: str = ""
) -> Dict[str, Any]:
    """
    Alta de instancia: una fila por fuente con la entidad de la instancia, sin historial
    y con la programación apagada. No pisa filas existentes (idempotente).
    """
    from amigo.session_instance import instance_scope
    from inegi_watcher.profile import _invalidate_state, _load_file_profile
    from inegi_watcher.sources import list_source_ids
    from inegi_watcher.territory import _slugify_entidad

    ent = str(cve_ent or "").strip().zfill(2)[-2:]
    slug = _slugify_entidad(entidad_nombre or "")
    seeded: list = []
    kept: list = []
    with instance_scope(connection_key):
        for sid in list_source_ids():
            current = load_state(sid)
            if current is None:
                raise RuntimeError(
                    f"WATCHER_PROFILE_STORE no disponible en {connection_key}"
                )
            if isinstance(current, dict):
                kept.append(sid)
                continue
            st = blank_state(_load_file_profile(sid))
            st["cve_ent"] = ent
            st["slug"] = slug
            if not save_state(sid, st):
                raise RuntimeError(f"WATCHER_PROFILE_STORE: no se sembró {sid}")
            _invalidate_state(sid)
            seeded.append(sid)
    return {
        "ok": True,
        "connection_key": connection_key,
        "cve_ent": ent,
        "slug": slug,
        "seeded": seeded,
        "kept": kept,
        "schedule_enabled": False,
    }


def seed_all() -> Dict[str, Any]:
    """Carga todos los perfiles en la instancia de la sesión (impl: hereda el JSON legacy)."""
    from inegi_watcher.profile import load_profile
    from inegi_watcher.sources import list_source_ids

    out: Dict[str, Any] = {}
    for sid in list_source_ids():
        p = load_profile(sid)
        out[sid] = {
            "cve_ent": p.get("cve_ent") or "",
            "schedule_enabled": bool(p.get("schedule_enabled")),
            "edition": (p.get("last_known") or {}).get("edition"),
        }
    return out


def _main() -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m inegi_watcher.profile_store")
    ap.add_argument("cmd", choices=["seed", "show"])
    ap.add_argument("--instance-key", default="")
    args = ap.parse_args()
    from amigo.session_instance import instance_scope

    with instance_scope(args.instance_key or None):
        if args.cmd == "seed":
            res = seed_all()
        else:
            from database import get_db

            with get_db() as conn, conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    f"SELECT source_id, state->>'cve_ent' AS cve_ent, "
                    f"state->>'schedule_enabled' AS schedule_enabled, updated_at "
                    f"FROM {TABLE} ORDER BY source_id"
                )
                res = {r["source_id"]: {k: str(v) for k, v in r.items()} for r in cur.fetchall()}
                conn.commit()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def delete_state(source_id: Optional[str] = None) -> int:
    """Borra el estado de una fuente (o de todas) en la instancia de la sesión."""
    from database import get_db

    with get_db() as conn:
        with conn.cursor() as cur:
            _ensure(cur)
            if source_id:
                cur.execute(f"DELETE FROM {TABLE} WHERE source_id = %s", (source_id,))
            else:
                cur.execute(f"DELETE FROM {TABLE}")
            n = cur.rowcount
        conn.commit()
    return int(n or 0)


if __name__ == "__main__":
    raise SystemExit(_main())
