"""Fuente Indicadores · Grado promedio de escolaridad (CPV tabulado Educación + ITER)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_escolaridad"
LABEL = "Indicadores · Grado promedio de escolaridad (CPV)"
SHORT_LABEL = "Escolaridad"
PACKAGE_PREFIX = "ind-esc"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_escolaridad"
FAMILY = "indicadores"
TEMPLATE_ID = "socio_escolaridad"
TEMPLATE_ID_NACIONAL = "socio_escolaridad__nacional"


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "pipeline_kind": PIPELINE_KIND,
        "family": FAMILY,
        "template_id": TEMPLATE_ID,
        "template_id_nacional": TEMPLATE_ID_NACIONAL,
        "catalog_url": "https://www.inegi.org.mx/programas/ccpv/2020/",
        "catalog_fetch_url": "https://www.inegi.org.mx/programas/ccpv/2020/",
        "scrape_mode": "cpv_escolaridad",
        # Tabulado nacional Educación (EUM) — hoja 14 / col N = grado promedio.
        "cpv_educacion_xlsx_url_template": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_eum_07_educacion.xlsx"
        ),
        # ITER entidad (CSV datos abiertos; mismas columnas que XLSX).
        "cpv_iter_zip_url_template": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/datosabiertos/iter/"
            "iter_{cve_ent}_cpv{year}_csv.zip"
        ),
        "cpv_census_years_fallback": [2020, 2010, 2000, 1990],
        "cpv_sheet_hints": ["14"],
        "cpv_title_include": "grado promedio de escolaridad",
        "cpv_graproes_col_index": 13,  # columna N (0-based)
        "iter_nom_loc_totals": ["Total del Municipio", "Total de municipio"],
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
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_escolaridad; contacto institucional)"
        ),
        "timeout_seconds": 60,
        "title_include_regex": "",
        "upc_regex": "",
        "latest_require_title_year_match": False,
        "latest_exclude_regex": "",
        "download_timeout_seconds": 1200,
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
            "published_at": None,
        },
        "last_run": None,
        "last_download": None,
        "last_package": None,
        "last_deliver": None,
        "last_pipeline": None,
        "last_schedule_tick": None,
    }
