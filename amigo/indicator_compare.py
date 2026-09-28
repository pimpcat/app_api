"""Comparador municipal de indicadores (N territorios, mismas métricas).

Dogma: solo valores duros + diferencia absoluta vs el primero (referencia).
No inventa tasas relativas ni métricas nuevas almacenadas.
"""

from __future__ import annotations

import re
from typing import Any, Optional, Sequence

from amigo.core_repository import CoreRepository
from amigo.final_two_slice import FINAL_SPECS
from amigo.municipal_ranking_slice import MUNICIPAL_RANKING_SPECS
from amigo.national_state_slice import NATIONAL_STATE_SPECS
from amigo.states_ranking_slice import STATES_RANKING_SPECS
from amigo.value_repository import ValueRepository
from indicators_catalog_loader import indicator_by_id
from utils import norm_cve_mun

MAX_TERRITORIES = 5


def _compare_block(catalog: dict[str, Any]) -> dict[str, Any]:
    block = catalog.get("compare")
    return block if isinstance(block, dict) else {}


def _legacy_compare_spec(key: str) -> Optional[dict[str, Any]]:
    """Specs cableados en Python (C3); fallback si el catálogo no declara compare."""
    if key in MUNICIPAL_RANKING_SPECS:
        s = MUNICIPAL_RANKING_SPECS[key]
        return {
            "core_clave": s["core_clave"],
            "sort_key": s["sort_key"],
            "metric_keys": list(s.get("metric_keys") or [s["sort_key"]]),
            "habxpol_fallback": bool(s.get("habxpol_fallback")),
        }

    if key in STATES_RANKING_SPECS:
        s = STATES_RANKING_SPECS[key]
        sort_key = s["mun_sort_key"]
        return {
            "core_clave": s["core_clave"],
            "sort_key": sort_key,
            "metric_keys": list(s.get("mun_metric_keys") or [sort_key]),
            "habxpol_fallback": False,
        }

    if key in NATIONAL_STATE_SPECS:
        s = NATIONAL_STATE_SPECS[key]
        sort_key = s["sort_key"]
        return {
            "core_clave": s["core_clave"],
            "sort_key": sort_key,
            "metric_keys": list(s.get("metric_keys") or [sort_key]),
            "habxpol_fallback": False,
        }

    if key in FINAL_SPECS:
        s = FINAL_SPECS[key]
        sort_key = s.get("sort_key") or (s.get("metric_keys") or [None])[0]
        if not sort_key:
            return None
        return {
            "core_clave": s["core_clave"],
            "sort_key": sort_key,
            "metric_keys": list(s.get("metric_keys") or [sort_key]),
            "habxpol_fallback": False,
        }

    return None


def _metric_keys_from_catalog(catalog: dict[str, Any], compare: dict[str, Any]) -> list[str]:
    explicit = compare.get("metric_keys")
    if isinstance(explicit, list):
        keys = [str(k).strip() for k in explicit if str(k).strip()]
        if keys:
            return keys
    pres = catalog.get("presentation") or {}
    for source in (pres.get("bar_metrics"), pres.get("chart_metrics")):
        if isinstance(source, list) and source:
            return [str(k).strip() for k in source if str(k).strip()]
    return [
        str(f.get("key") or "").strip()
        for f in (catalog.get("fields") or [])
        if str(f.get("key") or "").strip()
    ]


def _compare_spec_from_catalog(
    indicator_id: str, catalog: Optional[dict[str, Any]] = None
) -> Optional[dict[str, Any]]:
    """Deriva spec compare desde catalog.json (Indicators Studio)."""
    cat = catalog if catalog is not None else (indicator_by_id(indicator_id) or {})
    if not cat:
        return None
    compare = _compare_block(cat)
    if compare.get("enabled") is not True:
        return None

    amigo = cat.get("amigo") if isinstance(cat.get("amigo"), dict) else {}
    core_clave = (
        compare.get("core_clave")
        or amigo.get("core_clave")
        or cat.get("core_indicator_key")
        or ""
    ).strip()
    if not core_clave:
        legacy = _legacy_compare_spec(indicator_id)
        if legacy:
            core_clave = str(legacy.get("core_clave") or "").strip()
    if not core_clave:
        return None

    pres = cat.get("presentation") or {}
    sort_key = (compare.get("sort_key") or pres.get("sort_by") or "").strip()
    metric_keys = _metric_keys_from_catalog(cat, compare)
    legacy = _legacy_compare_spec(indicator_id)
    if not sort_key and legacy:
        sort_key = str(legacy.get("sort_key") or "").strip()
    if not metric_keys and legacy:
        metric_keys = list(legacy.get("metric_keys") or [])
    if not sort_key and metric_keys:
        sort_key = metric_keys[0]
    if not sort_key:
        return None
    if sort_key not in metric_keys:
        metric_keys = [sort_key] + [k for k in metric_keys if k != sort_key]

    habxpol_fallback = bool(compare.get("habxpol_fallback"))
    if not habxpol_fallback and legacy:
        habxpol_fallback = bool(legacy.get("habxpol_fallback"))

    return {
        "core_clave": core_clave,
        "sort_key": sort_key,
        "metric_keys": metric_keys,
        "habxpol_fallback": bool(compare.get("habxpol_fallback")),
    }


def _normalize_compare_spec(indicator_id: str) -> Optional[dict[str, Any]]:
    """Catálogo data-driven (compare.enabled) con fallback a specs legacy AMIGO."""
    key = (indicator_id or "").strip()
    if not key:
        return None

    catalog = indicator_by_id(key) or {}
    compare = _compare_block(catalog)
    if compare.get("enabled") is False:
        return None
    if compare.get("enabled") is True:
        spec = _compare_spec_from_catalog(key, catalog)
        if spec:
            return spec
        legacy = _legacy_compare_spec(key)
        if legacy:
            return legacy
        return None

    return _legacy_compare_spec(key)


def supported_compare_indicator_ids() -> list[str]:
    """Ids con compare habilitado: legacy + catálogo (compare.enabled)."""
    ids: set[str] = set()
    ids.update(MUNICIPAL_RANKING_SPECS.keys())
    ids.update(STATES_RANKING_SPECS.keys())
    ids.update(NATIONAL_STATE_SPECS.keys())
    ids.update(FINAL_SPECS.keys())

    try:
        from indicators_catalog_loader import load_indicators_catalog_raw

        for ind in load_indicators_catalog_raw().get("indicators") or []:
            if not isinstance(ind, dict):
                continue
            iid = str(ind.get("id") or "").strip()
            if not iid:
                continue
            compare = _compare_block(ind)
            if compare.get("enabled") is False:
                ids.discard(iid)
                continue
            if compare.get("enabled") is True:
                spec = _compare_spec_from_catalog(iid, ind) or _legacy_compare_spec(iid)
                if spec:
                    ids.add(iid)
    except Exception:
        pass

    return sorted(ids)


def compare_enabled_payload() -> dict[str, Any]:
    """Respuesta para GET /api/indicators/compare/enabled."""
    ids = supported_compare_indicator_ids()
    return {"ok": True, "indicator_ids": ids, "count": len(ids)}

# Etiquetas de periodo/serie para población (MULTI_METRIC).
_METRIC_LABELS_OVERRIDE: dict[str, dict[str, str]] = {
    "socio_poblacion": {
        "pob_tot_2010": "2010",
        "pob_tot": "2020",
    },
    "socio_edad_mediana": {
        "edad_mediana": "Edad mediana",
    },
}

# Variación temporal explícita (solo cuando first→last tiene sentido demográfico).
_TEMPORAL_VARIATION: dict[str, dict[str, str]] = {
    "socio_poblacion": {"from": "pob_tot_2010", "to": "pob_tot"},
}


def _pad_ent(raw: Optional[str]) -> str:
    digits = re.sub(r"\D", "", str(raw or ""))
    if not digits:
        return ""
    return digits.zfill(2)[-2:]


def parse_territory_token(raw: str) -> dict[str, str]:
    """Acepta '12:029' o '029' (ent implícita después)."""
    s = (raw or "").strip()
    if not s:
        raise ValueError("territorio vacío")
    if ":" in s:
        a, b = s.split(":", 1)
        ent, mun = _pad_ent(a), norm_cve_mun(b)
    else:
        ent, mun = "", norm_cve_mun(s)
    if not mun:
        raise ValueError(f"cve_mun inválido: {raw}")
    return {"cve_ent": ent, "cve_mun": mun}


def resolve_comparison_mode(metric_count: int, catalog_mode: Optional[str] = None) -> str:
    explicit = (catalog_mode or "").strip().upper()
    if explicit in ("SIMPLE", "MULTI_METRIC", "TABLE"):
        return explicit
    if metric_count <= 1:
        return "SIMPLE"
    if metric_count <= 4:
        return "MULTI_METRIC"
    return "TABLE"


def build_indicator_compare(
    indicator_id: str,
    territories: Sequence[dict[str, Any]],
    *,
    default_ent: Optional[str] = None,
) -> dict[str, Any]:
    """
    Compara el mismo indicador en N municipios.

    ``territories``: lista de dicts con cve_ent, cve_mun, nom_mun opcional.
    El primero es la referencia para diferencias absolutas.
    """
    key = (indicator_id or "").strip()
    spec = _normalize_compare_spec(key)
    if not spec:
        raise LookupError(
            f"Comparador aún no habilitado para '{key}'. "
            f"Ids soportados: {', '.join(supported_compare_indicator_ids())}."
        )

    if not territories:
        raise ValueError("Se requiere al menos un territorio")
    if len(territories) > MAX_TERRITORIES:
        raise ValueError(f"Máximo {MAX_TERRITORIES} municipios en la comparación")

    from amigo.settings import get_amigo_settings
    from amigo.territory_resolver import normalize_cve_ent

    settings = get_amigo_settings()
    try:
        fallback_ent = _pad_ent(default_ent) or normalize_cve_ent(None)
    except Exception as exc:
        raise ValueError(str(exc)) from exc

    # Normalizar + deduplicar por (ent, mun) conservando orden.
    seen: set[tuple[str, str]] = set()
    terrs: list[dict[str, str]] = []
    for t in territories:
        ent = _pad_ent(t.get("cve_ent")) or fallback_ent
        mun = norm_cve_mun(str(t.get("cve_mun") or ""))
        if not mun:
            continue
        pair = (ent, mun)
        if pair in seen:
            continue
        seen.add(pair)
        terrs.append(
            {
                "cve_ent": ent,
                "cve_mun": mun,
                "nom_mun": (t.get("nom_mun") or t.get("nomgeo") or "").strip(),
            }
        )
    if len(terrs) < 2:
        raise ValueError("Se requieren al menos 2 municipios distintos para comparar")

    core_clave = spec["core_clave"]
    metric_keys: list[str] = list(spec.get("metric_keys") or [spec["sort_key"]])
    catalog = indicator_by_id(key) or {}
    field_labels: dict[str, str] = {}
    for f in catalog.get("fields") or []:
        fk = (f.get("key") or "").strip()
        if fk:
            field_labels[fk] = (f.get("label") or fk).strip()
    overrides = _METRIC_LABELS_OVERRIDE.get(key) or {}

    # Agrupar por entidad → una lectura de mapa por DSN.
    by_ent: dict[str, list[str]] = {}
    for t in terrs:
        by_ent.setdefault(t["cve_ent"], []).append(t["cve_mun"])

    values_repo = ValueRepository()
    core = CoreRepository()
    values_by_ent: dict[str, dict[str, dict[str, Optional[float]]]] = {}
    names_by_ent: dict[str, dict[str, str]] = {}
    for ent, muns in by_ent.items():
        values_by_ent[ent] = values_repo.get_municipal_metric_map(ent, metric_keys)
        if spec.get("habxpol_fallback"):
            for _mun, metrics in values_by_ent[ent].items():
                if metrics.get("habxpol") is not None:
                    continue
                try:
                    pol = float(metrics.get("pol_prev") or 0)
                    pob = float(metrics.get("pob_tot") or 0)
                except (TypeError, ValueError):
                    pol, pob = 0.0, 0.0
                metrics["habxpol"] = (pob / pol) if pol > 0 else 0.0
        names_by_ent[ent] = {
            (r.get("cve_mun") or "").strip().zfill(3)[-3:]: (r.get("nomgeo") or "").strip()
            for r in core.list_municipalities(ent)
        }

    # Completar nombres
    for t in terrs:
        if not t["nom_mun"]:
            t["nom_mun"] = names_by_ent.get(t["cve_ent"], {}).get(t["cve_mun"]) or t["cve_mun"]

    # Intersección de métricas presentes en TODOS los territorios
    present_per_terr: list[set[str]] = []
    warnings: list[str] = []
    for t in terrs:
        mmap = values_by_ent.get(t["cve_ent"], {}).get(t["cve_mun"]) or {}
        have = {mk for mk in metric_keys if mmap.get(mk) is not None}
        if not have:
            warnings.append(
                f"Sin datos para {t['nom_mun']} ({t['cve_ent']}-{t['cve_mun']})"
            )
        present_per_terr.append(have)

    if not present_per_terr or any(not s for s in present_per_terr):
        # Si alguno no tiene nada, aún comparamos métricas con al menos un valor
        # pero avisamos; intersección estricta entre los que sí tienen.
        nonempty = [s for s in present_per_terr if s]
        common = set.intersection(*nonempty) if nonempty else set()
    else:
        common = set.intersection(*present_per_terr)

    ordered_metrics = [mk for mk in metric_keys if mk in common]
    if not ordered_metrics:
        # Fallback: mostrar métricas del spec aunque falten en algún lado (null)
        ordered_metrics = list(metric_keys)
        warnings.append(
            "No hay intersección completa de métricas; se muestran huecos como nulos."
        )

    metrics_out = []
    for mk in ordered_metrics:
        label = overrides.get(mk) or field_labels.get(mk) or mk
        metrics_out.append({"key": mk, "label": label})

    series: list[dict[str, Any]] = []
    ref = terrs[0]
    ref_map = values_by_ent.get(ref["cve_ent"], {}).get(ref["cve_mun"]) or {}

    for mk in ordered_metrics:
        values_row: list[dict[str, Any]] = []
        diffs: list[Optional[float]] = []
        ref_val = ref_map.get(mk)
        for i, t in enumerate(terrs):
            mmap = values_by_ent.get(t["cve_ent"], {}).get(t["cve_mun"]) or {}
            val = mmap.get(mk)
            values_row.append(
                {
                    "cve_ent": t["cve_ent"],
                    "cve_mun": t["cve_mun"],
                    "nom_mun": t["nom_mun"],
                    "value": val,
                }
            )
            if i == 0:
                diffs.append(None)
            elif val is None or ref_val is None:
                diffs.append(None)
            else:
                try:
                    diffs.append(float(val) - float(ref_val))
                except (TypeError, ValueError):
                    diffs.append(None)
        series.append(
            {
                "metric_key": mk,
                "label": overrides.get(mk) or field_labels.get(mk) or mk,
                "values": values_row,
                "diff_abs_vs_ref": diffs,
            }
        )

    compare_cfg = _compare_block(catalog)
    mode = resolve_comparison_mode(
        len(ordered_metrics),
        compare_cfg.get("mode")
        or (catalog.get("presentation") or {}).get("comparison_mode"),
    )

    sort_key = (spec.get("sort_key") or "").strip()
    temporal = _TEMPORAL_VARIATION.get(key)
    if not temporal:
        temporal_cfg = compare_cfg.get("temporal")
        if isinstance(temporal_cfg, dict):
            from_key = str(temporal_cfg.get("from") or temporal_cfg.get("from_metric") or "").strip()
            to_key = str(temporal_cfg.get("to") or temporal_cfg.get("to_metric") or "").strip()
            if from_key and to_key:
                temporal = {"from": from_key, "to": to_key}
    variation: dict[str, Any] = {"kind": "none"}
    if temporal:
        variation = {
            "kind": "temporal",
            "from_metric": temporal["from"],
            "to_metric": temporal["to"],
        }
    elif sort_key and sort_key in ordered_metrics and len(terrs) >= 2:
        variation = {
            "kind": "cross_municipal",
            "metric_key": sort_key,
        }

    return {
        "ok": True,
        "indicator_id": key,
        "label": catalog.get("label") or key,
        "subtitle": catalog.get("subtitle") or "",
        "unit": catalog.get("unit") or "",
        "core_indicator": core_clave,
        "comparison_mode": mode,
        "ref_index": 0,
        "territories": terrs,
        "metrics": metrics_out,
        "series": series,
        "variation": variation,
        "warnings": warnings,
        "footer": (catalog.get("presentation") or {}).get("footer")
        or ((catalog.get("export") or {}).get("footer") or ""),
    }


def compare_export_rows(payload: dict[str, Any]) -> list[list[Any]]:
    """Filas para CSV/XLSX: Métrica | Mun1 | Mun2 | … | Diff_Mun2 | …"""
    terrs = payload.get("territories") or []
    header = ["Métrica"] + [t.get("nom_mun") or t.get("cve_mun") for t in terrs]
    for i, t in enumerate(terrs):
        if i == 0:
            continue
        header.append(f"Diff abs vs {terrs[0].get('nom_mun') or 'ref'} ({t.get('nom_mun')})")
    rows: list[list[Any]] = [header]
    for s in payload.get("series") or []:
        line: list[Any] = [s.get("label") or s.get("metric_key")]
        for v in s.get("values") or []:
            line.append(v.get("value"))
        for i, d in enumerate(s.get("diff_abs_vs_ref") or []):
            if i == 0:
                continue
            line.append(d)
        rows.append(line)
    return rows
