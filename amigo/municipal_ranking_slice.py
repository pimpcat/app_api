"""Ranking municipal genérico desde AMIGO (lote ranking_municipal).

Cubre indicadores cuyo response_profile legacy es ``ranking_municipal``
y cuyas métricas viven en ``indicadores.valor`` a nivel MUNICIPIO.
"""

from __future__ import annotations

from typing import Any, Optional, Sequence

from amigo.catalog_repository import CatalogRepository
from amigo.core_repository import CoreRepository
from amigo.settings import get_amigo_settings
from amigo.value_repository import ValueRepository
from ranking import build_top_bottom_response
from utils import norm_cve_mun

# catalog.json id → especificación CORE
MUNICIPAL_RANKING_SPECS: dict[str, dict[str, Any]] = {
    "socio_poblacion": {
        "core_clave": "poblacion",
        "sort_key": "pob_tot",
        "metric_keys": ["pob_tot", "pob_tot_2010"],
    },
    "socio_crecimiento": {
        "core_clave": "poblacion_crecimiento",
        "sort_key": "dist_porc",
        "metric_keys": ["dist_porc", "creci_00_10", "creci_10_20"],
    },
    "socio_edad_mediana": {
        "core_clave": "edad_mediana",
        "sort_key": "edad_mediana",
        "metric_keys": ["edad_mediana"],
    },
    "eco_unidades_economicas": {
        "core_clave": "unidades_economicas",
        "sort_key": "ue_den",
        "metric_keys": ["ue_den"],
    },
    "gov_habitantes_por_policia": {
        "core_clave": "habitantes_por_policia",
        "sort_key": "habxpol",
        "metric_keys": ["habxpol", "pob_tot", "pol_prev"],
        "habxpol_fallback": True,
    },
}


def core_clave_for_legacy(indicator_id: str) -> Optional[str]:
    spec = MUNICIPAL_RANKING_SPECS.get((indicator_id or "").strip())
    return (spec or {}).get("core_clave")


def supported_legacy_ids() -> list[str]:
    return sorted(MUNICIPAL_RANKING_SPECS.keys())


def _num_eq(a: Any, b: Any, *, tol: float = 1e-6) -> bool:
    if a is None and b is None:
        return True
    try:
        fa, fb = float(a), float(b)
        return abs(fa - fb) <= tol
    except (TypeError, ValueError):
        return a == b


def build_municipal_ranking_amigo(
    legacy_id: str,
    cve_mun: Optional[str] = None,
    nom_mun: Optional[str] = None,
    *,
    cve_ent: Optional[str] = None,
) -> dict[str, Any]:
    """Payload top5/middle/bottom5 desde instancia AMIGO."""
    key = (legacy_id or "").strip()
    spec = MUNICIPAL_RANKING_SPECS.get(key)
    if not spec:
        raise LookupError(f"Indicador no cableado a ranking municipal AMIGO: {key}")

    core_clave = spec["core_clave"]
    sort_key = spec["sort_key"]
    fallback_metrics: Sequence[str] = spec.get("metric_keys") or [sort_key]

    settings = get_amigo_settings()
    ent = (cve_ent or settings.get("default_ent") or "12").strip().zfill(2)[-2:]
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
    # Asegurar sort_key y fallbacks en el SELECT
    for m in fallback_metrics:
        if m not in metric_keys:
            metric_keys.append(m)

    values = ValueRepository().get_municipal_metric_map(ent, metric_keys)

    # Compatibilidad legacy: habxpol = pob_tot / pol_prev si viene vacío
    if spec.get("habxpol_fallback"):
        for _mun, metrics in values.items():
            if metrics.get("habxpol") is not None:
                continue
            try:
                pol = float(metrics.get("pol_prev") or 0)
                pob = float(metrics.get("pob_tot") or 0)
            except (TypeError, ValueError):
                pol, pob = 0.0, 0.0
            metrics["habxpol"] = (pob / pol) if pol > 0 else 0.0

    names = {
        (r.get("cve_mun") or "").strip(): (r.get("nomgeo") or "").strip()
        for r in CoreRepository().list_municipalities(ent)
    }

    rows: list[dict[str, Any]] = []
    for mun, metrics in values.items():
        if metrics.get(sort_key) is None:
            continue
        nm = names.get(mun) or mun
        if not nm:
            continue
        row: dict[str, Any] = {"cve_mun": mun, "nom_mun": nm}
        for mk in metric_keys:
            if mk in metrics:
                row[mk] = metrics.get(mk)
        rows.append(row)

    if not rows:
        raise LookupError(
            f"No hay observaciones MUNICIPIO para '{core_clave}' en la instancia"
        )

    field_keys = [k for k in metric_keys if any(k in r for r in rows)]

    def fmt(r: dict[str, Any], h: bool) -> dict[str, Any]:
        out = {
            "cve_mun": r["cve_mun"],
            "nom_mun": r["nom_mun"],
            "highlight": h,
        }
        for fk in field_keys:
            out[fk] = r.get(fk)
        return out

    payload = build_top_bottom_response(rows, sort_key, cve, nom, fmt)
    payload["ok"] = True
    payload["data_source"] = "amigo"
    payload["cve_ent"] = ent
    payload["core_indicator"] = core_clave
    payload["legacy_indicator"] = key
    payload["sort_key"] = sort_key
    payload["municipios_con_dato"] = len(rows)
    return payload


def compare_ranking_payloads(
    legacy: dict[str, Any],
    amigo: dict[str, Any],
    *,
    sort_key: str,
) -> dict[str, Any]:
    """Diff top5/bottom5/middle por cve_mun + métrica de ordenamiento."""

    def _index(section: Any) -> dict[str, Any]:
        if not isinstance(section, list):
            return {}
        return {
            str(r.get("cve_mun") or "").strip(): r
            for r in section
            if r and r.get("cve_mun")
        }

    mismatches: list[dict[str, Any]] = []
    for sec in ("top5", "bottom5"):
        li = _index(legacy.get(sec))
        ai = _index(amigo.get(sec))
        if list(li.keys()) != list(ai.keys()):
            mismatches.append(
                {
                    "section": sec,
                    "type": "order_or_keys",
                    "legacy": list(li.keys()),
                    "amigo": list(ai.keys()),
                }
            )
        for k in set(li) | set(ai):
            if k not in li or k not in ai:
                mismatches.append({"section": sec, "type": "missing_row", "cve_mun": k})
                continue
            lv = li[k].get(sort_key)
            av = ai[k].get(sort_key)
            if not _num_eq(lv, av):
                mismatches.append(
                    {
                        "section": sec,
                        "type": sort_key,
                        "cve_mun": k,
                        "legacy": lv,
                        "amigo": av,
                    }
                )

    lm = legacy.get("middle")
    am = amigo.get("middle")
    if bool(lm) != bool(am):
        mismatches.append({"section": "middle", "type": "presence", "legacy": lm, "amigo": am})
    elif isinstance(lm, dict) and isinstance(am, dict):
        if (lm.get("cve_mun") or "") != (am.get("cve_mun") or ""):
            mismatches.append(
                {
                    "section": "middle",
                    "type": "cve_mun",
                    "legacy": lm.get("cve_mun"),
                    "amigo": am.get("cve_mun"),
                }
            )

    return {
        "match": len(mismatches) == 0,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:40],
        "sort_key": sort_key,
        "legacy_top5": [r.get("cve_mun") for r in (legacy.get("top5") or [])],
        "amigo_top5": [r.get("cve_mun") for r in (amigo.get("top5") or [])],
        "amigo_municipios_con_dato": amigo.get("municipios_con_dato"),
    }
