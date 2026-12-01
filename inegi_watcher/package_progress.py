"""Progreso de empaquetado (poll GET /package), por source_id/staging."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from inegi_watcher.download import staging_root

_PROGRESS_LOCK = threading.Lock()
# RNC clip/import puede superar 30 min; sin heartbeat reciente ⇒ huérfano.
_STALE_PACKAGING_SEC = 45 * 60


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def package_progress_path() -> Path:
    return staging_root() / "package_progress.json"


def write_package_progress(payload: Dict[str, Any]) -> Dict[str, Any]:
    root = staging_root()
    root.mkdir(parents=True, exist_ok=True)
    data = {
        **(payload or {}),
        "updated_at": _utc_now_iso(),
        "staging_root": str(root),
    }
    path = package_progress_path()
    tmp = path.with_suffix(".tmp")
    with _PROGRESS_LOCK:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    return data


def read_package_progress() -> Optional[Dict[str, Any]]:
    path = package_progress_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _parse_updated_at(raw: Any) -> Optional[datetime]:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s)
    except Exception:  # noqa: BLE001
        return None


def packaging_age_sec(progress: Optional[Dict[str, Any]] = None) -> Optional[float]:
    data = progress if progress is not None else read_package_progress()
    if not isinstance(data, dict):
        return None
    ts = _parse_updated_at(data.get("updated_at"))
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - ts).total_seconds())


def is_packaging_in_progress(
    progress: Optional[Dict[str, Any]] = None,
    *,
    stale_after_sec: int = _STALE_PACKAGING_SEC,
) -> bool:
    data = progress if progress is not None else read_package_progress()
    if not isinstance(data, dict):
        return False
    st = str(data.get("status") or "").strip().lower()
    if st not in ("packaging", "starting", "package_started"):
        return False
    age = packaging_age_sec(data)
    if age is None:
        return True
    return age < float(stale_after_sec)


def mark_stale_packaging_if_needed(
    *,
    stale_after_sec: int = _STALE_PACKAGING_SEC,
) -> Optional[Dict[str, Any]]:
    """Si quedó 'packaging' sin heartbeat, marca interrupted (p. ej. tras reinicio API)."""
    data = read_package_progress()
    if not isinstance(data, dict):
        return None
    st = str(data.get("status") or "").strip().lower()
    if st not in ("packaging", "starting", "package_started"):
        return data
    age = packaging_age_sec(data)
    if age is None or age < float(stale_after_sec):
        return data
    mins = int(age // 60)
    return write_package_progress(
        {
            **data,
            "status": "error",
            "phase": "interrupted",
            "percent": int(data.get("percent") or data.get("progress") or 0),
            "progress": int(data.get("percent") or data.get("progress") or 0),
            "message": (
                f"Empaquetado interrumpido (sin actividad ~{mins} min). "
                "Vuelva a Empaquetar; si ya existe el ZIP en packages/, puede Aplicar."
            ),
            "label": f"Interrumpido tras ~{mins} min sin progreso",
            "error_type": "PackageInterrupted",
            "result_ok": False,
        }
    )


def try_begin_packaging(*, source_id: str, message: str = "Empaquetado iniciado…") -> Dict[str, Any]:
    """
    Inicia un empaquetado en exclusividad.
    Si ya hay uno vivo → ok=False status=package_busy.
    """
    current = read_package_progress()
    if is_packaging_in_progress(current):
        age = packaging_age_sec(current) or 0
        return {
            "ok": False,
            "status": "package_busy",
            "message": (
                "Ya hay un empaquetado en curso "
                f"({current.get('phase') or 'packaging'}, "
                f"{current.get('percent') or current.get('progress') or '?'}%, "
                f"hace {int(age // 60)}m). Espere o refresque el panel; "
                "no lance otro Empaquetar (borra el staging del que corre)."
            ),
            "progress": current,
        }
    progress = write_package_progress(
        {
            "status": "packaging",
            "phase": "starting",
            "percent": 1,
            "progress": 1,
            "message": message,
            "label": message,
            "source_id": source_id,
        }
    )
    return {
        "ok": True,
        "status": "package_started",
        "async": True,
        "message": "Empaquetado en curso. Progreso en este panel.",
        "source_id": source_id,
        "progress": progress,
    }


def last_package_payload() -> Dict[str, Any]:
    from inegi_watcher.profile import load_profile

    mark_stale_packaging_if_needed()
    profile = load_profile()
    lp = profile.get("last_package") if isinstance(profile.get("last_package"), dict) else None
    return {
        "ok": True,
        "staging_root": str(staging_root()),
        "last_package": lp,
        "progress": read_package_progress(),
    }
