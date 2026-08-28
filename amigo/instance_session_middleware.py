"""Middleware: JWT admin → connection_key de instancia (get_db / geo)."""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from amigo.session_instance import reset_instance_key, set_instance_key
from auth.jwt_tokens import decode_access_token


def _bearer_from_request(request: Request) -> str:
    hdr = (
        request.headers.get("authorization")
        or request.headers.get("Authorization")
        or request.headers.get("x-atlas-authorization")
        or request.headers.get("X-Atlas-Authorization")
        or ""
    )
    parts = hdr.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return ""


class InstanceSessionMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        key = None
        raw = _bearer_from_request(request)
        if raw:
            payload = decode_access_token(raw)
            if payload:
                key = str(payload.get("connection_key") or "").strip() or None
        tok = set_instance_key(key)
        try:
            return await call_next(request)
        finally:
            reset_instance_key(tok)
