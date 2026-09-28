"""Login y sesión admin del Visor."""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from amigo.login_instancias import list_login_instancias, resolve_login_instance
from amigo.nodo_provision import ProvisionError
from amigo.session_instance import instance_scope
from auth.deps import require_admin_user
from auth.jwt_tokens import create_access_token
from auth.passwords import verify_password
from auth.rate_limit import enforce_admin_login_rate_limit
from auth.users import get_user_by_username, touch_last_login

router = APIRouter(prefix="/api/admin", tags=["admin-auth"])


class LoginBody(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=4, max_length=128)
    cve_ent: str = Field("", max_length=2)


def _public_user(user: Dict[str, Any], inst: Dict[str, Any] | None = None) -> Dict[str, Any]:
    out = {
        "id": user["id"],
        "username": user["username"],
        "display_name": user.get("display_name") or user["username"],
        "role": user["role"],
    }
    if inst:
        out["cve_ent"] = inst.get("cve_ent")
        out["instancia_clave"] = inst.get("instancia_clave")
        out["entidad"] = inst.get("nombre")
        out["estado_instancia"] = inst.get("estado")
    else:
        out["cve_ent"] = user.get("cve_ent")
        out["instancia_clave"] = user.get("instancia_clave")
        out["entidad"] = user.get("entidad")
        out["estado_instancia"] = user.get("estado_instancia")
        # Enriquecer nombre de entidad desde CORE si solo hay cve_ent (sesión /me).
        if out.get("cve_ent") and not out.get("entidad"):
            try:
                from amigo.territory_resolver import TerritoryResolver

                ctx = TerritoryResolver().resolve(str(out["cve_ent"]), None)
                out["entidad"] = ctx.entidad or out.get("instancia_clave")
                if not out.get("instancia_clave"):
                    out["instancia_clave"] = ctx.instancia_clave
            except Exception:
                pass
    return out


@router.get("/login-instancias")
def admin_login_instancias() -> Dict[str, Any]:
    """Público: entidades con instancia ACTIVA o PILOTO (combo de login)."""
    try:
        items = list_login_instancias()
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "error": "LOGIN_INSTANCES",
                "message": f"No se pudieron listar instancias: {exc}"[:240],
            },
        ) from exc
    return {"ok": True, "instancias": items}


@router.post("/login")
def admin_login(body: LoginBody, request: Request) -> Dict[str, Any]:
    enforce_admin_login_rate_limit(request)
    cve_ent = (body.cve_ent or "").strip()
    if not cve_ent:
        from amigo.territory_resolver import normalize_cve_ent

        try:
            cve_ent = normalize_cve_ent(None)
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "ok": False,
                    "error": "CVE_ENT_REQUIRED",
                    "message": str(exc),
                },
            ) from exc
    try:
        inst = resolve_login_instance(cve_ent)
    except ProvisionError as exc:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc
    with instance_scope(inst["connection_key"]):
        user = get_user_by_username(body.username)
        if not user or not user.get("active"):
            raise HTTPException(
                status_code=401,
                detail={"ok": False, "error": "INVALID_CREDENTIALS", "message": "Usuario o contraseña incorrectos"},
            )
        if user.get("role") != "visor_admin":
            raise HTTPException(
                status_code=403,
                detail={"ok": False, "error": "FORBIDDEN", "message": "Sin permisos de administrador del visor"},
            )
        if not verify_password(body.password, user.get("password_hash") or ""):
            raise HTTPException(
                status_code=401,
                detail={"ok": False, "error": "INVALID_CREDENTIALS", "message": "Usuario o contraseña incorrectos"},
            )
        touch_last_login(int(user["id"]))
    token = create_access_token(
        {
            "sub": int(user["id"]),
            "role": user["role"],
            "cve_ent": inst["cve_ent"],
            "instancia": inst["instancia_clave"],
            "connection_key": inst["connection_key"],
        }
    )
    return {
        "ok": True,
        "token": token,
        "user": _public_user(user, inst),
    }


@router.get("/me")
def admin_me(user: Dict[str, Any] = Depends(require_admin_user)) -> Dict[str, Any]:
    return {"ok": True, "user": _public_user(user)}
