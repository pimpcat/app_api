"""Fuente Indicadores · Crecimiento (CPV triple → molde socio_crecimiento).

Params de periodos CAGR y plantillas CPV 2000 viven SOLO en este perfil
(no se mezclan con indicadores_poblacion ni con watchers del visor).
"""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_crecimiento"
LABEL = "Indicadores · Crecimiento (CPV)"
SHORT_LABEL = "Crecimiento"
PACKAGE_PREFIX = "ind-creci"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_crecimiento"
FAMILY = "indicadores"
TEMPLATE_ID = "socio_crecimiento"

# Abreviaturas INEGI en nombres CPV ≥2020 (minúsculas): cpv2020_b_{abbr}_…
CVE_ENT_ABBR: Dict[str, str] = {
    "01": "ags",
    "02": "bc",
    "03": "bcs",
    "04": "cam",
    "05": "coa",
    "06": "col",
    "07": "chs",
    "08": "chih",
    "09": "cdmx",
    "10": "dgo",
    "11": "gto",
    "12": "gro",
    "13": "hgo",
    "14": "jal",
    "15": "mex",
    "16": "mich",
    "17": "mor",
    "18": "nay",
    "19": "nl",
    "20": "oax",
    "21": "pue",
    "22": "qro",
    "23": "qroo",
    "24": "slp",
    "25": "sin",
    "26": "son",
    "27": "tab",
    "28": "tamps",
    "29": "tlax",
    "30": "ver",
    "31": "yuc",
    "32": "zac",
}

# Abreviaturas en libros CPV 2000: CPyV2000_{Abbr}_Poblacion.xlsx
# (TitleCase INEGI; 09=Df Distrito Federal; 07=Chis; 05=Coah).
CVE_ENT_ABBR_2000: Dict[str, str] = {
    "01": "Ags",
    "02": "Bc",
    "03": "Bcs",
    "04": "Camp",
    "05": "Coah",
    "06": "Col",
    "07": "Chis",
    "08": "Chih",
    "09": "Df",
    "10": "Dgo",
    "11": "Gto",
    "12": "Gro",
    "13": "Hgo",
    "14": "Jal",
    "15": "Mex",
    "16": "Mich",
    "17": "Mor",
    "18": "Nay",
    "19": "Nl",
    "20": "Oax",
    "21": "Pue",
    "22": "Qro",
    "23": "Qroo",
    "24": "Slp",
    "25": "Sin",
    "26": "Son",
    "27": "Tab",
    "28": "Tamps",
    "29": "Tlax",
    "30": "Ver",
    "31": "Yuc",
    "32": "Zac",
}


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "pipeline_kind": PIPELINE_KIND,
        "family": FAMILY,
        "template_id": TEMPLATE_ID,
        "catalog_url": "https://www.inegi.org.mx/programas/ccpv/2020/",
        "catalog_fetch_url": "https://www.inegi.org.mx/programas/ccpv/2020/",
        # Distinto de indicadores_poblacion (cpv_years) para no cruzar dry-run.
        "scrape_mode": "cpv_years_triple",
        # Plantillas locales (placeholders: {year}, {abbr}, {Abbr}, {cve_ent}).
        "cpv_xlsx_url_template_2020": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_{abbr}_01_poblacion.xlsx"
        ),
        "cpv_xls_url_template_2010": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/Basico/"
            "01_02B_MUNICIPAL_{cve_ent}.xls"
        ),
        "cpv_xlsx_url_template_2000": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "CPyV{year}_{Abbr}_Poblacion.xlsx"
        ),
        # Fallback nacional si el libro estatal 2000 no existe.
        "cpv_xlsx_url_template_2000_nal": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "CPyV{year}_NAL_Poblacion.xlsx"
        ),
        "cpv_census_years_fallback": [2020, 2010, 2000, 1990],
        # Hojas: ≥2010 usa "02"; 2000 usa *POB2 (p. ej. CPyV2000_Gro_POB2).
        "cpv_sheet_hints": ["02", "2"],
        "cpv_sheet_hints_2000": ["POB2"],
        "cpv_title_include": (
            "población total por municipio, sexo y grupos quinquenales"
        ),
        "cpv_title_include_2000": (
            "población total por municipio, edad desplegada"
        ),
        # Años fraccionales entre levantamientos (editables; solo este watcher).
        # creci_00_10 ≡ CAGR prev_prev→prev; creci_10_20 ≡ CAGR prev→latest.
        "period_years_prev_prev_to_prev": 10.3233,
        "period_years_prev_to_latest": 9.7589,
        # Cadena de proveedores de población municipal por censo:
        #   cpv_tabulado = XLSX de INEGI (flujo normal)
        #   iter_csv     = respaldo con el ITER si el tabulado no existe para la entidad
        "municipal_pop_providers": ["cpv_tabulado", "iter_csv"],
        "iter_csv_url_template": "",
        "iter_total_loc_label": "TOTAL MUNICIPAL",
        "iter_pop_field": "pobtot",
        "state_zip_url_template": "",
        "state_zip_url_alternates": [],
        "api_resultados_url": "",
        "api_tema": "",
        "api_titg": "",
        "api_enti": "00",
        "api_page_size": 50,
        "api_max_pages": 1,
        "api_body": None,
        "ficha_url_template": "https://www.inegi.org.mx/programas/ccpv/{edition}/",
        "cve_ent": "",
        "slug": "",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_crecimiento; contacto institucional)"
        ),
        "timeout_seconds": 60,
        "title_include_regex": "",
        "upc_regex": "",
        "latest_require_title_year_match": False,
        "latest_exclude_regex": "",
        "download_timeout_seconds": 600,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "decenal",
        "schedule_anchor_year": 2020,
        "schedule_month": 12,
        "schedule_day": 1,
        "schedule_window_days": 45,
        "schedule_hour_local": 6,
        "schedule_interval_minutes": 360,
        "schedule_poll_minutes_in_window": 360,
        "auto_pipeline_on_new": True,
        "cleanup_after_deliver": True,
        "cleanup_include_packages": True,
        "last_known": {
            "title": None,
            "edition": None,  # latest|prev|prev_prev
            "upc": None,
            "corte": None,
            "content_length": None,
            "last_modified": None,
        },
        "last_run": None,
        "last_download": None,
        "last_package": None,
        "last_deliver": None,
        "last_pipeline": None,
        "last_schedule_tick": None,
    }
