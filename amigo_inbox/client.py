"""Cliente REST mínimo hacia Supabase (bandeja). No toca AMIGO operativo."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

_JOB_NOTE_RE = re.compile(r"^\[job:([^\]]+)\]\s*", re.MULTILINE)


def env_bool(name: str, default: bool = False) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def inbox_health_enabled() -> bool:
    return env_bool("AMIGO_INBOX_HEALTH_ENABLED", False)


def supabase_remote_active() -> bool:
    """
    Opt-in al consumo REST/Storage de Supabase.

    Default False: el flujo operativo es Vigilancia INEGI → paquete local →
    Data Refresh. Evita que Studio bandeja espere ~12s a PostgREST al montar.
    Active con AMIGO_INBOX_SUPABASE_ACTIVE=true solo si aún usa drop remoto.
    """
    return env_bool("AMIGO_INBOX_SUPABASE_ACTIVE", False)


def supabase_url() -> str:
    raw = (os.getenv("AMIGO_INBOX_SUPABASE_URL") or "").strip().rstrip("/")
    # Tolerar pegar …/rest/v1 por error en el .env
    lower = raw.lower()
    marker = "/rest/v1"
    if marker in lower:
        raw = raw[: lower.index(marker)].rstrip("/")
    return raw


def supabase_key() -> str:
    return (
        (os.getenv("AMIGO_INBOX_SUPABASE_SERVICE_KEY") or "").strip()
        or (os.getenv("AMIGO_INBOX_SUPABASE_ANON_KEY") or "").strip()
    )


def inbox_bucket() -> str:
    return (os.getenv("AMIGO_INBOX_BUCKET") or "amigo-inbox").strip() or "amigo-inbox"


def supabase_host() -> str:
    base = supabase_url()
    return base.replace("https://", "").replace("http://", "").split("/")[0] if base else ""


def config_status() -> Dict[str, Any]:
    """Estado de configuración sin secretos."""
    base = supabase_url()
    key = supabase_key()
    enabled = inbox_health_enabled()
    remote = supabase_remote_active()
    return {
        "enabled": enabled,
        "configured": bool(base and key),
        "supabase_active": remote,
        "mode": "supabase" if remote and base and key else "local",
        "supabase_host": supabase_host() if base else None,
        "bucket": inbox_bucket(),
        "has_url": bool(base),
        "has_key": bool(key),
        "worker_enabled": worker_enabled() and remote,
        "env_auto_mode": env_auto_mode(),
        "auto_cve_ent_configured": bool(auto_cve_ent()),
    }


def fetch_packages(*, limit: int = 50) -> Tuple[Optional[List[Dict[str, Any]]], Optional[Dict[str, Any]]]:
    """
    Lista filas de amigo_inbox_packages.
    Returns (rows, error_dict). error_dict tiene ok=False + error/detail.
    """
    if not supabase_remote_active():
        return [], None
    base = supabase_url()
    key = supabase_key()
    if not base or not key:
        return None, {
            "ok": False,
            "error": "missing_config",
            "hint": "Configure AMIGO_INBOX_SUPABASE_URL y AMIGO_INBOX_SUPABASE_SERVICE_KEY.",
        }
    lim = max(1, min(int(limit or 50), 200))
    qs = urllib.parse.urlencode(
        {
            "select": (
                "package_id,status,storage_prefix,amigo_keys,uploaded_at,"
                "validated_at,applied_at,notes,created_by,error_message,manifest"
            ),
            "order": "uploaded_at.desc",
            "limit": str(lim),
        }
    )
    url = f"{base}/rest/v1/amigo_inbox_packages?{qs}"
    req = urllib.request.Request(
        url,
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "User-Agent": "GroSIG/2.0 (amigo-inbox)",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read().decode("utf-8")
            rows = json.loads(raw) if raw else []
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8")[:400]
        except Exception:  # noqa: BLE001
            pass
        return None, {
            "ok": False,
            "error": f"http_{exc.code}",
            "detail": body or str(exc.reason),
        }
    except Exception as exc:  # noqa: BLE001
        return None, {
            "ok": False,
            "error": "request_failed",
            "detail": str(exc).split("\n", 1)[0][:240],
        }
    if not isinstance(rows, list):
        return None, {"ok": False, "error": "unexpected_payload"}
    out: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = dict(row)
        item["last_job_id"] = job_id_from_notes(item.get("notes"))
        out.append(item)
    return out, None


def _auth_headers(*, accept: str = "application/json") -> Dict[str, str]:
    key = supabase_key()
    return {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Accept": accept,
        "User-Agent": "GroSIG/2.0 (amigo-inbox)",
    }


def fetch_package(
    package_id: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Una fila de amigo_inbox_packages por package_id."""
    base = supabase_url()
    key = supabase_key()
    pid = (package_id or "").strip()
    if not base or not key:
        return None, {
            "ok": False,
            "error": "missing_config",
            "hint": "Configure AMIGO_INBOX_SUPABASE_URL y AMIGO_INBOX_SUPABASE_SERVICE_KEY.",
        }
    if not pid:
        return None, {"ok": False, "error": "missing_package_id"}
    qs = urllib.parse.urlencode(
        {
            "select": (
                "package_id,status,storage_prefix,amigo_keys,uploaded_at,"
                "validated_at,applied_at,notes,created_by,manifest,error_message"
            ),
            "package_id": f"eq.{pid}",
            "limit": "1",
        }
    )
    url = f"{base}/rest/v1/amigo_inbox_packages?{qs}"
    req = urllib.request.Request(url, headers=_auth_headers(), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read().decode("utf-8")
            rows = json.loads(raw) if raw else []
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8")[:400]
        except Exception:  # noqa: BLE001
            pass
        return None, {
            "ok": False,
            "error": f"http_{exc.code}",
            "detail": body or str(exc.reason),
        }
    except Exception as exc:  # noqa: BLE001
        return None, {
            "ok": False,
            "error": "request_failed",
            "detail": str(exc).split("\n", 1)[0][:240],
        }
    if not isinstance(rows, list) or not rows:
        return None, {"ok": False, "error": "package_not_found", "package_id": pid}
    row = rows[0]
    if isinstance(row, dict):
        row = dict(row)
        row["last_job_id"] = job_id_from_notes(row.get("notes"))
    return row, None


def patch_package(
    package_id: str,
    fields: Dict[str, Any],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Actualiza columnas de amigo_inbox_packages (service_role)."""
    base = supabase_url()
    key = supabase_key()
    pid = (package_id or "").strip()
    if not base or not key:
        return None, {"ok": False, "error": "missing_config"}
    if not pid:
        return None, {"ok": False, "error": "missing_package_id"}
    allowed = {
        "status",
        "notes",
        "error_message",
        "validated_at",
        "applied_at",
        "amigo_keys",
        "manifest",
    }
    payload = {k: v for k, v in (fields or {}).items() if k in allowed}
    if not payload:
        return None, {"ok": False, "error": "empty_patch"}
    qs = urllib.parse.urlencode({"package_id": f"eq.{pid}"})
    url = f"{base}/rest/v1/amigo_inbox_packages?{qs}"
    body = json.dumps(payload).encode("utf-8")
    headers = _auth_headers()
    headers["Content-Type"] = "application/json"
    headers["Prefer"] = "return=representation"
    req = urllib.request.Request(url, data=body, headers=headers, method="PATCH")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            rows = json.loads(raw) if raw else []
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8")[:400]
        except Exception:  # noqa: BLE001
            pass
        return None, {
            "ok": False,
            "error": f"http_{exc.code}",
            "detail": err_body or str(exc.reason),
        }
    except Exception as exc:  # noqa: BLE001
        return None, {
            "ok": False,
            "error": "request_failed",
            "detail": str(exc).split("\n", 1)[0][:240],
        }
    row = rows[0] if isinstance(rows, list) and rows else None
    if isinstance(row, dict):
        row = dict(row)
        row["last_job_id"] = job_id_from_notes(row.get("notes"))
    return row, None


def download_storage_object(
    object_path: str,
    *,
    timeout: int = 300,
) -> Tuple[Optional[bytes], Optional[Dict[str, Any]]]:
    """Descarga un objeto del bucket de bandeja (ruta relativa al bucket)."""
    base = supabase_url()
    key = supabase_key()
    bucket = inbox_bucket()
    path = (object_path or "").strip().lstrip("/")
    if not base or not key:
        return None, {"ok": False, "error": "missing_config"}
    if not path:
        return None, {"ok": False, "error": "missing_path"}
    # storage/v1/object/{bucket}/{path}
    encoded = "/".join(urllib.parse.quote(p, safe="") for p in path.split("/"))
    url = f"{base}/storage/v1/object/{urllib.parse.quote(bucket, safe='')}/{encoded}"
    req = urllib.request.Request(
        url,
        headers=_auth_headers(accept="*/*"),
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=max(30, int(timeout or 300))) as resp:
            data = resp.read()
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8")[:400]
        except Exception:  # noqa: BLE001
            pass
        return None, {
            "ok": False,
            "error": f"storage_http_{exc.code}",
            "detail": err_body or str(exc.reason),
            "path": path,
        }
    except Exception as exc:  # noqa: BLE001
        return None, {
            "ok": False,
            "error": "storage_download_failed",
            "detail": str(exc).split("\n", 1)[0][:240],
            "path": path,
        }
    if not data:
        return None, {"ok": False, "error": "empty_object", "path": path}
    return data, None


def job_id_from_notes(notes: Any) -> Optional[str]:
    text = str(notes or "")
    m = _JOB_NOTE_RE.search(text)
    return m.group(1).strip() if m else None


def notes_with_job_id(notes: Any, job_id: str) -> str:
    base = _JOB_NOTE_RE.sub("", str(notes or "")).strip()
    jid = (job_id or "").strip()
    if not jid:
        return base
    return f"[job:{jid}]\n{base}".strip()


def worker_enabled() -> bool:
    return env_bool("AMIGO_INBOX_WORKER_ENABLED", False)


def env_auto_mode() -> str:
    raw = (os.getenv("AMIGO_INBOX_AUTO_MODE") or "off").strip().lower()
    if raw not in ("off", "prepare", "apply"):
        return "off"
    return raw


def auto_cve_ent() -> str:
    return (os.getenv("AMIGO_INBOX_AUTO_CVE_ENT") or "").strip()


def default_settings() -> Dict[str, Any]:
    return {
        "id": 1,
        "auto_mode": env_auto_mode(),
        "poll_seconds": 60,
        "drop_prefix": "inbox/drop",
        "updated_at": None,
        "updated_by": None,
        "source": "env",
        "worker_enabled": worker_enabled(),
        "auto_cve_ent_configured": bool(auto_cve_ent()),
    }


def fetch_settings() -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Lee amigo_inbox_settings (id=1). Si falta tabla/fila, usa defaults env."""
    defaults = default_settings()
    if not supabase_remote_active():
        local = dict(defaults)
        local["source"] = "local"
        local["supabase_active"] = False
        return local, None
    base = supabase_url()
    key = supabase_key()
    if not base or not key:
        return defaults, {
            "ok": False,
            "error": "missing_config",
            "hint": "Configure AMIGO_INBOX_SUPABASE_URL y AMIGO_INBOX_SUPABASE_SERVICE_KEY.",
        }
    qs = urllib.parse.urlencode(
        {
            "select": "id,auto_mode,poll_seconds,drop_prefix,updated_at,updated_by",
            "id": "eq.1",
            "limit": "1",
        }
    )
    url = f"{base}/rest/v1/amigo_inbox_settings?{qs}"
    req = urllib.request.Request(url, headers=_auth_headers(), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read().decode("utf-8")
            rows = json.loads(raw) if raw else []
    except urllib.error.HTTPError as exc:
        # 404 / PGRST205 tabla inexistente → defaults
        return defaults, None if exc.code in (404, 406) else {
            "ok": False,
            "error": f"http_{exc.code}",
            "detail": _read_http_body(exc),
        }
    except Exception as exc:  # noqa: BLE001
        return defaults, {
            "ok": False,
            "error": "request_failed",
            "detail": str(exc).split("\n", 1)[0][:240],
        }
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return defaults, None
    row = dict(rows[0])
    mode = str(row.get("auto_mode") or "off").strip().lower()
    if mode not in ("off", "prepare", "apply"):
        mode = "off"
    try:
        poll = int(row.get("poll_seconds") or 60)
    except (TypeError, ValueError):
        poll = 60
    poll = max(15, min(poll, 3600))
    prefix = str(row.get("drop_prefix") or "inbox/drop").strip().strip("/") or "inbox/drop"
    return {
        "id": 1,
        "auto_mode": mode,
        "poll_seconds": poll,
        "drop_prefix": prefix,
        "updated_at": row.get("updated_at"),
        "updated_by": row.get("updated_by"),
        "source": "supabase",
        "worker_enabled": worker_enabled(),
        "auto_cve_ent_configured": bool(auto_cve_ent()),
    }, None


def patch_settings(
    fields: Dict[str, Any],
    *,
    updated_by: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Upsert fila única de settings."""
    base = supabase_url()
    key = supabase_key()
    if not base or not key:
        return None, {"ok": False, "error": "missing_config"}
    payload: Dict[str, Any] = {"id": 1}
    if "auto_mode" in fields and fields["auto_mode"] is not None:
        mode = str(fields["auto_mode"]).strip().lower()
        if mode not in ("off", "prepare", "apply"):
            return None, {"ok": False, "error": "invalid_auto_mode"}
        payload["auto_mode"] = mode
    if "poll_seconds" in fields and fields["poll_seconds"] is not None:
        try:
            poll = int(fields["poll_seconds"])
        except (TypeError, ValueError):
            return None, {"ok": False, "error": "invalid_poll_seconds"}
        payload["poll_seconds"] = max(15, min(poll, 3600))
    if "drop_prefix" in fields and fields["drop_prefix"] is not None:
        prefix = str(fields["drop_prefix"]).strip().strip("/")
        if not prefix:
            return None, {"ok": False, "error": "invalid_drop_prefix"}
        payload["drop_prefix"] = prefix
    if updated_by:
        payload["updated_by"] = str(updated_by)[:120]
    payload["updated_at"] = datetime_utc_iso()
    body = json.dumps(payload).encode("utf-8")
    headers = _auth_headers()
    headers["Content-Type"] = "application/json"
    headers["Prefer"] = "resolution=merge-duplicates,return=representation"
    url = f"{base}/rest/v1/amigo_inbox_settings"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            rows = json.loads(raw) if raw else []
    except urllib.error.HTTPError as exc:
        return None, {
            "ok": False,
            "error": f"http_{exc.code}",
            "detail": _read_http_body(exc),
        }
    except Exception as exc:  # noqa: BLE001
        return None, {
            "ok": False,
            "error": "request_failed",
            "detail": str(exc).split("\n", 1)[0][:240],
        }
    row = rows[0] if isinstance(rows, list) and rows else payload
    out = dict(row) if isinstance(row, dict) else dict(payload)
    out["source"] = "supabase"
    out["worker_enabled"] = worker_enabled()
    out["auto_cve_ent_configured"] = bool(auto_cve_ent())
    return out, None


def datetime_utc_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _read_http_body(exc: urllib.error.HTTPError) -> str:
    try:
        return exc.read().decode("utf-8")[:400]
    except Exception:  # noqa: BLE001
        return str(exc.reason)


def insert_package(fields: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Inserta (o upsert por package_id) una fila de paquete."""
    base = supabase_url()
    key = supabase_key()
    if not base or not key:
        return None, {"ok": False, "error": "missing_config"}
    allowed = {
        "package_id",
        "storage_prefix",
        "status",
        "amigo_keys",
        "notes",
        "created_by",
        "manifest",
        "validated_at",
        "error_message",
    }
    payload = {k: v for k, v in (fields or {}).items() if k in allowed}
    if not payload.get("package_id") or not payload.get("storage_prefix"):
        return None, {"ok": False, "error": "missing_package_fields"}
    body = json.dumps(payload).encode("utf-8")
    headers = _auth_headers()
    headers["Content-Type"] = "application/json"
    headers["Prefer"] = "resolution=merge-duplicates,return=representation"
    url = f"{base}/rest/v1/amigo_inbox_packages?on_conflict=package_id"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            rows = json.loads(raw) if raw else []
    except urllib.error.HTTPError as exc:
        return None, {
            "ok": False,
            "error": f"http_{exc.code}",
            "detail": _read_http_body(exc),
        }
    except Exception as exc:  # noqa: BLE001
        return None, {
            "ok": False,
            "error": "request_failed",
            "detail": str(exc).split("\n", 1)[0][:240],
        }
    row = rows[0] if isinstance(rows, list) and rows else None
    if isinstance(row, dict):
        row = dict(row)
        row["last_job_id"] = job_id_from_notes(row.get("notes"))
    return row, None


def list_storage_prefix(
    prefix: str,
    *,
    limit: int = 100,
) -> Tuple[Optional[List[Dict[str, Any]]], Optional[Dict[str, Any]]]:
    """Lista objetos bajo un prefijo del bucket (Storage list API)."""
    base = supabase_url()
    key = supabase_key()
    bucket = inbox_bucket()
    pref = (prefix or "").strip().strip("/")
    if not base or not key:
        return None, {"ok": False, "error": "missing_config"}
    url = (
        f"{base}/storage/v1/object/list/"
        f"{urllib.parse.quote(bucket, safe='')}"
    )
    payload = {
        "prefix": f"{pref}/" if pref else "",
        "limit": max(1, min(int(limit or 100), 200)),
        "offset": 0,
        "sortBy": {"column": "name", "order": "asc"},
    }
    body = json.dumps(payload).encode("utf-8")
    headers = _auth_headers()
    headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            rows = json.loads(raw) if raw else []
    except urllib.error.HTTPError as exc:
        return None, {
            "ok": False,
            "error": f"storage_list_http_{exc.code}",
            "detail": _read_http_body(exc),
        }
    except Exception as exc:  # noqa: BLE001
        return None, {
            "ok": False,
            "error": "storage_list_failed",
            "detail": str(exc).split("\n", 1)[0][:240],
        }
    if not isinstance(rows, list):
        return None, {"ok": False, "error": "unexpected_list_payload"}
    out: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name or name.endswith("/"):
            continue
        # list con prefix inbox/drop/ suele devolver solo el nombre relativo
        rel = name
        full = f"{pref}/{rel}" if pref and not rel.startswith(pref + "/") else rel
        item = dict(row)
        item["name"] = rel
        item["path"] = full.lstrip("/")
        out.append(item)
    return out, None


def upload_storage_object(
    object_path: str,
    content: bytes,
    *,
    content_type: str = "application/octet-stream",
    upsert: bool = True,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Sube bytes a Storage (ruta relativa al bucket)."""
    base = supabase_url()
    key = supabase_key()
    bucket = inbox_bucket()
    path = (object_path or "").strip().lstrip("/")
    if not base or not key:
        return False, {"ok": False, "error": "missing_config"}
    if not path or content is None:
        return False, {"ok": False, "error": "missing_path_or_content"}
    encoded = "/".join(urllib.parse.quote(p, safe="") for p in path.split("/"))
    url = f"{base}/storage/v1/object/{urllib.parse.quote(bucket, safe='')}/{encoded}"
    headers = _auth_headers(accept="application/json")
    headers["Content-Type"] = content_type
    if upsert:
        headers["x-upsert"] = "true"
    req = urllib.request.Request(url, data=content, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        # Algunos proyectos usan PUT para upsert
        if exc.code in (400, 409) and upsert:
            try:
                req2 = urllib.request.Request(
                    url, data=content, headers=headers, method="PUT"
                )
                with urllib.request.urlopen(req2, timeout=600) as resp2:
                    resp2.read()
                return True, None
            except Exception as exc2:  # noqa: BLE001
                return False, {
                    "ok": False,
                    "error": "storage_upload_failed",
                    "detail": str(exc2).split("\n", 1)[0][:240],
                    "path": path,
                }
        return False, {
            "ok": False,
            "error": f"storage_upload_http_{exc.code}",
            "detail": _read_http_body(exc),
            "path": path,
        }
    except Exception as exc:  # noqa: BLE001
        return False, {
            "ok": False,
            "error": "storage_upload_failed",
            "detail": str(exc).split("\n", 1)[0][:240],
            "path": path,
        }
    return True, None


def delete_storage_object(object_path: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Borra un objeto del bucket."""
    base = supabase_url()
    key = supabase_key()
    bucket = inbox_bucket()
    path = (object_path or "").strip().lstrip("/")
    if not base or not key:
        return False, {"ok": False, "error": "missing_config"}
    if not path:
        return False, {"ok": False, "error": "missing_path"}
    url = f"{base}/storage/v1/object/{urllib.parse.quote(bucket, safe='')}"
    body = json.dumps({"prefixes": [path]}).encode("utf-8")
    headers = _auth_headers()
    headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method="DELETE")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        return False, {
            "ok": False,
            "error": f"storage_delete_http_{exc.code}",
            "detail": _read_http_body(exc),
            "path": path,
        }
    except Exception as exc:  # noqa: BLE001
        return False, {
            "ok": False,
            "error": "storage_delete_failed",
            "detail": str(exc).split("\n", 1)[0][:240],
            "path": path,
        }
    return True, None


def move_storage_object(
    src_path: str,
    dest_path: str,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Copia contenido src→dest y borra src (move lógico)."""
    data, err = download_storage_object(src_path, timeout=600)
    if err or data is None:
        return False, err or {"ok": False, "error": "download_failed"}
    ok, up_err = upload_storage_object(dest_path, data, upsert=True)
    if not ok:
        return False, up_err
    del_ok, del_err = delete_storage_object(src_path)
    if not del_ok:
        # Destino ya quedó; reportar warning pero considerar move parcial OK
        return True, {
            "ok": True,
            "warning": "copied_but_source_not_deleted",
            "detail": (del_err or {}).get("detail") or (del_err or {}).get("error"),
        }
    return True, None
