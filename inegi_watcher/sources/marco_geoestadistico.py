"""Fuente Marco Geoestadístico (MGN) — capas visor c_a…c_e."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "marco_geoestadistico"
LABEL = "Marco (MGN)"
SHORT_LABEL = "MGN"
PACKAGE_PREFIX = "mg"
VISOR_AMIGO_KEYS = ["c_a", "c_ar", "c_l", "c_m", "c_e"]

SHP_LAYER_MAP: Dict[str, Dict[str, Any]] = {
    "ar": {
        "inegi_name": "Área Geoestadística Básica Rural",
        "amigo_key": "c_ar",
        "target": "visor",
        "notes": "AGEBS rurales.",
    },
    "a": {
        "inegi_name": "Área Geoestadística Básica Urbana",
        "amigo_key": "c_a",
        "target": "visor",
        "notes": "AGEBS urbanas.",
    },
    "l": {
        "inegi_name": "Localidad urbana y rural amanzanadas",
        "amigo_key": "c_l",
        "target": "visor",
        "notes": "Localidades con amanzanamiento.",
    },
    "lpr": {
        "inegi_name": "Localidad puntual rural",
        "amigo_key": None,
        "target": "deferred_other_source",
        "notes": "Localidades puntuales: otra fuente (no este tubo).",
    },
    "m": {
        "inegi_name": "Polígono de manzana",
        "amigo_key": "c_m",
        "target": "visor",
        "notes": "Manzanas.",
    },
    "e": {
        "inegi_name": "Eje de vialidad",
        "amigo_key": "c_e",
        "target": "visor",
        "notes": "Vialidades / calles.",
    },
    "ent": {
        "inegi_name": "Área Geoestadística Estatal",
        "amigo_key": None,
        "target": "deferred_core",
        "notes": "Marco estatal → proceso CORE aparte.",
    },
    "mun": {
        "inegi_name": "Área Geoestadística Municipal",
        "amigo_key": None,
        "target": "deferred_core",
        "notes": "Marco municipal → proceso CORE aparte.",
    },
    "ti": {
        "inegi_name": "Territorio insular",
        "amigo_key": None,
        "target": "deferred",
        "notes": "Sin capa canónica en el visor.",
    },
    "pe": {
        "inegi_name": "Polígono Externo",
        "amigo_key": None,
        "target": "deferred",
        "notes": "Caserío disperso / servicios fuera de localidad rural.",
    },
    "pem": {
        "inegi_name": "Polígono Externo de Manzana",
        "amigo_key": None,
        "target": "deferred",
        "notes": "Periferia urbana.",
    },
    "fm": {
        "inegi_name": "Frente de manzana",
        "amigo_key": None,
        "target": "deferred",
        "notes": "Sin amigo_key de visor.",
    },
    "cd": {
        "inegi_name": "Caserío disperso",
        "amigo_key": None,
        "target": "deferred",
        "notes": "Sin amigo_key de visor.",
    },
    "sia": {
        "inegi_name": "Servicio e información complementaria (área)",
        "amigo_key": None,
        "target": "deferred",
        "notes": "Área verde, camellón, glorieta, etc.",
    },
    "sil": {
        "inegi_name": "Servicio e información complementaria (línea)",
        "amigo_key": None,
        "target": "deferred",
        "notes": "Río, ferrocarril, corriente de agua, etc.",
    },
    "sip": {
        "inegi_name": "Servicio e información complementaria (punto)",
        "amigo_key": None,
        "target": "deferred",
        "notes": "Puntos de servicio / info complementaria.",
    },
}


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "catalog_url": "https://www.inegi.org.mx/temas/mg/#descargas",
        "catalog_fetch_url": "https://www.inegi.org.mx/temas/mg/",
        "scrape_mode": "api",
        "api_resultados_url": (
            "https://www.inegi.org.mx/app/api/productos/interna_v2/componente/mapas/lista/resultados/"
        ),
        "api_tema": "213",
        "api_titg": "4328",
        "api_enti": "00",
        "api_page_size": 50,
        "api_max_pages": 5,
        "api_body": None,
        "ficha_url_template": "https://www.inegi.org.mx/app/biblioteca/ficha.html?upc={upc}",
        "state_zip_url_template": (
            "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
            "espanol/bvinegi/productos/geografia/marcogeo/{upc}/{cve_ent}_{slug}.zip"
        ),
        "cve_ent": "12",
        "slug": "guerrero",
        "user_agent": "GroSIG-INEGI-Watcher/1.0 (+admin; dry-run; contacto institucional)",
        "timeout_seconds": 25,
        "title_include_regex": r"Marco\s+Geoestad[ií]stico",
        "upc_regex": r"upc=(\d{10,})",
        "latest_require_title_year_match": True,
        "latest_exclude_regex": r"(?i)\b(censo|encuesta)\b",
        "download_timeout_seconds": 7200,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_month": 12,
        "schedule_day": 1,
        "schedule_window_days": 21,
        "schedule_hour_local": 6,
        "schedule_interval_minutes": 360,
        "schedule_poll_minutes_in_window": 360,
        "auto_pipeline_on_new": True,
        "cleanup_after_deliver": True,
        "cleanup_include_packages": True,
        "last_known": {"title": None, "edition": None, "upc": None},
        "last_run": None,
        "last_download": None,
        "last_package": None,
        "last_deliver": None,
        "last_pipeline": None,
        "last_schedule_tick": None,
    }
