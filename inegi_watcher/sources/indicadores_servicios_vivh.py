"""Fuente Indicadores · Servicios en viviendas particulares habitadas (CPV).

Descarga automática ITER datos abiertos (entidad activa + nacional).
Equivalente al tabulado OLAP Viviendas (energía / agua / drenaje) sin upload.
"""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_servicios_vivh"
LABEL = "Indicadores · Servicios viv. habitadas (CPV)"
SHORT_LABEL = "Servicios vivh"
PACKAGE_PREFIX = "ind-serv-vivh"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_servicios_vivh"
FAMILY = "indicadores"
TEMPLATE_ID = "viv_servicios_vivh"
CORE_CLAVE = "servicios_viviendas"

DEFAULT_METRIC_KEYS = (
    "por_redo_ener",
    "por_redo_agua",
    "por_redo_drenaje",
)

SERVICE_SLUGS = ("energia", "agua", "drenaje")

OLAP_VIVIENDAS_URL = (
    "https://www.inegi.org.mx/sistemas/Olap/Proyectos/bd/censos/cpv2020/Viviendas.asp"
)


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
        "catalog_url": "https://www.inegi.org.mx/programas/ccpv/2020/",
        "catalog_fetch_url": "https://www.inegi.org.mx/programas/ccpv/2020/",
        "olap_viviendas_url": OLAP_VIVIENDAS_URL,
        "scrape_mode": "cpv_iter_servicios",
        "cpv_iter_zip_url_template": (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/datosabiertos/iter/"
            "iter_{cve_ent}_cpv{year}_csv.zip"
        ),
        "cpv_census_years_fallback": [2020, 2010, 2000],
        "iter_service_columns": {
            "energia": "VPH_C_ELEC",
            "agua": "VPH_AGUADV",
            "drenaje": "VPH_DRENAJ",
            "denominador": "VIVPARH_CV",
        },
        "service_files": {
            "energia": "energia.csv",
            "agua": "agua.csv",
            "drenaje": "drenaje.csv",
        },
        "olap_consulta": {
            "universo": "Viviendas particulares habitadas",
            "geo": "Entidad y municipio",
            "note": (
                "Referencia metodológica OLAP; el watcher descarga ITER automático "
                "(mismos %: VPH_*/VIVPARH_CV)."
            ),
            "variables": {
                "energia": "Disponibilidad de energía eléctrica",
                "agua": (
                    "Disponibilidad y ámbito de agua entubada y fuente de "
                    "abastecimiento u obtención de agua"
                ),
                "drenaje": "Disponibilidad de drenaje y lugar de desalojo",
            },
        },
        "download_timeout_seconds": 1200,
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_servicios_vivh; contacto institucional)"
        ),
        "timeout_seconds": 60,
        "schedule_enabled": False,
        "schedule_mode": "calendar",
        "schedule_recurrence": "decenal",
        "schedule_anchor_year": 2020,
        "schedule_month": 12,
        "schedule_day": 1,
        "schedule_window_days": 45,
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
