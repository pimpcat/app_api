"""Historial de ejecuciones del watcher (dry-run / pipe / error) por fuente."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from inegi_watcher.context import get_source_id
from inegi_watcher.download import staging_root

_KEEP = 40


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_history_dir(source_id: Optional[str] = None) -> Path:
    return staging_root(source_id) / "run_history"


def _index_path(source_id: Optional[str] = None) -> Path:
    return run_history_dir(source_id) / "index.json"


def _run_path(run_id: str, source_id: Optional[str] = None) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (run_id or "run"))
    return run_history_dir(source_id) / f"{safe}.json"


def _instance_key() -> str:
    try:
        from amigo.session_instance import get_instance_key

        return get_instance_key() or "impl"
    except Exception:  # noqa: BLE001
        return "impl"


def _wanted_instance(instance_key: Optional[str]) -> str:
    """Instancia a mostrar: la pedida o la de la sesión; sin sesión, la impl."""
    if instance_key is None:
        return _instance_key()
    return str(instance_key or "").strip() or "impl"


def _record_instance(record: Dict[str, Any]) -> str:
    """Instancia de un registro; los legacy (sin campo) se consideran de la impl."""
    return str((record or {}).get("instance_key") or "impl").strip() or "impl"


def append_run(
    entry: Dict[str, Any],
    *,
    source_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Guarda un run completo + actualiza índice (más reciente primero)."""
    sid = source_id or get_source_id()
    run_id = str(entry.get("run_id") or "").strip() or (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    )
    finished = str(entry.get("finished_at") or entry.get("ran_at") or _utc_now_iso())
    record = {
        **dict(entry or {}),
        "run_id": run_id,
        "source_id": sid,
        "finished_at": finished,
        "saved_at": _utc_now_iso(),
        "instance_key": _instance_key(),
    }
    root = run_history_dir(sid)
    root.mkdir(parents=True, exist_ok=True)
    path = _run_path(run_id, sid)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    record["path"] = str(path)

    index = _load_index(sid)
    index = [x for x in index if str(x.get("run_id") or "") != run_id]
    index.insert(
        0,
        {
            "run_id": run_id,
            "finished_at": finished,
            "status": record.get("status"),
            "ok": record.get("ok"),
            "trigger": record.get("trigger"),
            "pipeline_kind": record.get("pipeline_kind"),
            "instance_key": record.get("instance_key"),
            "upc": record.get("upc") or record.get("corte") or record.get("data_year"),
            "message": (str(record.get("message") or "")[:180] or None),
            "steps_count": len(record.get("steps") or [])
            if isinstance(record.get("steps"), list)
            else None,
            "path": str(path),
        },
    )
    # Podar
    drop = index[_KEEP:]
    index = index[:_KEEP]
    _index_path(sid).write_text(
        json.dumps({"source_id": sid, "runs": index, "updated_at": _utc_now_iso()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    for old in drop:
        try:
            p = Path(str(old.get("path") or ""))
            if p.is_file() and p.parent == root:
                p.unlink(missing_ok=True)
        except OSError:
            pass
    return record


def _load_index(source_id: Optional[str] = None) -> List[Dict[str, Any]]:
    path = _index_path(source_id)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        runs = data.get("runs") if isinstance(data, dict) else data
        return [x for x in (runs or []) if isinstance(x, dict)]
    except Exception:  # noqa: BLE001
        return []


def list_runs(
    *,
    source_id: Optional[str] = None,
    limit: int = 20,
    instance_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Corridas de la fuente en la instancia pedida (por defecto, la de la sesión)."""
    sid = source_id or get_source_id()
    wanted = _wanted_instance(instance_key)
    runs = [x for x in _load_index(sid) if _record_instance(x) == wanted]
    lim = max(1, min(int(limit or 20), _KEEP))
    return {
        "ok": True,
        "source_id": sid,
        "instance_key": wanted,
        "count": len(runs[:lim]),
        "total": len(runs),
        "runs": runs[:lim],
    }


def get_run(
    run_id: str,
    *,
    source_id: Optional[str] = None,
    instance_key: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Detalle de una corrida, solo si pertenece a la instancia pedida (sesión por defecto)."""
    sid = source_id or get_source_id()
    rid = (run_id or "").strip()
    if not rid:
        return None
    wanted = _wanted_instance(instance_key)
    path = _run_path(rid, sid)
    if not path.is_file():
        # buscar en índice por path
        for item in _load_index(sid):
            if str(item.get("run_id") or "") == rid:
                alt = Path(str(item.get("path") or ""))
                if alt.is_file():
                    path = alt
                    break
        else:
            return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    if _record_instance(data) != wanted:
        return None
    return data
