"""Indicadores con ranking municipal + filas Nacional/Estatal (vistas portal)."""

from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from amigo.catalog_repository import CatalogRepository
from amigo.core_repository import CoreRepository
from amigo.municipal_ranking_slice import compare_ranking_payloads
from amigo.settings import get_amigo_settings
from amigo.territory_resolver import TerritoryResolver
from amigo.value_repository import ValueRepository
from ranking import build_top_bottom_response
from utils import norm_cve_mun

# variant:
#   tabla — tabla_nacional + tabla_entidad (labels institucionales)
#   entidad_only — solo tabla_entidad (inversión pública)
#   vivienda_participacion — nacional/estatal con solo tasas creci_*

NATIONAL_STATE_SPECS: dict[str, dict[str, Any]] = {
    "viv_participacion_vivh": {
        "core_clave": "participacion_viviendas",
        "sort_key": "part_por_vivh",
        "metric_keys": [
            "part_por_vivh",
            "creci_viv_pp_prev",
            "creci_viv_prev_latest",
        ],
        "variant": "vivienda_participacion",
        "cve_max": 85,
    },
    "eco_caracteristicas_economicas": {
        "core_clave": "caracteristicas_economicas",
        "sort_key": "prod_brut",
        "metric_keys": ["ue", "pers_ocup", "prod_brut"],
        "variant": "tabla",
        "int_keys": ["ue", "pers_ocup"],
        "nacional_label": "Estados Unidos Mexicanos",
        "estatal_label": "Entidad Federativa",
    },
    "eco_superficie_agricultura": {
        "core_clave": "superficie_agricultura",
        "sort_key": "sup_sembrieg",
        "metric_keys": [
            "sup_cieloabtot",
            "sup_sembtot",
            "sup_sembtemp",
            "sup_sembrieg",
        ],
        "variant": "tabla",
        "nacional_label": "Estados Unidos Mexicanos",
        "estatal_label": "Entidad federativa",
    },
    "gov_inversion_publica": {
        "core_clave": "inversion_publica",
        "sort_key": "total_inv",
        "metric_keys": [
            "total_inv",
            "gob_inv",
            "desoc_inv",
            "desec_inv",
            "otras_inv",
        ],
        "variant": "entidad_only",
        "estatal_label": "Entidad federativa",
    },
    "gov_instituciones_admin_publica": {
        "core_clave": "instituciones_administracion_publica",
        "sort_key": "total_inst",
        "metric_keys": [
            "total_inst",
            "inst_central",
            "inst_parampal",
            "personal",
        ],
        "variant": "tabla",
        "nacional_label": "Estados Unidos Mexicanos",
        "estatal_label": "Entidad Federativa",
    },
}


def core_clave_for_legacy(indicator_id: str) -> Optional[str]:
    spec = NATIONAL_STATE_SPECS.get((indicator_id or "").strip())
    return (spec or {}).get("core_clave")


def supported_legacy_ids() -> list[str]:
    return sorted(NATIONAL_STATE_SPECS.keys())


def _cast_metrics(
    metrics: dict[str, Optional[float]], int_keys: Sequence[str]
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in metrics.items():
        if v is None:
            out[k] = None
        elif k in int_keys:
            out[k] = int(round(v))
        else:
            out[k] = v
    return out


def _fmt_row(
    cve_mun: Any,
    nom_mun: str,
    metrics: dict[str, Any],
    field_keys: Sequence[str],
    highlight: bool,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "cve_mun": cve_mun,
        "nom_mun": nom_mun,
        "highlight": highlight,
    }
    for fk in field_keys:
        if fk in metrics:
            out[fk] = metrics.get(fk)
    return out


def build_national_state_amigo(
    legacy_id: str,
    cve_mun: Optional[str] = None,
    nom_mun: Optional[str] = None,
    *,
    cve_ent: Optional[str] = None,
) -> dict[str, Any]:
    key = (legacy_id or "").strip()
    spec = NATIONAL_STATE_SPECS.get(key)
    if not spec:
        raise LookupError(f"Indicador no cableado (national_state): {key}")

    core_clave = spec["core_clave"]
    sort_key = spec["sort_key"]
    fallback_metrics: Sequence[str] = spec.get("metric_keys") or [sort_key]
    int_keys = set(spec.get("int_keys") or [])
    variant = spec.get("variant") or "tabla"
    cve_max = int(spec.get("cve_max") or 999)

    from amigo.territory_resolver import normalize_cve_ent

    ent = normalize_cve_ent(cve_ent)
    cve = norm_cve_mun(cve_mun or "")
    nom = (nom_mun or "").strip().lower()

    catalog = CatalogRepository()
    ind = catalog.get_indicator(core_clave)
    if not ind or ind.get("activo") is False:
        raise LookupError(f"Indicador CORE '{core_clave}' no encontrado o inactivo")

    metrics_meta = catalog.get_indicator_metrics(core_clave)
    metric_keys = [m["metrica_clave"] for m in metrics_meta if m.get("metrica_clave")]
    if not metric_keys:
        metric_keys = list(fallback_metrics)
    for m in fallback_metrics:
        if m not in metric_keys:
            metric_keys.append(m)

    resolver = TerritoryResolver()
    ctx = resolver.resolve(ent, None)
    if not ctx.connection_key:
        raise LookupError(f"Sin connection_key para {ent}")
    ck = ctx.connection_key

    vrepo = ValueRepository()
    mun_map = vrepo.get_municipal_metric_map(ent, metric_keys, connection_key=ck)
    ent_metrics = _cast_metrics(
        vrepo.get_entity_metrics(ent, metric_keys, connection_key=ck), int_keys
    )
    nat_metrics = _cast_metrics(
        vrepo.get_national_metrics(metric_keys, connection_key=ck), int_keys
    )

    names = {
        (r.get("cve_mun") or "").strip(): (r.get("nomgeo") or "").strip()
        for r in CoreRepository().list_municipalities(ent)
    }

    rows: list[dict[str, Any]] = []
    for mun, metrics in mun_map.items():
        try:
            if int(mun) > cve_max:
                continue
        except ValueError:
            continue
        casted = _cast_metrics(metrics, int_keys)
        if casted.get(sort_key) is None:
            continue
        nm = names.get(mun) or mun
        if not nm:
            continue
        row: dict[str, Any] = {"cve_mun": mun, "nom_mun": nm, **casted}
        rows.append(row)

    if not rows:
        raise LookupError(f"Sin observaciones MUNICIPIO para '{core_clave}'")

    field_keys = [k for k in metric_keys if any(k in r for r in rows)]

    def fmt(r: dict[str, Any], h: bool) -> dict[str, Any]:
        return _fmt_row(r.get("cve_mun"), r.get("nom_mun") or "", r, field_keys, h)

    payload = build_top_bottom_response(rows, sort_key, cve, nom, fmt)
    payload["ok"] = True
    payload["data_source"] = "amigo"
    payload["cve_ent"] = ent
    payload["core_indicator"] = core_clave
    payload["legacy_indicator"] = key
    payload["sort_key"] = sort_key
    payload["municipios_con_dato"] = len(rows)

    if variant == "vivienda_participacion":
        payload["nacional"] = (
            {
                "nom_mun": "Nacional",
                "creci_viv_pp_prev": nat_metrics.get("creci_viv_pp_prev"),
                "creci_viv_prev_latest": nat_metrics.get("creci_viv_prev_latest"),
                # compat lectura UI legacy
                "creci_00_10": nat_metrics.get("creci_viv_pp_prev"),
                "creci_10_20": nat_metrics.get("creci_viv_prev_latest"),
            }
            if nat_metrics
            else None
        )
        payload["estatal"] = (
            {
                "nom_mun": "Estatal",
                "creci_viv_pp_prev": ent_metrics.get("creci_viv_pp_prev"),
                "creci_viv_prev_latest": ent_metrics.get("creci_viv_prev_latest"),
                "creci_00_10": ent_metrics.get("creci_viv_pp_prev"),
                "creci_10_20": ent_metrics.get("creci_viv_prev_latest"),
            }
            if ent_metrics
            else None
        )
    elif variant == "entidad_only":
        if not ent_metrics or ent_metrics.get(sort_key) is None:
            raise LookupError(f"Falta fila ENTIDAD para '{core_clave}'")
        label = spec.get("estatal_label") or "Entidad federativa"
        payload["tabla_entidad"] = _fmt_row(
            ent, label, ent_metrics, field_keys, False
        )
    else:
        nat_label = spec.get("nacional_label") or "Estados Unidos Mexicanos"
        est_label = spec.get("estatal_label") or "Entidad Federativa"
        if nat_metrics and any(nat_metrics.get(k) is not None for k in field_keys):
            payload["tabla_nacional"] = _fmt_row(
                "00", nat_label, nat_metrics, field_keys, False
            )
        else:
            payload["tabla_nacional"] = None
        if ent_metrics and any(ent_metrics.get(k) is not None for k in field_keys):
            payload["tabla_entidad"] = _fmt_row(
                ent, est_label, ent_metrics, field_keys, False
            )
        else:
            payload["tabla_entidad"] = None

    return payload


def compare_national_state_payloads(
    legacy: dict[str, Any],
    amigo: dict[str, Any],
    *,
    sort_key: str,
) -> dict[str, Any]:
    base = compare_ranking_payloads(legacy, amigo, sort_key=sort_key)
    mismatches = list(base.get("mismatches") or [])

    def _cmp_block(name: str, lk: str, ak: str) -> None:
        lv = legacy.get(lk)
        av = amigo.get(ak)
        if lv is None and av is None:
            return
        if type(lv) is not type(av) and not (isinstance(lv, dict) and isinstance(av, dict)):
            # None vs dict
            if bool(lv) != bool(av):
                mismatches.append(
                    {"section": name, "type": "presence", "legacy": bool(lv), "amigo": bool(av)}
                )
            return
        if isinstance(lv, dict) and isinstance(av, dict):
            for field in (sort_key, "creci_00_10", "creci_10_20", "ue", "prod_brut", "total_inv", "total_inst"):
                if field not in lv and field not in av:
                    continue
                from amigo.municipal_ranking_slice import _num_eq

                if not _num_eq(lv.get(field), av.get(field)):
                    mismatches.append(
                        {
                            "section": name,
                            "type": field,
                            "legacy": lv.get(field),
                            "amigo": av.get(field),
                        }
                    )

    _cmp_block("nacional", "nacional", "nacional")
    _cmp_block("estatal", "estatal", "estatal")
    _cmp_block("tabla_nacional", "tabla_nacional", "tabla_nacional")
    _cmp_block("tabla_entidad", "tabla_entidad", "tabla_entidad")

    return {
        **base,
        "match": len(mismatches) == 0,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:50],
    }


LEGACY_VISTA_BUILDERS: dict[str, Callable[..., dict[str, Any]]] = {}


def register_legacy_vista_builders() -> None:
    """Carga lazy para evitar imports circulares al importar el módulo."""
    if LEGACY_VISTA_BUILDERS:
        return
    from database import get_db
    from vistas_tab_municipal import (
        build_caracteristicas_economicas_response,
        build_instituciones_admin_response,
        build_inversion_publica_response,
        build_superficie_agricultura_response,
        build_vivienda_participacion_response,
    )

    def _wrap(fn):
        def _call(cve: str, nom: str) -> dict[str, Any]:
            with get_db() as conn:
                return fn(conn, cve, nom)

        return _call

    LEGACY_VISTA_BUILDERS.update(
        {
            "viv_participacion_vivh": _wrap(build_vivienda_participacion_response),
            "eco_caracteristicas_economicas": _wrap(
                build_caracteristicas_economicas_response
            ),
            "eco_superficie_agricultura": _wrap(build_superficie_agricultura_response),
            "gov_inversion_publica": _wrap(build_inversion_publica_response),
            "gov_instituciones_admin_publica": _wrap(build_instituciones_admin_response),
        }
    )


def build_legacy_vista_payload(legacy_id: str, cve: str, nom: str) -> dict[str, Any]:
    register_legacy_vista_builders()
    fn = LEGACY_VISTA_BUILDERS.get(legacy_id)
    if not fn:
        raise LookupError(f"Sin builder legacy para {legacy_id}")
    return fn(cve, nom)
