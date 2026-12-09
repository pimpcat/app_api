"""Fuente INV manzanas (Descarga masiva) → geo.c_inv."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "inv_manzanas"
LABEL = "INV manzanas"
SHORT_LABEL = "INV manzanas"
PACKAGE_PREFIX = "inv-mza"
VISOR_AMIGO_KEYS = ["c_inv"]
PIPELINE_KIND = "inv_manzana"
FAMILY = "analisis"
TARGET_TABLE = "c_inv"

CATALOG_URL = "https://www.inegi.org.mx/app/descarga/default.html"
# pestaña INV de Descarga masiva (data-tinfo=13). El área es la entidad activa.
TINFO_INV = "13"
LIST_URL = (
    "https://www.inegi.org.mx/app/api/descarga/descarga/"
    "descargamasiva/lista/obtenerarchivos"
)
CONTENT_BASE = "https://www.inegi.org.mx/contenidos"

SHP_LAYER_MAP: Dict[str, Dict[str, Any]] = {
    "manzanas": {
        "inegi_name": "INV — Manzanas",
        "amigo_key": "c_inv",
        "target": "analisis",
        "notes": (
            "SHP de manzanas de la pestaña INV, filtrado a la entidad activa. "
            "No incluye Frentes de manzana ni SCINCE."
        ),
        "match_contains": "manzana",
    },
}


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
        "catalog_fetch_url": CATALOG_URL,
        "scrape_mode": "inv_manzanas",
        "state_zip_url_template": "",
        "ficha_url_template": CATALOG_URL,
        # Vacío: la entidad sale de la instancia (require_territory).
        "cve_ent": "",
        "slug": "",
        "user_agent": "GroSIG-INEGI-Watcher/1.0 (+admin; inv_manzanas; contacto institucional)",
        "timeout_seconds": 60,
        "title_include_regex": "",
        "upc_regex": "",
        "latest_require_title_year_match": False,
        "latest_exclude_regex": "",
        "download_timeout_seconds": 7200,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "quinquenal",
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
            "content_length": None,
            "last_modified": None,
        },
        "last_run": None,
        "last_download": None,
        "last_package": None,
        "last_deliver": None,
        "last_pipeline": None,
        "last_schedule_tick": None,
    }
