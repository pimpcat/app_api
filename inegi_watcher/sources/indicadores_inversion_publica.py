"""Fuente Indicadores · Inversión pública (México en Cifras 24.10 → gov_inversion_publica)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_inversion_publica"
LABEL = "Indicadores · Inversión pública"
SHORT_LABEL = "Inversión pública"
PACKAGE_PREFIX = "ind-invpub"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_inversion_publica"
FAMILY = "indicadores"
TEMPLATE_ID = "gov_inversion_publica"
CORE_CLAVE = "inversion_publica"

DEFAULT_METRIC_KEYS = (
    "total_inv",
    "gob_inv",
    "desoc_inv",
    "desec_inv",
    "otras_inv",
)

CATALOG_URL = "https://www.inegi.org.mx/app/areasgeograficas/#collapse-Tabulados"
API_BASE = "https://www.inegi.org.mx/app/api/descarga/areas/descargamasiva/lista"
FILE_BASE = "https://www.inegi.org.mx/contenidos"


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
        "catalog_fetch_url": CATALOG_URL,
        "scrape_mode": "mec_integracion_24_10",
        "mec_cuadro": "24.10",
        "mec_title_needle": "inversión pública ejercida por municipio según finalidad",
        # cve_ent / slug los resuelve el territorio activo. No sembrar 12/guerrero.
        "cve_ent": None,
        "slug": None,
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_inversion_publica; "
            "contacto institucional)"
        ),
        "timeout_seconds": 60,
        "download_timeout_seconds": 180,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "anual",
        "schedule_month": 6,
        "schedule_day": 1,
        "schedule_window_days": 45,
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
