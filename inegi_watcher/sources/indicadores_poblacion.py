"""Fuente Indicadores · Población (CPV → molde socio_poblacion)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_poblacion"
LABEL = "Indicadores · Población (CPV)"
SHORT_LABEL = "Población"
PACKAGE_PREFIX = "ind-pob"
# No es capa espacial; el deliver usa Data Refresh de indicadores.
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_poblacion"
FAMILY = "indicadores"
TEMPLATE_ID = "socio_poblacion"

# Abreviatura INEGI en nombres de archivo CPV 2020 (cpv2020_b_{abbr}_…).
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
        "scrape_mode": "cpv_years",
        # Plantillas de descarga (placeholders: {year}, {abbr}, {cve_ent}).
        "cpv_xlsx_url_template_2020": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_{abbr}_01_poblacion.xlsx"
        ),
        "cpv_xls_url_template_2010": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/Basico/"
            "01_02B_MUNICIPAL_{cve_ent}.xls"
        ),
        # Años candidatos si el scrape HTML falla (censos, no conteos).
        "cpv_census_years_fallback": [2020, 2010, 2000, 1990],
        "cpv_sheet_hints": ["02", "2"],
        "cpv_title_include": (
            "población total por municipio, sexo y grupos quinquenales"
        ),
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
        "cve_ent": "12",
        "slug": "guerrero",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_poblacion; contacto institucional)"
        ),
        "timeout_seconds": 60,
        "title_include_regex": "",
        "upc_regex": "",
        "latest_require_title_year_match": False,
        "latest_exclude_regex": "",
        "download_timeout_seconds": 600,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        # CPV suele publicarse en años censales (década); ventana amplia en dic.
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
            "edition": None,  # p.ej. "2020|2010"
            "upc": None,  # mismo fingerprint edición latest|prev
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
