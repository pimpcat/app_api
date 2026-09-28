"""API pública AMIGO Etapa 1 — territorio e instancias (sin secretos)."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from amigo.connection_manager import AmigoConnectionError, get_connection_manager
from amigo.core_repository import CoreRepository
from amigo.settings import get_amigo_settings
from amigo.territory_resolver import TerritoryNotFoundError, TerritoryResolver
from auth.deps import require_admin_user

router = APIRouter(tags=["amigo"])


def _http_amigo_error(exc: Exception) -> HTTPException:
    if isinstance(exc, TerritoryNotFoundError):
        return HTTPException(
            status_code=404,
            detail={"ok": False, "error": "TERRITORY_NOT_FOUND", "message": str(exc)},
        )
    if isinstance(exc, AmigoConnectionError):
        return HTTPException(
            status_code=503,
            detail={"ok": False, "error": "AMIGO_CONNECTION", "message": str(exc)},
        )
    return HTTPException(
        status_code=500,
        detail={"ok": False, "error": "AMIGO_INTERNAL", "message": str(exc)[:240]},
    )


@router.get("/api/amigo/config")
def amigo_config() -> dict[str, Any]:
    """
    Bootstrap público del explorador (sin secretos ni DSN).

    Front: deployment_mode, default_ent, capas Martin de marco.
    """
    settings = get_amigo_settings()
    mode = settings.get("deployment_mode") or "estatal"
    default_ent = (settings.get("default_ent") or "").strip()
    payload: dict[str, Any] = {
        "ok": True,
        "deployment_mode": mode,
        "default_ent": default_ent,
        "configured": bool(settings.get("configured")),
        "martin_marco": {
            "entidad": "amigo_c_ent",
            "municipios": "amigo_c_mun",
        },
        "basemap_mbtiles": "mexico",
    }
    try:
        from amigo.martin.instances import martin_source_prefix_by_ent

        payload["martin_source_prefix_by_ent"] = martin_source_prefix_by_ent()
    except Exception:
        payload["martin_source_prefix_by_ent"] = {}
    try:
        from amigo.catalog_package import resolve_package

        if default_ent:
            pkg = resolve_package(cve_ent=default_ent)
            payload["catalog_package"] = pkg.public_dict()
        else:
            payload["catalog_package"] = {
                "ok": True,
                "deferred": True,
                "message": "Sin AMIGO_DEFAULT_ENT; elija cve_ent",
            }
    except Exception as exc:
        payload["catalog_package"] = {"ok": False, "error": str(exc)[:200]}
    return payload


@router.get("/api/amigo/health")
def amigo_health() -> dict[str, Any]:
    """Ping CORE + mapa de connection_keys (sin DSN)."""
    settings = get_amigo_settings()
    payload: dict[str, Any] = {
        "ok": False,
        "service": "amigo",
        "stage": 1,
        "configured": bool(settings.get("configured")),
        "deployment_mode": settings.get("deployment_mode"),
        "default_ent": settings.get("default_ent"),
        "indicators_data_source": settings.get("indicators_data_source"),
        "data_refresh_amigo_write": settings.get("data_refresh_amigo_write"),
        "core_database": settings.get("core_database_name"),
        "connection_keys": sorted((settings.get("connection_map") or {}).keys()),
        "martin_marco": {
            "entidad": "amigo_c_ent",
            "municipios": "amigo_c_mun",
        },
    }
    try:
        from config import database_name_from_url, get_settings as get_api_settings

        api_s = get_api_settings()
        payload["geo"] = {
            "schema": api_s.get("geo_schema"),
            "database": database_name_from_url(api_s.get("geo_database_url") or ""),
        }
    except Exception:
        pass
    if not settings.get("configured"):
        payload["error"] = "AMIGO no configurado (revise AMIGO_CORE_DATABASE_URL / AMIGO_CONN_*)"
        return payload
    try:
        core = CoreRepository()
        payload["core"] = core.ping()
        # Smoke: solo si hay AMIGO_DEFAULT_ENT (estatal o seed nacional).
        smoke_ent = (settings.get("default_ent") or "").strip()
        if smoke_ent:
            resolver = TerritoryResolver()
            ctx = resolver.resolve(smoke_ent, None)
            payload["resolve_default"] = ctx.public_dict()
            mgr = get_connection_manager()
            if ctx.connection_key:
                with mgr.instance_connection(ctx.connection_key) as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT current_database() AS db")
                        payload["instance"] = {
                            "ok": True,
                            "database": (cur.fetchone() or {}).get("db"),
                            "connection_key": ctx.connection_key,
                        }
            try:
                from amigo.catalog_package import resolve_package

                payload["catalog_package"] = resolve_package(
                    connection_key=ctx.connection_key,
                    cve_ent=smoke_ent,
                ).public_dict()
            except Exception as pkg_exc:
                payload["catalog_package_error"] = str(pkg_exc)[:200]
        else:
            payload["resolve_default"] = {
                "deferred": True,
                "message": "Sin AMIGO_DEFAULT_ENT (modo nacional sin seed)",
            }
        payload["ok"] = True
    except Exception as exc:
        payload["ok"] = False
        payload["error"] = str(exc)[:320]
    return payload


@router.get("/api/entidades")
@router.get("/api/amigo/entidades")
def list_entidades() -> dict[str, Any]:
    """Catálogo nacional de entidades (CORE.geo.c_ent)."""
    try:
        rows = CoreRepository().list_entities()
        return {"ok": True, "count": len(rows), "rows": rows, "source": "AMIGO-00-CORE"}
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


@router.get("/api/amigo/municipios")
def list_municipios_amigo(
    cve_ent: str = Query(..., min_length=1, max_length=2, description="Clave entidad INEGI"),
) -> dict[str, Any]:
    """
    Municipios de una entidad desde CORE.geo.c_mun.

    Ruta dedicada para no romper GET /api/municipios legacy (atlas Guerrero).
    """
    try:
        ent = cve_ent.strip().zfill(2)[-2:]
        rows = CoreRepository().list_municipalities(ent)
        return {
            "ok": True,
            "cve_ent": ent,
            "count": len(rows),
            "rows": rows,
            "source": "AMIGO-00-CORE",
        }
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


@router.get("/api/amigo/pais/extent")
def pais_extent() -> dict[str, Any]:
    """BBox WGS84 de México (unión geo.c_ent)."""
    try:
        bbox = CoreRepository().country_bbox()
        if not bbox:
            raise LookupError("PAIS_EXTENT_NOT_FOUND")
        return {"ok": True, "bbox": bbox, "source": "AMIGO-00-CORE"}
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


@router.get("/api/amigo/entidad/extent")
def entidad_extent(
    cve_ent: str = Query(..., min_length=1, max_length=2),
) -> dict[str, Any]:
    """BBox WGS84 de una entidad (geo.c_ent)."""
    try:
        ent = cve_ent.strip().zfill(2)[-2:]
        bbox = CoreRepository().entity_bbox(ent)
        if not bbox:
            raise TerritoryNotFoundError(f"Entidad sin geometría: {ent}")
        return {
            "ok": True,
            "cve_ent": ent,
            "bbox": bbox,
            "source": "AMIGO-00-CORE",
        }
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


@router.get("/api/amigo/municipio/extent")
def amigo_municipio_extent(
    cve_mun: str = Query(..., min_length=1, max_length=3),
    cve_ent: Optional[str] = Query(None, max_length=2),
) -> dict[str, Any]:
    """
    BBox WGS84 municipal desde CORE (capa nacional).

    ``cve_ent`` opcional: si falta, usa AMIGO_DEFAULT_ENT.
    """
    try:
        from amigo.territory_resolver import normalize_cve_ent

        ent = normalize_cve_ent(cve_ent)
        mun = "".join(ch for ch in str(cve_mun) if ch.isdigit()).zfill(3)[-3:]
        if len(mun) != 3:
            raise ValueError("INVALID_CVE_MUN")
        bbox = CoreRepository().municipality_bbox(ent, mun)
        if not bbox:
            raise TerritoryNotFoundError(f"Municipio sin geometría: {ent}-{mun}")
        return {
            "ok": True,
            "cve_ent": ent,
            "cve_mun": mun,
            "bbox": bbox,
            "source": "AMIGO-00-CORE",
        }
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


@router.get("/api/amigo/catalog-package")
def amigo_catalog_package(
    cve_ent: Optional[str] = Query(None, max_length=2),
) -> dict[str, Any]:
    """
    Paquete de catálogos de presentación para una entidad (P4).
    Sin secretos; paths solo informativos para operadores/debug.
    """
    try:
        from amigo.catalog_package import resolve_package
        from amigo.territory_resolver import normalize_cve_ent

        ent = normalize_cve_ent(cve_ent)
        pkg = resolve_package(cve_ent=ent)
        return {"ok": True, "catalog_package": pkg.public_dict()}
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


@router.get("/api/amigo/territorio")
def resolve_territorio(
    cve_ent: Optional[str] = Query(None, max_length=2),
    cve_mun: Optional[str] = Query(None, max_length=3),
) -> dict[str, Any]:
    """
    Resuelve territorio → instancia (payload público, sin DSN).

    Ej.: ?cve_ent=12&cve_mun=029
    """
    try:
        ctx = TerritoryResolver().resolve(cve_ent, cve_mun)
        out: dict[str, Any] = {"ok": True, "territorio": ctx.public_dict()}
        try:
            from amigo.catalog_package import resolve_package

            out["catalog_package"] = resolve_package(
                connection_key=ctx.connection_key,
                cve_ent=ctx.cve_ent,
            ).public_dict()
        except Exception:
            pass
        return out
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


@router.get("/api/amigo/indicators/socio_poblacion")
@router.get("/api/amigo/indicators/{indicator_id}")
def amigo_indicator_forced(
    indicator_id: str = "socio_poblacion",
    cve_mun: Optional[str] = Query(None),
    nom_mun: Optional[str] = Query(None),
) -> dict[str, Any]:
    """Payload AMIGO forzado (ignora INDICATORS_DATA_SOURCE)."""
    try:
        from amigo.municipal_ranking_slice import (
            build_municipal_ranking_amigo,
            supported_legacy_ids as mun_ids,
        )
        from amigo.national_state_slice import (
            build_national_state_amigo,
            supported_legacy_ids as ns_ids,
        )
        from amigo.states_ranking_slice import (
            build_states_ranking_amigo,
            supported_legacy_ids as st_ids,
        )
        from amigo.final_two_slice import (
            build_final_amigo,
            supported_legacy_ids as fin_ids,
        )

        iid = (indicator_id or "").strip() or "socio_poblacion"
        if iid in mun_ids():
            return build_municipal_ranking_amigo(iid, cve_mun, nom_mun)
        if iid in ns_ids():
            return build_national_state_amigo(iid, cve_mun, nom_mun)
        if iid in st_ids():
            return build_states_ranking_amigo(iid, cve_mun, nom_mun)
        if iid in fin_ids():
            return build_final_amigo(iid, cve_mun, nom_mun)
        supported = sorted(
            set(mun_ids()) | set(ns_ids()) | set(st_ids()) | set(fin_ids())
        )
        raise LookupError(
            f"Indicador no cableado aún. Soportados: {', '.join(supported)}"
        )
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


@router.get("/api/amigo/diff/poblacion")
@router.get("/api/amigo/diff/{indicator_id}")
def amigo_diff_indicator(
    indicator_id: str = "socio_poblacion",
    cve_mun: Optional[str] = Query(None),
    nom_mun: Optional[str] = Query(None),
) -> dict[str, Any]:
    """A/B: payload legacy vs AMIGO."""
    try:
        from amigo.municipal_ranking_slice import (
            MUNICIPAL_RANKING_SPECS,
            build_municipal_ranking_amigo,
            compare_ranking_payloads,
            supported_legacy_ids as mun_ids,
        )
        from amigo.national_state_slice import (
            NATIONAL_STATE_SPECS,
            build_legacy_vista_payload,
            build_national_state_amigo,
            compare_national_state_payloads,
            supported_legacy_ids as ns_ids,
        )
        from amigo.states_ranking_slice import (
            STATES_RANKING_SPECS,
            build_legacy_states_payload,
            build_states_ranking_amigo,
            compare_states_ranking_payloads,
            supported_legacy_ids as st_ids,
        )
        from amigo.final_two_slice import (
            build_final_amigo,
            build_legacy_final_payload,
            compare_final_payloads,
            supported_legacy_ids as fin_ids,
        )
        from indicators_catalog_loader import indicator_by_id
        from indicator_profiles import build_from_catalog_indicator
        from utils import norm_cve_mun

        iid = (indicator_id or "").strip() or "socio_poblacion"
        if iid == "poblacion":
            iid = "socio_poblacion"
        cve = norm_cve_mun(cve_mun or "")
        nom = (nom_mun or "").strip().lower()

        if iid in mun_ids():
            ind = indicator_by_id(iid)
            if not ind:
                raise LookupError(f"catalog.json sin {iid}")
            legacy = build_from_catalog_indicator(ind, cve, nom)
            amigo = build_municipal_ranking_amigo(iid, cve, nom)
            sort_key = MUNICIPAL_RANKING_SPECS[iid]["sort_key"]
            cmp_ = compare_ranking_payloads(legacy, amigo, sort_key=sort_key)
        elif iid in ns_ids():
            legacy = build_legacy_vista_payload(iid, cve, nom)
            amigo = build_national_state_amigo(iid, cve, nom)
            sort_key = NATIONAL_STATE_SPECS[iid]["sort_key"]
            cmp_ = compare_national_state_payloads(legacy, amigo, sort_key=sort_key)
        elif iid in st_ids():
            legacy = build_legacy_states_payload(iid, cve, nom)
            amigo = build_states_ranking_amigo(iid, cve, nom)
            st_spec = STATES_RANKING_SPECS[iid]
            cmp_ = compare_states_ranking_payloads(
                legacy,
                amigo,
                sort_key=st_spec["mun_sort_key"],
                state_metric=st_spec["state_metric"],
            )
        elif iid in fin_ids():
            legacy = build_legacy_final_payload(iid, cve, nom)
            amigo = build_final_amigo(iid, cve, nom)
            cmp_ = compare_final_payloads(iid, legacy, amigo)
        else:
            supported = sorted(
                set(mun_ids()) | set(ns_ids()) | set(st_ids()) | set(fin_ids())
            )
            raise LookupError(
                f"Indicador no cableado aún. Soportados: {', '.join(supported)}"
            )

        return {
            "ok": True,
            "indicator_id": iid,
            "match": cmp_.get("match"),
            "compare": cmp_,
            "legacy_ranking_size": legacy.get("ranking_size"),
            "amigo_ranking_size": amigo.get("ranking_size"),
            "amigo_municipios_con_dato": amigo.get("municipios_con_dato"),
            "sample_amigo_top5": amigo.get("top5"),
            "sample_legacy_top5": legacy.get("top5"),
            "amigo_states_n": len(amigo.get("states") or []),
            "legacy_states_n": len(legacy.get("states") or []),
            "sample_amigo_nacional": amigo.get("nacional"),
            "sample_legacy_nacional": legacy.get("nacional"),
            "sample_amigo_entidad": amigo.get("entidad"),
            "sample_legacy_entidad": legacy.get("entidad"),
        }
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


# --- P5 / H5: contrato indicador en CORE (admin) ---


@router.get("/api/amigo/admin/indicators")
def amigo_admin_list_indicators(_user: dict = Depends(require_admin_user)):
    """Lista contratos CORE (clave, nombre, n_metricas) para Indicators Studio."""
    from amigo.core_indicator_writer import list_core_indicators

    try:
        items = list_core_indicators()
        return {"ok": True, "count": len(items), "indicators": items}
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


@router.get("/api/amigo/admin/indicators/{clave}")
def amigo_admin_get_indicator(clave: str, _user: dict = Depends(require_admin_user)):
    """Lectura de contrato CORE (indicador + métricas + niveles)."""
    from amigo.core_indicator_writer import get_core_indicator_bundle

    try:
        bundle = get_core_indicator_bundle(clave)
        if not bundle:
            raise HTTPException(
                status_code=404,
                detail={
                    "ok": False,
                    "error": "CORE_INDICATOR_NOT_FOUND",
                    "message": f"No hay indicador clave={clave!r} en CORE",
                },
            )
        return bundle
    except HTTPException:
        raise
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


@router.post("/api/amigo/admin/indicators")
def amigo_admin_upsert_indicator(
    body: dict[str, Any], _user: dict = Depends(require_admin_user)
):
    """
    Upsert contrato en AMIGO-00-CORE.

    Body: { clave, nombre, tema?, descripcion?, activo?, replace_metrics?,
    metrics: [{clave, nombre?, principal?, orden?, niveles, periodo?}] }
    """
    from amigo.core_indicator_writer import upsert_core_indicator

    try:
        return upsert_core_indicator(body or {})
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "VALIDATION", "message": str(exc)},
        ) from exc
    except Exception as exc:
        raise _http_amigo_error(exc) from exc


@router.get("/api/amigo/admin/mold-spec/{template_id}")
def amigo_admin_mold_spec(template_id: str, _user: dict = Depends(require_admin_user)):
    """Inspección: cómo Refresh resolvería el molde (estático | catalog | CORE)."""
    from amigo.mold_maps import mold_spec_for_template

    spec = mold_spec_for_template(template_id)
    if not spec:
        raise HTTPException(
            status_code=404,
            detail={
                "ok": False,
                "error": "MOLD_SPEC_NOT_FOUND",
                "message": f"Sin mold_spec para {template_id!r}",
            },
        )
    return {"ok": True, "template_id": template_id, "spec": spec}


@router.post("/api/amigo/martin/bootstrap")
def amigo_martin_bootstrap(
    apply_grants: bool = Query(True),
    _user: dict = Depends(require_admin_user),
):
    """Regenera martin.yaml desde allow-list + GRANTs grosig_martin (admin)."""
    from amigo.martin.publisher import regenerate_martin_config

    try:
        meta = regenerate_martin_config(apply_grants=apply_grants)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "MARTIN_BOOTSTRAP_FAILED", "message": str(exc)},
        ) from exc
    return {"ok": True, **meta}


@router.get("/api/amigo/martin/catalog-meta")
def amigo_martin_catalog_meta(_user: dict = Depends(require_admin_user)):
    """Metadatos del último bootstrap (config/martin/generated_meta.json)."""
    from pathlib import Path

    from amigo.martin.settings import table_properties_path

    meta_path = Path(table_properties_path()).parent / "generated_meta.json"
    if not meta_path.is_file():
        return {"ok": True, "meta": None}
    import json

    try:
        return {"ok": True, "meta": json.loads(meta_path.read_text(encoding="utf-8"))}
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "META_READ_FAILED", "message": str(exc)},
        ) from exc
