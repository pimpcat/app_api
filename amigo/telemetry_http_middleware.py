"""Middleware T3: API_REQUEST (muestreado) + ERROR_APLICACION (5xx)."""

from __future__ import annotations

import logging
import os
import random
import re
import time
from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from auth.jwt_tokens import decode_access_token

logger = logging.getLogger("amigo.telemetry.http")

_SKIP_PREFIXES = (
    "/api/telemetry",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/favicon",
)

_SKIP_EXACT = frozenset({"/", "/health", "/api/health"})


def _env_flag(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _sample_pct() -> float:
    raw = (os.getenv("TELEMETRY_API_SAMPLE_PCT") or "5").strip()
    try:
        return max(0.0, min(100.0, float(raw)))
    except ValueError:
        return 5.0


def _bearer(request: Request) -> str:
    hdr = (
        request.headers.get("authorization")
        or request.headers.get("x-atlas-authorization")
        or ""
    )
    parts = hdr.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return ""


def _cve_ent_from_request(request: Request) -> Optional[str]:
    q = (request.query_params.get("cve_ent") or "").strip()
    if q:
        return q
    raw = _bearer(request)
    if not raw:
        return None
    payload = decode_access_token(raw)
    if not payload:
        return None
    return str(payload.get("cve_ent") or "").strip() or None


def _should_skip(path: str, method: str) -> bool:
    if method.upper() == "OPTIONS":
        return True
    p = path or "/"
    if p in _SKIP_EXACT:
        return True
    for pref in _SKIP_PREFIXES:
        if p == pref or p.startswith(pref + "/"):
            return True
    # Solo instrumentar superficie API (evita ruido si el API sirve estáticos).
    if not (p.startswith("/api/") or p.startswith("/indicators")):
        return True
    return False


def _path_key(path: str) -> str:
    # Colapsa IDs numéricos largos / UUIDs para no explotar cardinalidad.
    p = (path or "")[:120]
    p = re.sub(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        "{id}",
        p,
    )
    p = re.sub(r"/\d{4,}(?=/|$)", "/{n}", p)
    return p[:120]


def _error_code_from_response(response) -> Optional[str]:
    try:
        # Starlette Response no parsea body fácil; usar header si existe.
        hdr = response.headers.get("x-atlas-error") or response.headers.get("x-error-code")
        if hdr:
            return str(hdr)[:60]
    except Exception:
        pass
    return None


def _track_safe(**kwargs) -> None:
    try:
        from amigo.telemetry_service import track_event

        track_event(**kwargs)
    except Exception as exc:
        logger.debug("telemetry http track: %s", exc)


class TelemetryHttpMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not _env_flag("TELEMETRY_HTTP_ENABLED", True):
            return await call_next(request)

        path = request.url.path or "/"
        method = request.method or "GET"
        if _should_skip(path, method):
            return await call_next(request)

        t0 = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = int(getattr(response, "status_code", 500) or 500)
        except Exception as exc:
            ms = max(0, int((time.perf_counter() - t0) * 1000))
            _track_safe(
                tipo_evento="ERROR_APLICACION",
                cve_ent=_cve_ent_from_request(request),
                recurso_tipo="ENDPOINT",
                recurso_clave=_path_key(path),
                status_code=500,
                duracion_ms=ms,
                metadata={
                    "error_code": type(exc).__name__[:60],
                    "method": method[:10],
                },
                origen="api",
            )
            raise

        ms = max(0, int((time.perf_counter() - t0) * 1000))
        try:
            ent = _cve_ent_from_request(request)
            clave = _path_key(path)
            if status >= 500:
                code = _error_code_from_response(response) or f"HTTP_{status}"
                _track_safe(
                    tipo_evento="ERROR_APLICACION",
                    cve_ent=ent,
                    recurso_tipo="ENDPOINT",
                    recurso_clave=clave,
                    status_code=status,
                    duracion_ms=ms,
                    metadata={"error_code": code[:60], "method": method[:10]},
                    origen="api",
                )
            elif random.random() * 100.0 < _sample_pct():
                _track_safe(
                    tipo_evento="API_REQUEST",
                    cve_ent=ent,
                    recurso_tipo="ENDPOINT",
                    recurso_clave=clave,
                    status_code=status,
                    duracion_ms=ms,
                    metadata={"method": method[:10]},
                    origen="api",
                )
        except Exception:
            pass
        return response
