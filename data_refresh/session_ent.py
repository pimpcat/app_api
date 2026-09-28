"""Entidad activa para Data Refresh (sesión admin JWT → TerritoryResolver)."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from geography_context.services import resolve_contexto_ent
from amigo.session_instance import ent_from_connection_key, get_instance_key


def _norm_ent_digits(raw: Any) -> str:
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    return digits.zfill(2)[-2:] if digits else ""


def _norm_ck(ck: Any) -> str:
    return str(ck or "").strip().upper().replace("_", "-")


def refresh_cve_ent(
    user: Optional[Dict[str, Any]] = None,
    *,
    cve_ent: Optional[str] = None,
) -> str:
    """Resuelve cve_ent desde parámetro explícito o JWT admin (`user.cve_ent`)."""
    if cve_ent is not None and str(cve_ent).strip():
        return resolve_contexto_ent(cve_ent)
    if user:
        raw = str(user.get("cve_ent") or "").strip()
        if raw:
            return resolve_contexto_ent(raw)
    return resolve_contexto_ent(None)


def refresh_connection_key(
    user: Optional[Dict[str, Any]] = None,
    *,
    connection_key: Optional[str] = None,
) -> str:
    """connection_key de argumento, JWT o middleware de la petición."""
    ck = str(connection_key or "").strip()
    if ck:
        return ck
    if user:
        ck = str(user.get("connection_key") or "").strip()
        if ck:
            return ck
    try:
        return (get_instance_key() or "").strip()
    except Exception:
        return ""


def stamp_refresh_home(
    report: Dict[str, Any],
    user: Optional[Dict[str, Any]] = None,
    *,
    cve_ent: Optional[str] = None,
) -> Dict[str, Any]:
    """Graba cve_ent + connection_key en el informe del job (apply no debe usar default_ent)."""
    ent = refresh_cve_ent(user, cve_ent=cve_ent)
    ck = refresh_connection_key(user)
    if not ck and ent:
        try:
            from amigo.territory_resolver import TerritoryResolver

            ctx = TerritoryResolver().resolve_strict(ent)
            ck = str(ctx.connection_key or "").strip()
        except Exception:
            ck = ""
    report["cve_ent"] = ent
    if ck:
        report["connection_key"] = ck
    return report


def job_refresh_home(
    job: Optional[Dict[str, Any]] = None,
    user: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str]:
    """
    Destino de escritura del job: informe persistido, luego JWT/sesión.

    Nunca cae en AMIGO_DEFAULT_ENT si el job o la sesión ya tienen instancia.
    """
    report = (job or {}).get("report") or {}
    ck = str(report.get("connection_key") or "").strip() or refresh_connection_key(user)

    ent = ""
    raw_ent = str(report.get("cve_ent") or "").strip()
    if raw_ent:
        ent = refresh_cve_ent(None, cve_ent=raw_ent)
    elif user and str(user.get("cve_ent") or "").strip():
        ent = refresh_cve_ent(user)
    else:
        ent = ent_from_connection_key(ck)

    if not ent:
        ent = refresh_cve_ent(user)
    return ent, ck


def assert_refresh_write_scope(
    *,
    user: Optional[Dict[str, Any]] = None,
    job: Optional[Dict[str, Any]] = None,
    cve_ent: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Guardia obligatoria antes de escribir en Refresh.

    Compara sesión (request_ent + connection_key) con TerritoryContext.
    ABORT si request_ent != resolved_ent o la BD no corresponde.
    Nunca resuelve con default_ent.
    """
    from amigo.territory_resolver import TerritoryNotFoundError, TerritoryResolver

    report = (job or {}).get("report") or {}
    request_ent = _norm_ent_digits(
        (user or {}).get("cve_ent") or cve_ent or report.get("cve_ent")
    )
    request_ck = str(
        (user or {}).get("connection_key")
        or refresh_connection_key(user)
        or report.get("connection_key")
        or ""
    ).strip()

    if not request_ent:
        raise ValueError(
            "REFRESH_HOME_ABORT: falta request_ent (sesión JWT sin cve_ent)"
        )
    if not request_ck:
        raise ValueError(
            "REFRESH_HOME_ABORT: falta connection_key (sesión JWT sin instancia)"
        )

    job_ent = _norm_ent_digits(report.get("cve_ent"))
    if job_ent and job_ent != request_ent:
        raise ValueError(
            f"REFRESH_HOME_ABORT: job cve_ent={job_ent} != request_ent={request_ent}"
        )
    job_ck = str(report.get("connection_key") or "").strip()
    if job_ck and _norm_ck(job_ck) != _norm_ck(request_ck):
        raise ValueError(
            f"REFRESH_HOME_ABORT: job connection_key={job_ck} != sesión {request_ck}"
        )

    ck_ent = ent_from_connection_key(request_ck)
    if ck_ent and ck_ent != request_ent:
        raise ValueError(
            f"REFRESH_HOME_ABORT: connection_key={request_ck} es entidad {ck_ent}, "
            f"no request_ent={request_ent}"
        )

    try:
        ctx = TerritoryResolver().resolve_strict(request_ent)
    except TerritoryNotFoundError as exc:
        raise ValueError(f"REFRESH_HOME_ABORT: {exc}") from exc

    resolved_ent = _norm_ent_digits(ctx.cve_ent)
    resolved_ck = str(ctx.connection_key or "").strip()
    instance_db = str(ctx.instance_db or ctx.database_name or "").strip()

    if resolved_ent != request_ent:
        raise ValueError(
            f"REFRESH_HOME_ABORT: request_ent={request_ent} != resolved_ent={resolved_ent or '?'}"
        )
    if not resolved_ck:
        raise ValueError(
            f"REFRESH_HOME_ABORT: TerritoryContext sin connection_key para {request_ent}"
        )
    if _norm_ck(request_ck) != _norm_ck(resolved_ck):
        raise ValueError(
            f"REFRESH_HOME_ABORT: connection_key sesión={request_ck} "
            f"resuelto={resolved_ck}"
        )
    if not instance_db:
        raise ValueError(
            f"REFRESH_HOME_ABORT: TerritoryContext sin instance_db para {request_ent}"
        )
    db_ent = ent_from_connection_key(instance_db) or ent_from_connection_key(resolved_ck)
    if db_ent and db_ent != request_ent:
        raise ValueError(
            f"REFRESH_HOME_ABORT: instance_db={instance_db} no corresponde a "
            f"request_ent={request_ent}"
        )
    if ctx.core_only:
        raise ValueError(
            f"REFRESH_HOME_ABORT: territorio {request_ent} es CORE-only (sin AMIGO-NN)"
        )

    return {
        "request_ent": request_ent,
        "resolved_ent": resolved_ent,
        "connection_key": resolved_ck,
        "instance_db": instance_db,
    }
