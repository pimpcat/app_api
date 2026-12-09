"""Fuente Explorador municipal · Población en pobreza (CONEVAL, panel Inicio)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "explorador_pobreza"
LABEL = "Explorador municipal · Población en pobreza"
SHORT_LABEL = "Población en pobreza"
PACKAGE_PREFIX = "exp-pobreza"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_pobreza"
FAMILY = "explorador_municipal"
TEMPLATE_ID = "home_kpi_pobreza"
CORE_CLAVE = "pobreza"

DEFAULT_METRIC_KEYS = ("pob_pobre",)

RESOURCE_ID = "6e409e3a-aa08-45f5-b84b-f5d8cc6fafa8"
CATALOG_URL = (
    "https://www.datos.gob.mx/dataset/pobreza_mexico/resource/" + RESOURCE_ID
)
RESOURCE_API = (
    "https://www.datos.gob.mx/api/3/action/resource_show?id=" + RESOURCE_ID
)
DATASTORE_URLS = (
    "https://www.datos.gob.mx/api/3/action/datastore_search",
    "https://www.datos.gob.mx/api/action/datastore_search",
)
FALLBACK_CSV_URL = (
    "https://www.datos.gob.mx/dataset/b6981ccc-083b-4e57-ba6f-d800a7398fa8"
    "/resource/" + RESOURCE_ID + "/download/pobreza_municipal.csv"
)


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "pipeline_kind": PIPELINE_KIND,
        "family": FAMILY,
        "template_id": TEMPLATE_ID,
        "core_clave": CORE_CLAVE,
        "catalog_url": CATALOG_URL,
        "catalog_fetch_url": RESOURCE_API,
        "csv_url": FALLBACK_CSV_URL,
        "scrape_mode": "coneval_pobreza_municipal",
        "title_needle": "pobreza_poblacion",
        "cve_ent": "",
        "slug": "",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; explorador_pobreza; "
            "contacto institucional)"
        ),
        "timeout_seconds": 60,
        "download_timeout_seconds": 180,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "quinquenal",
        "schedule_anchor_year": 2020,
        "schedule_month": 8,
        "schedule_day": 1,
        "schedule_window_days": 90,
        "schedule_hour_local": 6,
        "schedule_interval_minutes": 1440,
        "schedule_poll_minutes_in_window": 1440,
        "auto_pipeline_on_new": False,
        "cleanup_after_deliver": False,
        "cleanup_include_packages": False,
        "last_known": {
            "title": None,
            "edition": None,
            "upc": None,
            "corte": None,
        },
        "last_run": None,
        "last_download": None,
        "last_package": None,
        "last_deliver": None,
        "last_pipeline": None,
        "last_schedule_tick": None,
    }
