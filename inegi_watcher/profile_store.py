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
# strict (default): con instancia en la sesión, una BD que no responde es error; no se usa el JSON.
FALLBACK_ENV = "INEGI_WATCHER_PROFILE_FALLBACK"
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


def legacy_fallback_allowed() -> bool:
    """Escape de emergencia: ``legacy`` permite usar el JSON si la BD de la instancia no responde."""
    return (os.getenv(FALLBACK_ENV) or "strict").strip().lower() == "legacy"


class WatcherStoreUnavailable(RuntimeError):
    """La BD de la instancia no entregó el estado del watcher; no se sustituye por el JSON del repo."""

    code = "WATCHER_PROFILE_STORE_UNAVAILABLE"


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


def _entity_of(state: Dict[str, Any]) -> tuple[str, str]:
    """(cve_ent, slug) normalizados de un estado guardado; vacíos si el campo falta."""
    raw_ent = str((state or {}).get("cve_ent") or "").strip()
    ent = raw_ent.zfill(2)[-2:] if raw_ent else ""
    slug = str((state or {}).get("slug") or "").strip().lower()
    return ent, slug


def repair_instance_entity(
    connection_key: str, cve_ent: str, entidad_nombre: str = ""
) -> Dict[str, Any]:
    """
    Rellena ``cve_ent`` / ``slug`` vacíos con la entidad de la instancia (filas sembradas
    antes del split receta/estado). Idempotente y mínima:
    - solo escribe un campo si está vacío; ``last_*``, ``schedule_*`` y ``enabled`` no se tocan;
    - una fila con entidad (o slug) distinta a la de la instancia no se modifica: va en ``conflict``;
    - una fuente sin fila no se crea aquí (eso es ``seed_instance``): va en ``missing``.
    """
    from amigo.session_instance import instance_scope
    from inegi_watcher.profile import _invalidate_state
    from inegi_watcher.sources import list_source_ids
    from inegi_watcher.territory import _slugify_entidad

    # La entidad se valida antes de normalizar: un cve_ent vacío no debe volverse "00".
    raw_ent = str(cve_ent or "").strip()
    ent = raw_ent.zfill(2)[-2:]
    slug = _slugify_entidad(entidad_nombre or "")
    if not raw_ent or not raw_ent.isascii() or not raw_ent.isdigit() or not slug:
        raise ValueError(
            "repair_instance_entity: entidad inválida "
            f"(cve_ent={cve_ent!r}, entidad_nombre={entidad_nombre!r})"
        )
    repaired: list = []
    kept: list = []
    conflict: list = []
    missing: list = []
    with instance_scope(connection_key):
        for sid in list_source_ids():
            current = load_state(sid)
            if current is None:
                raise RuntimeError(
                    f"WATCHER_PROFILE_STORE no disponible en {connection_key}"
                )
            if not isinstance(current, dict):
                missing.append(sid)
                continue
            row_ent, row_slug = _entity_of(current)
            if row_ent and row_ent != ent:
                conflict.append({"source_id": sid, "field": "cve_ent", "value": row_ent})
                continue
            if row_slug and row_slug != slug:
                conflict.append({"source_id": sid, "field": "slug", "value": row_slug})
                continue
            if row_ent and row_slug:
                kept.append(sid)
                continue
            state = dict(current)
            filled: list = []
            if not row_ent:
                state["cve_ent"] = ent
                filled.append("cve_ent")
            if not row_slug:
                state["slug"] = slug
                filled.append("slug")
            if not save_state(sid, state):
                raise RuntimeError(f"WATCHER_PROFILE_STORE: no se reparó {sid}")
            _invalidate_state(sid)
            repaired.append({"source_id": sid, "filled": filled})
    return {
        "ok": True,
        "connection_key": connection_key,
        "cve_ent": ent,
        "slug": slug,
        "repaired": repaired,
        "kept": kept,
        "conflict": conflict,
        "missing": missing,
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
    ap.add_argument("cmd", choices=["seed", "show", "repair"])
    ap.add_argument("--instance-key", default="")
    ap.add_argument(
        "--cve-ent", default="", help="repair: entidad de la instancia (p. ej. 12)"
    )
    ap.add_argument(
        "--entidad-nombre",
        default="",
        help="repair: nombre oficial de la entidad; si se omite, se consulta a CORE",
    )
    args = ap.parse_args()
    from amigo.session_instance import instance_scope

    if args.cmd == "repair":
        ent = str(args.cve_ent or "").strip()
        if not ent and args.instance_key:
            from amigo.session_instance import ent_from_connection_key

            ent = ent_from_connection_key(args.instance_key)
        nombre = args.entidad_nombre
        if not nombre and ent:
            from amigo.core_repository import CoreRepository

            nombre = str((CoreRepository().get_entity(ent) or {}).get("nomgeo") or "")
        res = repair_instance_entity(args.instance_key, ent, nombre)
    else:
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
                    res = {
                        r["source_id"]: {k: str(v) for k, v in r.items()}
                        for r in cur.fetchall()
                    }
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
