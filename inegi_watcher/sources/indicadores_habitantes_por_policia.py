"""Fuente Indicadores · Habitantes por policía (CNGMD datos abiertos + CPV)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_habitantes_por_policia"
LABEL = "Indicadores · Habitantes por policía"
SHORT_LABEL = "Habitantes por policía"
PACKAGE_PREFIX = "ind-habpol"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_habitantes_por_policia"
FAMILY = "indicadores"
TEMPLATE_ID = "gov_habitantes_por_policia"
CORE_CLAVE = "habitantes_por_policia"

DEFAULT_METRIC_KEYS = (
    "habxpol",
    "pob_tot",
    "pol_prev",
)

# Puerta de entrada. El año de esta URL no es la edición elegida.
CATALOG_URL = "https://www.inegi.org.mx/programas/cngmd/2025/"
PROGRAM_SLUG = "cngmd"
TITLE_NEEDLE = "seguridad pública|recursos humanos"
FILE_BASE = "https://www.inegi.org.mx/contenidos"
MENU_URL = "https://www.inegi.org.mx/app/menu/0/{idm}/1"
FILES_URL = (
    "https://www.inegi.org.mx/app/api/descarga/componente/descargamasiva/lista/"
    "archivoscompaginacion?tema=0&subtema=0&areaGeografica=0&proyecto=0&anio=0"
    "&tipodocto=0&agrupacion=VG9kYXM=&idBiinegi={idm}&desde=1&hasta=1000"
    "&textoBuscar=&ordenar=orden&ingles=0&datosAbiertos=0&orden="
)
CPV_CATALOG_URL = "https://www.inegi.org.mx/programas/ccpv/2020/"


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
        "catalog_fetch_url": CATALOG_URL + "#datos_abiertos",
        "scrape_mode": "cngmd_rec_huma_sp",
        "program_slug": PROGRAM_SLUG,
        "open_data_title_needle": TITLE_NEEDLE,
        "cpv_catalog_url": CPV_CATALOG_URL,
        # cve_ent / slug los resuelve el territorio activo. No sembrar 12/guerrero.
        "cve_ent": None,
        "slug": None,
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_habitantes_por_policia; "
            "contacto institucional)"
        ),
        "timeout_seconds": 60,
        "download_timeout_seconds": 300,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "bienal",
        "schedule_month": 12,
        "schedule_day": 1,
        "schedule_window_days": 60,
        "schedule_hour_local": 6,
        "schedule_interval_minutes": 360,
        "schedule_poll_minutes_in_window": 360,
        "auto_pipeline_on_new": False,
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
