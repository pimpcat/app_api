"""Fuente DENUE (Descarga masiva) → c_denue."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "denue"
LABEL = "DENUE (unidades económicas)"
SHORT_LABEL = "DENUE"
PACKAGE_PREFIX = "denue"
VISOR_AMIGO_KEYS = ["c_denue"]
PIPELINE_KIND = "denue"

# El ZIP estatal suele traer stem denue / denue_inegi_12_ / similar.
SHP_LAYER_MAP: Dict[str, Dict[str, Any]] = {
    "denue": {
        "inegi_name": "DENUE (unidades económicas)",
        "amigo_key": "c_denue",
        "target": "visor",
        "notes": "Puntos de establecimientos; vistas filtered Martin por codigo_act.",
        "match_contains": "denue",
    },
}


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "pipeline_kind": PIPELINE_KIND,
        "catalog_url": "https://www.inegi.org.mx/app/descarga/?ti=6",
        "catalog_fetch_url": "https://www.inegi.org.mx/app/mapa/denue/default.aspx",
        "scrape_mode": "denue",
        # ZIP estatal completo (todas las actividades). No requiere UPC de biblioteca.
        "state_zip_url_template": (
            "https://www.inegi.org.mx/contenidos/masiva/denue/denue_{cve_ent}_shp.zip"
        ),
        "state_zip_url_alternates": [],
        # DENUE puede publicar el ZIP estatal en partes (p. ej. Edomex "1 de 2").
        # Plantillas exactas si el nombre cambia; vacío = patrón automático <base>_<n>.zip.
        "state_zip_url_part_templates": [],
        "state_zip_parts_max": 4,
        # Opcional: boletín / hint de edición YYYY/MM (p. ej. 2026/11)
        "denue_edition_hint": None,
        "denue_boletin_index_url": (
            "https://www.inegi.org.mx/temas/directorio/"
        ),
        "api_resultados_url": "",
        "api_tema": "",
        "api_titg": "",
        "api_enti": "00",
        "api_page_size": 50,
        "api_max_pages": 1,
        "api_body": None,
        "ficha_url_template": "https://www.inegi.org.mx/app/descarga/?ti=6",
        "cve_ent": "",
        "slug": "",
        "user_agent": "GroSIG-INEGI-Watcher/1.0 (+admin; denue; contacto institucional)",
        "timeout_seconds": 60,
        "title_include_regex": "",
        "upc_regex": "",
        "latest_require_title_year_match": False,
        "latest_exclude_regex": "",
        "download_timeout_seconds": 7200,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        # DENUE suele publicar en mayo y noviembre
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
            "edition": None,  # p.ej. 2026/11
            "upc": None,  # fingerprint size|etag|lastmod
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
