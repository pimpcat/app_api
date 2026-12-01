"""Fuente Indicadores · Edad mediana (CPV latest → molde socio_edad_mediana)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_edad_mediana"
LABEL = "Indicadores · Edad mediana (CPV)"
SHORT_LABEL = "Edad mediana"
PACKAGE_PREFIX = "ind-edad"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_edad_mediana"
FAMILY = "indicadores"
TEMPLATE_ID = "socio_edad_mediana"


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
        "scrape_mode": "cpv_years_latest",
        # Mismo libro que población ≥2020; {abbr} = gro, mor, … según cve_ent.
        "cpv_xlsx_url_template_2020": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_{abbr}_01_poblacion.xlsx"
        ),
        "cpv_xls_url_template_2010": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/Basico/"
            "01_02B_MUNICIPAL_{cve_ent}.xls"
        ),
        "cpv_census_years_fallback": [2020, 2010, 2000, 1990],
        # Hoja Población 4 (edad mediana).
        "cpv_sheet_hints": ["04", "4"],
        "cpv_title_include": "edad mediana",
        "cpv_edad_mediana_col_index": 5,  # columna F (0-based); respaldo si no hay header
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
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_edad_mediana; contacto institucional)"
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
            "edition": None,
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
