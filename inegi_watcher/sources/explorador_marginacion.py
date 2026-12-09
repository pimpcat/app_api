"""Fuente Explorador municipal · Grado de marginación (CONAPO, panel Inicio)."""

from __future__ import annotations

from typing import Any, Dict, Tuple

SOURCE_ID = "explorador_marginacion"
LABEL = "Explorador municipal · Grado de marginación"
SHORT_LABEL = "Marginación"
PACKAGE_PREFIX = "exp-marginacion"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "resumen_marginacion"
FAMILY = "explorador_municipal"
TEMPLATE_ID = "municipio_resumen_marginacion"
RESUMEN_FIELD = "grado_marginacion"

CATALOG_URL = (
    "https://www.gob.mx/conapo/documentos/indices-de-marginacion-2020-284372"
)

# Plantillas del XLS municipal. El dry-run elige el año más reciente disponible.
URL_TEMPLATES: Tuple[str, ...] = (
    "https://conapo.segob.gob.mx/work/models/CONAPO/Datos_Abiertos/Municipio/IMM_{year}.xls",
    "http://www.conapo.gob.mx/work/models/CONAPO/Marginacion/Datos_Abiertos/Municipio/IMM_{year}.xls",
    "http://www.conapo.gob.mx/work/models/CONAPO/Datos_Abiertos/Municipio/IMM_{year}.xls",
    "https://conapo.segob.gob.mx/work/models/CONAPO/Datos_Abiertos/Municipio/IMM_{year}.xlsx",
)

FALLBACK_YEAR = 2020
FALLBACK_XLS_URL = URL_TEMPLATES[0].format(year=FALLBACK_YEAR)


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
        "xls_url": FALLBACK_XLS_URL,
        "scrape_mode": "conapo_marginacion_municipal",
        "title_needle": "GM_2020",
        "cve_ent": "",
        "slug": "",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; explorador_marginacion; "
            "contacto institucional)"
        ),
        "timeout_seconds": 60,
        "download_timeout_seconds": 180,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "quinquenal",
        "schedule_anchor_year": 2020,
        "schedule_month": 10,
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
