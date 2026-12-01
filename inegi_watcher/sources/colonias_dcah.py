"""Fuente Delimitación de colonias y otros asentamientos humanos (DCAH) → c_col_ase."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "colonias_dcah"
LABEL = "Colonias (DCAH)"
SHORT_LABEL = "Colonias"
PACKAGE_PREFIX = "dcah"
VISOR_AMIGO_KEYS = ["c_col_ase"]

# Capa AS del producto DCAH: stems 12as.shp / 00as.shp
SHP_LAYER_MAP: Dict[str, Dict[str, Any]] = {
    "as": {
        "inegi_name": "Asentamientos humanos / colonias (DCAH)",
        "amigo_key": "c_col_ase",
        "target": "visor",
        "notes": "Polígonos de colonias y otros asentamientos humanos.",
    },
}


def default_profile() -> Dict[str, Any]:
    # API: búsqueda por texto en el mismo endpoint de mapas (Referer DCAH).
    # Si INEGI cambia tema/titg, editar perfil en Studio.
    api_body = {
        "enti": "00",
        "muni": "",
        "loca": "",
        "tema": "",
        "titg": "",
        "esca": "",
        "form": "",
        "edic": "",
        "seri": "",
        "prog": None,
        "clave": "",
        "rango": "",
        "busc": "Delimitación de colonias",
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
    }
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "catalog_url": "https://www.inegi.org.mx/programas/dcah/#descargas",
        "catalog_fetch_url": "https://www.inegi.org.mx/programas/dcah/",
        "scrape_mode": "api",
        "api_resultados_url": (
            "https://www.inegi.org.mx/app/api/productos/interna_v2/componente/mapas/lista/resultados/"
        ),
        "api_tema": "",
        "api_titg": "",
        "api_enti": "00",
        "api_page_size": 50,
        "api_max_pages": 5,
        "api_body": api_body,
        "ficha_url_template": "https://www.inegi.org.mx/app/biblioteca/ficha.html?upc={upc}",
        # ZIP estatal real (verificado 2025 UPC 794551163078 Guerrero ~15 MB):
        # .../geografia/delimitaciones/{upc}/{cve_ent}_{slug}.zip
        # Nacional: .../delimitaciones/{upc}_s.zip (~530 MB) — no usar en piloto.
        "state_zip_url_template": (
            "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
            "espanol/bvinegi/productos/geografia/delimitaciones/{upc}/{cve_ent}_{slug}.zip"
        ),
        "state_zip_url_alternates": [
            (
                "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
                "espanol/bvinegi/productos/geografia/infogeo/{upc}/{cve_ent}_{slug}.zip"
            ),
            (
                "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
                "espanol/bvinegi/productos/geografia/marcogeo/{upc}/{cve_ent}_{slug}.zip"
            ),
            (
                "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
                "espanol/bvinegi/productos/nueva_estruc/{upc}/{cve_ent}_{slug}.zip"
            ),
        ],
        "cve_ent": "12",
        "slug": "guerrero",
        "user_agent": "GroSIG-INEGI-Watcher/1.0 (+admin; dcah; contacto institucional)",
        "timeout_seconds": 25,
        "title_include_regex": (
            r"Delimitaci[oó]n\s+de\s+colonias(?:\s+y\s+otros\s+asentamientos\s+humanos)?"
        ),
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
