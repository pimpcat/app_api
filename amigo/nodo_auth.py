"""SuperAdmin (CORE sistema.nodo_admin) — JWT distinto de visor_admin GRO."""

from __future__ import annotations

from typing import Any, Optional

import psycopg
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from amigo.connection_manager import get_connection_manager
from auth.deps import _extract_bearer_token
from auth.jwt_tokens import decode_access_token
from auth.passwords import verify_password

_bearer = HTTPBearer(auto_error=False)


def get_nodo_admin_by_username(username: str) -> Optional[dict[str, Any]]:
    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, username, password_hash, display_name, email, active
                  FROM sistema.nodo_admin
                 WHERE username = %s
                 LIMIT 1
                """,
                ((username or "").strip(),),
            )
            row = cur.fetchone()
    return dict(row) if row else None


def get_nodo_admin_by_id(admin_id: int) -> Optional[dict[str, Any]]:
    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, username, password_hash, display_name, email, active
                  FROM sistema.nodo_admin
                 WHERE id = %s
                 LIMIT 1
                """,
                (admin_id,),
            )
            row = cur.fetchone()
    return dict(row) if row else None


def touch_nodo_last_login(admin_id: int) -> None:
    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE sistema.nodo_admin SET last_login = NOW() WHERE id = %s",
                (admin_id,),
            )


def insert_nodo_admin(
    *,
    username: str,
    password_hash: str,
    display_name: str,
    email: str = "",
) -> int:
    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sistema.nodo_admin (username, password_hash, display_name, email)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                (username, password_hash, display_name, email or None),
            )
            row = cur.fetchone() or {}
    return int(row["id"])


def verify_nodo_password(username: str, password: str) -> Optional[dict[str, Any]]:
    user = get_nodo_admin_by_username(username)
    if not user or not user.get("active"):
        return None
    if not verify_password(password, user.get("password_hash") or ""):
        return None
    return user


async def require_superadmin(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> dict[str, Any]:
    token = _extract_bearer_token(request, credentials)
    if not token:
        raise HTTPException(
            status_code=401,
            detail={"ok": False, "error": "MISSING_AUTH", "message": "Sesión SuperAdmin requerida"},
        )
    payload = decode_access_token(token)
    if not payload or str(payload.get("role") or "") != "superadmin":
        raise HTTPException(
            status_code=401,
            detail={"ok": False, "error": "INVALID_TOKEN", "message": "Token SuperAdmin inválido"},
        )
    try:
        admin_id = int(payload.get("sub"))
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=401,
            detail={"ok": False, "error": "INVALID_TOKEN", "message": "Token SuperAdmin inválido"},
        )
    try:
        user = get_nodo_admin_by_id(admin_id)
    except psycopg.Error:
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "error": "NODO_ADMIN_TABLE",
                "message": "Falta sistema.nodo_admin en AMIGO-00-CORE. Ejecute sql/amigo/04_nodo_superadmin_core.sql",
            },
        )
    if not user or not user.get("active"):
        raise HTTPException(
            status_code=401,
            detail={"ok": False, "error": "USER_NOT_FOUND", "message": "SuperAdmin no encontrado"},
        )
    return user
