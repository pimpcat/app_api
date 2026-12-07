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
        # Tasas propias (no reutilizar creci_00_10/creci_10_20 de población).
        "metrics": {
            "part_por_vivh": _m("2020"),
            "creci_viv_pp_prev": _m("2010"),
            "creci_viv_prev_latest": _m("2020"),
            # Aliases legacy de molde viejo → mismas métricas nuevas si aún llegan.
            "creci_00_10": _m("2010", clave="creci_viv_pp_prev"),
            "creci_10_20": _m("2020", clave="creci_viv_prev_latest"),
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
            "sup_cieloabtot": _m("2016"),
            "sup_sembtot": _m("2016"),
            "sup_sembtemp": _m("2016"),
            "sup_sembrieg": _m("2016"),
        },
    },
    "gov_inversion_publica": {
        "core_clave": "inversion_publica",
        "metrics": {
            "total_inv": _m("2025"),
            "gob_inv": _m("2025"),
            "desoc_inv": _m("2025"),
            "desec_inv": _m("2025"),
            "otras_inv": _m("2025"),
        },
    },
    "gov_instituciones_admin_publica": {
        "core_clave": "instituciones_administracion_publica",
        "metrics": {
            "total_inst": _m("2024"),
            "inst_central": _m("2024"),
            "inst_parampal": _m("2024"),
            "personal": _m("2024"),
        },
    },
    "gov_habitantes_por_policia": {
        "core_clave": "habitantes_por_policia",
        "metrics": {
            "habxpol": _m("2024"),
            "pob_tot": _m("2020"),
            "pol_prev": _m("2024"),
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


def _core_clave_hint(base: str) -> Optional[str]:
    """core_clave desde mapa estático o catalog (sin armar metrics)."""
    static = MOLD_TO_VALOR.get(base)
    if static and static.get("core_clave"):
        return str(static["core_clave"])
    try:
        from indicators_catalog_loader import load_indicators_catalog_raw

        for ind in load_indicators_catalog_raw().get("indicators") or []:
            if str(ind.get("id") or "") != base:
                continue
            amigo = ind.get("amigo") if isinstance(ind.get("amigo"), dict) else {}
            return str(
                ind.get("core_indicator_key")
                or amigo.get("core_clave")
                or (ind.get("refresh_mold") or {}).get("core_clave")
                or ""
            ).strip() or None
    except Exception:
        return None
    return None


def _merge_static_aliases(
    preferred: dict[str, Any], static: Optional[dict[str, Any]]
) -> dict[str, Any]:
    """Conserva columnas alias del mapa fijo (moldes viejos) sin pisar claves Studio/CORE."""
    if not static or not isinstance(static.get("metrics"), dict):
        return preferred
    merged = dict(preferred.get("metrics") or {})
    for col, meta in static["metrics"].items():
        if col not in merged:
            merged[col] = meta
    out = dict(preferred)
    out["metrics"] = merged
    src = str(preferred.get("source") or "dynamic")
    if "static_aliases" not in src:
        out["source"] = f"{src}+static_aliases"
    if not out.get("core_clave") and static.get("core_clave"):
        out["core_clave"] = static["core_clave"]
    return out


def mold_spec_for_template(template_id: str) -> Optional[dict[str, Any]]:
    """
    Acepta id municipal (`socio_poblacion`) o nacional (`socio_nacimientos__nacional`).

    Orden (Studio manda sobre el mapa fijo):
      1) CORE (métricas actuales del Indicators Studio)
      2) catalog.json refresh_mold / fields
      3) MOLD_TO_VALOR estático
    Los alias del mapa fijo se mezclan al final para moldes legacy.
    """
    tid = (template_id or "").strip()
    if not tid:
        return None
    scope = "municipal"
    base = tid
    if tid.endswith("__nacional"):
        scope = "nacional"
        base = tid[: -len("__nacional")]

    static = MOLD_TO_VALOR.get(base)
    core_clave = _core_clave_hint(base)

    dyn = _spec_from_core_clave(core_clave) if core_clave else None
    if not (dyn and dyn.get("metrics")):
        dyn = _spec_from_catalog(base)
    if not (dyn and dyn.get("metrics")) and not core_clave:
        dyn = _spec_from_core_clave(base)

    if dyn and dyn.get("metrics"):
        spec = _merge_static_aliases(dict(dyn), static)
        spec["scope"] = scope
        return spec

    if static:
        spec = dict(static)
        spec["scope"] = scope
        spec["source"] = "static_map"
        return spec
    return None


def role_metric_keys(
    template_id: str,
    *,
    defaults: tuple[str, ...],
    min_roles: int | None = None,
) -> tuple[str, ...]:
    """
    Claves de molde por rol: principal primero, luego orden CORE.

    Sirve a watchers (p. ej. vivh: part + 2 CAGR) para que un rename en
    Indicators Studio se refleje al armar el XLSX sin hardcode.
    """
    needed = int(min_roles or len(defaults))
    fallback = tuple(defaults[:needed]) if defaults else tuple()
    try:
        spec = mold_spec_for_template(template_id) or {}
        core = str(spec.get("core_clave") or "").strip()
        rows: list[dict[str, Any]] = []
        if core:
            from amigo.catalog_repository import CatalogRepository

            rows = list(CatalogRepository().get_indicator_metrics(core) or [])
        if len(rows) >= needed:
            principal = next((r for r in rows if r.get("principal")), None)
            others = [r for r in rows if not r.get("principal")]
            others.sort(
                key=lambda r: (
                    int(r.get("orden") or 99),
                    str(r.get("metrica_clave") or ""),
                )
            )
            ordered: list[str] = []
            if principal and principal.get("metrica_clave"):
                ordered.append(str(principal["metrica_clave"]))
            for r in others:
                mk = str(r.get("metrica_clave") or "").strip()
                if mk and mk not in ordered:
                    ordered.append(mk)
                if len(ordered) >= needed:
                    break
            if len(ordered) >= needed:
                return tuple(ordered[:needed])

        # Spec metrics 1:1 (sin alias) en orden de aparición
        cols: list[str] = []
        for col, meta in (spec.get("metrics") or {}).items():
            if not isinstance(meta, dict):
                continue
            target = str(meta.get("metrica_clave") or col).strip()
            if target != col:
                continue  # alias legacy
            if col not in cols:
                cols.append(col)
            if len(cols) >= needed:
                return tuple(cols[:needed])
    except Exception:
        pass
    return fallback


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
