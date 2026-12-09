"""Registry de fuentes Vigilancia INEGI (MGN, DCAH, …)."""

from __future__ import annotations

from typing import Any, Dict, List

from inegi_watcher.sources import (
    agua_saneamiento,
    clues,
    colonias_dcah,
    denue,
    indicadores_caracteristicas_economicas,
    indicadores_crecimiento,
    indicadores_defunciones,
    indicadores_edad_mediana,
    indicadores_escolaridad,
    indicadores_analfabetismo,
    indicadores_nacimientos,
    indicadores_participacion_vivh,
    indicadores_poblacion,
    indicadores_poblacion_ocupada,
    indicadores_servicios_vivh,
    indicadores_habitantes_por_policia,
    indicadores_instituciones_admin,
    iter_localidades,
    inv_manzanas,
    indicadores_viviendas_particulares,
    explorador_pobreza,
    explorador_rezago,
    explorador_marginacion,
    indicadores_inversion_publica,
    indicadores_superficie_agricultura,
    indicadores_unidades_economicas,
    indicadores_unidades_medicas,
    localidades_ageeml,
    marco_geoestadistico,
    red_nacional_caminos,
    residuos_solidos,
)

DEFAULT_SOURCE_ID = marco_geoestadistico.SOURCE_ID

_SOURCES: Dict[str, Any] = {
    marco_geoestadistico.SOURCE_ID: marco_geoestadistico,
    colonias_dcah.SOURCE_ID: colonias_dcah,
    localidades_ageeml.SOURCE_ID: localidades_ageeml,
    denue.SOURCE_ID: denue,
    agua_saneamiento.SOURCE_ID: agua_saneamiento,
    residuos_solidos.SOURCE_ID: residuos_solidos,
    clues.SOURCE_ID: clues,
    red_nacional_caminos.SOURCE_ID: red_nacional_caminos,
    indicadores_poblacion.SOURCE_ID: indicadores_poblacion,
    indicadores_crecimiento.SOURCE_ID: indicadores_crecimiento,
    indicadores_edad_mediana.SOURCE_ID: indicadores_edad_mediana,
    indicadores_escolaridad.SOURCE_ID: indicadores_escolaridad,
    indicadores_analfabetismo.SOURCE_ID: indicadores_analfabetismo,
    indicadores_nacimientos.SOURCE_ID: indicadores_nacimientos,
    indicadores_defunciones.SOURCE_ID: indicadores_defunciones,
    indicadores_unidades_medicas.SOURCE_ID: indicadores_unidades_medicas,
    indicadores_unidades_economicas.SOURCE_ID: indicadores_unidades_economicas,
    indicadores_participacion_vivh.SOURCE_ID: indicadores_participacion_vivh,
    indicadores_servicios_vivh.SOURCE_ID: indicadores_servicios_vivh,
    indicadores_poblacion_ocupada.SOURCE_ID: indicadores_poblacion_ocupada,
    indicadores_caracteristicas_economicas.SOURCE_ID: indicadores_caracteristicas_economicas,
    indicadores_superficie_agricultura.SOURCE_ID: indicadores_superficie_agricultura,
    indicadores_inversion_publica.SOURCE_ID: indicadores_inversion_publica,
    indicadores_instituciones_admin.SOURCE_ID: indicadores_instituciones_admin,
    indicadores_habitantes_por_policia.SOURCE_ID: indicadores_habitantes_por_policia,
    iter_localidades.SOURCE_ID: iter_localidades,
    inv_manzanas.SOURCE_ID: inv_manzanas,
    indicadores_viviendas_particulares.SOURCE_ID: indicadores_viviendas_particulares,
    explorador_pobreza.SOURCE_ID: explorador_pobreza,
    explorador_rezago.SOURCE_ID: explorador_rezago,
    explorador_marginacion.SOURCE_ID: explorador_marginacion,
}


def normalize_source_id(source_id: str | None) -> str:
    sid = str(source_id or "").strip().lower() or DEFAULT_SOURCE_ID
    # aliases
    if sid in ("mgn", "marco", "mg", "inegi_watcher"):
        return marco_geoestadistico.SOURCE_ID
    if sid in ("dcah", "colonias", "colonia", "c_col_ase"):
        return colonias_dcah.SOURCE_ID
    if sid in ("ageeml", "localidades", "loc_punto", "c_loc_punto", "locs"):
        return localidades_ageeml.SOURCE_ID
    if sid in ("denue", "c_denue", "directorio"):
        return denue.SOURCE_ID
    if sid in (
        "aps",
        "agua",
        "agua_sanea",
        "c_agua_sanea",
        "saneamiento",
        "agua_saneamiento",
    ):
        return agua_saneamiento.SOURCE_ID
    if sid in (
        "rsu",
        "residuos",
        "residuo_solido",
        "c_residuo_solido",
        "residuos_solidos",
    ):
        return residuos_solidos.SOURCE_ID
    if sid in (
        "clues",
        "c_clues",
        "salud",
        "establecimientos_salud",
        "dgis",
    ):
        return clues.SOURCE_ID
    if sid in (
        "rnc",
        "c_rnc",
        "caminos",
        "red_vial",
        "red_nacional_caminos",
        "red_nacional_de_caminos",
    ):
        return red_nacional_caminos.SOURCE_ID
    if sid in (
        "indicadores_poblacion",
        "poblacion",
        "socio_poblacion",
        "cpv_poblacion",
        "indicator_poblacion",
    ):
        return indicadores_poblacion.SOURCE_ID
    if sid in (
        "indicadores_crecimiento",
        "crecimiento",
        "socio_crecimiento",
        "cpv_crecimiento",
        "indicator_crecimiento",
    ):
        return indicadores_crecimiento.SOURCE_ID
    if sid in (
        "indicadores_edad_mediana",
        "edad_mediana",
        "socio_edad_mediana",
        "cpv_edad_mediana",
        "indicator_edad_mediana",
    ):
        return indicadores_edad_mediana.SOURCE_ID
    if sid in (
        "indicadores_escolaridad",
        "escolaridad",
        "socio_escolaridad",
        "grado_promedio_escolaridad",
        "graproes",
        "cpv_escolaridad",
        "indicator_escolaridad",
    ):
        return indicadores_escolaridad.SOURCE_ID
    if sid in (
        "indicadores_analfabetismo",
        "analfabetismo",
        "socio_analfabetismo",
        "tasa_analfabetismo",
        "cpv_analfabetismo",
        "indicator_analfabetismo",
    ):
        return indicadores_analfabetismo.SOURCE_ID
    if sid in (
        "indicadores_nacimientos",
        "nacimientos",
        "socio_nacimientos",
        "enr",
        "enr_nacimientos",
        "indicator_nacimientos",
        "natalidad",
    ):
        return indicadores_nacimientos.SOURCE_ID
    if sid in (
        "indicadores_defunciones",
        "defunciones",
        "socio_defunciones",
        "edr",
        "edr_defunciones",
        "indicator_defunciones",
        "mortalidad",
    ):
        return indicadores_defunciones.SOURCE_ID
    if sid in (
        "indicadores_unidades_medicas",
        "unidades_medicas",
        "socio_unidades_medicas",
        "um",
        "clues_indicador",
        "indicator_unidades_medicas",
    ):
        return indicadores_unidades_medicas.SOURCE_ID
    if sid in (
        "indicadores_unidades_economicas",
        "unidades_economicas",
        "eco_unidades_economicas",
        "ue_den",
        "ue",
        "denue_indicador",
        "indicator_unidades_economicas",
    ):
        return indicadores_unidades_economicas.SOURCE_ID
    if sid in (
        "indicadores_participacion_vivh",
        "participacion_vivh",
        "participacion_viviendas",
        "viv_participacion_vivh",
        "part_por_vivh",
        "cpv_vivienda",
        "indicator_participacion_vivh",
    ):
        return indicadores_participacion_vivh.SOURCE_ID
    if sid in (
        "indicadores_servicios_vivh",
        "servicios_vivh",
        "servicios_viviendas",
        "viv_servicios_vivh",
        "por_redo_ener",
        "cpv_servicios_vivh",
        "indicator_servicios_vivh",
    ):
        return indicadores_servicios_vivh.SOURCE_ID
    if sid in (
        "indicadores_poblacion_ocupada",
        "poblacion_ocupada",
        "eco_poblacion_ocupada",
        "pea_ocup",
        "cpv_poblacion_ocupada",
        "indicator_poblacion_ocupada",
        "ocupada",
    ):
        return indicadores_poblacion_ocupada.SOURCE_ID
    if sid in (
        "indicadores_caracteristicas_economicas",
        "caracteristicas_economicas",
        "eco_caracteristicas_economicas",
        "ce_caracteristicas",
        "ce_datos_abiertos",
        "indicator_caracteristicas_economicas",
        "pers_ocup",
        "prod_brut",
    ):
        return indicadores_caracteristicas_economicas.SOURCE_ID
    if sid in (
        "indicadores_superficie_agricultura",
        "superficie_agricultura",
        "eco_superficie_agricultura",
        "amca",
        "amca_2016",
        "amca_superficie",
        "sup_cieloabtot",
        "sup_sembrieg",
        "indicator_superficie_agricultura",
    ):
        return indicadores_superficie_agricultura.SOURCE_ID
    if sid in (
        "indicadores_inversion_publica",
        "inversion_publica",
        "gov_inversion_publica",
        "inv_publica",
        "indicator_inversion_publica",
        "total_inv",
    ):
        return indicadores_inversion_publica.SOURCE_ID
    if sid in (
        "indicadores_instituciones_admin",
        "instituciones_admin",
        "gov_instituciones_admin_publica",
        "inst_admin",
        "indicator_instituciones_admin",
        "total_inst",
    ):
        return indicadores_instituciones_admin.SOURCE_ID
    if sid in (
        "indicadores_habitantes_por_policia",
        "habitantes_por_policia",
        "gov_habitantes_por_policia",
        "hab_policia",
        "habxpol",
        "indicator_habitantes_por_policia",
    ):
        return indicadores_habitantes_por_policia.SOURCE_ID
    if sid in (
        "iter_localidades",
        "iter_localidad",
        "iter",
        "geo_iter",
        "cpv_iter_localidades",
    ):
        return iter_localidades.SOURCE_ID
    if sid in (
        "inv_manzanas",
        "inv_manzana",
        "c_inv",
        "manzanas_inv",
        "inv",
    ):
        return inv_manzanas.SOURCE_ID
    if sid in (
        "indicadores_viviendas_particulares",
        "viviendas_particulares",
        "home_kpi_viviendas",
        "vivpar_hab",
        "tvivpar",
        "cpv_iter_viviendas",
    ):
        return indicadores_viviendas_particulares.SOURCE_ID
    if sid in (
        "explorador_pobreza",
        "pobreza",
        "pobreza_poblacion",
        "home_kpi_pobreza",
        "pob_pobre",
        "coneval_pobreza_municipal",
    ):
        return explorador_pobreza.SOURCE_ID
    if sid in (
        "explorador_rezago",
        "rezago",
        "rezago_social",
        "grado_rezago_social",
        "grad_rezsoc",
        "grs",
        "coneval_rezago_municipal",
        "municipio_resumen_rezago",
    ):
        return explorador_rezago.SOURCE_ID
    if sid in (
        "explorador_marginacion",
        "marginacion",
        "grado_marginacion",
        "grad_marg",
        "gm_2020",
        "conapo_marginacion_municipal",
        "municipio_resumen_marginacion",
    ):
        return explorador_marginacion.SOURCE_ID
    if sid not in _SOURCES:
        return DEFAULT_SOURCE_ID
    return sid


def list_source_ids() -> List[str]:
    return list(_SOURCES.keys())


def list_sources() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for sid, mod in _SOURCES.items():
        out.append(
            {
                "source_id": sid,
                "label": getattr(mod, "LABEL", sid),
                "short_label": getattr(mod, "SHORT_LABEL", sid),
                "package_prefix": getattr(mod, "PACKAGE_PREFIX", "pkg"),
                "amigo_keys": list(getattr(mod, "VISOR_AMIGO_KEYS", [])),
                "pipeline_kind": getattr(mod, "PIPELINE_KIND", "marco"),
                "family": getattr(mod, "FAMILY", "visor"),
            }
        )
    return out


def get_source_module(source_id: str | None = None):
    sid = normalize_source_id(source_id)
    return _SOURCES[sid]


def pipeline_kind(source_id: str | None = None) -> str:
    mod = get_source_module(source_id)
    return str(getattr(mod, "PIPELINE_KIND", "marco") or "marco")


def layer_map(source_id: str | None = None) -> Dict[str, Dict[str, Any]]:
    mod = get_source_module(source_id)
    return dict(getattr(mod, "SHP_LAYER_MAP", {}) or {})


def package_prefix(source_id: str | None = None) -> str:
    mod = get_source_module(source_id)
    return str(getattr(mod, "PACKAGE_PREFIX", "pkg") or "pkg")


def default_profile_for(source_id: str | None = None) -> Dict[str, Any]:
    mod = get_source_module(source_id)
    fn = getattr(mod, "default_profile", None)
    if callable(fn):
        return dict(fn())
    return {}


def source_label(source_id: str | None = None) -> str:
    mod = get_source_module(source_id)
    return str(getattr(mod, "LABEL", normalize_source_id(source_id)))
