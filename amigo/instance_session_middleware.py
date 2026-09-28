"""Middleware: instancia AMIGO de la petición (JWT admin o cve_ent público)."""

from __future__ import annotations

from typing import Optional

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from amigo.session_instance import reset_instance_key, set_instance_key
from auth.jwt_tokens import decode_access_token

# Escritura / Studio: siempre JWT. Un cve_ent de query no debe redirigir el insert.
_ADMIN_PREFIXES = (
    "/api/admin",
    "/admin/",
    "/api/data-refresh",
    "/api/visor/admin",
    "/api/geography-context/admin",
    "/api/inv/admin",
    "/api/indicators/admin",
    "/api/explorer/admin",
    "/api/amigo/nodo",
    "/api/cartography",
    "/api/auth",
)

CVE_ENT_HEADER = "x-grosig-cve-ent"


def is_admin_instance_path(path: str) -> bool:
    p = (path or "").split("?")[0]
    if not p.startswith("/"):
        p = "/" + p
    return any(p == pref or p.startswith(pref.rstrip("/") + "/") or p.startswith(pref) for pref in _ADMIN_PREFIXES)


def cve_ent_from_request(request: Request) -> Optional[str]:
    q = (request.query_params.get("cve_ent") or "").strip()
    if q:
        return q
    hdr = (
        request.headers.get(CVE_ENT_HEADER)
        or request.headers.get("X-GroSIG-Cve-Ent")
        or ""
    ).strip()
    return hdr or None


def jwt_connection_key(request: Request) -> Optional[str]:
    raw = _bearer_from_request(request)
    if not raw:
        return None
    payload = decode_access_token(raw)
    if not payload:
        return None
    return str(payload.get("connection_key") or "").strip() or None


def resolve_request_instance_key(request: Request) -> Optional[str]:
    """
    Admin/Studio: connection_key del JWT → DSN de AMIGO-NN (get_db / get_geo_db).
    Atlas público: TerritoryResolver(cve_ent) → misma INSTANCE BD.

    No afecta AMIGO-00-CORE: get_core_db() / core_connection() ignoran instance_key.
    """
    jwt_key = jwt_connection_key(request)
    if is_admin_instance_path(request.url.path):
        return jwt_key

    from amigo.instance_geo import connection_key_for_ent

    ent_key = connection_key_for_ent(cve_ent_from_request(request))
    if ent_key:
        return ent_key
    return jwt_key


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
        key = resolve_request_instance_key(request)
        tok = set_instance_key(key)
        try:
            return await call_next(request)
        finally:
            reset_instance_key(tok)
