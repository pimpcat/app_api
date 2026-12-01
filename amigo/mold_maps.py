"""Mapeo molde Indicator Refresh (columnas XLSX) → contrato indicadores.valor.

Los moldes UI no cambian: mismas columnas que catalog/tab_*.
El backend traduce a metrica_clave + nivel + periodo.

Periodo: si está vacío en el mapa, el writer intenta reutilizar el periodo
ya existente en indicadores.valor para esa métrica (evita duplicados).
"""

from __future__ import annotations

from typing import Any, Optional


def _m(periodo: str = "", *, clave: Optional[str] = None) -> dict[str, Any]:
    out: dict[str, Any] = {"periodo": periodo or ""}
    if clave:
        out["metrica_clave"] = clave
    return out


# template_id municipal Refresh (= catalog.json id) → spec AMIGO
MOLD_TO_VALOR: dict[str, dict[str, Any]] = {
    "socio_poblacion": {
        "core_clave": "poblacion",
        "metrics": {
            "pob_tot": _m("2020"),
            "pob_tot_2010": _m("2010"),
        },
    },
    "socio_crecimiento": {
        "core_clave": "poblacion_crecimiento",
        "metrics": {
            "dist_porc": _m("2020"),
            "creci_00_10": _m("2010"),
            "creci_10_20": _m("2020"),
        },
    },
    "socio_edad_mediana": {
        "core_clave": "edad_mediana",
        "metrics": {
            "edad_mediana": _m("2020"),
        },
    },
    "socio_nacimientos": {
        "core_clave": "nacimientos",
        # Periodo vacío: el writer usa periodo_override (data_year ENR) o lookup.
        "metrics": {
            "naci": _m(""),
            "naci_24": _m("", clave="naci"),
            "naci24": _m("", clave="naci"),
            "por_naci_ent": _m(""),
            "por_naci24": _m("", clave="por_naci_ent"),
            "por_naci_24": _m("", clave="por_naci_ent"),
            "por_naci_mun": _m(""),
            "por_naci_2024_redo": _m("", clave="por_naci_mun"),
            "porc_naci_2024_redo": _m("", clave="por_naci_mun"),
            "por_naci_2024": _m("", clave="por_naci_mun"),
        },
    },
    "socio_defunciones": {
        "core_clave": "defunciones",
        # Periodo vacío: writer usa periodo_override (data_year EDR) o lookup.
        "metrics": {
            "defu": _m(""),
            "por_def_ent": _m(""),
            "defu_por": _m("", clave="por_def_ent"),
            "por_def_24": _m("", clave="por_def_ent"),
            "por_def24": _m("", clave="por_def_ent"),
            "por_def_mun": _m(""),
            "por_def_2024_redo": _m("", clave="por_def_mun"),
            "porc_def_2024_redo": _m("", clave="por_def_mun"),
            "por_def_2024": _m("", clave="por_def_mun"),
        },
    },
    "socio_unidades_medicas": {
        "core_clave": "unidades_medicas",
        # Periodo vacío: writer usa periodo_override (edición CLUES YYYYMM → año).
        "metrics": {
            "imss": _m(""),
            "issste": _m(""),
            "semar": _m(""),
            "imb": _m(""),
            "sesa": _m(""),
            "ssa": _m(""),
            "total": _m("", clave="total_unidades_medicas"),
            "total_unidades_medicas": _m(""),
        },
    },
    "socio_escolaridad": {
        "core_clave": "grado_promedio_escolaridad",
        # Periodo vacío: writer usa periodo_override (año CPV latest).
        "metrics": {
            "graproes": _m(""),
        },
    },
    "socio_analfabetismo": {
        "core_clave": "tasa_analfabetismo",
        "metrics": {
            "tasa_an_red": _m("2020"),
            "tasa_an2020": _m("2020"),
            "tasa_an2010": _m("2010"),
        },
    },
    "viv_participacion_vivh": {
        "core_clave": "participacion_viviendas",
        "metrics": {
            "part_por_vivh": _m("2020"),
            "creci_00_10": _m("2010"),
            "creci_10_20": _m("2020"),
        },
    },
    "viv_servicios_vivh": {
        "core_clave": "servicios_viviendas",
        "metrics": {
            "por_redo_ener": _m("2020"),
            "por_redo_agua": _m("2020"),
            "por_redo_drenaje": _m("2020"),
        },
    },
    "eco_poblacion_ocupada": {
        "core_clave": "poblacion_ocupada",
        "metrics": {
            "ocupada": _m("2020"),
            "sin_escol": _m("2020"),
            "primaria": _m("2020"),
            "secund": _m("2020"),
            "med_sup": _m("2020"),
            "superior": _m("2020"),
            "no_esp": _m("2020"),
            "pea_ocup": _m("2020"),
        },
    },
    "eco_caracteristicas_economicas": {
        "core_clave": "caracteristicas_economicas",
        "metrics": {
            "ue": _m("2023"),
            "pers_ocup": _m("2023"),
            "prod_brut": _m("2023"),
        },
    },
    "eco_unidades_economicas": {
        "core_clave": "unidades_economicas",
        "metrics": {
            "ue_den": _m("2024"),
        },
    },
    "eco_superficie_agricultura": {
        "core_clave": "superficie_agricultura",
        "metrics": {
            "sup_cieloabtot": _m("2022"),
            "sup_sembtot": _m("2022"),
            "sup_sembtemp": _m("2022"),
            "sup_sembrieg": _m("2022"),
        },
    },
    "gov_inversion_publica": {
        "core_clave": "inversion_publica",
        "metrics": {
            "total_inv": _m("2022"),
            "gob_inv": _m("2022"),
            "desoc_inv": _m("2022"),
            "desec_inv": _m("2022"),
            "otras_inv": _m("2022"),
        },
    },
    "gov_instituciones_admin_publica": {
        "core_clave": "instituciones_administracion_publica",
        "metrics": {
            "total_inst": _m("2022"),
            "inst_central": _m("2022"),
            "inst_parampal": _m("2022"),
            "personal": _m("2022"),
        },
    },
    "gov_habitantes_por_policia": {
        "core_clave": "habitantes_por_policia",
        "metrics": {
            "habxpol": _m("2022"),
            "pob_tot": _m("2020"),
            "pol_prev": _m("2022"),
        },
    },
    # Solo panel Inicio (no hay vista de indicador dedicada).
    "home_kpi_viviendas": {
        "core_clave": "viviendas_particulares",
        "metrics": {
            "vivpar_hab": _m("2020"),
            "tvivpar": _m("2020"),
        },
    },
    "home_kpi_pobreza": {
        "core_clave": "pobreza",
        "metrics": {
            "pob_pobre": _m("2020"),
        },
    },
}


def _spec_from_core_clave(core_clave: str) -> Optional[dict[str, Any]]:
    """Arma mold spec desde métricas publicadas en CORE."""
    try:
        from amigo.catalog_repository import CatalogRepository

        repo = CatalogRepository()
        ind = repo.get_indicator(core_clave)
        if not ind:
            return None
        rows = repo.get_indicator_metrics(core_clave)
        if not rows:
            return None
        metrics: dict[str, Any] = {}
        for r in rows:
            mk = str(r.get("metrica_clave") or "").strip()
            if not mk:
                continue
            # Columna XLSX = metrica_clave (contrato AMIGO); periodo vacío → writer reutiliza.
            metrics[mk] = _m("", clave=mk)
        if not metrics:
            return None
        return {"core_clave": core_clave, "metrics": metrics, "source": "core"}
    except Exception:
        return None


def _spec_from_catalog(template_id: str) -> Optional[dict[str, Any]]:
    """
    P5: entrada catalog.json con core_indicator_key y/o refresh_mold / amigo.mold.
    """
    try:
        from indicators_catalog_loader import load_indicators_catalog_raw

        cat = load_indicators_catalog_raw()
    except Exception:
        return None
    tid = (template_id or "").strip()
    for ind in cat.get("indicators") or []:
        if str(ind.get("id") or "") != tid:
            continue
        amigo = ind.get("amigo") if isinstance(ind.get("amigo"), dict) else {}
        mold = ind.get("refresh_mold") or amigo.get("mold")
        if isinstance(mold, dict) and mold.get("metrics"):
            metrics_in = mold.get("metrics") or {}
            metrics: dict[str, Any] = {}
            for col, meta in metrics_in.items():
                if isinstance(meta, dict):
                    metrics[str(col)] = _m(
                        str(meta.get("periodo") or ""),
                        clave=meta.get("metrica_clave"),
                    )
                else:
                    metrics[str(col)] = _m("", clave=str(meta) if meta else None)
            core = (
                mold.get("core_clave")
                or ind.get("core_indicator_key")
                or amigo.get("core_clave")
                or tid
            )
            return {"core_clave": str(core), "metrics": metrics, "source": "catalog_mold"}
        core_key = (
            ind.get("core_indicator_key")
            or amigo.get("core_clave")
            or None
        )
        if core_key:
            spec = _spec_from_core_clave(str(core_key))
            if spec:
                return spec
        # Fallback: fields del catálogo → métricas 1:1
        fields = ind.get("fields") or []
        if fields:
            metrics = {}
            for f in fields:
                col = str(f.get("column") or f.get("key") or "").strip()
                if col:
                    metrics[col] = _m("", clave=str(f.get("key") or col))
            if metrics:
                return {
                    "core_clave": str(core_key or tid),
                    "metrics": metrics,
                    "source": "catalog_fields",
                }
        break
    return None


def mold_spec_for_template(template_id: str) -> Optional[dict[str, Any]]:
    """
    Acepta id municipal (`socio_poblacion`) o nacional (`socio_nacimientos__nacional`).
    Orden: mapa fijo 17 → catalog/CORE dinámico (P5) → None.
    """
    tid = (template_id or "").strip()
    if not tid:
        return None
    scope = "municipal"
    base = tid
    if tid.endswith("__nacional"):
        scope = "nacional"
        base = tid[: -len("__nacional")]

    if base in MOLD_TO_VALOR:
        spec = dict(MOLD_TO_VALOR[base])
        spec["scope"] = scope
        spec["source"] = "static_map"
        return spec

    dyn = _spec_from_catalog(base)
    if dyn:
        dyn = dict(dyn)
        dyn["scope"] = scope
        return dyn

    # Último intento: template_id == clave CORE
    dyn = _spec_from_core_clave(base)
    if dyn:
        dyn = dict(dyn)
        dyn["scope"] = scope
        return dyn
    return None


def resolve_metric_clave(column: str, spec: dict[str, Any]) -> Optional[tuple[str, str]]:
    """Columna del molde/staging → (metrica_clave, periodo)."""
    metrics = spec.get("metrics") or {}
    col = (column or "").strip()
    if col in metrics:
        m = metrics[col]
        clave = m.get("metrica_clave") or col
        periodo = str(m.get("periodo") or "")
        return str(clave), periodo
    low = {k.lower(): k for k in metrics}
    hit = low.get(col.lower())
    if hit:
        m = metrics[hit]
        clave = m.get("metrica_clave") or hit
        periodo = str(m.get("periodo") or "")
        return str(clave), periodo
    return None


def supported_refresh_templates() -> list[str]:
    bases = set(MOLD_TO_VALOR.keys())
    try:
        from indicators_catalog_loader import load_indicators_catalog_raw

        for ind in load_indicators_catalog_raw().get("indicators") or []:
            if not ind.get("enabled", True):
                continue
            iid = str(ind.get("id") or "").strip()
            if not iid:
                continue
            amigo = ind.get("amigo") if isinstance(ind.get("amigo"), dict) else {}
            if (
                ind.get("core_indicator_key")
                or amigo.get("core_clave")
                or ind.get("refresh_mold")
                or amigo.get("mold")
                or iid in MOLD_TO_VALOR
            ):
                bases.add(iid)
    except Exception:
        pass
    ordered = sorted(bases)
    return ordered + [f"{b}__nacional" for b in ordered]
