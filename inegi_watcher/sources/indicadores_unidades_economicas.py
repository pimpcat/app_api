"""Fuente Indicadores · Unidades económicas (DENUE → molde eco_unidades_economicas)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_unidades_economicas"
LABEL = "Indicadores · Unidades económicas (DENUE)"
SHORT_LABEL = "Unidades económicas"
PACKAGE_PREFIX = "ind-ue"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_unidades_economicas"
FAMILY = "indicadores"
TEMPLATE_ID = "eco_unidades_economicas"
CORE_CLAVE = "unidades_economicas"

DEFAULT_METRIC_KEYS = ("ue_den",)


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
        # Mismo origen que el watcher espacial DENUE (reusa ZIP / edición).
        "catalog_url": "https://www.inegi.org.mx/app/descarga/?ti=6",
        "catalog_fetch_url": "https://www.inegi.org.mx/app/mapa/denue/default.aspx",
        "scrape_mode": "denue_ue_indicator",
        "state_zip_url_template": (
            "https://www.inegi.org.mx/contenidos/masiva/denue/denue_{cve_ent}_shp.zip"
        ),
        "state_zip_url_alternates": [],
        "denue_edition_hint": None,
        "denue_boletin_index_url": "https://www.inegi.org.mx/temas/directorio/",
        "ficha_url_template": "https://www.inegi.org.mx/app/descarga/?ti=6",
        "cve_ent": "12",
        "slug": "guerrero",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_unidades_economicas; "
            "contacto institucional)"
        ),
        "timeout_seconds": 60,
        "download_timeout_seconds": 7200,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_month": 11,
        "schedule_day": 25,
        "schedule_window_days": 21,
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
        "schedule": {"mode": "manual"},
    }
