"""Fuente Catálogo Único AGEEML → c_loc_punto (localidades punto)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "localidades_ageeml"
LABEL = "Localidades (AGEEML)"
SHORT_LABEL = "Localidades"
PACKAGE_PREFIX = "ageeml"
VISOR_AMIGO_KEYS = ["c_loc_punto"]
# Motor distinto a scrape de productos/mapas
PIPELINE_KIND = "ageeml"

# No hay SHP de Marco; el adaptador construye c_loc_punto.shp desde tabular.
SHP_LAYER_MAP: Dict[str, Dict[str, Any]] = {
    "loc_punto": {
        "inegi_name": "Localidad geoestadística (punto AGEEML)",
        "amigo_key": "c_loc_punto",
        "target": "visor",
        "notes": "Puntos desde lat/lon decimal (GAIA / CSV / DBF).",
    },
}


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "pipeline_kind": PIPELINE_KIND,
        "catalog_url": "https://www.inegi.org.mx/app/ageeml/",
        "catalog_fetch_url": "https://www.inegi.org.mx/app/ageeml/",
        "scrape_mode": "ageeml",
        # Cortes / publicación (catuniAPI)
        "ageeml_fec_cor_url": (
            "https://www.inegi.org.mx/app/api/cateml/catuniAPI/ObtenerFecCorLoc/"
        ),
        "ageeml_fec_pub_url": (
            "https://www.inegi.org.mx/app/api/cateml/catuniAPI/ObtenerFecPubLoc/"
        ),
        # Descarga tabular: gaia (recomendado) | ageeml_export | manual
        "ageeml_fetch_mode": "gaia",
        "gaia_base_url": "https://gaia.inegi.org.mx/wscatgeo/v2",
        "ageeml_loc_url": (
            "https://www.inegi.org.mx/app/api/cateml/catuniAPI/LOCAGEML/"
        ),
        "ageeml_export_url": (
            "https://www.inegi.org.mx/app/api/cateml/catuniAPI/EXPLOCAGEML/"
        ),
        # Compat UI (no usados para ZIP Marco)
        "api_resultados_url": "",
        "api_tema": "",
        "api_titg": "",
        "api_enti": "00",
        "api_page_size": 50,
        "api_max_pages": 1,
        "api_body": None,
        "ficha_url_template": "https://www.inegi.org.mx/app/ageeml/",
        "state_zip_url_template": "",
        "state_zip_url_alternates": [],
        "cve_ent": "12",
        "slug": "guerrero",
        "user_agent": "GroSIG-INEGI-Watcher/1.0 (+admin; ageeml; contacto institucional)",
        "timeout_seconds": 60,
        "title_include_regex": "",
        "upc_regex": "",
        "latest_require_title_year_match": False,
        "latest_exclude_regex": "",
        "download_timeout_seconds": 3600,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        # AGEEML suele publicar hacia mitad/fin de mes siguiente al corte
        "schedule_month": 11,
        "schedule_day": 15,
        "schedule_window_days": 21,
        "schedule_hour_local": 6,
        "schedule_interval_minutes": 360,
        "schedule_poll_minutes_in_window": 360,
        "auto_pipeline_on_new": True,
        "cleanup_after_deliver": True,
        "cleanup_include_packages": True,
        "last_known": {
            "title": None,
            "edition": None,  # corte p.ej. 2026/OCT o 01/07/2025
            "upc": None,  # no aplica; reutilizamos edition=corte
            "corte": None,
            "published": None,
        },
        "last_run": None,
        "last_download": None,
        "last_package": None,
        "last_deliver": None,
        "last_pipeline": None,
        "last_schedule_tick": None,
    }
