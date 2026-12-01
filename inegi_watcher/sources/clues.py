"""Fuente CLUES (DGIS / Secretaría de Salud) → c_clues."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "clues"
LABEL = "Establecimientos de salud (CLUES)"
SHORT_LABEL = "CLUES"
PACKAGE_PREFIX = "clues"
VISOR_AMIGO_KEYS = ["c_clues"]
PIPELINE_KIND = "clues"

SHP_LAYER_MAP: Dict[str, Dict[str, Any]] = {
    "clues": {
        "inegi_name": "Catálogo CLUES — Establecimientos de Salud",
        "amigo_key": "c_clues",
        "target": "visor",
        "notes": (
            "XLSX nacional DGIS; el adaptador filtra cve_ent (territorio) "
            "y excluye ULTIMO MOVIMIENTO=BAJA; puntos desde LONGITUD/LATITUD."
        ),
        "match_contains": "clues",
    },
}


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "pipeline_kind": PIPELINE_KIND,
        "catalog_url": (
            "http://www.dgis.salud.gob.mx/contenidos/intercambio/clues_gobmx.html"
        ),
        "catalog_fetch_url": (
            "http://www.dgis.salud.gob.mx/contenidos/intercambio/clues_gobmx.html"
        ),
        # Un solo archivo “siempre el más actual”; no listado histórico.
        "scrape_mode": "clues",
        "xlsx_url_template": (
            "http://gobi.salud.gob.mx/gobi/catalogos/catalogosmaestros/"
            "ESTABLECIMIENTO_SALUD_{yyyymm}.xlsx"
        ),
        # Hint opcional si el scrape HTML falla (piloto nov-2026).
        "xlsx_url_fallback": (
            "http://gobi.salud.gob.mx/gobi/catalogos/catalogosmaestros/"
            "ESTABLECIMIENTO_SALUD_202610.xlsx?V=2026.11.11"
        ),
        "cve_ent": "12",
        "slug": "guerrero",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; clues; contacto institucional)"
        ),
        "timeout_seconds": 90,
        "download_timeout_seconds": 7200,
        # Excluir bajas; conservar ALTA / MODIFICACION (y cualquier otro ≠ BAJA).
        "exclude_ultimo_movimiento": ["BAJA"],
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_month": 11,
        "schedule_day": 15,
        "schedule_window_days": 45,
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
            "version_param": None,
        },
        "last_run": None,
        "last_download": None,
        "last_package": None,
        "last_deliver": None,
        "last_pipeline": None,
        "last_schedule_tick": None,
    }
