"""Fuente RSU (Residuos Sólidos Urbanos) → c_residuo_solido."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "residuos_solidos"
LABEL = "Residuos sólidos (RSU)"
SHORT_LABEL = "RSU"
PACKAGE_PREFIX = "rsu"
VISOR_AMIGO_KEYS = ["c_residuo_solido"]
PIPELINE_KIND = "rsu"

# Stems INEGI (edición 2025 sigue nombrando rsu_2023_*) → valor `tipo` del Visor.
TIPO_FROM_STEM: Dict[str, str] = {
    "sitio_disposicion": "Sitio de disposición final de residuos",
    "disposicion": "Sitio de disposición final de residuos",
    "prestador_residuos": "Prestador de Servicio de recolección de residuos",
    "prestador": "Prestador de Servicio de recolección de residuos",
    "tratamiento_residuos": "Planta de tratamiento de residuos",
    "tratamiento": "Planta de tratamiento de residuos",
    "estacion_transferencia": "Estación de transferencia",
    "transferencia": "Estación de transferencia",
}

SHP_LAYER_MAP: Dict[str, Dict[str, Any]] = {
    "rsu": {
        "inegi_name": "Gestión municipal de residuos sólidos urbanos",
        "amigo_key": "c_residuo_solido",
        "target": "visor",
        "notes": (
            "ZIP nacional con 4 SHP; el adaptador fusiona a una capa, "
            "asigna tipo y filtra por cve_ent."
        ),
        "match_contains": "rsu_",
    },
}


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "pipeline_kind": PIPELINE_KIND,
        "catalog_url": "https://www.inegi.org.mx/programas/rsu/#descargas",
        "catalog_fetch_url": "https://www.inegi.org.mx/programas/rsu/",
        "scrape_mode": "api",
        "state_zip_url_template": (
            "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
            "espanol/bvinegi/productos/geografia/tematicas/"
            "residuos_solidos_urbanos/{upc}_s.zip"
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
            "busc": "residuos sólidos urbanos",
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
            "GroSIG-INEGI-Watcher/1.0 (+admin; rsu; contacto institucional)"
        ),
        "timeout_seconds": 60,
        "title_include_regex": (
            r"residuos\s+s[oó]lidos\s+urbanos|"
            r"gesti[oó]n municipal de los\s+[Rr]esiduos"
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
