"""Fuente Indicadores · Superficie con agricultura (AMCA 2016 → eco_superficie_agricultura)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_superficie_agricultura"
LABEL = "Indicadores · Superficie con agricultura (AMCA)"
SHORT_LABEL = "Superficie con agricultura"
PACKAGE_PREFIX = "ind-amca"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_superficie_agricultura"
FAMILY = "indicadores"
TEMPLATE_ID = "eco_superficie_agricultura"
CORE_CLAVE = "superficie_agricultura"

DEFAULT_METRIC_KEYS = (
    "sup_cieloabtot",
    "sup_sembtot",
    "sup_sembtemp",
    "sup_sembrieg",
)

# Cuadro canónico AMCA 2016 (municipal + cultivo).
DEFAULT_XLSX_URL = (
    "https://www.inegi.org.mx/contenidos/programas/amca/2016/tabulados/amca_2016_07.xlsx"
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
        "catalog_url": "https://www.inegi.org.mx/programas/amca/2016/",
        "catalog_fetch_url": "https://www.inegi.org.mx/programas/amca/2016/#tabulados",
        "scrape_mode": "amca_tabulado",
        "amca_edition": "2016",
        "amca_cuadro": "AMCA_2016_07",
        "amca_xlsx_url": DEFAULT_XLSX_URL,
        "amca_xlsx_url_template": (
            "https://www.inegi.org.mx/contenidos/programas/amca/{edition}/tabulados/"
            "amca_{edition}_07.xlsx"
        ),
        # cve_ent / slug los resuelve el territorio activo al guardar/usar perfil.
        "cve_ent": None,
        "slug": None,
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_superficie_agricultura; "
            "contacto institucional)"
        ),
        "timeout_seconds": 60,
        "download_timeout_seconds": 1200,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "unico",
        "schedule_month": 7,
        "schedule_day": 1,
        "schedule_window_days": 30,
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
        "ficha_url_template": "https://www.inegi.org.mx/programas/amca/{edition}/",
    }
