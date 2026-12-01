"""TEMP: reinicia fastapi_backend vía docker.sock para recargar código."""
from __future__ import annotations

import http.client
import socket
from pathlib import Path
from typing import Any, Dict, Optional


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float = 90) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


def restart_fastapi() -> Dict[str, Any]:
    sock_path = "/var/run/docker.sock"
    if not Path(sock_path).exists():
        return {"ok": False, "reason": "no_sock"}
    conn: Optional[_UnixHTTPConnection] = None
    try:
        conn = _UnixHTTPConnection(sock_path, timeout=90)
        conn.request("POST", "/v1.41/containers/fastapi_backend/restart?t=5")
        resp = conn.getresponse()
        body = (resp.read() or b"").decode("utf-8", errors="replace")[:400]
        return {"ok": resp.status in (200, 204), "status": resp.status, "body": body}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:200]}
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
