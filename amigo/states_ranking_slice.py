"""Indicadores con barras estatales (32) + ranking municipal (vistas portal)."""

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

# variant:
#   nac_def — states 01–32 + por_entidad_guerrero
#   escolaridad — states (+ nacional) + grap_nacional/entidad
#   analfabetismo — states ASC + tasas nacional/entidad
#   poblacion_ocupada — states + tablas nac/ent + métricas mun múltiples

STATES_RANKING_SPECS: dict[str, dict[str, Any]] = {
    "socio_nacimientos": {
        "core_clave": "nacimientos",
        "variant": "nac_def",
        "state_metric": "naci",
        "share_key": "por_naci_ent",
        "mun_sort_key": "por_naci_mun",
        "mun_metric_keys": [
            "por_naci_mun",
            "por_naci_2024_redo",
            "porc_naci_2024_redo",
        ],
        "state_metric_keys": ["naci", "naci_24", "por_naci_ent", "por_naci24"],
    },
    "socio_defunciones": {
        "core_clave": "defunciones",
        "variant": "nac_def",
        "state_metric": "defu",
        "share_key": "por_def_ent",
        "mun_sort_key": "por_def_mun",
        "mun_metric_keys": [
            "por_def_mun",
            "por_def_2024_redo",
            "porc_def_2024_redo",
        ],
        "state_metric_keys": ["defu", "por_def_ent", "defu_por", "por_def_24"],
    },
    "socio_escolaridad": {
        "core_clave": "grado_promedio_escolaridad",
        "variant": "escolaridad",
        "state_metric": "graproes",
        "mun_sort_key": "graproes",
        "mun_metric_keys": ["graproes"],
        "state_metric_keys": ["graproes"],
        "include_nacional_in_states": True,
        "states_sort": "desc",
    },
    "socio_analfabetismo": {
        "core_clave": "tasa_analfabetismo",
        "variant": "analfabetismo",
        "state_metric": "tasa_an2020",
        "mun_sort_key": "tasa_an_red",
        "mun_metric_keys": ["tasa_an_red"],
        "state_metric_keys": ["tasa_an2020", "tasa_an2010"],
        "include_nacional_in_states": True,
        "states_sort": "asc",
    },
    "eco_poblacion_ocupada": {
        "core_clave": "poblacion_ocupada",
        "variant": "poblacion_ocupada",
        "state_metric": "pea_ocup",
        "mun_sort_key": "ocupada",
        "mun_metric_keys": [
            "ocupada",
            "sin_escol",
            "primaria",
            "secund",
            "med_sup",
            "superior",
            "no_esp",
        ],
        "state_metric_keys": ["pea_ocup"],
        "int_keys": [
            "ocupada",
            "sin_escol",
            "primaria",
            "secund",
            "med_sup",
            "superior",
            "no_esp",
            "pea_ocup",
        ],
        "include_nacional_in_states": True,
        "states_sort": "desc",
    },
}


def core_clave_for_legacy(indicator_id: str) -> Optional[str]:
    spec = STATES_RANKING_SPECS.get((indicator_id or "").strip())
    return (spec or {}).get("core_clave")


def supported_legacy_ids() -> list[str]:
    return sorted(STATES_RANKING_SPECS.keys())


def _cast(metrics: dict[str, Optional[float]], int_keys: set[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in metrics.items():
        if v is None:
            out[k] = None
        elif k in int_keys:
            out[k] = int(round(v))
        else:
            out[k] = v
    return out


def build_states_ranking_amigo(
    legacy_id: str,
    cve_mun: Optional[str] = None,
    nom_mun: Optional[str] = None,
    *,
    cve_ent: Optional[str] = None,
) -> dict[str, Any]:
    key = (legacy_id or "").strip()
    spec = STATES_RANKING_SPECS.get(key)
    if not spec:
        raise LookupError(f"Indicador no cableado (states_ranking): {key}")

    core_clave = spec["core_clave"]
    variant = spec["variant"]
    state_metric = spec["state_metric"]
    mun_sort = spec["mun_sort_key"]
    mun_keys: Sequence[str] = spec.get("mun_metric_keys") or [mun_sort]
    state_keys: Sequence[str] = spec.get("state_metric_keys") or [state_metric]
    int_keys = set(spec.get("int_keys") or [])
    include_nat = bool(spec.get("include_nacional_in_states"))
    states_sort = (spec.get("states_sort") or "desc").lower()
    from amigo.territory_resolver import normalize_cve_ent

    home_ent = normalize_cve_ent(cve_ent)
    cve = norm_cve_mun(cve_mun or "")
    nom = (nom_mun or "").strip().lower()

    catalog = CatalogRepository()
    ind = catalog.get_indicator(core_clave)
    if not ind or ind.get("activo") is False:
        raise LookupError(f"Indicador CORE '{core_clave}' no encontrado o inactivo")

    all_keys = list(dict.fromkeys([*mun_keys, *state_keys]))
    metrics_meta = catalog.get_indicator_metrics(core_clave)
    for m in metrics_meta:
        mk = m.get("metrica_clave")
        if mk and mk not in all_keys:
            all_keys.append(mk)

    resolver = TerritoryResolver()
    ctx = resolver.resolve(home_ent, None)
    if not ctx.connection_key:
        raise LookupError(f"Sin connection_key para {home_ent}")
    ck = ctx.connection_key

    vrepo = ValueRepository()
    mun_map = vrepo.get_municipal_metric_map(home_ent, all_keys, connection_key=ck)
    ent_all = vrepo.get_all_entity_metrics(state_keys, connection_key=ck)
    nat_metrics = _cast(
        vrepo.get_national_metrics(state_keys + list(mun_keys), connection_key=ck),
        int_keys,
    )
    home_ent_metrics = _cast(
        vrepo.get_entity_metrics(home_ent, state_keys + list(mun_keys), connection_key=ck),
        int_keys,
    )

    ent_names = {
        (r.get("cve_ent") or "").strip().zfill(2)[-2:]: (r.get("nomgeo") or "").strip()
        for r in CoreRepository().list_entities()
    }
    mun_names = {
        (r.get("cve_mun") or "").strip(): (r.get("nomgeo") or "").strip()
        for r in CoreRepository().list_municipalities(home_ent)
    }

    rows: list[dict[str, Any]] = []
    for mun, metrics in mun_map.items():
        casted = _cast(metrics, int_keys)
        if casted.get(mun_sort) is None:
            continue
        nm = mun_names.get(mun) or mun
        if not nm:
            continue
        rows.append({"cve_mun": mun, "nom_mun": nm, **casted})
    if not rows:
        raise LookupError(f"Sin observaciones MUNICIPIO para '{core_clave}'")

    field_keys = [k for k in mun_keys if any(k in r for r in rows)]

    def fmt(r: dict[str, Any], h: bool) -> dict[str, Any]:
        out: dict[str, Any] = {
            "cve_mun": r.get("cve_mun"),
            "nom_mun": r.get("nom_mun") or "",
            "highlight": h,
        }
        for fk in field_keys:
            if fk in r:
                out[fk] = r.get(fk)
        return out

    payload = build_top_bottom_response(rows, mun_sort, cve, nom, fmt)
    payload["ok"] = True
    payload["data_source"] = "amigo"
    payload["cve_ent"] = home_ent
    payload["core_indicator"] = core_clave
    payload["legacy_indicator"] = key
    payload["sort_key"] = mun_sort
    payload["municipios_con_dato"] = len(rows)

    states: list[dict[str, Any]] = []
    for ent, metrics in ent_all.items():
        casted = _cast(metrics, int_keys)
        sm = casted.get(state_metric)
        if sm is None:
            continue
        nm = ent_names.get(ent) or ent
        if not nm:
            continue
        entry: dict[str, Any] = {
            "ent": ent,
            "nom_ent": nm,
            state_metric: sm,
            "estatal_si": ent == home_ent,
        }
        if include_nat or variant in ("escolaridad", "analfabetismo", "poblacion_ocupada"):
            entry["nacional"] = False
        states.append(entry)

    if include_nat and nat_metrics.get(state_metric) is not None:
        nat_entry: dict[str, Any] = {
            "ent": "00",
            "nom_ent": "Estados Unidos Mexicanos",
            state_metric: nat_metrics[state_metric],
            "estatal_si": False,
            "nacional": True,
        }
        # Si legacy usaba "Nacional", el compare de nombres puede diferir; métrica sí.
        states.append(nat_entry)

    if states_sort == "asc":
        states.sort(key=lambda s: ((s.get(state_metric) or 0), s.get("nom_ent", "")))
    else:
        states.sort(key=lambda s: (-(s.get(state_metric) or 0), s.get("nom_ent", "")))

    if not states:
        raise LookupError(f"Sin observaciones ENTIDAD para '{core_clave}'")
    payload["states"] = states

    if variant == "nac_def":
        share_key = spec.get("share_key")
        por = None
        if share_key:
            home = ent_all.get(home_ent) or {}
            por = home.get(share_key)
            if por is None:
                por = home_ent_metrics.get(share_key)
        payload["por_entidad_guerrero"] = por

    elif variant == "escolaridad":
        grap_nat = nat_metrics.get("graproes")
        grap_ent = home_ent_metrics.get("graproes")
        payload["grap_nacional"] = grap_nat
        payload["grap_entidad"] = grap_ent
        # Contexto arriba de rankings (como fuente INEGI / población ocupada).
        if grap_nat is not None:
            payload["tabla_nacional"] = {
                "cve_mun": "00",
                "nom_mun": "Estados Unidos Mexicanos",
                "graproes": grap_nat,
                "highlight": False,
            }
        if grap_ent is not None:
            payload["tabla_entidad"] = {
                "cve_mun": home_ent,
                "nom_mun": "Entidad federativa",
                "graproes": grap_ent,
                "highlight": False,
            }

    elif variant == "analfabetismo":
        payload["tasa_nacional_2010"] = nat_metrics.get("tasa_an2010")
        payload["tasa_nacional_2020"] = nat_metrics.get("tasa_an2020")
        payload["tasa_entidad_2010"] = home_ent_metrics.get("tasa_an2010")
        payload["tasa_entidad_2020"] = home_ent_metrics.get("tasa_an2020")
        payload["nom_ent_estatal"] = ent_names.get(home_ent) or None

    elif variant == "poblacion_ocupada":
        mun_fields = field_keys
        if nat_metrics and any(nat_metrics.get(k) is not None for k in mun_fields):
            # NACIONAL puede no tener desglose escolaridad; intenta mun keys en nat
            tn: dict[str, Any] = {
                "cve_mun": "00",
                "nom_mun": "Estados Unidos Mexicanos",
                "highlight": False,
            }
            for fk in mun_fields:
                tn[fk] = nat_metrics.get(fk)
            payload["tabla_nacional"] = tn
        else:
            # Fallback: a veces solo hay pea_ocup nacional; tablas desde ENTIDAD/NACIONAL mun keys
            payload["tabla_nacional"] = None
            # Releer mun keys a nivel NACIONAL si existen
            nat_mun = _cast(
                vrepo.get_national_metrics(mun_keys, connection_key=ck), int_keys
            )
            if any(nat_mun.get(k) is not None for k in mun_fields):
                tn = {
                    "cve_mun": "00",
                    "nom_mun": "Estados Unidos Mexicanos",
                    "highlight": False,
                    **{fk: nat_mun.get(fk) for fk in mun_fields},
                }
                payload["tabla_nacional"] = tn

        ent_mun = _cast(
            vrepo.get_entity_metrics(home_ent, mun_keys, connection_key=ck), int_keys
        )
        if any(ent_mun.get(k) is not None for k in mun_fields):
            payload["tabla_entidad"] = {
                "cve_mun": home_ent,
                "nom_mun": "Entidad Federativa",
                "highlight": False,
                **{fk: ent_mun.get(fk) for fk in mun_fields},
            }
        else:
            payload["tabla_entidad"] = None

    return payload


def compare_states_ranking_payloads(
    legacy: dict[str, Any],
    amigo: dict[str, Any],
    *,
    sort_key: str,
    state_metric: str,
) -> dict[str, Any]:
    base = compare_ranking_payloads(legacy, amigo, sort_key=sort_key)
    mismatches = list(base.get("mismatches") or [])

    ls = legacy.get("states") or []
    ams = amigo.get("states") or []
    # Comparar solo entidades 01–32 (omitir fila nacional en nombres)
    def _ents(states: list) -> dict[str, Any]:
        out = {}
        for s in states:
            if not isinstance(s, dict):
                continue
            if s.get("nacional"):
                continue
            ent = str(s.get("ent") or "").zfill(2)[-2:]
            if not ent or ent == "00":
                continue
            out[ent] = s.get(state_metric)
        return out

    le, ae = _ents(ls), _ents(ams)
    if set(le.keys()) != set(ae.keys()):
        mismatches.append(
            {
                "section": "states",
                "type": "ent_set",
                "legacy_n": len(le),
                "amigo_n": len(ae),
                "only_legacy": sorted(set(le) - set(ae))[:10],
                "only_amigo": sorted(set(ae) - set(le))[:10],
            }
        )
    else:
        for ent in sorted(le.keys()):
            if not _num_eq(le[ent], ae[ent]):
                mismatches.append(
                    {
                        "section": "states",
                        "ent": ent,
                        "legacy": le[ent],
                        "amigo": ae[ent],
                    }
                )
                if len(mismatches) > 40:
                    break

    for field in (
        "por_entidad_guerrero",
        "grap_nacional",
        "grap_entidad",
        "tasa_nacional_2010",
        "tasa_nacional_2020",
        "tasa_entidad_2010",
        "tasa_entidad_2020",
    ):
        if field not in legacy and field not in amigo:
            continue
        if not _num_eq(legacy.get(field), amigo.get(field)):
            mismatches.append(
                {
                    "section": field,
                    "legacy": legacy.get(field),
                    "amigo": amigo.get(field),
                }
            )

    for block in ("tabla_nacional", "tabla_entidad"):
        lv, av = legacy.get(block), amigo.get(block)
        if not lv and not av:
            continue
        if bool(lv) != bool(av):
            mismatches.append(
                {"section": block, "type": "presence", "legacy": bool(lv), "amigo": bool(av)}
            )
            continue
        if isinstance(lv, dict) and isinstance(av, dict):
            for fk in (sort_key, "ocupada", "pea_ocup"):
                if fk in lv or fk in av:
                    if not _num_eq(lv.get(fk), av.get(fk)):
                        mismatches.append(
                            {
                                "section": block,
                                "field": fk,
                                "legacy": lv.get(fk),
                                "amigo": av.get(fk),
                            }
                        )

    return {
        **base,
        "match": len(mismatches) == 0,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:50],
        "state_metric": state_metric,
        "legacy_states_n": len(ls),
        "amigo_states_n": len(ams),
    }


LEGACY_STATES_BUILDERS: dict[str, Callable[..., dict[str, Any]]] = {}


def register_legacy_states_builders() -> None:
    if LEGACY_STATES_BUILDERS:
        return
    from database import get_db
    from vistas_educacion import build_analfabetismo_response, build_escolaridad_response
    from vistas_nac_def import build_defunciones_response, build_nacimientos_response
    from vistas_tab_municipal import build_poblacion_ocupada_response

    def _wrap(fn):
        def _call(cve: str, nom: str) -> dict[str, Any]:
            with get_db() as conn:
                return fn(conn, cve, nom)

        return _call

    LEGACY_STATES_BUILDERS.update(
        {
            "socio_nacimientos": _wrap(build_nacimientos_response),
            "socio_defunciones": _wrap(build_defunciones_response),
            "socio_escolaridad": _wrap(build_escolaridad_response),
            "socio_analfabetismo": _wrap(build_analfabetismo_response),
            "eco_poblacion_ocupada": _wrap(build_poblacion_ocupada_response),
        }
    )


def build_legacy_states_payload(legacy_id: str, cve: str, nom: str) -> dict[str, Any]:
    register_legacy_states_builders()
    fn = LEGACY_STATES_BUILDERS.get(legacy_id)
    if not fn:
        raise LookupError(f"Sin builder legacy states para {legacy_id}")
    return fn(cve, nom)
