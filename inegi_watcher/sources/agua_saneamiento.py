"""Fuente APS (Agua Potable y Saneamiento) → c_agua_sanea."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "agua_saneamiento"
LABEL = "Agua y saneamiento (APS)"
SHORT_LABEL = "APS"
PACKAGE_PREFIX = "aps"
VISOR_AMIGO_KEYS = ["c_agua_sanea"]
PIPELINE_KIND = "aps"

# Stems INEGI (edición 2025 sigue nombrando aps_2023_*) → valor `tipo` del Visor.
TIPO_FROM_STEM: Dict[str, str] = {
    "obra_toma": "Obra de toma para la captación de agua",
    "planta_potabilizadora": "Planta de potabilización",
    "potabiliz": "Planta de potabilización",
    "prestador_agua": "Prestador de Servicio de agua potable",
    "prestador": "Prestador de Servicio de agua potable",
    "punto_descarga": "Punto de descarga",
    "descarga": "Punto de descarga",
    "tratamiento_agua": "Planta de tratamiento",
    "tratamiento": "Planta de tratamiento",
}

SHP_LAYER_MAP: Dict[str, Dict[str, Any]] = {
    "aps": {
        "inegi_name": "Gestión municipal de servicios de agua y saneamiento",
        "amigo_key": "c_agua_sanea",
        "target": "visor",
        "notes": (
            "ZIP nacional con 5 SHP; el adaptador fusiona a una capa, "
            "asigna tipo y filtra por cve_ent."
        ),
        "match_contains": "aps_",
    },
}


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "pipeline_kind": PIPELINE_KIND,
        "catalog_url": "https://www.inegi.org.mx/programas/aps/#descargas",
        "catalog_fetch_url": "https://www.inegi.org.mx/programas/aps/",
        "scrape_mode": "api",
        # ZIP nacional por UPC (no estatal). El filtro territorial es en el adaptador.
        "state_zip_url_template": (
            "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
            "espanol/bvinegi/productos/geografia/tematicas/"
            "servicio_aguas_saneamiento/{upc}_s.zip"
        ),
        "state_zip_url_alternates": [],
        "api_resultados_url": (
            "https://www.inegi.org.mx/app/api/productos/interna_v2/"
            "componente/mapas/lista/resultados/"
        ),
        "api_tema": "",
        "api_titg": "",
        "api_enti": "00",
        "api_page_size": 50,
        "api_max_pages": 1,
        # Búsqueda frase (como tab Descargas APS) → 2 productos (edición 2025 y 2023).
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
            "busc": "servicios de agua y saneamiento",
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
            "GroSIG-INEGI-Watcher/1.0 (+admin; aps; contacto institucional)"
        ),
        "timeout_seconds": 60,
        # Título puede decir 2023 aunque edición=2025; no exigir año en título.
        "title_include_regex": (
            r"gesti[oó]n municipal de los servicios de agua|"
            r"servicios de agua y saneamiento"
        ),
        "upc_regex": "",
        "latest_require_title_year_match": False,
        "latest_exclude_regex": "",
        "download_timeout_seconds": 7200,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_month": 11,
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
