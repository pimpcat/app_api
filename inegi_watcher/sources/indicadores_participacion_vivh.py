"""Fuente Indicadores · Participación viviendas particulares habitadas (CPV triple).

Clona el contrato de crecimiento (latest/prev/prev_prev + period_years_*),
pero tabulados de **vivienda** y métricas propias `creci_viv_*` (sin colisión
con población/crecimiento).
"""

from __future__ import annotations

from typing import Any, Dict

from inegi_watcher.cpv_abbr import CVE_ENT_ABBR, CVE_ENT_ABBR_2000

SOURCE_ID = "indicadores_participacion_vivh"
LABEL = "Indicadores · Participación viv. habitadas (CPV)"
SHORT_LABEL = "Participación vivh"
PACKAGE_PREFIX = "ind-vivh"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_participacion_vivh"
FAMILY = "indicadores"
TEMPLATE_ID = "viv_participacion_vivh"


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
        "scrape_mode": "cpv_years_triple",
        # ≥2020: libro estatal tema Vivienda = 16 (hoja 04 = material en pisos mun).
        # NO usar 04_vivienda (SOFT_404); abbr siempre minúsculas en CDN.
        "cpv_xlsx_url_template_2020": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_{abbr}_16_vivienda.xlsx"
        ),
        "cpv_xlsx_url_alternates_2020": [
            (
                "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
                "cpv{year}_b_{abbr}_vivienda.xlsx"
            ),
        ],
        # 2010: tema 14 vivienda, tabulado 04 municipal (material en pisos).
        "cpv_xls_url_template_2010": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/Basico/"
            "14_04B_MUNICIPAL_{cve_ent}.xls"
        ),
        "cpv_xls_url_alternates_2010": [
            (
                "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/Basico/"
                "14_04B_MUNICIPAL_{cve_ent}.xlsx"
            ),
            (
                "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/Basico/"
                "14_03B_MUNICIPAL_{cve_ent}.xls"
            ),
            (
                "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/Basico/"
                "14_05B_MUNICIPAL_{cve_ent}.xls"
            ),
        ],
        # ≤2000: cuestionario básico vivienda.
        "cpv_xlsx_url_template_2000": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "CPyV{year}_{Abbr}_Vivienda.xlsx"
        ),
        "cpv_xlsx_url_template_2000_nal": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "CPyV{year}_NAL_Vivienda.xlsx"
        ),
        "cpv_census_years_fallback": [2020, 2010, 2000, 1990],
        "cpv_sheet_hints": ["04", "4"],
        "cpv_sheet_hints_2010": ["04", "4", "Hoja1", "Sheet1"],
        "cpv_sheet_hints_2000": ["VIV3", "Viv3", "3"],
        "cpv_title_include": (
            "viviendas particulares habitadas y ocupantes por municipio "
            "según material en pisos"
        ),
        "cpv_title_include_2010": (
            "viviendas particulares habitadas y ocupantes por municipio "
            "según material en pisos"
        ),
        "cpv_title_include_2000": (
            "viviendas particulares habitadas por municipio y material "
            "predominante en pisos"
        ),
        # CAGR editables (mismos defaults que crecimiento poblacional).
        "period_years_prev_prev_to_prev": 10.3233,
        "period_years_prev_to_latest": 9.7589,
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
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_participacion_vivh; "
            "contacto institucional)"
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
        # Expose abbr maps for tooling/debug (fetch usa cpv_abbr).
        "_abbr_map_note": "cpv_abbr.CVE_ENT_ABBR / CVE_ENT_ABBR_2000",
        "_cve_ent_abbr_keys": sorted(CVE_ENT_ABBR.keys()),
        "_cve_ent_abbr_2000_keys": sorted(CVE_ENT_ABBR_2000.keys()),
    }
