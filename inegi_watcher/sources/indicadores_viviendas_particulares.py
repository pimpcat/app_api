"""Fuente Explorador municipal · Viviendas particulares (ITER, panel Inicio)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_viviendas_particulares"
LABEL = "Explorador municipal · Viviendas particulares (ITER)"
SHORT_LABEL = "Viviendas particulares"
PACKAGE_PREFIX = "ind-vivpar"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_viviendas_particulares"
FAMILY = "explorador_municipal"
TEMPLATE_ID = "home_kpi_viviendas"
CORE_CLAVE = "viviendas_particulares"

DEFAULT_METRIC_KEYS = (
    "vivpar_hab",
    "tvivpar",
)

CATALOG_URL = "https://www.inegi.org.mx/programas/ccpv/2020/"
TITLE_NEEDLE = "principales resultados por localidad"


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
        "catalog_fetch_url": CATALOG_URL + "#microdatos",
        "scrape_mode": "cpv_iter_viviendas",
        "title_needle": TITLE_NEEDLE,
        # Vacío: la entidad sale de la instancia activa.
        "cve_ent": "",
        "slug": "",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_viviendas_particulares; "
            "contacto institucional)"
        ),
        "timeout_seconds": 60,
        "download_timeout_seconds": 900,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "decenal",
        "schedule_anchor_year": 2020,
        "schedule_month": 3,
        "schedule_day": 1,
        "schedule_window_days": 60,
        "schedule_hour_local": 6,
        "schedule_interval_minutes": 360,
        "schedule_poll_minutes_in_window": 360,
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
