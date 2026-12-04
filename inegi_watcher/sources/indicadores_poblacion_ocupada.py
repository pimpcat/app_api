"""Fuente Indicadores · Población ocupada por escolaridad (CPV tabulados).

Descarga Características económicas entidad activa + EUM (hoja 04).
"""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_poblacion_ocupada"
LABEL = "Indicadores · Población ocupada (CPV)"
SHORT_LABEL = "Población ocupada"
PACKAGE_PREFIX = "ind-pocup"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_poblacion_ocupada"
FAMILY = "indicadores"
TEMPLATE_ID = "eco_poblacion_ocupada"
TEMPLATE_ID_NACIONAL = "eco_poblacion_ocupada__nacional"
CORE_CLAVE = "poblacion_ocupada"

DEFAULT_MUNICIPAL_KEYS = (
    "ocupada",
    "sin_escol",
    "primaria",
    "secund",
    "med_sup",
    "superior",
    "no_esp",
)
DEFAULT_NACIONAL_KEY = "pea_ocup"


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
        "core_clave": CORE_CLAVE,
        "catalog_url": "https://www.inegi.org.mx/programas/ccpv/2020/",
        "catalog_fetch_url": "https://www.inegi.org.mx/programas/ccpv/2020/#tabulados",
        "scrape_mode": "cpv_poblacion_ocupada",
        "cpv_economia_ent_url_template": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_{abbr}_08_caracteristicas_economicas.xlsx"
        ),
        "cpv_economia_eum_url_template": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_eum_08_caracteristicas_economicas.xlsx"
        ),
        "cpv_census_years_fallback": [2020, 2010, 2000],
        "cpv_sheet_name": "04",
        "cpv_sheet_hints": ["04"],
        "download_timeout_seconds": 1200,
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_poblacion_ocupada; "
            "contacto institucional)"
        ),
        "timeout_seconds": 60,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "decenal",
        "schedule_anchor_year": 2020,
        "schedule_month": 12,
        "schedule_day": 1,
        "schedule_window_days": 45,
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
        "schedule": {"mode": "manual"},
    }
