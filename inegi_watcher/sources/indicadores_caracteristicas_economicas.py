"""Fuente Indicadores · Características económicas (Censos Económicos datos abiertos)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_caracteristicas_economicas"
LABEL = "Indicadores · Características económicas (CE)"
SHORT_LABEL = "Características económicas"
PACKAGE_PREFIX = "ind-ceco"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_caracteristicas_economicas"
FAMILY = "indicadores"
TEMPLATE_ID = "eco_caracteristicas_economicas"
CORE_CLAVE = "caracteristicas_economicas"

DEFAULT_METRIC_KEYS = ("ue", "pers_ocup", "prod_brut")


def default_profile() -> Dict[str, Any]:
    return {
        "version": 1,
        "source_id": SOURCE_ID,
        "enabled": True,
        "source_key": SOURCE_ID,
        "pipeline_kind": PIPELINE_KIND,
        "family": FAMILY,
        "template_id": TEMPLATE_ID,
        "core_clave": CORE_CLAVE,
        "catalog_url": "https://www.inegi.org.mx/programas/ce/2024/",
        "catalog_fetch_url": "https://www.inegi.org.mx/programas/ce/2024/#datos_abiertos",
        "scrape_mode": "ce_datos_abiertos",
        # Program years quinquenales (terminan en 4 o 9). Data year = program_year - 1.
        "ce_program_years_fallback": [2024, 2019, 2014, 2009, 2004],
        "ce_ent_zip_url_template": (
            "https://www.inegi.org.mx/contenidos/programas/ce/{year}/datosabiertos/"
            "conjunto_de_datos_ce_{abbr}_{year}_csv.zip"
        ),
        "ce_nac_zip_url_template": (
            "https://www.inegi.org.mx/contenidos/programas/ce/{year}/datosabiertos/"
            "conjunto_de_datos_ce_nac_{year}_csv.zip"
        ),
        # Legacy 2019 naming also accepted as alternate.
        "ce_ent_zip_url_alternates": [
            "https://www.inegi.org.mx/contenidos/programas/ce/{year}/Datosabiertos/"
            "ce{year}_{abbr}_csv.zip",
            "https://www.inegi.org.mx/contenidos/programas/ce/{year}/datosabiertos/"
            "ce{year}_{abbr}_csv.zip",
        ],
        "ce_nac_zip_url_alternates": [
            "https://www.inegi.org.mx/contenidos/programas/ce/{year}/Datosabiertos/"
            "ce{year}_00_csv.zip",
            "https://www.inegi.org.mx/contenidos/programas/ce/{year}/datosabiertos/"
            "ce{year}_nac_csv.zip",
        ],
        "ce_codigo_total": "TOTAL DE SECTOR",
        "ce_field_ue": "UE",
        "ce_field_pers_ocup": "H001A",
        "ce_field_prod_brut": "A111A",
        "download_timeout_seconds": 1200,
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_caracteristicas_economicas; "
            "contacto institucional)"
        ),
        "timeout_seconds": 60,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "quinquenal",
        "schedule_anchor_year": 2024,
        "schedule_month": 7,
        "schedule_day": 1,
        "schedule_window_days": 60,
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
            "published_at": None,
        },
        "last_run": None,
        "last_download": None,
        "last_package": None,
        "last_deliver": None,
        "last_pipeline": None,
        "last_schedule_tick": None,
        "schedule": {"mode": "manual"},
    }
