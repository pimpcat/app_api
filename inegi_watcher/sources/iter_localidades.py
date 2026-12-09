"""Fuente Análisis · ITER por localidad (microdatos CPV, XLSX) → geo.iter."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "iter_localidades"
LABEL = "ITER localidades (CPV)"
SHORT_LABEL = "ITER localidades"
PACKAGE_PREFIX = "iter-loc"
VISOR_AMIGO_KEYS = ["iter"]
PIPELINE_KIND = "iter_localidad"
FAMILY = "analisis"
TARGET_TABLE = "iter"

CATALOG_URL = "https://www.inegi.org.mx/programas/ccpv/2020/"
FILE_BASE = "https://www.inegi.org.mx/contenidos"
MENU_URL = "https://www.inegi.org.mx/app/menu/0/{idm}/1"
FILES_URL = (
    "https://www.inegi.org.mx/app/api/descarga/componente/descargamasiva/lista/"
    "archivoscompaginacion?tema=0&subtema=0&areaGeografica=0&proyecto=0&anio=0"
    "&tipodocto=0&agrupacion=VG9kYXM=&idBiinegi={idm}&desde=1&hasta=1000"
    "&textoBuscar=&ordenar=orden&ingles=0&datosAbiertos=0&orden="
)
PROGRAM_SLUG = "ccpv"
TITLE_NEEDLE = "principales resultados por localidad"


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "pipeline_kind": PIPELINE_KIND,
        "family": FAMILY,
        "target_table": TARGET_TABLE,
        "catalog_url": CATALOG_URL,
        "catalog_fetch_url": CATALOG_URL + "#microdatos",
        "scrape_mode": "cpv_iter_localidades",
        "program_slug": PROGRAM_SLUG,
        "title_needle": TITLE_NEEDLE,
        # Vacío a propósito: la entidad sale de la instancia (require_territory).
        "cve_ent": "",
        "slug": "",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; iter_localidades; contacto institucional)"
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
        "last_known": {},
        "last_run": None,
        "last_download": None,
        "last_package": None,
        "last_deliver": None,
        "last_pipeline": None,
        "last_schedule_tick": None,
    }
