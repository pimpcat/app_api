"""Fuente Explorador municipal · Grado de rezago social (CONEVAL, panel Inicio)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "explorador_rezago"
LABEL = "Explorador municipal · Grado de rezago social"
SHORT_LABEL = "Rezago social"
PACKAGE_PREFIX = "exp-rezago"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "resumen_rezago"
FAMILY = "explorador_municipal"
TEMPLATE_ID = "municipio_resumen_rezago"
RESUMEN_FIELD = "grado_rezago_social"
DATA_YEAR = "2020"

RESOURCE_ID = "862d0ad7-3c26-46dd-8e0d-7f2c49c88d1c"
CATALOG_URL = (
    "https://www.datos.gob.mx/dataset/rezago_social/resource/" + RESOURCE_ID
)
RESOURCE_API = (
    "https://www.datos.gob.mx/api/3/action/resource_show?id=" + RESOURCE_ID
)
DATASTORE_URLS = (
    "https://www.datos.gob.mx/api/3/action/datastore_search",
    "https://www.datos.gob.mx/api/action/datastore_search",
)
FALLBACK_CSV_URL = (
    "https://www.datos.gob.mx/dataset/ef697817-92a9-4937-8323-c08dda8bd00f"
    "/resource/" + RESOURCE_ID + "/download/irs_municipal_2020.csv"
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
        "resumen_field": RESUMEN_FIELD,
        "catalog_url": CATALOG_URL,
        "catalog_fetch_url": RESOURCE_API,
        "csv_url": FALLBACK_CSV_URL,
        "scrape_mode": "coneval_rezago_municipal",
        "title_needle": "grs",
        "cve_ent": "",
        "slug": "",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; explorador_rezago; "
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
