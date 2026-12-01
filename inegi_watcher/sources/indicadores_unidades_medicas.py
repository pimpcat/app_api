"""Fuente Indicadores · Unidades médicas (CLUES → molde socio_unidades_medicas)."""

from __future__ import annotations

from typing import Any, Dict

SOURCE_ID = "indicadores_unidades_medicas"
LABEL = "Indicadores · Unidades médicas (CLUES)"
SHORT_LABEL = "Unidades médicas"
PACKAGE_PREFIX = "ind-um"
VISOR_AMIGO_KEYS: list[str] = []
PIPELINE_KIND = "indicator_unidades_medicas"
FAMILY = "indicadores"
TEMPLATE_ID = "socio_unidades_medicas"

# CLAVE DE LA INS ADM (cve_insadm) → columna del molde / catálogo.
# Total = suma de estas 6 (no incluye CIJ, DIFE, SEDENA, etc.).
INS_ADM_TO_COLUMN: Dict[str, str] = {
    "IMSS": "imss",
    "ISSSTE": "issste",
    "SEMAR": "semar",
    "IMB": "imb",
    "SESA": "sesa",
    "SSA": "ssa",
}

MOLD_COLUMNS: tuple[str, ...] = (
    "cve_mun",
    "nom_mun",
    "imss",
    "issste",
    "semar",
    "imb",
    "sesa",
    "ssa",
    "total",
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
        "catalog_url": (
            "http://www.dgis.salud.gob.mx/contenidos/intercambio/clues_gobmx.html"
        ),
        "catalog_fetch_url": (
            "http://www.dgis.salud.gob.mx/contenidos/intercambio/clues_gobmx.html"
        ),
        # Mismo origen/proceso que el watcher espacial CLUES.
        "scrape_mode": "clues",
        "xlsx_url_template": (
            "http://gobi.salud.gob.mx/gobi/catalogos/catalogosmaestros/"
            "ESTABLECIMIENTO_SALUD_{yyyymm}.xlsx"
        ),
        "xlsx_url_fallback": (
            "http://gobi.salud.gob.mx/gobi/catalogos/catalogosmaestros/"
            "ESTABLECIMIENTO_SALUD_202610.xlsx?V=2026.11.11"
        ),
        "cve_ent": "12",
        "slug": "guerrero",
        "user_agent": (
            "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_unidades_medicas; "
            "contacto institucional)"
        ),
        "timeout_seconds": 90,
        "download_timeout_seconds": 7200,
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
            "published_at": None,
        },
        "last_run": None,
        "last_download": None,
        "last_package": None,
        "last_deliver": None,
        "last_pipeline": None,
        "last_schedule_tick": None,
    }
