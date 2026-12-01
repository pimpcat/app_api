"""Fuente Indicadores · Nacimientos (ENR microdatos → moldes socio_nacimientos)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_nacimientos"
LABEL = "Indicadores · Nacimientos (ENR)"
SHORT_LABEL = "Nacimientos"
PACKAGE_PREFIX = "ind-nac"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_nacimientos"
FAMILY = "indicadores"
TEMPLATE_ID = "socio_nacimientos"
TEMPLATE_ID_NACIONAL = "socio_nacimientos__nacional"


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
        "catalog_url": "https://www.inegi.org.mx/programas/natalidad/",
        "catalog_fetch_url": "https://www.inegi.org.mx/programas/natalidad/",
        "scrape_mode": "enr_microdatos",
        "enr_program_id": "2066",
        "enr_tipodocto_microdatos": "4",
        "enr_home_url": "https://www.inegi.org.mx/programas/natalidad/",
        "enr_banner_api_url": (
            "https://www.inegi.org.mx/app/api/saladeprensa/api/saladeprensa/"
            "ComObtenerCalendarioPubPorProyecto/{program_id}/0/0"
        ),
        "enr_microdatos_list_url": (
            "https://www.inegi.org.mx/app/api/descarga/componente/descargamasiva/lista/"
            "archivoscompaginacion"
        ),
        "enr_contenidos_base": "https://www.inegi.org.mx/contenidos",
        "enr_list_page_size": 80,
        "state_zip_url_template": "",
        "state_zip_url_alternates": [],
        "api_resultados_url": "",
        "api_tema": "",
        "api_titg": "",
        "api_enti": "00",
        "api_page_size": 50,
        "api_max_pages": 1,
        "api_body": None,
        "ficha_url_template": "https://www.inegi.org.mx/programas/natalidad/",
        "cve_ent": "12",
        "slug": "guerrero",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_nacimientos; contacto institucional)"
        ),
        "timeout_seconds": 60,
        "title_include_regex": "",
        "upc_regex": "",
        "latest_require_title_year_match": False,
        "latest_exclude_regex": "",
        "download_timeout_seconds": 1200,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "anual",
        "schedule_month": 9,
        "schedule_day": 25,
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
