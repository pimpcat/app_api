"""Últimos perfiles compuestos: servicios vivienda + unidades médicas."""

from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from amigo.catalog_repository import CatalogRepository
from amigo.core_repository import CoreRepository
from amigo.municipal_ranking_slice import _num_eq, compare_ranking_payloads
from amigo.settings import get_amigo_settings
from amigo.territory_resolver import TerritoryResolver
from amigo.value_repository import ValueRepository
from ranking import build_top_bottom_response
from utils import norm_cve_mun

SERVICIOS_KEYS = ("por_redo_ener", "por_redo_agua", "por_redo_drenaje")
UM_PARTS = ("imss", "issste", "semar", "imb", "sesa", "ssa")

FINAL_SPECS: dict[str, dict[str, Any]] = {
    "viv_servicios_vivh": {
        "core_clave": "servicios_viviendas",
        "variant": "nacional_estatal_municipio",
        "metric_keys": list(SERVICIOS_KEYS),
    },
    "socio_unidades_medicas": {
        "core_clave": "unidades_medicas",
        "variant": "ranking_entity_only",
        "sort_key": "total",
        "metric_keys": [*UM_PARTS, "total_unidades_medicas", "total"],
        "part_keys": list(UM_PARTS),
    },
}


def core_clave_for_legacy(indicator_id: str) -> Optional[str]:
    spec = FINAL_SPECS.get((indicator_id or "").strip())
    return (spec or {}).get("core_clave")


def supported_legacy_ids() -> list[str]:
    return sorted(FINAL_SPECS.keys())


def _pick_metrics(src: dict[str, Any], keys: Sequence[str]) -> dict[str, Any]:
    return {k: src.get(k) for k in keys}


def build_servicios_vivienda_amigo(
    cve_mun: Optional[str] = None,
    nom_mun: Optional[str] = None,
    *,
    cve_ent: Optional[str] = None,
) -> dict[str, Any]:
    settings = get_amigo_settings()
    ent = (cve_ent or settings.get("default_ent") or "12").strip().zfill(2)[-2:]
    cve = norm_cve_mun(cve_mun or "")
    nom = (nom_mun or "").strip().lower()
    keys = list(SERVICIOS_KEYS)

    catalog = CatalogRepository()
    ind = catalog.get_indicator("servicios_viviendas")
    if not ind or ind.get("activo") is False:
        raise LookupError("Indicador CORE 'servicios_viviendas' no encontrado o inactivo")

    resolver = TerritoryResolver()
    ctx = resolver.resolve(ent, None)
    if not ctx.connection_key:
        raise LookupError(f"Sin connection_key para {ent}")
    ck = ctx.connection_key
    vrepo = ValueRepository()

    nat = vrepo.get_national_metrics(keys, connection_key=ck)
    est = vrepo.get_entity_metrics(ent, keys, connection_key=ck)
    mun_map = vrepo.get_municipal_metric_map(ent, keys, connection_key=ck)

    municipio = None
    if cve and cve in mun_map:
        municipio = _pick_metrics(mun_map[cve], keys)
    elif nom:
        names = {
            (r.get("cve_mun") or "").strip(): (r.get("nomgeo") or "").strip().lower()
            for r in CoreRepository().list_municipalities(ent)
        }
        for mk, metrics in mun_map.items():
            if names.get(mk) == nom:
                municipio = _pick_metrics(metrics, keys)
                break

    return {
        "ok": True,
        "data_source": "amigo",
        "cve_ent": ent,
        "core_indicator": "servicios_viviendas",
        "legacy_indicator": "viv_servicios_vivh",
        "nacional": _pick_metrics(nat, keys) if nat else None,
        "estatal": _pick_metrics(est, keys) if est else None,
        "municipio": municipio,
        "cve_mun_selected": cve or None,
    }


def build_unidades_medicas_amigo(
    cve_mun: Optional[str] = None,
    nom_mun: Optional[str] = None,
    *,
    cve_ent: Optional[str] = None,
) -> dict[str, Any]:
    settings = get_amigo_settings()
    ent = (cve_ent or settings.get("default_ent") or "12").strip().zfill(2)[-2:]
    cve = norm_cve_mun(cve_mun or "")
    nom = (nom_mun or "").strip().lower()
    part_keys = list(UM_PARTS)
    all_keys = [*part_keys, "total_unidades_medicas", "total"]

    catalog = CatalogRepository()
    ind = catalog.get_indicator("unidades_medicas")
    if not ind or ind.get("activo") is False:
        raise LookupError("Indicador CORE 'unidades_medicas' no encontrado o inactivo")

    resolver = TerritoryResolver()
    ctx = resolver.resolve(ent, None)
    if not ctx.connection_key:
        raise LookupError(f"Sin connection_key para {ent}")
    ck = ctx.connection_key
    vrepo = ValueRepository()
    mun_map = vrepo.get_municipal_metric_map(ent, all_keys, connection_key=ck)
    ent_metrics = vrepo.get_entity_metrics(ent, all_keys, connection_key=ck)
    names = {
        (r.get("cve_mun") or "").strip(): (r.get("nomgeo") or "").strip()
        for r in CoreRepository().list_municipalities(ent)
    }

    def _row_from_metrics(metrics: dict[str, Optional[float]], *, zero_fill: bool) -> dict[str, float]:
        parts: dict[str, float] = {}
        for k in part_keys:
            v = metrics.get(k)
            if v is None:
                parts[k] = 0.0 if zero_fill else 0.0
            else:
                parts[k] = float(v)
        total = metrics.get("total_unidades_medicas")
        if total is None:
            total = metrics.get("total")
        if total is None:
            total = sum(parts.values())
            used_sum = True
        else:
            total = float(total)
            used_sum = False
        return {**parts, "total": float(total), "_used_sum": used_sum}  # type: ignore[dict-item]

    used_runtime_sum = 0
    rows: list[dict[str, Any]] = []
    for mun, metrics in mun_map.items():
        # Solo municipios con al menos una observación del indicador
        if not any(metrics.get(k) is not None for k in all_keys):
            continue
        built = _row_from_metrics(metrics, zero_fill=True)
        if built.pop("_used_sum"):
            used_runtime_sum += 1
        nm = names.get(mun) or mun
        if not nm:
            continue
        rows.append({"cve_mun": mun, "nom_mun": nm, **built})

    if not rows:
        raise LookupError("Sin observaciones MUNICIPIO para unidades_medicas")

    def fmt(r: dict[str, Any], h: bool) -> dict[str, Any]:
        return {
            "cve_mun": r["cve_mun"],
            "nom_mun": r["nom_mun"],
            "total": r["total"],
            "imss": r["imss"],
            "issste": r["issste"],
            "semar": r["semar"],
            "imb": r["imb"],
            "sesa": r["sesa"],
            "ssa": r["ssa"],
            "highlight": h,
        }

    payload = build_top_bottom_response(rows, "total", cve, nom, fmt)
    payload["ok"] = True
    payload["data_source"] = "amigo"
    payload["cve_ent"] = ent
    payload["core_indicator"] = "unidades_medicas"
    payload["legacy_indicator"] = "socio_unidades_medicas"
    payload["sort_key"] = "total"
    payload["municipios_con_dato"] = len(rows)

    if ent_metrics and any(ent_metrics.get(k) is not None for k in all_keys):
        eb = _row_from_metrics(ent_metrics, zero_fill=True)
        eb.pop("_used_sum", None)
        payload["entidad"] = {
            "cve_mun": ent,
            "nom_mun": "Entidad Federativa",
            **eb,
        }
    else:
        payload["entidad"] = None

    has_etl = any(
        (mun_map.get(m) or {}).get("total_unidades_medicas") is not None
        or (mun_map.get(m) or {}).get("total") is not None
        for m in mun_map
    )
    payload["etl"] = {
        "total_unidades_medicas": (
            "ready" if has_etl and used_runtime_sum == 0 else (
                "partial" if has_etl else "missing_column"
            )
        ),
        "runtime_fallback_rows": used_runtime_sum,
    }
    return payload


def build_final_amigo(
    legacy_id: str,
    cve_mun: Optional[str] = None,
    nom_mun: Optional[str] = None,
    *,
    cve_ent: Optional[str] = None,
) -> dict[str, Any]:
    key = (legacy_id or "").strip()
    if key == "viv_servicios_vivh":
        return build_servicios_vivienda_amigo(cve_mun, nom_mun, cve_ent=cve_ent)
    if key == "socio_unidades_medicas":
        return build_unidades_medicas_amigo(cve_mun, nom_mun, cve_ent=cve_ent)
    raise LookupError(f"Indicador no cableado (final): {key}")


def compare_servicios_payloads(
    legacy: dict[str, Any], amigo: dict[str, Any]
) -> dict[str, Any]:
    mismatches: list[dict[str, Any]] = []
    for block in ("nacional", "estatal", "municipio"):
        lv, av = legacy.get(block), amigo.get(block)
        if lv is None and av is None:
            continue
        if not isinstance(lv, dict) or not isinstance(av, dict):
            mismatches.append(
                {"section": block, "type": "presence", "legacy": bool(lv), "amigo": bool(av)}
            )
            continue
        for k in SERVICIOS_KEYS:
            if not _num_eq(lv.get(k), av.get(k)):
                mismatches.append(
                    {
                        "section": block,
                        "field": k,
                        "legacy": lv.get(k),
                        "amigo": av.get(k),
                    }
                )
    return {
        "match": len(mismatches) == 0,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:50],
        "sort_key": None,
    }


def compare_unidades_medicas_payloads(
    legacy: dict[str, Any], amigo: dict[str, Any]
) -> dict[str, Any]:
    base = compare_ranking_payloads(legacy, amigo, sort_key="total")
    mismatches = list(base.get("mismatches") or [])
    lv, av = legacy.get("entidad"), amigo.get("entidad")
    if bool(lv) != bool(av):
        mismatches.append(
            {"section": "entidad", "type": "presence", "legacy": bool(lv), "amigo": bool(av)}
        )
    elif isinstance(lv, dict) and isinstance(av, dict):
        for k in ("total", *UM_PARTS):
            if not _num_eq(lv.get(k), av.get(k)):
                mismatches.append(
                    {
                        "section": "entidad",
                        "field": k,
                        "legacy": lv.get(k),
                        "amigo": av.get(k),
                    }
                )
    return {
        **base,
        "match": len(mismatches) == 0,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:50],
    }


LEGACY_FINAL_BUILDERS: dict[str, Callable[..., dict[str, Any]]] = {}


def register_legacy_final_builders() -> None:
    if LEGACY_FINAL_BUILDERS:
        return
    from database import get_db
    from tab_municipal import fetch_nacional_estatal_municipio
    from vistas_tab_municipal import build_unidades_medicas_response

    def _servicios(cve: str, nom: str) -> dict[str, Any]:
        with get_db() as conn:
            data = fetch_nacional_estatal_municipio(conn, cve, nom, SERVICIOS_KEYS)
        return {"ok": True, **data, "cve_mun_selected": cve or None}

    def _um(cve: str, nom: str) -> dict[str, Any]:
        with get_db() as conn:
            return build_unidades_medicas_response(conn, cve, nom)

    LEGACY_FINAL_BUILDERS.update(
        {
            "viv_servicios_vivh": _servicios,
            "socio_unidades_medicas": _um,
        }
    )


def build_legacy_final_payload(legacy_id: str, cve: str, nom: str) -> dict[str, Any]:
    register_legacy_final_builders()
    fn = LEGACY_FINAL_BUILDERS.get(legacy_id)
    if not fn:
        raise LookupError(f"Sin builder legacy final para {legacy_id}")
    return fn(cve, nom)


def compare_final_payloads(
    legacy_id: str, legacy: dict[str, Any], amigo: dict[str, Any]
) -> dict[str, Any]:
    if legacy_id == "viv_servicios_vivh":
        return compare_servicios_payloads(legacy, amigo)
    return compare_unidades_medicas_payloads(legacy, amigo)
