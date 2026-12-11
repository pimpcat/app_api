"""«Correr todo» de la instancia: pipe completo de cada fuente habilitada, en serie.

El estado vive en disco (no en memoria): la API corre con varios workers y cualquiera
puede atender el GET de avance.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from inegi_watcher.context import context_thread, source_context
from inegi_watcher.pipeline import (
    _pipe_threads,
    pipeline_busy,
    read_pipeline_progress,
    run_full_pipeline,
)
from inegi_watcher.profile import load_profile
from inegi_watcher.sources import list_source_ids, normalize_source_id

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _elapsed_seconds(started_at: Optional[str], finished_at: Optional[str] = None) -> Optional[int]:
    if not started_at:
        return None
    try:
        t0 = datetime.fromisoformat(str(started_at).replace("Z", "+00:00"))
        t1 = (
            datetime.fromisoformat(str(finished_at).replace("Z", "+00:00"))
            if finished_at
            else datetime.now(timezone.utc)
        )
        if t0.tzinfo is None:
            t0 = t0.replace(tzinfo=timezone.utc)
        if t1.tzinfo is None:
            t1 = t1.replace(tzinfo=timezone.utc)
        return max(0, int((t1 - t0).total_seconds()))
    except Exception:  # noqa: BLE001
        return None


def _run_key() -> str:
    from amigo.session_instance import get_instance_key

    return get_instance_key() or "impl"


def _boot_id() -> str:
    """Cambia al reiniciar el contenedor; igual para todos sus workers."""
    try:
        return Path("/proc/1/stat").read_text().split()[21]
    except Exception:  # noqa: BLE001
        return ""


def _state_path(key: str) -> Path:
    from inegi_watcher.download import data_root

    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in key)
    return data_root() / "run_all" / f"{safe}.json"


def _save(state: Dict[str, Any]) -> None:
    path = _state_path(str(state.get("instance_key") or "impl"))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({**state, "updated_at": _now()}, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _load(key: str) -> Optional[Dict[str, Any]]:
    path = _state_path(key)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    if data.get("status") == "running" and data.get("boot_id") != _boot_id():
        data.update(status="interrupted", current=None, finished_at=data.get("updated_at"))
        try:
            _save(data)
        except Exception:  # noqa: BLE001
            logger.warning("run_all: no se pudo marcar interrumpido %s", key)
    return data


def run_all_current_source(key: Optional[str] = None) -> Optional[str]:
    """Fuente en curso del «Correr todo» de la instancia (visible desde cualquier worker)."""
    st = _load(key or _run_key())
    if st and st.get("status") == "running":
        return st.get("current") or None
    return None


def run_all_status() -> Dict[str, Any]:
    key = _run_key()
    st = _load(key)
    if not st:
        return {"ok": True, "status": "idle", "instance_key": key}
    out = {**st}
    if out.get("status") == "running":
        out["elapsed_seconds"] = _elapsed_seconds(out.get("started_at"))
        out["current_elapsed_seconds"] = _elapsed_seconds(out.get("current_started_at"))
    elif out.get("elapsed_seconds") is None:
        out["elapsed_seconds"] = _elapsed_seconds(out.get("started_at"), out.get("finished_at"))
    return {"ok": True, **out}


def start_run_all(
    *,
    user: Optional[Dict[str, Any]] = None,
    source_ids: Optional[List[str]] = None,
    only_if_new: bool = True,
) -> Dict[str, Any]:
    from inegi_watcher.territory import default_watcher_cve_ent

    key = _run_key()
    cve_ent = default_watcher_cve_ent()
    wanted = [normalize_source_id(s) for s in (source_ids or list_source_ids())]
    with _LOCK:
        cur = _load(key)
        if cur and cur.get("status") == "running":
            return {"ok": True, **cur, "status": "run_all_in_progress"}
        sids = []
        for sid in wanted:
            with source_context(sid):
                if load_profile(sid).get("enabled"):
                    sids.append(sid)
        state: Dict[str, Any] = {
            "status": "running",
            "instance_key": key,
            "boot_id": _boot_id(),
            "cve_ent": cve_ent,
            "only_if_new": bool(only_if_new),
            "started_at": _now(),
            "finished_at": None,
            "total": len(sids),
            "done": 0,
            "current": None,
            "results": [],
        }
        _save(state)

    def _worker() -> None:
        for sid in sids:
            started = _now()
            state.update(current=sid, current_started_at=started)
            _save(state)
            try:
                if pipeline_busy(sid):
                    ok, status, msg = False, "pipeline_busy", "Pipe de la fuente ya en curso"
                else:
                    with source_context(sid):
                        res = run_full_pipeline(
                            force_download=False,
                            force_package=True,
                            accept_latest=True,
                            deliver=True,
                            cleanup=None,
                            only_if_new=bool(only_if_new),
                            background=True,
                            user=user,
                            trigger="run_all",
                        ) or {}
                        t = _pipe_threads.get(sid)
                        if t is not None:
                            t.join()
                        progress = read_pipeline_progress() or {}
                    status = str(progress.get("status") or res.get("status") or "unknown")
                    ok = status != "error" and res.get("status") != "pipeline_in_progress"
                    msg = str(progress.get("label") or res.get("message") or "")[:300]
            except Exception as exc:  # noqa: BLE001
                logger.exception("run_all %s source=%s", key, sid)
                ok, status, msg = False, "error", str(exc)[:300]
            finished = _now()
            state["results"].append(
                {
                    "source_id": sid,
                    "ok": ok,
                    "status": status,
                    "message": msg,
                    "started_at": started,
                    "finished_at": finished,
                    "elapsed_seconds": _elapsed_seconds(started, finished),
                }
            )
            state["done"] += 1
            state["elapsed_seconds"] = _elapsed_seconds(state.get("started_at"), finished)
            _save(state)
        finished_at = _now()
        state.update(
            current=None,
            status="finished",
            finished_at=finished_at,
            elapsed_seconds=_elapsed_seconds(state.get("started_at"), finished_at),
            failed=[r["source_id"] for r in state["results"] if not r["ok"]],
        )
        _save(state)

    context_thread(_worker, name=f"inegi-watcher-run-all-{key}").start()
    return {"ok": True, **state, "status": "run_all_started"}
