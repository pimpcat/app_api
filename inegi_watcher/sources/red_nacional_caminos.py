"""Fuente RNC (Red Nacional de Caminos) → c_rnc."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "red_nacional_caminos"
LABEL = "Red Nacional de Caminos (RNC)"
SHORT_LABEL = "RNC"
PACKAGE_PREFIX = "rnc"
VISOR_AMIGO_KEYS = ["c_rnc"]
PIPELINE_KIND = "rnc"

# Capa canónica dentro del GPKG 2025+ (SHP histórico: stem red_vial*).
GPKG_LAYER = "red_vial"
AMIGO_KEY = "c_rnc"

SHP_LAYER_MAP: Dict[str, Dict[str, Any]] = {
    "rnc": {
        "inegi_name": "Red Nacional de Caminos — red_vial",
        "amigo_key": AMIGO_KEY,
        "target": "visor",
        "notes": (
            "GPKG/SHP nacional → clip PostGIS con geo.c_mun (municipios) → "
            "cve_ent/cve_mun/cvegeo → c_rnc.zip"
        ),
        "match_contains": "red_vial",
    },
}


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "pipeline_kind": PIPELINE_KIND,
        "catalog_url": "https://www.inegi.org.mx/programas/rnc/#descargas",
        "catalog_fetch_url": "https://www.inegi.org.mx/programas/rnc/",
        "scrape_mode": "api",
        # Ficha INEGI (UPC latest): GPKG empaquetado como *_gpk.zip (~910 MB en 2025).
        # NO usar inf_ruta/{upc}_s.zip ni fuentes ATDT/datos.gob.mx.
        "state_zip_url_template": (
            "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
            "espanol/bvinegi/productos/geografia/caminos/{edition}/{upc}_gpk.zip"
        ),
        "state_zip_url_alternates": [
            (
                "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
                "espanol/bvinegi/productos/geografia/caminos/{edition}/{upc}_s.zip"
            ),
            (
                "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
                "espanol/bvinegi/productos/geografia/caminos/{edition}/{upc}.gpkg"
            ),
        ],
        "api_resultados_url": (
            "https://www.inegi.org.mx/app/api/productos/interna_v2/"
            "componente/mapas/lista/resultados/"
        ),
        "api_tema": "",
        "api_titg": "",
        "api_enti": "00",
        "api_page_size": 50,
        "api_max_pages": 1,
        "api_body": {
            "enti": "00",
            "muni": "",
            "loca": "",
            "tema": "",
            "titg": "",
            "esca": "0",
            "form": "",
            "edic": "",
            "seri": "",
            "prog": None,
            "clave": "",
            "rango": "",
            "busc": "red nacional de caminos",
            "tipoB": 1,
            "adv": False,
            "wordag": "",
            "mkeys": "",
            "mageo": "",
            "formIncl": "",
            "formExcl": "",
            "orden": 4,
            "desc": True,
            "pag": 0,
            "tam": 50,
        },
        "ficha_url_template": (
            "https://www.inegi.org.mx/app/biblioteca/ficha.html?upc={upc}"
        ),
        "cve_ent": "12",
        "slug": "guerrero",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; rnc; contacto institucional)"
        ),
        "timeout_seconds": 60,
        "title_include_regex": (
            r"red nacional de caminos|"
            r"\brnc\b"
        ),
        "upc_regex": "",
        "latest_require_title_year_match": False,
        "latest_exclude_regex": r"(?i)\b(diccionario|estad[ií]sticas|metadato|pdf)\b",
        "download_timeout_seconds": 14400,
        "rnc_gpkg_layer": GPKG_LAYER,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        # Publicación típica RNC: 15 de diciembre.
        "schedule_month": 12,
        "schedule_day": 15,
        "schedule_window_days": 30,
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
        },
        "last_run": None,
        "last_download": None,
        "last_package": None,
        "last_deliver": None,
        "last_pipeline": None,
        "last_schedule_tick": None,
    }
