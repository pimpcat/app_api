"""Explorador municipal (Inicio KPI 1–5) desde AMIGO CORE + instancia.

Sin fallback a atlas. Sin instancia → context CORE + amigo_status NO_INSTANCE.
"""

from __future__ import annotations

import os
import time
from typing import Any, Optional

from amigo.connection_manager import AmigoConnectionError, get_connection_manager
from amigo.core_repository import CoreRepository
from amigo.settings import get_amigo_settings
from amigo.territory_resolver import TerritoryNotFoundError, TerritoryResolver
from amigo.value_repository import ValueRepository
from explorador import _build_selected_payload
from utils import is_mun_cve3, norm_cve_mun

# Claves esperadas en indicadores.valor (nombres históricos tab_* / moldes).
VALOR_METRICAS = (
    "pob_tot",
    "ocupada",
    "graproes",
    "vivpar_hab",
    "tvivpar",
    "pob_pobre",
    "ue_den",
)

_CACHE_TTL_ENV = "EXPLORADOR_CACHE_TTL_SEC"
_CACHE_TTL_DEFAULT = 60.0

# {cve_ent: (timestamp_monotonic, bundle)}. Por proceso: con varios workers cada
# uno tiene su copia, por eso caduca y nunca guarda negativos.
_cache_by_ent: dict[str, tuple[float, dict[str, Any]]] = {}


def _cache_ttl() -> float:
    """Segundos de vida del cache (0 = sin cache)."""
    raw = os.getenv(_CACHE_TTL_ENV)
    try:
        val = float(raw) if raw not in (None, "") else _CACHE_TTL_DEFAULT
    except (TypeError, ValueError):
        val = _CACHE_TTL_DEFAULT
    return max(0.0, val)


def _cache_get(cve_ent: str) -> Optional[dict[str, Any]]:
    hit = _cache_by_ent.get(cve_ent)
    if not hit:
        return None
    ts, bundle = hit
    if (time.monotonic() - ts) > _cache_ttl():
        _cache_by_ent.pop(cve_ent, None)
        return None
    return bundle


def _cache_set(cve_ent: str, bundle: dict[str, Any]) -> None:
    """Guarda solo bundles útiles: NO_INSTANCE no se cachea (una instancia nueva se ve al instante)."""
    if not isinstance(bundle, dict) or bundle.get("status") == "NO_INSTANCE":
        return
    if _cache_ttl() <= 0:
        return
    _cache_by_ent[cve_ent] = (time.monotonic(), bundle)


def _norm_ent(cve_ent: Optional[str]) -> str:
    """Normaliza cve_ent. No usa AMIGO_DEFAULT_ENT si el caller ya pasó territorio."""
    raw = (cve_ent or "").strip()
    if raw:
        return raw.zfill(2)[-2:]
    settings = get_amigo_settings()
    fallback = (settings.get("default_ent") or "").strip()
    if fallback:
        return fallback.zfill(2)[-2:]
    raise LookupError("cve_ent requerido para KPIs del explorador")


def _norm_grad(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _f(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _pick(row: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in row and row[k] is not None and str(row[k]).strip() != "":
            return row[k]
    # case-insensitive fallback
    lower = {str(k).lower(): v for k, v in row.items()}
    for k in keys:
        v = lower.get(k.lower())
        if v is not None and str(v).strip() != "":
            return v
    return None


def _load_resumen_map(conn, cve_ent: str) -> dict[str, dict[str, Any]]:
    """
    Solo filas de la entidad. Sin fallback SELECT * (evita mezclar cve_mun entre territorios).
    """
    out: dict[str, dict[str, Any]] = {}
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM explorador.municipio_resumen WHERE TRIM(cve_ent::text) = %s",
                (cve_ent,),
            )
            rows = cur.fetchall() or []
        for r in rows:
            row = dict(r)
            mun = norm_cve_mun(_pick(row, "cve_mun", "CVE_MUN") or "")
            if not mun:
                continue
            out[mun] = {
                "sup_km2": _f(_pick(row, "sup_km2", "SUP_KM2")),
                "region": _norm_grad(_pick(row, "region", "REGION") or ""),
                "grad_marg": _norm_grad(
                    _pick(
                        row,
                        "grado_marginacion",
                        "grad_marg",
                        "grado_marg",
                        "GRAD_MARG",
                    )
                    or ""
                ),
                "grad_rezsoc": _norm_grad(
                    _pick(
                        row,
                        "grado_rezago_social",
                        "grad_rezsoc",
                        "grado_rezsoc",
                        "GRAD_REZSOC",
                    )
                    or ""
                ),
            }
    except Exception:
        return {}
    return out


def _load_conteos_map(conn, cve_ent: str) -> dict[str, tuple[Optional[int], Optional[int]]]:
    """n_localidades, n_denue desde explorador.municipio_conteos (solo cve_ent)."""
    out: dict[str, tuple[Optional[int], Optional[int]]] = {}
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM explorador.municipio_conteos WHERE TRIM(cve_ent::text) = %s",
                (cve_ent,),
            )
            rows = cur.fetchall() or []
        for r in rows:
            row = dict(r)
            mun = norm_cve_mun(_pick(row, "cve_mun", "CVE_MUN") or "")
            if not mun:
                continue
            loc = _pick(row, "n_localidades", "N_LOCALIDADES")
            den = _pick(row, "n_denue", "N_DENUE")
            out[mun] = (
                int(loc) if loc is not None else None,
                int(den) if den is not None else None,
            )
    except Exception:
        return {}
    return out


def _build_municipio_rows(
    cve_ent: str,
    *,
    connection_key: str,
) -> list[dict[str, Any]]:
    core = CoreRepository()
    names = core.list_municipalities(cve_ent)
    vmap = ValueRepository().get_municipal_metric_map(
        cve_ent, VALOR_METRICAS, connection_key=connection_key
    )
    mgr = get_connection_manager()
    with mgr.instance_connection(connection_key) as conn:
        resumen = _load_resumen_map(conn, cve_ent)
        conteos = _load_conteos_map(conn, cve_ent)

    rows: list[dict[str, Any]] = []
    for n in names:
        cve = norm_cve_mun(n.get("cve_mun") or "")
        nom = (n.get("nomgeo") or "").strip()
        if not cve or not is_mun_cve3(cve) or not nom:
            continue
        vals = vmap.get(cve) or {}
        res = resumen.get(cve) or {}
        pop = _f(vals.get("pob_tot"))
        sup = _f(res.get("sup_km2"))
        dens = (pop / sup) if (pop is not None and sup is not None and sup > 0) else None
        loc_n, den_n = conteos.get(cve, (None, None))
        # Fallback: molde eco_unidades_economicas → ue_den si aún no hay conteos DENUE.
        if den_n is None:
            ue = _f(vals.get("ue_den"))
            den_n = int(ue) if ue is not None else None
        rows.append(
            {
                "cve_mun": cve,
                "nom_mun": nom,
                "pop_tot": pop if pop is not None else 0.0,
                "sup_km2": sup if sup is not None else 0.0,
                "densidad": dens if dens is not None else 0.0,
                "vivpar_hab": _f(vals.get("vivpar_hab")) or 0.0,
                "grad_marg": res.get("grad_marg") or "",
                "grad_rezsoc": res.get("grad_rezsoc") or "",
                "region": res.get("region") or "",
                "tvivpar": _f(vals.get("tvivpar")) or 0.0,
                "ocupada": _f(vals.get("ocupada")) or 0.0,
                "graproes": _f(vals.get("graproes")) or 0.0,
                "pob_pobre": _f(vals.get("pob_pobre")) or 0.0,
                # Campos crudos para panel (null si no hay dato; ranks usan 0 arriba)
                "_pop_raw": pop,
                "_sup_raw": sup,
                "_dens_raw": dens,
                "_vivpar_raw": _f(vals.get("vivpar_hab")),
                "_tvivpar_raw": _f(vals.get("tvivpar")),
                "_ocupada_raw": _f(vals.get("ocupada")),
                "_graproes_raw": _f(vals.get("graproes")),
                "_pob_pobre_raw": _f(vals.get("pob_pobre")),
                "_loc_raw": loc_n,
                "_denue_raw": den_n,
            }
        )
    return rows


def _selected_payload_amigo(
    row: dict[str, Any],
    municipios: list[dict[str, Any]],
    cve_selected: str,
) -> dict[str, Any]:
    loc = row.get("_loc_raw")
    den = row.get("_denue_raw")
    # rank/bars sobre campos numéricos (0 si falta); panel usa raw nullables
    payload = _build_selected_payload(
        row,
        municipios,
        cve_selected,
        int(loc) if loc is not None else 0,
        int(den) if den is not None else 0,
    )
    payload["panel"]["pop_tot"] = row.get("_pop_raw")
    payload["panel"]["sup_km2"] = row.get("_sup_raw")
    payload["panel"]["densidad"] = row.get("_dens_raw")
    payload["panel"]["localidades"] = loc
    payload["kpi2"]["value"] = row.get("_pop_raw")
    payload["kpi3"]["value"] = row.get("_vivpar_raw")
    payload["kpi5"]["tvivpar"] = row.get("_tvivpar_raw")
    payload["kpi5"]["ocupada"] = row.get("_ocupada_raw")
    payload["kpi5"]["graproes"] = row.get("_graproes_raw")
    payload["kpi5"]["pob_pobre"] = row.get("_pob_pobre_raw")
    payload["kpi5"]["unidades_economicas"] = den
    return payload


def _context_core(cve_ent: str) -> dict[str, Any]:
    core = CoreRepository()
    ent = core.get_entity(cve_ent)
    muns = core.list_municipalities(cve_ent)
    return {
        "nom_ent": (ent or {}).get("nomgeo") or "",
        "municipio_count": len(muns),
        "cve_ent": cve_ent,
    }


def _no_instance_payload(cve_ent: str, cve_mun: str = "") -> dict[str, Any]:
    ctx = _context_core(cve_ent)
    return {
        "ok": True,
        "source": "AMIGO",
        "amigo_status": "NO_INSTANCE",
        "cve_ent": cve_ent,
        "message": (
            f"La entidad {cve_ent} ({ctx.get('nom_ent') or '—'}) no tiene "
            "instancia AMIGO registrada. Solo catálogo territorial (CORE)."
        ),
        "context": ctx,
        "selected": None,
        "cve_mun": cve_mun or None,
    }


def _no_ent_payload(selected: Any = None) -> dict[str, Any]:
    """Modo nacional sin entidad elegida aún: respuesta vacía, no error."""
    return {
        "ok": True,
        "source": "AMIGO",
        "amigo_status": "NO_ENT",
        "cve_ent": None,
        "context": None,
        "selected": selected,
    }


def _load_ent_bundle(cve_ent: str) -> dict[str, Any]:
    hit = _cache_get(cve_ent)
    if hit is not None:
        return hit

    try:
        ctx = TerritoryResolver().resolve_strict(cve_ent, None)
    except TerritoryNotFoundError:
        bundle = {"status": "NO_INSTANCE", "context": _context_core(cve_ent)}
        _cache_set(cve_ent, bundle)
        return bundle

    if not ctx.connection_key:
        bundle = {"status": "NO_INSTANCE", "context": _context_core(cve_ent)}
        _cache_set(cve_ent, bundle)
        return bundle

    rows = _build_municipio_rows(cve_ent, connection_key=ctx.connection_key)
    context = {
        "nom_ent": ctx.entidad or _context_core(cve_ent).get("nom_ent") or "",
        "municipio_count": len(rows) or _context_core(cve_ent).get("municipio_count") or 0,
        "cve_ent": cve_ent,
    }
    selected_by_cve: dict[str, dict[str, Any]] = {}
    for m in rows:
        cve = m["cve_mun"]
        selected_by_cve[cve] = _selected_payload_amigo(m, rows, cve)

    bundle = {
        "status": "OK",
        "context": context,
        "municipios": rows,
        "selected_by_cve": selected_by_cve,
        "connection_key": ctx.connection_key,
    }
    _cache_set(cve_ent, bundle)
    return bundle


def build_explorador_amigo_response(
    cve_mun: Optional[str] = None,
    cve_ent: Optional[str] = None,
) -> dict[str, Any]:
    try:
        ent = _norm_ent(cve_ent)
    except LookupError:
        return _no_ent_payload()
    cve = norm_cve_mun(cve_mun or "") if cve_mun else ""
    if cve and not is_mun_cve3(cve):
        cve = ""

    try:
        bundle = _load_ent_bundle(ent)
    except AmigoConnectionError as exc:
        return {
            "ok": False,
            "source": "AMIGO",
            "amigo_status": "CONNECTION_ERROR",
            "message": str(exc)[:240],
            "context": _context_core(ent),
            "selected": None,
        }

    if bundle.get("status") == "NO_INSTANCE":
        return _no_instance_payload(ent, cve)

    payload: dict[str, Any] = {
        "ok": True,
        "source": "AMIGO",
        "amigo_status": "OK",
        "cve_ent": ent,
        "context": bundle["context"],
        "selected": None,
    }
    if not cve:
        return payload
    payload["selected"] = bundle["selected_by_cve"].get(cve)
    return payload


def build_explorador_amigo_all_response(
    cve_ent: Optional[str] = None,
) -> dict[str, Any]:
    try:
        ent = _norm_ent(cve_ent)
    except LookupError:
        return _no_ent_payload({})
    try:
        bundle = _load_ent_bundle(ent)
    except AmigoConnectionError as exc:
        return {
            "ok": False,
            "source": "AMIGO",
            "amigo_status": "CONNECTION_ERROR",
            "message": str(exc)[:240],
            "context": _context_core(ent),
            "selected": {},
        }

    if bundle.get("status") == "NO_INSTANCE":
        out = _no_instance_payload(ent)
        out["selected"] = {}
        return out

    return {
        "ok": True,
        "source": "AMIGO",
        "amigo_status": "OK",
        "cve_ent": ent,
        "context": bundle["context"],
        "selected": bundle["selected_by_cve"],
    }


def invalidate_explorador_amigo_caches(cve_ent: Optional[str] = None) -> None:
    if cve_ent:
        _cache_by_ent.pop(_norm_ent(cve_ent), None)
    else:
        _cache_by_ent.clear()
