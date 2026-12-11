"""API Vigilancia INEGI — health público + admin multi-fuente (source_id)."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from auth.deps import require_admin_user
from http_errors import http_error
from inegi_watcher.adapt import inventory_state_zip, package_visor_for_bandeja
from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.deliver import (
    deliver_local_package,
    last_deliver_payload,
    load_deliver_report,
)
from inegi_watcher.package_export import build_package_xlsx
from inegi_watcher.package_progress import (
    last_package_payload,
    read_package_progress,
    write_package_progress,
)
from inegi_watcher.download import (
    delete_staging,
    download_state_zip,
    last_download_payload,
)
from inegi_watcher.pipeline import last_pipeline_payload, run_full_pipeline
from inegi_watcher.profile import load_profile, normalize_profile_update, public_profile_view, save_profile
from inegi_watcher.service import health_payload, run_dry_run, status_payload
from inegi_watcher.sources import list_sources, normalize_source_id, pipeline_kind
from inegi_watcher.worker import run_scheduler_once, scheduler_status

router = APIRouter(tags=["inegi-watcher"])


def _source_dep(
    source_id: Optional[str] = Query(
        default=None,
        description=(
            "Fuente: marco_geoestadistico | colonias_dcah | localidades_ageeml | denue | "
            "agua_saneamiento | residuos_solidos | clues | red_nacional_caminos | "
            "indicadores_* (default: marco)"
        ),
    ),
) -> str:
    return normalize_source_id(source_id)


class ProfileBody(BaseModel):
    enabled: Optional[bool] = None
    source_key: Optional[str] = None
    catalog_url: Optional[str] = None
    catalog_fetch_url: Optional[str] = None
    scrape_mode: Optional[str] = None
    api_resultados_url: Optional[str] = None
    api_tema: Optional[str] = None
    api_titg: Optional[str] = None
    api_enti: Optional[str] = None
    api_page_size: Optional[int] = Field(default=None, ge=10, le=100)
    api_max_pages: Optional[int] = Field(default=None, ge=1, le=10)
    ficha_url_template: Optional[str] = None
    state_zip_url_template: Optional[str] = None
    cve_ent: Optional[str] = None
    slug: Optional[str] = None
    user_agent: Optional[str] = None
    timeout_seconds: Optional[int] = Field(default=None, ge=5, le=120)
    title_include_regex: Optional[str] = None
    upc_regex: Optional[str] = None
    latest_require_title_year_match: Optional[bool] = None
    latest_exclude_regex: Optional[str] = None
    download_timeout_seconds: Optional[int] = Field(default=None, ge=60, le=14400)
    schedule_enabled: Optional[bool] = None
    schedule_mode: Optional[str] = Field(
        default=None, description="calendar | interval"
    )
    schedule_recurrence: Optional[str] = Field(
        default=None,
        description="mensual|semestral|anual|bianual|quinquenal|decenal",
    )
    schedule_anchor_year: Optional[int] = Field(
        default=None,
        ge=1990,
        le=2100,
        description="Año ancla para bianual/quinquenal/decenal (p. ej. 2020)",
    )
    schedule_month: Optional[int] = Field(default=None, ge=1, le=12)
    schedule_day: Optional[int] = Field(default=None, ge=1, le=31)
    schedule_window_days: Optional[int] = Field(default=None, ge=1, le=90)
    schedule_hour_local: Optional[int] = Field(default=None, ge=0, le=23)
    schedule_interval_minutes: Optional[int] = Field(default=None, ge=15, le=10080)
    schedule_poll_minutes_in_window: Optional[int] = Field(default=None, ge=30, le=1440)
    auto_pipeline_on_new: Optional[bool] = None
    cleanup_after_deliver: Optional[bool] = None
    cleanup_include_packages: Optional[bool] = None
    last_known: Optional[Dict[str, Any]] = None
    # AGEEML
    pipeline_kind: Optional[str] = None
    ageeml_fetch_mode: Optional[str] = Field(
        default=None, description="gaia | manual"
    )
    ageeml_fec_cor_url: Optional[str] = None
    ageeml_fec_pub_url: Optional[str] = None
    gaia_base_url: Optional[str] = None
    ageeml_loc_url: Optional[str] = None
    ageeml_export_url: Optional[str] = None
    # DENUE
    denue_edition_hint: Optional[str] = Field(
        default=None, description="Edición DENUE YYYY/MM (p. ej. 2026/11)"
    )


class RunBody(BaseModel):
    force: bool = Field(default=False, description="Ejecutar aunque enabled=false")
    accept_latest: bool = Field(
        default=False,
        description="Tras el scrape, marca el latest canónico como last_known",
    )


class DownloadBody(BaseModel):
    upc: Optional[str] = Field(
        default=None,
        description="UPC a descargar; si omite, usa latest canónico",
    )
    dry_run: bool = Field(
        default=False,
        description="Solo valida URL/tamaño (Range probe), no descarga el ZIP",
    )
    force: bool = Field(
        default=False,
        description="Re-descarga aunque el ZIP ya exista en staging",
    )
    background: bool = Field(
        default=True,
        description="Arranca descarga en hilo y responde al instante (poll GET /download)",
    )


class InventoryBody(BaseModel):
    upc: Optional[str] = Field(
        default=None,
        description="UPC del ZIP en staging; si omite, last_download / latest",
    )
    zip_path: Optional[str] = Field(
        default=None,
        description="Ruta absoluta opcional al ZIP (tests / operadores)",
    )


class DeleteStagingBody(BaseModel):
    upc: Optional[str] = Field(
        default=None,
        description="UPC a borrar; si omite, usa last_download",
    )
    include_packages: bool = Field(
        default=False,
        description="También borrar paquetes bandeja locales de ese UPC/entidad",
    )


class PackageBody(BaseModel):
    upc: Optional[str] = None
    zip_path: Optional[str] = None
    force: bool = Field(
        default=False,
        description="Regenerar paquete aunque ya exista",
    )
    background: bool = Field(
        default=True,
        description="Arranca empaquetado en hilo; poll GET /package (barra de progreso)",
    )


class DeliverBody(BaseModel):
    package_id: Optional[str] = Field(
        default=None,
        description="Id del paquete en staging/packages; si omite, usa last_package",
    )
    package_dir: Optional[str] = Field(
        default=None,
        description="Ruta absoluta opcional a la carpeta del paquete",
    )
    amigo_keys: Optional[list[str]] = Field(
        default=None,
        description="Subconjunto de capas; si omite, aplica todas las del manifest",
    )
    confirm: bool = Field(
        default=False,
        description="Debe ser true para escribir en AMIGO operativo",
    )
    background: bool = Field(
        default=True,
        description="Arranca en hilo y responde al instante (poll GET /deliver)",
    )
    reconcile: bool = Field(
        default=True,
        description="Tras apply: reconcile_all (bootstrap vistas/índices Martin)",
    )


class PipelineBody(BaseModel):
    force_download: bool = False
    force_package: bool = True
    accept_latest: bool = True
    deliver: bool = True
    cleanup: Optional[bool] = Field(
        default=None,
        description="Si omite, usa profile.cleanup_after_deliver",
    )
    only_if_new: bool = Field(
        default=False,
        description="Si true, no baja/aplica cuando no hay novedad vs last_known",
    )
    background: bool = True
    confirm: bool = Field(
        default=False,
        description="Debe ser true para ejecutar el pipe (escribe en AMIGO si deliver)",
    )


@router.get("/api/inegi-watcher/health")
def inegi_watcher_health():
    """Health no crítico para el Resumen de GroSIG Studio (agregado multi-fuente)."""
    try:
        return health_payload()
    except Exception as exc:
        return {
            "ok": False,
            "status": "error",
            "message": str(exc),
            "last_run_at": None,
            "latest_detected": None,
        }


@router.get("/api/inegi-watcher/clues-compare-diag")
def inegi_watcher_clues_compare_diag():
    """Diagnóstico one-shot origen XLSX vs SHP (sin auth; staging local)."""
    try:
        from inegi_watcher.clues_diag_runner import run_safe

        return run_safe()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:800]}


@router.get("/api/admin/inegi-watcher/sources")
def inegi_watcher_sources(_user: Dict[str, Any] = Depends(require_admin_user)):
    return {"ok": True, "sources": list_sources()}


@router.get("/api/admin/inegi-watcher/status")
def inegi_watcher_status(
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            return status_payload()
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_STATUS") from exc


@router.get("/api/admin/inegi-watcher/profile")
def inegi_watcher_get_profile(
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    with source_context(source_id):
        return {"ok": True, "profile": public_profile_view(load_profile(source_id))}


@router.put("/api/admin/inegi-watcher/profile")
def inegi_watcher_put_profile(
    body: ProfileBody,
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    patch = body.model_dump(exclude_unset=True)
    try:
        with source_context(source_id):
            current = load_profile(source_id)
            merged = {**current, **patch, "source_id": source_id}
            saved = save_profile(normalize_profile_update(merged, source_id=source_id), source_id=source_id)
            return {"ok": True, "profile": public_profile_view(saved, source_id=source_id)}
    except Exception as exc:
        raise http_error(400, str(exc), error="INEGI_WATCHER_PROFILE") from exc


@router.post("/api/admin/inegi-watcher/run")
def inegi_watcher_run(
    body: RunBody = RunBody(),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            return run_dry_run(force=bool(body.force), accept_latest=bool(body.accept_latest))
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_RUN") from exc


@router.get("/api/admin/inegi-watcher/download")
def inegi_watcher_download_status(
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            return last_download_payload()
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_DOWNLOAD_STATUS") from exc


@router.post("/api/admin/inegi-watcher/download")
def inegi_watcher_download(
    body: DownloadBody = DownloadBody(),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            if pipeline_kind(source_id) == "clues":
                from inegi_watcher.clues_fetch import download_clues_xlsx

                return download_clues_xlsx(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_unidades_medicas":
                from inegi_watcher.indicator_unidades_medicas_fetch import (
                    download_um_clues_xlsx,
                )

                return download_um_clues_xlsx(force=bool(body.force))
            if pipeline_kind(source_id) == "rnc":
                from inegi_watcher.rnc_fetch import download_rnc_via_generic

                return download_rnc_via_generic(
                    upc=body.upc,
                    dry_run=bool(body.dry_run),
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            if pipeline_kind(source_id) == "indicator_poblacion":
                from inegi_watcher.indicator_poblacion_fetch import download_cpv_pair

                return download_cpv_pair(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_crecimiento":
                from inegi_watcher.indicator_crecimiento_fetch import download_cpv_triple

                return download_cpv_triple(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_participacion_vivh":
                from inegi_watcher.indicator_participacion_vivh_fetch import (
                    download_cpv_vivh_triple,
                )

                return download_cpv_vivh_triple(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_servicios_vivh":
                from inegi_watcher.indicator_servicios_vivh_fetch import (
                    download_cpv_servicios_iter_pair,
                )

                return download_cpv_servicios_iter_pair(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_edad_mediana":
                from inegi_watcher.indicator_edad_mediana_fetch import download_cpv_latest

                return download_cpv_latest(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_nacimientos":
                from inegi_watcher.indicator_nacimientos_fetch import download_enr_latest

                return download_enr_latest(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_defunciones":
                from inegi_watcher.indicator_defunciones_fetch import download_edr_latest

                return download_edr_latest(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_escolaridad":
                from inegi_watcher.indicator_escolaridad_fetch import (
                    download_cpv_escolaridad_pair,
                )

                return download_cpv_escolaridad_pair(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_analfabetismo":
                from inegi_watcher.indicator_analfabetismo_fetch import (
                    download_cpv_analfabetismo_bundle,
                )

                return download_cpv_analfabetismo_bundle(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_poblacion_ocupada":
                from inegi_watcher.indicator_poblacion_ocupada_fetch import (
                    download_cpv_poblacion_ocupada_pair,
                )

                return download_cpv_poblacion_ocupada_pair(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_caracteristicas_economicas":
                from inegi_watcher.indicator_caracteristicas_economicas_fetch import (
                    download_ce_caracteristicas_pair,
                )

                return download_ce_caracteristicas_pair(
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            if pipeline_kind(source_id) == "indicator_unidades_economicas":
                from inegi_watcher.indicator_unidades_economicas_fetch import (
                    download_ue_denue_zip,
                )

                return download_ue_denue_zip(force=bool(body.force))
            if pipeline_kind(source_id) == "indicator_superficie_agricultura":
                from inegi_watcher.indicator_superficie_agricultura_fetch import (
                    download_amca_superficie_xlsx,
                )

                return download_amca_superficie_xlsx(
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            if pipeline_kind(source_id) == "indicator_inversion_publica":
                from inegi_watcher.indicator_inversion_publica_fetch import (
                    download_inversion_publica_xls,
                )

                return download_inversion_publica_xls(
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            if pipeline_kind(source_id) == "indicator_instituciones_admin":
                from inegi_watcher.indicator_instituciones_admin_fetch import (
                    download_instituciones_admin_xlsx,
                )

                return download_instituciones_admin_xlsx(
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            if pipeline_kind(source_id) == "indicator_habitantes_por_policia":
                from inegi_watcher.indicator_habitantes_por_policia_fetch import (
                    download_habitantes_por_policia,
                )

                return download_habitantes_por_policia(
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            if pipeline_kind(source_id) == "iter_localidad":
                from inegi_watcher.iter_localidad_fetch import download_iter_localidades

                return download_iter_localidades(
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            if pipeline_kind(source_id) == "inv_manzana":
                from inegi_watcher.inv_manzana_fetch import download_inv_manzanas

                return download_inv_manzanas(
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            if pipeline_kind(source_id) == "indicator_viviendas_particulares":
                from inegi_watcher.indicator_viviendas_particulares_fetch import (
                    download_viviendas_particulares,
                )

                return download_viviendas_particulares(
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            if pipeline_kind(source_id) == "indicator_pobreza":
                from inegi_watcher.explorador_pobreza_fetch import download_pobreza

                return download_pobreza(
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            if pipeline_kind(source_id) == "resumen_rezago":
                from inegi_watcher.explorador_rezago_fetch import download_rezago

                return download_rezago(
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            if pipeline_kind(source_id) == "resumen_marginacion":
                from inegi_watcher.explorador_marginacion_fetch import (
                    download_marginacion,
                )

                return download_marginacion(
                    force=bool(body.force),
                    background=bool(body.background) if not body.dry_run else False,
                )
            return download_state_zip(
                upc=body.upc,
                dry_run=bool(body.dry_run),
                force=bool(body.force),
                background=bool(body.background) if not body.dry_run else False,
            )
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_DOWNLOAD") from exc


@router.post("/api/admin/inegi-watcher/inventory")
def inegi_watcher_inventory(
    body: InventoryBody = InventoryBody(),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            if pipeline_kind(source_id) == "ageeml":
                from inegi_watcher.ageeml_fetch import latest_tabular_path

                path = latest_tabular_path()
                return {
                    "ok": True,
                    "status": "ageeml_tabular",
                    "message": (
                        "AGEEML no inventaria ZIP Marco. "
                        + (
                            f"Tabular listo: {path.name}"
                            if path
                            else "Sin CSV/DBF en staging; descargue o suba."
                        )
                    ),
                    "tabular_path": str(path) if path else None,
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "denue":
                from inegi_watcher.denue_fetch import latest_denue_zip_path

                path = latest_denue_zip_path()
                return {
                    "ok": True,
                    "status": "denue_zip",
                    "message": (
                        "DENUE: inventario embebido en empaquetado c_denue. "
                        + (
                            f"ZIP listo: {path.name}"
                            if path
                            else "Sin ZIP en staging; descargue o suba el SHP estatal."
                        )
                    ),
                    "zip_path": str(path) if path else None,
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "aps":
                from inegi_watcher.aps_adapt import latest_aps_zip_path

                path = latest_aps_zip_path()
                return {
                    "ok": True,
                    "status": "aps_zip",
                    "message": (
                        "APS: merge 5 SHP → c_agua_sanea en empaquetado. "
                        + (
                            f"ZIP listo: {path.name}"
                            if path
                            else "Sin ZIP en staging; descargue (UPC) o suba el SHP nacional."
                        )
                    ),
                    "zip_path": str(path) if path else None,
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "rsu":
                from inegi_watcher.rsu_adapt import latest_rsu_zip_path

                path = latest_rsu_zip_path()
                return {
                    "ok": True,
                    "status": "rsu_zip",
                    "message": (
                        "RSU: merge 4 SHP → c_residuo_solido en empaquetado. "
                        + (
                            f"ZIP listo: {path.name}"
                            if path
                            else "Sin ZIP en staging; descargue (UPC) o suba el SHP nacional."
                        )
                    ),
                    "zip_path": str(path) if path else None,
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "clues":
                from inegi_watcher.clues_fetch import latest_clues_xlsx_path

                path = latest_clues_xlsx_path()
                return {
                    "ok": True,
                    "status": "clues_xlsx",
                    "message": (
                        "CLUES: XLSX → filtro cve_ent + sin BAJA → c_clues. "
                        + (
                            f"XLSX listo: {path.name}"
                            if path
                            else "Sin XLSX en staging; descargue o suba el catálogo DGIS."
                        )
                    ),
                    "xlsx_path": str(path) if path else None,
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "rnc":
                from inegi_watcher.rnc_fetch import latest_rnc_artifact_path

                path = latest_rnc_artifact_path()
                return {
                    "ok": True,
                    "status": "rnc_artifact",
                    "message": (
                        "RNC: red_vial → clip PostGIS geo.c_mun → c_rnc. "
                        + (
                            f"Artefacto listo: {path.name}"
                            if path
                            else "Sin GPKG/ZIP en staging; descargue o suba la RNC nacional."
                        )
                    ),
                    "path": str(path) if path else None,
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_poblacion":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Población: sin inventario SHP. "
                        "Descargue CPV latest+prev y arme el molde."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_crecimiento":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Crecimiento: sin inventario SHP. "
                        "Descargue CPV latest+prev+prev_prev y arme el molde."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_participacion_vivh":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Participación vivh: sin inventario SHP. "
                        "Descargue CPV latest+prev+prev_prev (vivienda) y arme el molde."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_servicios_vivh":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Servicios vivh: sin inventario SHP. "
                        "Descargue ITER entidad+00 y arme el molde."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_edad_mediana":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Edad mediana: sin inventario SHP. "
                        "Descargue CPV latest (hoja 04) y arme el molde."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_nacimientos":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Nacimientos: sin inventario SHP. "
                        "Descargue microdatos ENR (DBF) y arme moldes municipal+nacional."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_instituciones_admin":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Instituciones administración pública: sin inventario SHP. "
                        "Descargue el tabulado CNGMD y arme molde gov_instituciones_admin_publica."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_habitantes_por_policia":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Habitantes por policía: sin inventario SHP. "
                        "Descargue Recursos humanos y arme molde gov_habitantes_por_policia."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "iter_localidad":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "ITER por localidad: sin inventario SHP. "
                        "Descargue el XLSX y arme el paquete de geo.iter."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "inv_manzana":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "INV manzanas: el empaquetado arma c_inv.zip directo. "
                        "Descargue el shape de la pestaña INV."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_viviendas_particulares":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Viviendas particulares: sin inventario SHP. "
                        "Descargue el ITER de la entidad y arme el molde de Inicio."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_pobreza":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Población en pobreza: sin inventario SHP. "
                        "Descargue el CSV completo y arme el molde de Inicio."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "resumen_rezago":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Rezago social: sin inventario SHP. "
                        "Descargue el CSV IRS 2020 y arme el molde de Inicio."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "resumen_marginacion":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Marginación: sin inventario SHP. "
                        "Descargue la base municipal CONAPO (IMM) y arme el molde de Inicio."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_defunciones":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Defunciones: sin inventario SHP. "
                        "Descargue microdatos EDR (DBF) y arme moldes municipal+nacional."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_unidades_medicas":
                from inegi_watcher.indicator_unidades_medicas_fetch import (
                    latest_um_clues_xlsx_path,
                )

                path = latest_um_clues_xlsx_path()
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Unidades médicas: XLSX CLUES → conteo INS ADM "
                        "(IMSS…SSA) → molde socio_unidades_medicas. "
                        + (
                            f"XLSX listo: {path.name}"
                            if path
                            else "Sin XLSX en staging; descargue el catálogo DGIS."
                        )
                    ),
                    "xlsx_path": str(path) if path else None,
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_escolaridad":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Escolaridad: sin inventario SHP. "
                        "Descargue tabulado Educación (EUM hoja 14) + ITER entidad "
                        "y arme moldes municipal+nacional."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_analfabetismo":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Analfabetismo: sin inventario SHP. "
                        "Descargue Educación entidad+EUM (hoja 04) + prev alfabetismo "
                        "estatal y arme moldes municipal+nacional."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_poblacion_ocupada":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Población ocupada: sin inventario SHP. "
                        "Descargue Características económicas entidad+EUM (hoja 04) "
                        "y arme moldes municipal+nacional."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_caracteristicas_economicas":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Características económicas: sin inventario SHP. "
                        "Descargue ZIPs CE datos abiertos (entidad + nacional) "
                        "y arme molde eco_caracteristicas_economicas."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_unidades_economicas":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Unidades económicas: sin inventario SHP. "
                        "Reutilice ZIP/capa DENUE y arme molde eco_unidades_economicas."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_superficie_agricultura":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Superficie con agricultura: sin inventario SHP. "
                        "Descargue AMCA cuadro 07 y arme molde eco_superficie_agricultura."
                    ),
                    "source_id": source_id,
                }
            if pipeline_kind(source_id) == "indicator_inversion_publica":
                return {
                    "ok": True,
                    "status": "skipped_indicator",
                    "message": (
                        "Indicador Inversión pública: sin inventario SHP. "
                        "Descargue el cuadro 24.10 de la entidad activa y arme "
                        "molde gov_inversion_publica."
                    ),
                    "source_id": source_id,
                }
            return inventory_state_zip(upc=body.upc, zip_path=body.zip_path)
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_INVENTORY") from exc


@router.post("/api/admin/inegi-watcher/ageeml/upload")
async def inegi_watcher_ageeml_upload(
    file: UploadFile = File(...),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Subida manual CSV UTF-8 o DBF → staging AGEEML (fallback si GAIA falla)."""
    sid = normalize_source_id(source_id or "localidades_ageeml")
    if pipeline_kind(sid) != "ageeml":
        # Forzar contexto AGEEML si el query apunta a otra fuente por error
        sid = "localidades_ageeml"
    try:
        content = await file.read()
        with source_context(sid):
            from inegi_watcher.ageeml_fetch import save_uploaded_tabular

            return save_uploaded_tabular(
                filename=file.filename or "upload.csv",
                content=content,
            )
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_AGEEML_UPLOAD") from exc


@router.post("/api/admin/inegi-watcher/denue/upload")
async def inegi_watcher_denue_upload(
    file: UploadFile = File(...),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Subida manual ZIP SHP DENUE estatal (fallback Descarga masiva)."""
    sid = normalize_source_id(source_id or "denue")
    if pipeline_kind(sid) != "denue":
        sid = "denue"
    try:
        content = await file.read()
        with source_context(sid):
            from inegi_watcher.denue_fetch import save_uploaded_denue_zip

            return save_uploaded_denue_zip(
                filename=file.filename or "denue_upload.zip",
                data=content,
            )
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_DENUE_UPLOAD") from exc


@router.post("/api/admin/inegi-watcher/aps/upload")
async def inegi_watcher_aps_upload(
    file: UploadFile = File(...),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Subida manual ZIP APS nacional (fallback ficha biblioteca)."""
    sid = normalize_source_id(source_id or "agua_saneamiento")
    if pipeline_kind(sid) != "aps":
        sid = "agua_saneamiento"
    try:
        content = await file.read()
        with source_context(sid):
            from inegi_watcher.aps_fetch import save_uploaded_aps_zip

            return save_uploaded_aps_zip(
                filename=file.filename or "aps_upload.zip",
                data=content,
            )
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_APS_UPLOAD") from exc


@router.post("/api/admin/inegi-watcher/rsu/upload")
async def inegi_watcher_rsu_upload(
    file: UploadFile = File(...),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Subida manual ZIP RSU nacional (fallback ficha biblioteca)."""
    sid = normalize_source_id(source_id or "residuos_solidos")
    if pipeline_kind(sid) != "rsu":
        sid = "residuos_solidos"
    try:
        content = await file.read()
        with source_context(sid):
            from inegi_watcher.rsu_fetch import save_uploaded_rsu_zip

            return save_uploaded_rsu_zip(
                filename=file.filename or "rsu_upload.zip",
                data=content,
            )
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_RSU_UPLOAD") from exc


@router.post("/api/admin/inegi-watcher/clues/upload")
async def inegi_watcher_clues_upload(
    file: UploadFile = File(...),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Subida manual XLSX CLUES (fallback si gobi/DGIS falla)."""
    sid = normalize_source_id(source_id or "clues")
    if pipeline_kind(sid) != "clues":
        sid = "clues"
    try:
        content = await file.read()
        with source_context(sid):
            from inegi_watcher.clues_fetch import save_uploaded_clues_xlsx

            return save_uploaded_clues_xlsx(
                filename=file.filename or "clues_upload.xlsx",
                data=content,
            )
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_CLUES_UPLOAD") from exc


@router.post("/api/admin/inegi-watcher/servicios-vivh/upload")
async def inegi_watcher_servicios_vivh_upload(
    file: UploadFile = File(...),
    service: str = Query(..., description="energia|agua|drenaje"),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Fallback opcional: CSV/TSV OLAP. El flujo normal descarga ITER automático."""
    sid = normalize_source_id(source_id or "indicadores_servicios_vivh")
    if pipeline_kind(sid) != "indicator_servicios_vivh":
        sid = "indicadores_servicios_vivh"
    try:
        content = await file.read()
        with source_context(sid):
            from inegi_watcher.indicator_servicios_vivh_fetch import (
                save_uploaded_servicios_csv,
            )

            return save_uploaded_servicios_csv(
                service=service,
                filename=file.filename or f"{service}.csv",
                content=content,
            )
    except ValueError as exc:
        raise http_error(400, str(exc), error="INEGI_WATCHER_SERVICIOS_UPLOAD") from exc
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_SERVICIOS_UPLOAD") from exc


@router.post("/api/admin/inegi-watcher/rnc/upload")
async def inegi_watcher_rnc_upload(
    file: UploadFile = File(...),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Subida manual GPKG/ZIP RNC nacional (capa red_vial)."""
    sid = normalize_source_id(source_id or "red_nacional_caminos")
    if pipeline_kind(sid) != "rnc":
        sid = "red_nacional_caminos"
    try:
        content = await file.read()
        with source_context(sid):
            from inegi_watcher.rnc_fetch import save_uploaded_rnc_artifact

            return save_uploaded_rnc_artifact(
                filename=file.filename or "rnc_upload.gpkg",
                data=content,
            )
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_RNC_UPLOAD") from exc


@router.post("/api/admin/inegi-watcher/staging/delete")
def inegi_watcher_delete_staging(
    body: DeleteStagingBody = DeleteStagingBody(),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            return delete_staging(
                upc=body.upc, include_packages=bool(body.include_packages)
            )
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_STAGING_DELETE") from exc


def _dispatch_package(body: PackageBody) -> Dict[str, Any]:
    """Ejecuta el empaquetado de la fuente activa (síncrono)."""
    sid = get_source_id()
    kind = pipeline_kind(sid)
    if kind == "ageeml":
        from inegi_watcher.ageeml_adapt import package_ageeml_loc_punto

        return package_ageeml_loc_punto(
            tabular_path=body.zip_path,
            force=bool(body.force),
        )
    if kind == "denue":
        from inegi_watcher.denue_adapt import package_denue_c_denue

        return package_denue_c_denue(
            zip_path=body.zip_path,
            force=bool(body.force),
        )
    if kind == "aps":
        from inegi_watcher.aps_adapt import package_aps_c_agua_sanea

        return package_aps_c_agua_sanea(
            zip_path=body.zip_path,
            force=bool(body.force),
        )
    if kind == "rsu":
        from inegi_watcher.rsu_adapt import package_rsu_c_residuo_solido

        return package_rsu_c_residuo_solido(
            zip_path=body.zip_path,
            force=bool(body.force),
        )
    if kind == "clues":
        from inegi_watcher.clues_adapt import package_clues_c_clues

        return package_clues_c_clues(
            xlsx_path=body.zip_path,
            force=bool(body.force),
        )
    if kind == "rnc":
        from inegi_watcher.rnc_adapt import package_rnc_c_rnc

        return package_rnc_c_rnc(
            zip_path=body.zip_path,
            force=bool(body.force),
        )
    if kind == "indicator_poblacion":
        from inegi_watcher.indicator_poblacion_adapt import package_indicator_poblacion

        return package_indicator_poblacion(force=bool(body.force))
    if kind == "indicator_crecimiento":
        from inegi_watcher.indicator_crecimiento_adapt import (
            package_indicator_crecimiento,
        )

        return package_indicator_crecimiento(force=bool(body.force))
    if kind == "indicator_participacion_vivh":
        from inegi_watcher.indicator_participacion_vivh_adapt import (
            package_indicator_participacion_vivh,
        )

        return package_indicator_participacion_vivh(force=bool(body.force))
    if kind == "indicator_servicios_vivh":
        from inegi_watcher.indicator_servicios_vivh_adapt import (
            package_indicator_servicios_vivh,
        )

        return package_indicator_servicios_vivh(force=bool(body.force))
    if kind == "indicator_edad_mediana":
        from inegi_watcher.indicator_edad_mediana_adapt import (
            package_indicator_edad_mediana,
        )

        return package_indicator_edad_mediana(force=bool(body.force))
    if kind == "indicator_nacimientos":
        from inegi_watcher.indicator_nacimientos_adapt import (
            package_indicator_nacimientos,
        )

        return package_indicator_nacimientos(force=bool(body.force))
    if kind == "indicator_defunciones":
        from inegi_watcher.indicator_defunciones_adapt import (
            package_indicator_defunciones,
        )

        return package_indicator_defunciones(force=bool(body.force))
    if kind == "indicator_unidades_medicas":
        from inegi_watcher.indicator_unidades_medicas_adapt import (
            package_indicator_unidades_medicas,
        )

        return package_indicator_unidades_medicas(force=bool(body.force))
    if kind == "indicator_escolaridad":
        from inegi_watcher.indicator_escolaridad_adapt import (
            package_indicator_escolaridad,
        )

        return package_indicator_escolaridad(force=bool(body.force))
    if kind == "indicator_analfabetismo":
        from inegi_watcher.indicator_analfabetismo_adapt import (
            package_indicator_analfabetismo,
        )

        return package_indicator_analfabetismo(force=bool(body.force))
    if kind == "indicator_poblacion_ocupada":
        from inegi_watcher.indicator_poblacion_ocupada_adapt import (
            package_indicator_poblacion_ocupada,
        )

        return package_indicator_poblacion_ocupada(force=bool(body.force))
    if kind == "indicator_caracteristicas_economicas":
        from inegi_watcher.indicator_caracteristicas_economicas_adapt import (
            package_indicator_caracteristicas_economicas,
        )

        return package_indicator_caracteristicas_economicas(force=bool(body.force))
    if kind == "indicator_unidades_economicas":
        from inegi_watcher.indicator_unidades_economicas_adapt import (
            package_indicator_unidades_economicas,
        )

        return package_indicator_unidades_economicas(force=bool(body.force))
    if kind == "indicator_superficie_agricultura":
        from inegi_watcher.indicator_superficie_agricultura_adapt import (
            package_indicator_superficie_agricultura,
        )

        return package_indicator_superficie_agricultura(force=bool(body.force))
    if kind == "indicator_inversion_publica":
        from inegi_watcher.indicator_inversion_publica_adapt import (
            package_indicator_inversion_publica,
        )

        return package_indicator_inversion_publica(force=bool(body.force))
    if kind == "indicator_instituciones_admin":
        from inegi_watcher.indicator_instituciones_admin_adapt import (
            package_indicator_instituciones_admin,
        )

        return package_indicator_instituciones_admin(force=bool(body.force))
    if kind == "indicator_habitantes_por_policia":
        from inegi_watcher.indicator_habitantes_por_policia_adapt import (
            package_indicator_habitantes_por_policia,
        )

        return package_indicator_habitantes_por_policia(force=bool(body.force))
    if kind == "iter_localidad":
        from inegi_watcher.iter_localidad_adapt import package_iter_localidades

        return package_iter_localidades(force=bool(body.force))
    if kind == "inv_manzana":
        from inegi_watcher.inv_manzana_adapt import package_inv_manzanas

        return package_inv_manzanas(force=bool(body.force))
    if kind == "indicator_viviendas_particulares":
        from inegi_watcher.indicator_viviendas_particulares_adapt import (
            package_indicator_viviendas_particulares,
        )

        return package_indicator_viviendas_particulares(force=bool(body.force))
    if kind == "indicator_pobreza":
        from inegi_watcher.explorador_pobreza_adapt import package_explorador_pobreza

        return package_explorador_pobreza(force=bool(body.force))
    if kind == "resumen_rezago":
        from inegi_watcher.explorador_rezago_adapt import package_explorador_rezago

        return package_explorador_rezago(force=bool(body.force))
    if kind == "resumen_marginacion":
        from inegi_watcher.explorador_marginacion_adapt import (
            package_explorador_marginacion,
        )

        return package_explorador_marginacion(force=bool(body.force))
    return package_visor_for_bandeja(
        upc=body.upc, zip_path=body.zip_path, force=bool(body.force)
    )


@router.get("/api/admin/inegi-watcher/package")
def inegi_watcher_package_status(
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            return last_package_payload()
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_PACKAGE_STATUS") from exc


@router.post("/api/admin/inegi-watcher/package")
def inegi_watcher_package(
    body: PackageBody = PackageBody(),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            if not body.background:
                result = _dispatch_package(body)
                if isinstance(result, dict) and "progress" not in result:
                    result = {**result, "progress": read_package_progress()}
                return result

            sid = source_id
            from inegi_watcher.package_progress import try_begin_packaging

            began = try_begin_packaging(
                source_id=sid, message="Empaquetado iniciado…"
            )
            if not began.get("ok"):
                return began

            def _worker() -> None:
                with source_context(sid):
                    try:
                        result = _dispatch_package(body)
                        if not isinstance(result, dict):
                            return
                        st = str(result.get("status") or "")
                        if result.get("ok") and st in (
                            "packaged",
                            "already_packaged",
                            "package_already_present",
                        ):
                            write_package_progress(
                                {
                                    "status": st if st != "package_already_present" else "already_packaged",
                                    "phase": "done",
                                    "percent": 100,
                                    "progress": 100,
                                    "message": result.get("message") or "Paquete listo",
                                    "label": result.get("message") or "Paquete listo",
                                    "package_id": result.get("package_id"),
                                    "source_id": sid,
                                    "result_ok": True,
                                }
                            )
                        elif not result.get("ok"):
                            write_package_progress(
                                {
                                    "status": "error",
                                    "phase": "error",
                                    "percent": 100,
                                    "progress": 100,
                                    "message": result.get("message") or st or "Error al empaquetar",
                                    "label": result.get("message") or "Error al empaquetar",
                                    "error_type": result.get("error_type"),
                                    "source_id": sid,
                                    "result_ok": False,
                                }
                            )
                    except Exception as exc:  # noqa: BLE001
                        write_package_progress(
                            {
                                "status": "error",
                                "phase": "error",
                                "percent": 100,
                                "progress": 100,
                                "message": f"{type(exc).__name__}: {exc}"[:800],
                                "label": f"Error: {exc}"[:400],
                                "source_id": sid,
                                "result_ok": False,
                            }
                        )

            from inegi_watcher.context import context_thread

            context_thread(
                _worker, name=f"inegi-watcher-package-{sid}", daemon=True
            ).start()
            return began
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_PACKAGE") from exc


@router.get("/api/admin/inegi-watcher/package/xlsx")
def inegi_watcher_package_xlsx(
    package_id: Optional[str] = Query(
        default=None,
        description="Id del paquete; si omite, usa last_package del perfil",
    ),
    force: bool = Query(
        default=False,
        description="Regenerar XLSX aunque exista caché en staging/exports",
    ),
    mold: str = Query(
        default="municipal",
        description="Indicadores ENR: municipal|nacional (cuál molde XLSX descargar)",
    ),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Descarga atributos del paquete empaquetado como XLSX (solo lectura; no altera ZIPs).

    Fuera del pipe «Correr todo». Una hoja por amigo_key.
    """
    try:
        with source_context(source_id):
            meta = build_package_xlsx(
                package_id=package_id, force=bool(force), mold=mold
            )
            path = Path(str(meta["xlsx_path"]))
            if not path.is_file():
                raise ValueError(f"EXPORT_XLSX_MISSING:{path}")
            download_name = str(meta.get("source_mold") or "").strip() or path.name
            return FileResponse(
                path,
                media_type=(
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                ),
                filename=download_name,
            )
    except ValueError as exc:
        msg = str(exc)
        code = 404 if any(
            t in msg
            for t in (
                "NOT_FOUND",
                "MISSING_PACKAGE",
                "MANIFEST_MISSING",
                "PACKAGE_ZIP_MISSING",
                "SHP_MISSING",
            )
        ) else 400
        raise http_error(
            code, msg, error=msg.split(":", 1)[0] if msg else "PACKAGE_XLSX_ERROR"
        ) from exc
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_PACKAGE_XLSX") from exc


@router.post("/api/admin/inegi-watcher/package/xlsx")
def inegi_watcher_package_xlsx_build(
    package_id: Optional[str] = Query(default=None),
    force: bool = Query(default=False),
    mold: str = Query(default="municipal"),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Genera/regenera el XLSX sin descargarlo (JSON de metadatos)."""
    try:
        with source_context(source_id):
            return build_package_xlsx(
                package_id=package_id, force=bool(force), mold=mold
            )
    except ValueError as exc:
        msg = str(exc)
        code = 404 if "NOT_FOUND" in msg or "MISSING_PACKAGE" in msg else 400
        raise http_error(
            code, msg, error=msg.split(":", 1)[0] if msg else "PACKAGE_XLSX_ERROR"
        ) from exc
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_PACKAGE_XLSX") from exc


@router.get("/api/admin/inegi-watcher/deliver")
def inegi_watcher_deliver_status(
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            return last_deliver_payload()
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_DELIVER_STATUS") from exc


@router.get("/api/admin/inegi-watcher/deliver/report")
def inegi_watcher_deliver_report(
    package_id: Optional[str] = None,
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            payload = last_deliver_payload()
            report = load_deliver_report(package_id) if package_id else payload.get("last_deliver")
            if not report:
                raise http_error(
                    404,
                    "No hay resumen de entrega guardado aún.",
                    error="DELIVER_REPORT_NOT_FOUND",
                )
            return {
                "ok": True,
                "source_id": source_id,
                "report": report,
                "report_path": (report.get("report_path") if isinstance(report, dict) else None)
                or payload.get("report_path"),
                "deliver_in_progress": payload.get("deliver_in_progress"),
            }
    except HTTPException:
        raise
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_DELIVER_REPORT") from exc


@router.post("/api/admin/inegi-watcher/deliver")
def inegi_watcher_deliver(
    body: DeliverBody = DeliverBody(),
    source_id: str = Depends(_source_dep),
    user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            if pipeline_kind(source_id) == "indicator_poblacion":
                from inegi_watcher.indicator_poblacion_deliver import (
                    deliver_indicator_poblacion,
                )

                return deliver_indicator_poblacion(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_crecimiento":
                from inegi_watcher.indicator_crecimiento_deliver import (
                    deliver_indicator_crecimiento,
                )

                return deliver_indicator_crecimiento(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_participacion_vivh":
                from inegi_watcher.indicator_participacion_vivh_deliver import (
                    deliver_indicator_participacion_vivh,
                )

                return deliver_indicator_participacion_vivh(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_servicios_vivh":
                from inegi_watcher.indicator_servicios_vivh_deliver import (
                    deliver_indicator_servicios_vivh,
                )

                return deliver_indicator_servicios_vivh(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_edad_mediana":
                from inegi_watcher.indicator_edad_mediana_deliver import (
                    deliver_indicator_edad_mediana,
                )

                return deliver_indicator_edad_mediana(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_nacimientos":
                from inegi_watcher.indicator_nacimientos_deliver import (
                    deliver_indicator_nacimientos,
                )

                return deliver_indicator_nacimientos(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_unidades_medicas":
                from inegi_watcher.indicator_unidades_medicas_deliver import (
                    deliver_indicator_unidades_medicas,
                )

                return deliver_indicator_unidades_medicas(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_escolaridad":
                from inegi_watcher.indicator_escolaridad_deliver import (
                    deliver_indicator_escolaridad,
                )

                return deliver_indicator_escolaridad(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_analfabetismo":
                from inegi_watcher.indicator_analfabetismo_deliver import (
                    deliver_indicator_analfabetismo,
                )

                return deliver_indicator_analfabetismo(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_poblacion_ocupada":
                from inegi_watcher.indicator_poblacion_ocupada_deliver import (
                    deliver_indicator_poblacion_ocupada,
                )

                return deliver_indicator_poblacion_ocupada(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_caracteristicas_economicas":
                from inegi_watcher.indicator_caracteristicas_economicas_deliver import (
                    deliver_indicator_caracteristicas_economicas,
                )

                return deliver_indicator_caracteristicas_economicas(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_unidades_economicas":
                from inegi_watcher.indicator_unidades_economicas_deliver import (
                    deliver_indicator_unidades_economicas,
                )

                return deliver_indicator_unidades_economicas(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_superficie_agricultura":
                from inegi_watcher.indicator_superficie_agricultura_deliver import (
                    deliver_indicator_superficie_agricultura,
                )

                return deliver_indicator_superficie_agricultura(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_inversion_publica":
                from inegi_watcher.indicator_inversion_publica_deliver import (
                    deliver_indicator_inversion_publica,
                )

                return deliver_indicator_inversion_publica(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_instituciones_admin":
                from inegi_watcher.indicator_instituciones_admin_deliver import (
                    deliver_indicator_instituciones_admin,
                )

                return deliver_indicator_instituciones_admin(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_habitantes_por_policia":
                from inegi_watcher.indicator_habitantes_por_policia_deliver import (
                    deliver_indicator_habitantes_por_policia,
                )

                return deliver_indicator_habitantes_por_policia(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_viviendas_particulares":
                from inegi_watcher.indicator_viviendas_particulares_deliver import (
                    deliver_indicator_viviendas_particulares,
                )

                return deliver_indicator_viviendas_particulares(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_pobreza":
                from inegi_watcher.explorador_pobreza_deliver import (
                    deliver_explorador_pobreza,
                )

                return deliver_explorador_pobreza(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "resumen_rezago":
                from inegi_watcher.explorador_rezago_deliver import (
                    deliver_explorador_rezago,
                )

                return deliver_explorador_rezago(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "resumen_marginacion":
                from inegi_watcher.explorador_marginacion_deliver import (
                    deliver_explorador_marginacion,
                )

                return deliver_explorador_marginacion(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "iter_localidad":
                from inegi_watcher.iter_localidad_deliver import deliver_iter_localidades

                return deliver_iter_localidades(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            if pipeline_kind(source_id) == "indicator_defunciones":
                from inegi_watcher.indicator_defunciones_deliver import (
                    deliver_indicator_defunciones,
                )

                return deliver_indicator_defunciones(
                    package_id=body.package_id,
                    confirm=bool(body.confirm),
                    cleanup=False,
                    user=user,
                )
            return deliver_local_package(
                package_id=body.package_id,
                package_dir=body.package_dir,
                amigo_keys=body.amigo_keys,
                confirm=bool(body.confirm),
                background=bool(body.background),
                reconcile=bool(body.reconcile),
                user=user,
            )
    except ValueError as exc:
        msg = str(exc)
        code = 400
        if "NOT_FOUND" in msg or "MISSING_PACKAGE" in msg:
            code = 404
        raise http_error(code, msg, error=msg.split(":", 1)[0] if msg else "DELIVER_ERROR") from exc
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_DELIVER") from exc


class RunAllBody(BaseModel):
    confirm: bool = False
    only_if_new: bool = True
    source_ids: Optional[List[str]] = None


@router.get("/api/admin/inegi-watcher/run-all")
def inegi_watcher_run_all_status(
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    from inegi_watcher.run_all import run_all_status

    return run_all_status()


@router.post("/api/admin/inegi-watcher/run-all")
def inegi_watcher_run_all(
    body: RunAllBody = RunAllBody(),
    user: Dict[str, Any] = Depends(require_admin_user),
):
    """Pipe completo de todas las fuentes habilitadas de la instancia de la sesión."""
    if not body.confirm:
        raise http_error(
            400,
            "CONFIRM_REQUIRED: pase confirm=true para correr todas las fuentes",
            error="CONFIRM_REQUIRED",
        )
    from inegi_watcher.run_all import start_run_all

    try:
        return start_run_all(
            user=user, source_ids=body.source_ids, only_if_new=bool(body.only_if_new)
        )
    except ValueError as exc:
        raise http_error(400, str(exc), error="INEGI_WATCHER_RUN_ALL") from exc
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_RUN_ALL") from exc


@router.get("/api/admin/inegi-watcher/pipeline")
def inegi_watcher_pipeline_status(
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            return last_pipeline_payload()
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_PIPELINE_STATUS") from exc


@router.post("/api/admin/inegi-watcher/pipeline")
def inegi_watcher_pipeline(
    body: PipelineBody = PipelineBody(),
    source_id: str = Depends(_source_dep),
    user: Dict[str, Any] = Depends(require_admin_user),
):
    if not body.confirm:
        raise http_error(
            400,
            "CONFIRM_REQUIRED: pase confirm=true para ejecutar el pipe completo",
            error="CONFIRM_REQUIRED",
        )
    try:
        with source_context(source_id):
            return run_full_pipeline(
                force_download=bool(body.force_download),
                force_package=bool(body.force_package),
                accept_latest=bool(body.accept_latest),
                deliver=bool(body.deliver),
                cleanup=body.cleanup,
                only_if_new=bool(body.only_if_new),
                background=bool(body.background),
                user=user,
                trigger="manual",
            )
    except ValueError as exc:
        raise http_error(400, str(exc), error="PIPELINE_ERROR") from exc
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_PIPELINE") from exc


@router.get("/api/admin/inegi-watcher/runs")
def inegi_watcher_runs_list(
    limit: int = Query(default=20, ge=1, le=40),
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Historial reciente de corridas (pipe / up_to_date / error) de la fuente."""
    try:
        with source_context(source_id):
            from inegi_watcher.run_history import list_runs

            return list_runs(source_id=source_id, limit=limit)
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_RUNS") from exc


@router.get("/api/admin/inegi-watcher/runs/{run_id}")
def inegi_watcher_runs_get(
    run_id: str,
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        with source_context(source_id):
            from inegi_watcher.run_history import get_run

            run = get_run(run_id, source_id=source_id)
            if not run:
                raise http_error(
                    404, f"Run no encontrado: {run_id}", error="RUN_NOT_FOUND"
                )
            return {"ok": True, "source_id": source_id, "run": run}
    except HTTPException:
        raise
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_RUN") from exc


@router.get("/api/admin/inegi-watcher/schedule")
def inegi_watcher_schedule_status(
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    with source_context(source_id):
        return {"ok": True, **scheduler_status()}


@router.post("/api/admin/inegi-watcher/schedule/tick")
def inegi_watcher_schedule_tick(
    source_id: str = Depends(_source_dep),
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        return run_scheduler_once(source_id)
    except Exception as exc:
        raise http_error(500, str(exc), error="INEGI_WATCHER_SCHEDULE_TICK") from exc
