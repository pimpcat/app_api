"""Instancias a las que se puede entrar desde GroSIG Studio (login nacional)."""

from __future__ import annotations

from typing import Any

from amigo.nodo_provision import ProvisionError, list_instancias
from amigo.territory_resolver import TerritoryNotFoundError, TerritoryResolver

LOGIN_ESTADOS = frozenset({"ACTIVA", "PILOTO"})


def list_login_instancias() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in list_instancias():
        if r.get("activa") is False:
            continue
        estado = str(r.get("estado") or "").strip().upper()
        if estado not in LOGIN_ESTADOS:
            continue
        ent = str(r.get("cve_ent") or "").zfill(2)[-2:]
        clave = str(r.get("clave") or "").strip()
        nombre = str(r.get("nombre") or clave or ent).strip()
        out.append(
            {
                "cve_ent": ent,
                "clave": clave,
                "nombre": nombre,
                "estado": estado,
                "label": f"[{ent}] {nombre} ({clave}) · {estado}",
            }
        )
    out.sort(key=lambda x: x["cve_ent"])
    return out


def resolve_login_instance(cve_ent: str) -> dict[str, Any]:
    ent = (cve_ent or "").strip().zfill(2)[-2:]
    if not ent or not ent.isdigit():
        raise ProvisionError("INVALID_ENT", "Seleccione una entidad con instancia AMIGO")
    allowed = {r["cve_ent"]: r for r in list_login_instancias()}
    if ent not in allowed:
        raise ProvisionError(
            "INSTANCE_NOT_LOGINABLE",
            "Esa entidad no tiene instancia activa o piloto para Studios",
        )
    try:
        ctx = TerritoryResolver().resolve(ent, None)
    except TerritoryNotFoundError as exc:
        raise ProvisionError("NO_INSTANCE", str(exc)) from exc
    key = (ctx.connection_key or "").strip()
    if not key:
        raise ProvisionError("NO_INSTANCE", f"Sin connection_key para entidad {ent}")
    return {
        "cve_ent": ctx.cve_ent or ent,
        "instancia_clave": ctx.instancia_clave or allowed[ent]["clave"],
        "connection_key": key,
        "estado": (ctx.estado or allowed[ent]["estado"] or "").strip().upper(),
        "nombre": ctx.entidad or allowed[ent]["nombre"],
    }
