"""Control de Martin: restart estructural, health y aplicación post-reconcile."""

from __future__ import annotations

import http.client
import logging
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

from amigo.martin.martin_runtime import martin_catalog_url, martin_thematic_base_url
from amigo.martin.settings import publication_mode, yaml_basemap_output_path, yaml_output_path

logger = logging.getLogger("amigo.martin.control")

DEFAULT_HEALTH_TIMEOUT_S = float(os.getenv("MARTIN_HEALTH_TIMEOUT_S", "90") or "90")
DEFAULT_HEALTH_INTERVAL_S = float(os.getenv("MARTIN_HEALTH_INTERVAL_S", "2") or "2")


class _UnixHTTPConnection(http.client.HTTPConnection):
    """HTTP sobre docker.sock (sin CLI docker en api_backend)."""

    def __init__(self, socket_path: str, timeout: float = 60) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


def auto_restart_enabled() -> bool:
    raw = (os.getenv("MARTIN_AUTO_RESTART") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _docker_socket_path() -> str:
    return (os.getenv("MARTIN_DOCKER_SOCKET") or "/var/run/docker.sock").strip() or "/var/run/docker.sock"


def _martin_container_name(service: str) -> str:
    if service == "martin_basemap":
        return (os.getenv("MARTIN_BASEMAP_CONTAINER") or "martin_basemap").strip() or "martin_basemap"
    return (os.getenv("MARTIN_THEMATIC_CONTAINER") or "martin_thematic").strip() or "martin_thematic"


def _compose_project_root() -> Path:
    for candidate in (Path("/stack"), Path(__file__).resolve().parents[3]):
        if (candidate / "docker-compose.yml").is_file():
            return candidate
    return Path.cwd()


def _restart_via_docker_engine(container: str) -> Dict[str, Any]:
    sock_path = _docker_socket_path()
    if not Path(sock_path).exists():
        return {
            "ok": False,
            "skipped": True,
            "method": "engine-api",
            "container": container,
            "reason": "docker_socket_missing",
        }
    conn: Optional[_UnixHTTPConnection] = None
    try:
        conn = _UnixHTTPConnection(sock_path, timeout=90)
        conn.request("POST", f"/v1.41/containers/{container}/restart?t=20")
        resp = conn.getresponse()
        body = (resp.read() or b"").decode("utf-8", errors="replace")[:400]
        ok = resp.status in (200, 204)
        return {
            "ok": ok,
            "skipped": False,
            "method": "engine-api",
            "container": container,
            "http_status": resp.status,
            "body": body,
        }
    except (OSError, TimeoutError, http.client.HTTPException) as exc:
        logger.warning("docker engine restart %s: %s", container, exc)
        return {
            "ok": False,
            "skipped": False,
            "method": "engine-api",
            "container": container,
            "error": str(exc)[:200],
        }
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


def _restart_via_compose(service: str) -> Dict[str, Any]:
    root = _compose_project_root()
    cmd = ["docker", "compose", "restart", service]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("compose restart %s failed: %s", service, exc)
        return {
            "ok": False,
            "skipped": True,
            "method": "compose",
            "service": service,
            "error": str(exc)[:200],
        }
    return {
        "ok": proc.returncode == 0,
        "skipped": False,
        "method": "compose",
        "service": service,
        "returncode": proc.returncode,
        "stdout": (proc.stdout or "")[-500:],
        "stderr": (proc.stderr or "")[-500:],
    }


def restart_martin_service(service: str = "martin_thematic") -> Dict[str, Any]:
    """
    Reinicia Martin si MARTIN_AUTO_RESTART=true.
    Preferencia: Docker Engine API (docker.sock) — api_backend no tiene CLI compose.
    """
    if not auto_restart_enabled():
        return {
            "ok": False,
            "skipped": True,
            "service": service,
            "reason": "MARTIN_AUTO_RESTART disabled",
        }
    container = _martin_container_name(service)
    engine = _restart_via_docker_engine(container)
    if engine.get("ok"):
        engine["service"] = service
        return engine
    compose = _restart_via_compose(service)
    if compose.get("ok"):
        return compose
    if engine.get("skipped") and compose.get("skipped"):
        return {
            "ok": False,
            "skipped": True,
            "service": service,
            "reason": engine.get("reason") or compose.get("error") or "no docker access",
            "engine": engine,
            "compose": compose,
        }
    merged = dict(engine)
    merged["service"] = service
    merged["compose"] = compose
    return merged


def wait_martin_health(
    *,
    catalog_url: Optional[str] = None,
    timeout_s: Optional[float] = None,
    require_tiles: bool = True,
) -> Dict[str, Any]:
    url = (catalog_url or martin_catalog_url()).strip()
    timeout = DEFAULT_HEALTH_TIMEOUT_S if timeout_s is None else float(timeout_s)
    started = time.monotonic()
    attempts = 0
    last_error = ""

    while time.monotonic() - started < timeout:
        attempts += 1
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "GroSIG/martin-control"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = resp.read().decode("utf-8", errors="replace")
            if require_tiles and '"tiles"' not in body and '"c_' not in body:
                last_error = "catalog_without_thematic_sources"
            else:
                waited_ms = int((time.monotonic() - started) * 1000)
                return {
                    "ok": True,
                    "catalog_url": url,
                    "waited_ms": waited_ms,
                    "attempts": attempts,
                }
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)[:200]
        time.sleep(DEFAULT_HEALTH_INTERVAL_S)

    return {
        "ok": False,
        "catalog_url": url,
        "waited_ms": int((time.monotonic() - started) * 1000),
        "attempts": attempts,
        "error": last_error or "timeout",
    }


def apply_structural_restart(meta: Dict[str, Any]) -> Dict[str, Any]:
    """
    Tras regenerate: reinicia martin_thematic si cambió firma estructural.
    martin_basemap no participa en reconcile (YAML estático).
    """
    result: Dict[str, Any] = {"thematic": None, "basemap": None, "health": None}
    if meta.get("needs_martin_thematic_restart"):
        result["thematic"] = restart_martin_service("martin_thematic")
        if result["thematic"].get("ok"):
            # Corto: si el YAML está mal, Martin crashea al instante; 90s de poll no ayuda.
            result["health"] = wait_martin_health(timeout_s=12)
    if meta.get("needs_martin_basemap_restart"):
        result["basemap"] = restart_martin_service("martin_basemap")
    return result


def reconcile_martin_after_provision() -> Dict[str, Any]:
    """
    Hook provisioning: regen YAML (impl + CORE + AMIGO-NN federadas) y restart si cambió estructura.
    """
    from amigo.martin.publisher import regenerate_martin_config

    try:
        meta = regenerate_martin_config(apply_grants=True)
    except Exception as exc:
        return {"ok": False, "status": "MARTIN_CONFIG_ERROR", "error": str(exc)[:300]}

    restart_info = None
    if meta.get("needs_martin_thematic_restart") and auto_restart_enabled():
        restart_info = apply_structural_restart(meta)

    status = "ALREADY_RECONCILED" if meta.get("noop") else "RECONCILED"
    if meta.get("needs_martin_thematic_restart"):
        thematic = ((restart_info or {}).get("thematic") or {})
        health = ((restart_info or {}).get("health") or {})
        if not thematic.get("ok"):
            status = "RESTART_REQUIRED"
        elif health and not health.get("ok"):
            status = "MARTIN_UNHEALTHY"

    return {
        "ok": True,
        "status": status,
        "publication_mode": publication_mode(),
        "thematic_yaml": meta.get("yaml"),
        "basemap_yaml": meta.get("basemap_yaml"),
        "federated": meta.get("federated") or [],
        "needs_martin_thematic_restart": bool(meta.get("needs_martin_thematic_restart")),
        "needs_martin_reload": bool(meta.get("needs_martin_reload")),
        "structural_signature": meta.get("structural_signature"),
        "restart": restart_info,
    }
