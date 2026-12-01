"""Endpoints REST del Atlas (equivalente a api/*.php)."""

import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse

from auth.deps import require_admin_user
from auth.rate_limit import enforce_public_api_rate_limit
from column_resolver import resolve_column
from config import get_settings
from database import get_db, get_geo_db, get_core_db
from explorador import build_explorador_all_response, build_explorador_response
from amigo.settings import get_amigo_settings
from amigo.explorador_slice import (
    build_explorador_amigo_all_response,
    build_explorador_amigo_response,
)
from ranking import build_top_bottom_response
from tab_municipal import fetch_nacional_estatal_municipio, load_tab_municipal_rows
from tables import (
    GEO_SCHEMA,
    SCHEMA,
    T_COL_ASE,
    T_CONTEXTO,
    T_L,
    T_MUN,
    T_TAB_MUNICIPAL,
    T_TAB_NACIONAL,
    T_CLUES,
    qualified_geo,
)
from utils import is_mun_cve3, mun_where_sql, norm_cve_mun, quote_ident, row_numeric


def _ent_param(cve_ent: Optional[str] = None) -> str:
    from amigo.territory_resolver import normalize_cve_ent

    return normalize_cve_ent(cve_ent)
from vistas_educacion import build_analfabetismo_response, build_escolaridad_response
from vistas_tab_municipal import (
    build_caracteristicas_economicas_response,
    build_instituciones_admin_response,
    build_inversion_publica_response,
    build_poblacion_ocupada_response,
    build_superficie_agricultura_response,
    build_unidades_medicas_response,
    build_vivienda_participacion_response,
)
from vistas_nacional import ent_key_to_int
from visor_export import export_error_message, export_layer
from visor_layers import layer_catalog, visor_catalog_payload
from indicators_catalog_loader import indicators_catalog_path, indicators_catalog_payload
from indicators_export import export_indicator
from indicators_service import (
    IndicatorError,
    build_habitantes_policia_response,
    build_indicator_payload,
    validate_indicators_catalog,
)
from presentation_presets_loader import (
    presentation_presets_path,
    presentation_presets_payload,
)
from visor_tabular import (
    build_tabular_xlsx,
    fetch_tabular_data,
    list_tabular_layers,
    tabular_error_message,
)
from visor_cluster import cluster_error_message, fetch_layer_points_geojson
from visor_buffer import buffer_geometry_geojson, fetch_feature_geometry_geojson, fetch_feature_outline_geojson
from visor_polygon_labels import polygon_label_geojson
from spatial_analysis import (
    detectar_capas_intersectantes,
    ejecutar_analisis_espacial,
    listar_capas_disponibles,
    listar_columnas_numericas,
)
from spatial_analysis_export import build_spatial_analysis_xlsx, spatial_export_filename


router = APIRouter()

INEGI_WMTS_LAYER = "MapaBaseTopograficov61_sinsombreado_gris"


def _martin_catalog_layer_ids(catalog: Any) -> List[str]:
    """IDs de capas en catálogo Martin (dict legacy o lista con campo id)."""
    ids: List[str] = []
    if isinstance(catalog, dict):
        tiles = catalog.get("tiles")
        if isinstance(tiles, dict):
            ids.extend(str(k) for k in tiles.keys())
        else:
            ids.extend(str(k) for k in catalog.keys() if k not in ("tiles", "sprites", "fonts"))
    elif isinstance(catalog, list):
        for item in catalog:
            if isinstance(item, dict) and item.get("id"):
                ids.append(str(item["id"]))
    return ids


def _martin_catalog_has_layer(catalog: Any, layer_id: str) -> bool:
    return layer_id in _martin_catalog_layer_ids(catalog)
INEGI_WMTS_UPSTREAM = (
    "https://gaiamapas.inegi.org.mx/mdmCache/service/wmts"
    "?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0"
    f"&LAYER={INEGI_WMTS_LAYER}"
    "&STYLE=default&FORMAT=image/jpeg&TILEMATRIXSET=EPSG:3857"
)


def _fetch_inegi_wmts_tile(z: int, x: int, y: int) -> bytes:
    url = f"{INEGI_WMTS_UPSTREAM}&TILEMATRIX=EPSG:900913:{z}&TILEROW={y}&TILECOL={x}"
    req = urllib.request.Request(url, headers={"User-Agent": "AtlasGro/2.0 (tile-proxy)"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
    except urllib.error.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"INEGI_HTTP_{exc.code}") from exc
    except urllib.error.URLError as exc:
        raise HTTPException(status_code=502, detail="INEGI_UNREACHABLE") from exc
    if not data or data[:2] != b"\xff\xd8":
        raise HTTPException(status_code=502, detail="INEGI_INVALID_TILE")
    return data


def _sel_params(cve_mun: Optional[str], nom_mun: Optional[str]):
    cve = norm_cve_mun(cve_mun or "")
    nom = (nom_mun or "").strip().lower()
    return cve, nom


# --- Infra ---

@router.get("/health")
@router.get("/api/health")
@router.get("/api/health.php")
def health():
    """Health público mínimo (sin BD, conteos ni catálogo Martin)."""
    return {
        "ok": True,
        "service": "atlasgro-api",
        "version": "2.0.0",
        "time": datetime.now(timezone.utc).isoformat(),
    }


def _health_detail_payload() -> Dict[str, Any]:
    """Diagnóstico rico para operadores (solo vía ruta admin)."""
    settings = get_settings()
    payload: Dict[str, Any] = {
        "ok": True,
        "service": "atlasgro-api",
        "version": "2.0.0",
        "time": datetime.now(timezone.utc).isoformat(),
        "database": settings.get("database_name") or None,
        "schema": settings.get("schema") or None,
    }
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database() AS db, current_schema() AS sch")
                row = cur.fetchone() or {}
                payload["database_connected"] = row.get("db")
                payload["search_path_schema"] = row.get("sch")
        with get_geo_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT COUNT(*)::int AS total,
                           COUNT(the_geom)::int AS con_geom,
                           COUNT(DISTINCT cve_mun)::int AS muns
                      FROM {qualified_geo(T_CLUES)}
                    """
                )
                clues = cur.fetchone() or {}
                cur.execute(
                    """
                    SELECT type, srid
                      FROM geometry_columns
                     WHERE f_table_schema = %s AND f_table_name = %s
                    """,
                    (GEO_SCHEMA, T_CLUES),
                )
                geom = cur.fetchone() or {}
                payload["c_clues"] = {
                    "table": f"{GEO_SCHEMA}.{T_CLUES}",
                    "rows": clues.get("total"),
                    "with_geom": clues.get("con_geom"),
                    "municipios": clues.get("muns"),
                    "geom_type": geom.get("type"),
                    "srid": geom.get("srid"),
                }
                cur.execute(
                    f"""
                    SELECT TRIM(cve_mun::text) AS cve_mun, COUNT(*)::int AS n
                      FROM {qualified_geo(T_CLUES)}
                     WHERE cve_mun IS NOT NULL AND TRIM(cve_mun::text) <> ''
                     GROUP BY 1
                     ORDER BY n DESC
                     LIMIT 5
                    """
                )
                payload["c_clues"]["sample_cve_mun"] = cur.fetchall()
        try:
            from amigo.martin.martin_runtime import martin_catalog_url, martin_thematic_base_url

            catalog_url = martin_catalog_url()
            req = urllib.request.Request(
                catalog_url,
                headers={"User-Agent": "AtlasGro/2.0 (health)"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                catalog = json.loads(resp.read().decode("utf-8"))
            layer_ids = _martin_catalog_layer_ids(catalog)
            payload["martin_tiles"] = sorted(layer_ids)
            payload["martin_has_c_clues"] = _martin_catalog_has_layer(catalog, T_CLUES)
            try:
                tj_req = urllib.request.Request(
                    f"{martin_thematic_base_url()}/{T_CLUES}",
                    headers={"User-Agent": "AtlasGro/2.0 (health)"},
                )
                with urllib.request.urlopen(tj_req, timeout=5) as tj_resp:
                    tilejson = json.loads(tj_resp.read().decode("utf-8"))
                layers = tilejson.get("vector_layers") or []
                for layer in layers:
                    if layer.get("id") == T_CLUES:
                        payload["c_clues_mvt_fields"] = (
                            layer.get("fields")
                            or layer.get("properties")
                            or layer.get("attributes")
                        )
                        break
                if payload.get("c_clues_mvt_fields") is None and layers:
                    payload["c_clues_mvt_layer_sample"] = layers[0]
            except Exception as tj_exc:
                payload["c_clues_tilejson_error"] = str(tj_exc).split("\n", 1)[0]
        except Exception as martin_exc:
            payload["martin_catalog_error"] = str(martin_exc).split("\n", 1)[0]
    except Exception as exc:
        payload["ok"] = False
        payload["database_error"] = str(exc).split("\n", 1)[0]
    # Bandeja AMIGO (Supabase): opcional, no toca PostGIS operativo.
    try:
        from amigo_inbox.health import inbox_health_payload

        payload["amigo_inbox"] = inbox_health_payload()
        inbox = payload["amigo_inbox"]
        if inbox.get("enabled") and inbox.get("ok") is False:
            # No tumba el health global de BD/Martin; solo marca el subbloque.
            payload["amigo_inbox_warning"] = True
    except Exception as inbox_exc:  # noqa: BLE001
        payload["amigo_inbox"] = {
            "enabled": False,
            "ok": False,
            "error": "probe_exception",
            "detail": str(inbox_exc).split("\n", 1)[0][:240],
        }
    # SVTI vigencia: opt-in; por defecto apagado (no sondea nada).
    try:
        from vigencia.flags import vigencia_enabled, vigencia_health_enabled

        if not vigencia_enabled() or not vigencia_health_enabled():
            payload["vigencia"] = {
                "enabled": False,
                "skipped": True,
                "ok": True,
                "hint": (
                    "SVTI apagado. VIGENCIA_ENABLED=true y "
                    "VIGENCIA_HEALTH_ENABLED=true para sondear."
                ),
            }
        else:
            from vigencia.schema import ensure_schema
            from vigencia import service

            ensure_schema()
            payload["vigencia"] = {
                "enabled": True,
                "ok": True,
                "summary": service.summary(user_id=None),
            }
    except Exception as vig_exc:  # noqa: BLE001
        payload["vigencia"] = {
            "enabled": False,
            "ok": False,
            "error": "probe_exception",
            "detail": str(vig_exc).split("\n", 1)[0][:240],
        }
    return payload


@router.get("/api/admin/health")
@router.get("/admin/health")
def health_admin(_user: Dict[str, Any] = Depends(require_admin_user)):
    """Health detallado (BD, samples, Martin, bandeja AMIGO opcional). Requiere JWT admin."""
    return _health_detail_payload()


@router.get("/inegi/wmts/tile")
@router.get("/api/inegi/wmts/tile")
@router.get("/api/inegi_wmts_tile.php")
def inegi_wmts_tile(
    z: int = Query(..., ge=0, le=22),
    x: int = Query(..., ge=0),
    y: int = Query(..., ge=0),
):
    """Proxy de teselas WMTS INEGI (evita bloqueo CORS en el navegador)."""
    data = _fetch_inegi_wmts_tile(z, x, y)
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=7200"},
    )


@router.get("/municipios")
@router.get("/api/municipios")
@router.get("/api/municipios.php")
def municipios(cve_ent: Optional[str] = Query(None)):
    """Marco municipal desde CORE.geo.c_mun (filtrado por cve_ent activa)."""
    ent = _ent_param(cve_ent)
    sql = """
      SELECT TRIM(cve_mun::text) AS cve_mun,
             TRIM(nomgeo::text) AS nomgeo
        FROM c_mun
       WHERE TRIM(cve_ent::text) = %(ent)s
       ORDER BY CASE WHEN TRIM(cve_mun::text) ~ '^[0-9]+$'
                THEN CAST(TRIM(cve_mun::text) AS INTEGER) ELSE 99999 END, nomgeo
    """
    with get_core_db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, {"ent": ent})
            seen = set()
            rows = []
            for r in cur.fetchall():
                cve = (r.get("cve_mun") or "").strip()
                if not cve or cve in seen:
                    continue
                seen.add(cve)
                rows.append({"cve_mun": cve, "nomgeo": r.get("nomgeo") or ""})
    return {"ok": True, "count": len(rows), "rows": rows}


# --- Buscador geográfico offline (PostGIS multitabla) ---

@router.get("/buscar")
@router.get("/api/buscar")
def buscar(
    q: str = Query(..., min_length=2, max_length=120, description="Texto a buscar"),
    cve_mun: str = Query(
        "",
        description="Clave municipal (3 dígitos). Limita resultados al municipio seleccionado.",
    ),
    cve_ent: Optional[str] = Query(
        None,
        description="Entidad (2 dígitos). Instancia AMIGO / TerritoryResolver.",
    ),
    timings: Optional[str] = Query(
        None,
        description="Si es 1/true, incluye detalle por fuente (también GROSIG_SEARCH_TIMINGS).",
    ),
    _rl: None = Depends(enforce_public_api_rate_limit),
):
    """
    Geocoder local data-driven: fuentes declaradas en catalog.json (bloque search).
    Con ``cve_mun`` válido aplica filtro municipal según cada fuente.
    Sin ``cve_mun`` incluye fuentes de ámbito estatal (p. ej. municipios).
    """
    from contextlib import nullcontext

    from amigo.instance_geo import connection_key_for_ent, norm_cve_ent
    from amigo.session_instance import get_instance_key, instance_scope
    from geocoder import buscar_lugares_detailed, search_timings_enabled

    term = q.strip()
    cve = norm_cve_mun(cve_mun)
    scoped = bool(cve and is_mun_cve3(cve))
    ent = norm_cve_ent(cve_ent)
    key = (connection_key_for_ent(ent or None) or get_instance_key() or "").strip()
    ctx = instance_scope(key) if key else nullcontext()
    with ctx:
        payload = buscar_lugares_detailed(
            term,
            cve_mun=cve if scoped else None,
            cve_ent=ent or None,
        )
    rows = payload["rows"]
    out: Dict[str, Any] = {
        "ok": True,
        "query": term,
        "cve_mun": cve if scoped else None,
        "cve_ent": ent or None,
        "count": len(rows),
        "rows": rows,
        "sources": payload.get("sources") or 0,
        "instance_key": payload.get("instance_key"),
        "performance": payload.get("performance") or {},
    }
    if payload.get("omitted"):
        out["omitted"] = payload["omitted"]
    want_timings = search_timings_enabled() or str(timings or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    if want_timings:
        out["timings"] = payload.get("timings") or []
    return out


@router.get("/buscar/geometria")
@router.get("/api/buscar/geometria")
def buscar_geometria(
    tabla: str = Query(..., min_length=2, max_length=64),
    cvegeo: str = Query(..., min_length=1, max_length=32),
    cve_ent: Optional[str] = Query(None),
    _rl: None = Depends(enforce_public_api_rate_limit),
):
    """Geometría WGS84 del resultado del buscador (colonias, localidades con amanzanamiento, municipios)."""
    from contextlib import nullcontext

    from amigo.instance_geo import connection_key_for_ent, norm_cve_ent
    from amigo.session_instance import get_instance_key, instance_scope
    from geocoder import fetch_lugar_geometria

    ent = norm_cve_ent(cve_ent)
    key = (connection_key_for_ent(ent or None) or get_instance_key() or "").strip()
    ctx = instance_scope(key) if key else nullcontext()
    try:
        with ctx:
            feature = fetch_lugar_geometria(tabla, cvegeo)
    except ValueError as exc:
        code = str(exc)
        status = 404 if code == "GEOMETRIA_NO_ENCONTRADA" else 400
        raise HTTPException(
            status_code=status,
            detail={"ok": False, "error": code, "message": code},
        ) from exc
    return {"ok": True, "feature": feature}


@router.get("/municipio/extent")
@router.get("/api/municipio/extent")
@router.get("/api/municipio_extent.php")
def municipio_extent(
    cve_mun: str = Query(...),
    cve_ent: Optional[str] = Query(None),
):
    """BBox WGS84 del polígono municipal (CORE.geo.c_mun) para encuadre del mapa."""
    cve = norm_cve_mun(cve_mun)
    if not is_mun_cve3(cve):
        raise HTTPException(status_code=400, detail="INVALID_CVE")
    ent = _ent_param(cve_ent)
    sql = """
      SELECT ST_XMin(env) AS west, ST_YMin(env) AS south,
             ST_XMax(env) AS east, ST_YMax(env) AS north
        FROM (
          SELECT ST_Envelope(ST_Transform(the_geom, 4326)) AS env
            FROM c_mun
           WHERE TRIM(BOTH FROM cve_mun::text) = %(cve)s
             AND TRIM(cve_ent::text) = %(ent)s
             AND the_geom IS NOT NULL
           LIMIT 1
        ) AS q
    """
    with get_core_db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, {"cve": cve, "ent": ent})
            row = cur.fetchone()
    if not row or row["west"] is None:
        raise HTTPException(status_code=404, detail="MUNICIPIO_NOT_FOUND")
    west, south, east, north = float(row["west"]), float(row["south"]), float(row["east"]), float(row["north"])
    if west >= east or south >= north:
        raise HTTPException(status_code=500, detail="INVALID_BOUNDS")
    return {"ok": True, "cve_mun": cve, "bbox": {"west": west, "south": south, "east": east, "north": north}}


@router.get("/visor/colonias-labels")
@router.get("/api/visor/colonias-labels")
def colonias_labels(cve_mun: str = Query(...)):
    """Un punto de etiqueta por colonia (ST_PointOnSurface), sin duplicados por tesela MVT."""
    cve = norm_cve_mun(cve_mun)
    if not is_mun_cve3(cve):
        raise HTTPException(status_code=400, detail="INVALID_CVE")
    with get_geo_db() as conn:
        nom_col = resolve_column(conn, GEO_SCHEMA, T_COL_ASE, ("nom_asen", "NOM_ASEN"))
        gid_col = resolve_column(conn, GEO_SCHEMA, T_COL_ASE, ("gid", "GID", "ogc_fid", "OGC_FID"))
        if not nom_col:
            raise HTTPException(status_code=500, detail="NOM_COLUMN_NOT_FOUND")
        gid_sel = f"TRIM({quote_ident(gid_col)}::text)" if gid_col else "NULL::text"
        where = mun_where_sql("", with_cvegeo=True)
        sql = f"""
          SELECT {gid_sel} AS gid,
                 TRIM({quote_ident(nom_col)}::text) AS nom_asen,
                 ST_X(ST_Transform(ST_PointOnSurface(the_geom), 4326)) AS lon,
                 ST_Y(ST_Transform(ST_PointOnSurface(the_geom), 4326)) AS lat
            FROM {qualified_geo(T_COL_ASE)}
           WHERE the_geom IS NOT NULL
             AND TRIM(COALESCE({quote_ident(nom_col)}::text, '')) <> ''
             AND {where}
        """
        with conn.cursor() as cur:
            cur.execute(sql, {"cve": cve})
            rows = cur.fetchall()
    features = []
    for row in rows:
        lon, lat = row.get("lon"), row.get("lat")
        nom = (row.get("nom_asen") or "").strip()
        if lon is None or lat is None or not nom:
            continue
        props = {"nom_asen": nom, "NOM_ASEN": nom}
        gid = row.get("gid")
        if gid is not None and str(gid).strip():
            props["gid"] = str(gid).strip()
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [float(lon), float(lat)]},
                "properties": props,
            }
        )
    return {
        "ok": True,
        "cve_mun": cve,
        "count": len(features),
        "featureCollection": {"type": "FeatureCollection", "features": features},
    }


@router.get("/visor/locs-atlas-labels")
@router.get("/api/visor/locs-atlas-labels")
def locs_atlas_labels(cve_mun: str = Query(...)):
    """Un punto de etiqueta por localidad con amanzanamiento (c_l), sin duplicados por tesela MVT."""
    cve = norm_cve_mun(cve_mun)
    if not is_mun_cve3(cve):
        raise HTTPException(status_code=400, detail="INVALID_CVE")
    with get_geo_db() as conn:
        nom_col = resolve_column(conn, GEO_SCHEMA, T_L, ("nomgeo", "NOMGEO"))
        cvegeo_col = resolve_column(conn, GEO_SCHEMA, T_L, ("cvegeo", "CVEGEO"))
        gid_col = resolve_column(conn, GEO_SCHEMA, T_L, ("gid", "GID", "ogc_fid", "OGC_FID"))
        if not nom_col and not cvegeo_col:
            raise HTTPException(status_code=500, detail="LABEL_COLUMNS_NOT_FOUND")
        gid_sel = f"TRIM({quote_ident(gid_col)}::text)" if gid_col else "NULL::text"
        nom_sel = f"TRIM({quote_ident(nom_col)}::text)" if nom_col else "NULL::text"
        cvegeo_sel = f"TRIM({quote_ident(cvegeo_col)}::text)" if cvegeo_col else "NULL::text"
        nom_pred = (
            f"TRIM(COALESCE({quote_ident(nom_col)}::text, '')) <> ''"
            if nom_col
            else "FALSE"
        )
        cvegeo_pred = (
            f"TRIM(COALESCE({quote_ident(cvegeo_col)}::text, '')) <> ''"
            if cvegeo_col
            else "FALSE"
        )
        where = mun_where_sql("", with_cvegeo=True)
        sql = f"""
          SELECT {gid_sel} AS gid,
                 {nom_sel} AS nomgeo,
                 {cvegeo_sel} AS cvegeo,
                 ST_X(ST_Transform(ST_PointOnSurface(the_geom), 4326)) AS lon,
                 ST_Y(ST_Transform(ST_PointOnSurface(the_geom), 4326)) AS lat
            FROM {qualified_geo(T_L)}
           WHERE the_geom IS NOT NULL
             AND ({nom_pred} OR {cvegeo_pred})
             AND {where}
        """
        with conn.cursor() as cur:
            cur.execute(sql, {"cve": cve})
            rows = cur.fetchall()
    features = []
    for row in rows:
        lon, lat = row.get("lon"), row.get("lat")
        nom = (row.get("nomgeo") or "").strip()
        cvegeo = (row.get("cvegeo") or "").strip()
        if lon is None or lat is None or (not nom and not cvegeo):
            continue
        props = {}
        if nom:
            props["nomgeo"] = nom
            props["NOMGEO"] = nom
        if cvegeo:
            props["cvegeo"] = cvegeo
            props["CVEGEO"] = cvegeo
        gid = row.get("gid")
        if gid is not None and str(gid).strip():
            props["gid"] = str(gid).strip()
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [float(lon), float(lat)]},
                "properties": props,
            }
        )
    return {
        "ok": True,
        "cve_mun": cve,
        "count": len(features),
        "featureCollection": {"type": "FeatureCollection", "features": features},
    }


@router.get("/visor/polygon-labels/{layer_id}")
@router.get("/api/visor/polygon-labels/{layer_id}")
def visor_polygon_labels(
    layer_id: str,
    cve_mun: str = Query("", description="Clave municipal (3 dígitos); omitir en vista estatal"),
    state_wide: bool = Query(False, description="Etiquetas de toda la entidad sin filtro municipal"),
):
    """Un punto de etiqueta por polígono (catálogo, source=centroid)."""
    try:
        payload = polygon_label_geojson(
            layer_id,
            cve_mun=cve_mun or None,
            state_wide=state_wide,
        )
    except ValueError as exc:
        code = str(exc)
        if code == "LAYER_NOT_FOUND":
            raise HTTPException(status_code=404, detail={"ok": False, "error": code}) from exc
        if code in ("NOT_CENTROID_LABELS", "NOT_POLYGON_LAYER", "LABEL_FIELD_REQUIRED", "TABLE_REQUIRED"):
            raise HTTPException(status_code=400, detail={"ok": False, "error": code}) from exc
        raise HTTPException(status_code=400, detail={"ok": False, "error": "BAD_REQUEST", "message": code}) from exc
    return payload


_geo_contexto_bulk_cache: Optional[Dict[str, Dict[str, Any]]] = None


def _load_geo_contexto_bulk(cve_ent: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    try:
        from geography_context.services import get_contexto_all

        return get_contexto_all(cve_ent)
    except Exception:
        pass

    global _geo_contexto_bulk_cache
    if _geo_contexto_bulk_cache is not None and cve_ent is None:
        return _geo_contexto_bulk_cache

    ent = "12"
    if cve_ent:
        digits = "".join(ch for ch in str(cve_ent) if ch.isdigit())
        if digits:
            ent = digits.zfill(2)[-2:]
    sql = f"""
      SELECT TRIM(ent::text) AS ent, TRIM(cve_mun::text) AS cve_mun,
             ubicacion, superficie, relieve, clima, hidrografia, uso_suelo
        FROM {qualified_geo(T_CONTEXTO)}
       WHERE TRIM(ent::text) = %s
    """
    rows: Dict[str, Dict[str, Any]] = {}
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (ent,))
            for row in cur.fetchall():
                cve = norm_cve_mun(row.get("cve_mun"))
                if cve:
                    rows[cve] = dict(row)
    if cve_ent is None:
        _geo_contexto_bulk_cache = rows
    return rows


@router.get("/geo/contexto")
@router.get("/api/geo/contexto")
@router.get("/api/geo_contexto.php")
def geo_contexto(
    cve_mun: str = Query(...),
    cve_ent: Optional[str] = Query(None),
):
    cve = norm_cve_mun(cve_mun)
    rows = _load_geo_contexto_bulk(cve_ent)
    row = rows.get(cve)
    ent = cve_ent
    try:
        from geography_context.services import resolve_contexto_ent

        ent = resolve_contexto_ent(cve_ent)
    except Exception:
        pass
    return {"ok": True, "row": row, "cve_ent": ent}


@router.get("/geo/contexto/all")
@router.get("/api/geo/contexto/all")
@router.get("/api/geo_contexto_all.php")
def geo_contexto_all(cve_ent: Optional[str] = Query(None)):
    rows = _load_geo_contexto_bulk(cve_ent)
    ent = cve_ent
    try:
        from geography_context.services import resolve_contexto_ent

        ent = resolve_contexto_ent(cve_ent)
    except Exception:
        pass
    return {"ok": True, "rows": rows, "cve_ent": ent}


@router.get("/municipio/at-click")
@router.get("/api/municipio/at-click")
@router.get("/api/municipio_at_click.php")
def municipio_at_click(
    lon: float = Query(...),
    lat: float = Query(...),
    cve_ent: Optional[str] = Query(None),
):
    """Hit-test municipal sobre CORE.geo.c_mun (search_path=geo)."""
    ent = _ent_param(cve_ent)
    sql = """
      WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326) AS g),
      cand AS (
        SELECT TRIM(m.cve_mun::text) AS cve_mun, TRIM(m.nomgeo::text) AS nomgeo,
               ST_MakeValid(ST_Transform(m.the_geom, 4326)) AS geom4326
          FROM c_mun m CROSS JOIN pt
         WHERE m.the_geom IS NOT NULL
           AND TRIM(m.cve_ent::text) = %(ent)s
           AND ST_Transform(m.the_geom, 4326) && ST_Expand(pt.g, 0.0008)
      ),
      ranked AS (
        SELECT cve_mun, nomgeo,
               CASE WHEN ST_Contains(geom4326, pt.g) THEN 0 ELSE 1 END AS prio,
               ST_Distance(geom4326::geography, pt.g::geography) AS dist_m
          FROM cand CROSS JOIN pt
         WHERE ST_Contains(geom4326, pt.g)
            OR ST_DWithin(geom4326::geography, pt.g::geography, 40)
      )
      SELECT cve_mun, nomgeo FROM ranked ORDER BY prio, dist_m LIMIT 1
    """
    with get_core_db() as conn:
        conn.execute("SET statement_timeout TO 8000")
        with conn.cursor() as cur:
            cur.execute(sql, {"lon": lon, "lat": lat, "ent": ent})
            row = cur.fetchone()
    if not row:
        return {"ok": True, "hit": None}
    return {"ok": True, "hit": {"cve_mun": norm_cve_mun(row["cve_mun"]), "nomgeo": row["nomgeo"] or ""}}


@router.get("/explorador/municipal")
@router.get("/api/explorador/municipal")
@router.get("/api/explorador_municipal.php")
def explorador_municipal(
    cve_mun: Optional[str] = None,
    cve_ent: Optional[str] = None,
):
    """Panel Inicio KPI 1–5. AMIGO si INDICATORS_DATA_SOURCE=amigo|dual."""
    cve, _ = _sel_params(cve_mun, None)
    settings = get_amigo_settings()
    source = (settings.get("indicators_data_source") or "legacy").strip().lower()
    if source in ("amigo", "dual"):
        try:
            return build_explorador_amigo_response(cve, cve_ent)
        except Exception as e:
            raise HTTPException(500, detail={"ok": False, "message": str(e)}) from e
    try:
        with get_db() as conn:
            return build_explorador_response(conn, cve)
    except Exception as e:
        raise HTTPException(500, detail={"ok": False, "message": str(e)}) from e


@router.get("/explorador/municipal/all")
@router.get("/api/explorador/municipal/all")
@router.get("/api/explorador_municipal_all.php")
def explorador_municipal_all(cve_ent: Optional[str] = None):
    settings = get_amigo_settings()
    source = (settings.get("indicators_data_source") or "legacy").strip().lower()
    if source in ("amigo", "dual"):
        try:
            return build_explorador_amigo_all_response(cve_ent)
        except Exception as e:
            raise HTTPException(500, detail={"ok": False, "message": str(e)}) from e
    try:
        with get_db() as conn:
            return build_explorador_all_response(conn)
    except Exception as e:
        raise HTTPException(500, detail={"ok": False, "message": str(e)}) from e


# --- Comparativas ---

def _comparativa_tab(sort_key: str, extra, fmt_row, cve, nom):
    with get_db() as conn:
        rows = load_tab_municipal_rows(conn, extra)
    if not rows:
        raise HTTPException(500, detail={"ok": False, "error": "NO_DATA"})
    return build_top_bottom_response(rows, sort_key, cve, nom, fmt_row)


@router.get("/comparativas/poblacion")
@router.get("/api/comparativas/poblacion")
@router.get("/api/poblacion_comparativa.php")
def poblacion_comparativa(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    """Población: legacy tab_* o AMIGO según INDICATORS_DATA_SOURCE."""
    try:
        return build_indicator_payload("socio_poblacion", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/comparativas/crecimiento")
@router.get("/api/comparativas/crecimiento")
@router.get("/api/crecimiento_comparativa.php")
def crecimiento_comparativa(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("socio_crecimiento", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/comparativas/edad-mediana")
@router.get("/api/comparativas/edad-mediana")
@router.get("/api/edad_mediana_comparativa.php")
def edad_mediana(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("socio_edad_mediana", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/comparativas/superficie")
@router.get("/api/comparativas/superficie")
@router.get("/api/superficie_comparativa.php")
def superficie_comparativa(
    cve_mun: Optional[str] = None,
    nom_mun: Optional[str] = None,
    cve_ent: Optional[str] = Query(None),
):
    """Top/bottom por % superficie: explorador.municipio_resumen + nombres CORE."""
    cve, nom = _sel_params(cve_mun, nom_mun)
    ent = _ent_param(cve_ent)

    names: Dict[str, str] = {}
    with get_core_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT TRIM(cve_mun::text) AS cve_mun,
                       TRIM(nomgeo::text) AS nomgeo
                  FROM c_mun
                 WHERE TRIM(cve_ent::text) = %(ent)s
                """,
                {"ent": ent},
            )
            for r in cur.fetchall() or []:
                mc = norm_cve_mun(r.get("cve_mun"))
                if mc and is_mun_cve3(mc):
                    names[mc] = (r.get("nomgeo") or "").strip()

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name
                  FROM information_schema.columns
                 WHERE table_schema = 'explorador'
                   AND table_name = 'municipio_resumen'
                   AND column_name IN ('porcsup', 'sup_km2', 'nom_mun', 'nomgeo')
                """
            )
            cols = {(r.get("column_name") or "").lower() for r in (cur.fetchall() or [])}
            has_porc = "porcsup" in cols
            sel = ["TRIM(cve_mun::text) AS cve_mun", "sup_km2"]
            if has_porc:
                sel.append("porcsup")
            if "nom_mun" in cols:
                sel.append("TRIM(nom_mun::text) AS nom_mun")
            elif "nomgeo" in cols:
                sel.append("TRIM(nomgeo::text) AS nom_mun")
            cur.execute(f"SELECT {', '.join(sel)} FROM explorador.municipio_resumen")
            db_rows = [dict(r) for r in (cur.fetchall() or [])]

    total_sup = sum(float(row_numeric(r, ("sup_km2",), 0) or 0) for r in db_rows)
    rows = []
    for r in db_rows:
        mc = norm_cve_mun(r.get("cve_mun"))
        if not is_mun_cve3(mc):
            continue
        nom_r = (r.get("nom_mun") or names.get(mc) or "").strip()
        if not nom_r:
            continue
        if has_porc and r.get("porcsup") is not None:
            porc = float(row_numeric(r, ("porcsup",), 0) or 0)
        else:
            sup = float(row_numeric(r, ("sup_km2",), 0) or 0)
            porc = (100.0 * sup / total_sup) if total_sup > 0 else 0.0
        rows.append({"cve_mun": mc, "nom_mun": nom_r, "porcsup": porc})
    if not rows:
        raise HTTPException(500, detail={"ok": False, "error": "NO_DATA"})

    def fmt(r, h):
        return {"cve_mun": r["cve_mun"], "nom_mun": r["nom_mun"], "porcsup": r["porcsup"], "highlight": h}

    return build_top_bottom_response(rows, "porcsup", cve, nom, fmt)


# --- Vistas tab_municipal ---

@router.get("/vistas/vivienda-servicios")
@router.get("/api/vistas/vivienda-servicios")
@router.get("/api/vivienda_servicios_vista.php")
def vivienda_servicios(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("viv_servicios_vivh", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/vivienda-participacion")
@router.get("/api/vistas/vivienda-participacion")
@router.get("/api/vivienda_participacion_vista.php")
def vivienda_participacion(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("viv_participacion_vivh", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/unidades-economicas")
@router.get("/api/vistas/unidades-economicas")
@router.get("/api/unidades_economicas_vista.php")
def unidades_economicas(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("eco_unidades_economicas", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/unidades-medicas")
@router.get("/api/vistas/unidades-medicas")
@router.get("/api/unidades_medicas_vista.php")
def unidades_medicas(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("socio_unidades_medicas", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/nacimientos")
@router.get("/api/vistas/nacimientos")
@router.get("/api/nacimientos_vista.php")
def nacimientos_vista(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("socio_nacimientos", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/defunciones")
@router.get("/api/vistas/defunciones")
@router.get("/api/defunciones_vista.php")
def defunciones_vista(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("socio_defunciones", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


# --- Más vistas (ranking genérico) ---

def _vista_simple(path_key: str, sort_col, col_candidates, fields_out):
    """Factory interno — no usado en runtime; endpoints explícitos abajo."""

    pass


@router.get("/vistas/escolaridad")
@router.get("/api/vistas/escolaridad")
@router.get("/api/escolaridad_vista.php")
def escolaridad_vista(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("socio_escolaridad", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/analfabetismo")
@router.get("/api/vistas/analfabetismo")
@router.get("/api/analfabetismo_vista.php")
def analfabetismo_vista(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("socio_analfabetismo", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/poblacion-ocupada")
@router.get("/api/vistas/poblacion-ocupada")
@router.get("/api/poblacion_ocupada_vista.php")
def poblacion_ocupada(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("eco_poblacion_ocupada", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/caracteristicas-economicas")
@router.get("/api/vistas/caracteristicas-economicas")
@router.get("/api/caracteristicas_economicas_vista.php")
def caracteristicas_economicas(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("eco_caracteristicas_economicas", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/superficie-agricultura")
@router.get("/api/vistas/superficie-agricultura")
@router.get("/api/superficie_agricultura_vista.php")
def superficie_agricultura(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("eco_superficie_agricultura", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/inversion-publica")
@router.get("/api/vistas/inversion-publica")
@router.get("/api/inversion_publica_vista.php")
def inversion_publica(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload("gov_inversion_publica", cve_mun, nom_mun)
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/instituciones-admin-publica")
@router.get("/api/vistas/instituciones-admin-publica")
@router.get("/api/instituciones_admin_publica_municipal_vista.php")
def instituciones_admin(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    try:
        return build_indicator_payload(
            "gov_instituciones_admin_publica", cve_mun, nom_mun
        )
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc


@router.get("/vistas/habitantes-por-policia")
@router.get("/api/vistas/habitantes-por-policia")
@router.get("/api/habitantes_por_policia_vista.php")
def habitantes_policia(cve_mun: Optional[str] = None, nom_mun: Optional[str] = None):
    cve, nom = _sel_params(cve_mun, nom_mun)
    return build_habitantes_policia_response(cve, nom)


# --- Indicadores / columnas ---

@router.get("/poblacion/columns")
@router.get("/api/poblacion/columns")
@router.get("/api/poblacion_columns.php")
def poblacion_columns():
    sql = """
      SELECT table_name, column_name, data_type
        FROM information_schema.columns
       WHERE table_schema = %s
         AND table_name IN (%s, %s, %s)
       ORDER BY table_name, ordinal_position
    """
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (SCHEMA, T_TAB_MUNICIPAL, T_TAB_NACIONAL, T_MUN))
            rows = cur.fetchall()
    return {"ok": True, "columns": rows}


@router.get("/indicators")
@router.get("/api/indicators")
@router.get("/api/indicator.php")
def indicator(indicatorId: str = Query(...)):
    queries = {
        "geo_altitud": {
            "sql": """
              SELECT m.nom_mun AS municipio, COALESCE(i.valor, 0) AS valor
                FROM public.c_mun_attr m
                LEFT JOIN public.indicadores_mock i
                  ON i.clave_mun = m.cvegeo AND i.indicator_id = %(indicatorId)s
               WHERE m.cve_ent = '12'
               ORDER BY valor DESC LIMIT 200
            """,
        }
    }
    if indicatorId not in queries:
        raise HTTPException(404, detail={"ok": False, "error": "INDICATOR_NOT_MAPPED"})
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(queries[indicatorId]["sql"], {"indicatorId": indicatorId})
            rows = [
                {"municipio": r.get("municipio", ""), "valor": r.get("valor")}
                for r in cur.fetchall()
            ]
    return {"ok": True, "indicatorId": indicatorId, "rows": rows}


# INV bbox vive en inv_engine (whitelist desde config/inv/catalog.json).
# Rutas: GET /api/inv/bbox (montado solo si INV_ENGINE_ENABLED=true).


# --- Análisis espacial dinámico (polígono + campos INV) ---


class AnalisisDinamicoBody(BaseModel):
    """Cuerpo POST /api/analisis/dinamico: polígono GeoJSON y columnas a agregar."""

    tabla: str = Field(..., description="Identificador de capa (ej. c_inv)")
    campos_elegidos: List[str] = Field(default_factory=list)
    geojson: Dict[str, Any] = Field(..., description="Feature, Geometry o FeatureCollection")
    cve_mun: Optional[str] = Field(None, description="Filtro municipal opcional (3 dígitos)")


class AnalisisIntersectBody(BaseModel):
    """Cuerpo POST /api/analisis/capas-intersectantes: polígono para filtrar capas."""

    geojson: Dict[str, Any] = Field(..., description="Feature, Geometry o FeatureCollection")
    cve_mun: Optional[str] = Field(None, description="Filtro municipal opcional (3 dígitos)")


class AnalisisExportBody(BaseModel):
    """Cuerpo POST /api/analisis/export: resultado ya calculado del modal."""

    resultado: Dict[str, Any] = Field(..., description="Payload de POST /api/analisis/dinamico")


@router.get("/analisis/capas")
@router.get("/api/analisis/capas")
def analisis_listar_capas():
    """Catálogo de capas disponibles para análisis espacial (paso 1 del flujo UI)."""
    return {"ok": True, "capas": listar_capas_disponibles()}


@router.post("/analisis/capas-intersectantes")
@router.post("/api/analisis/capas-intersectantes")
def analisis_capas_intersectantes(
    body: AnalisisIntersectBody,
    _rl: None = Depends(enforce_public_api_rate_limit),
):
    """Capas INV/ITER con al menos un registro dentro del polígono dibujado."""
    try:
        with get_geo_db() as conn:
            capas = detectar_capas_intersectantes(
                conn,
                geojson=body.geojson,
                cve_mun=body.cve_mun,
            )
        return {"ok": True, "capas": capas, "total": len(capas)}
    except ValueError as exc:
        msg = str(exc)
        err = msg.split(":", 1)[0]
        raise HTTPException(
            400,
            detail={"ok": False, "error": err, "message": msg},
        ) from exc
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "error": "QUERY_FAILED",
                "message": str(exc),
            },
        )


@router.get("/capas/{nombre_tabla}/columnas")
@router.get("/api/capas/{nombre_tabla}/columnas")
def capas_columnas(nombre_tabla: str):
    """
    Descubre columnas numéricas agregables vía information_schema (paso 2).

    No requiere modelos Pydantic por columna: la lista se genera en caliente desde Postgres.
    """
    try:
        with get_geo_db() as conn:
            columnas = listar_columnas_numericas(conn, nombre_tabla)
    except ValueError as exc:
        code = str(exc)
        raise HTTPException(
            400,
            detail={"ok": False, "error": code, "message": "Tabla no habilitada para análisis."},
        ) from exc
    return {"ok": True, "tabla": nombre_tabla.lower(), "columnas": columnas, "total": len(columnas)}


@router.post("/analisis/dinamico")
@router.post("/api/analisis/dinamico")
def analisis_dinamico(
    body: AnalisisDinamicoBody,
    _rl: None = Depends(enforce_public_api_rate_limit),
):
    """
    Ejecuta SUM/AVG espacial sobre campos elegidos intersectando el polígono (paso 4).

    PostGIS resuelve ST_Intersects + agregaciones en una sola consulta.
    """
    try:
        with get_geo_db() as conn:
            resultado = ejecutar_analisis_espacial(
                conn,
                nombre_tabla=body.tabla,
                campos_elegidos=body.campos_elegidos,
                geojson=body.geojson,
                cve_mun=body.cve_mun,
            )
        return resultado
    except ValueError as exc:
        msg = str(exc)
        err = msg.split(":", 1)[0]
        raise HTTPException(
            400,
            detail={"ok": False, "error": err, "message": msg},
        ) from exc
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "error": "QUERY_FAILED",
                "message": str(exc),
            },
        )


@router.post("/analisis/export")
@router.post("/api/analisis/export")
def analisis_export(
    body: AnalisisExportBody,
    _rl: None = Depends(enforce_public_api_rate_limit),
):
    """Exporta a Excel (openpyxl) el resultado ya mostrado en el modal del visor."""
    try:
        xlsx = build_spatial_analysis_xlsx(body.resultado or {})
        filename = spatial_export_filename(body.resultado or {})
    except ValueError as exc:
        code = str(exc)
        msg = {
            "EXPORT_FAILED": "openpyxl no está disponible en el servidor.",
            "RESULTADO_INVALIDO": "No hay resultado de análisis para exportar.",
        }.get(code, str(exc))
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": code, "message": msg},
        ) from exc
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "error": "EXPORT_FAILED",
                "message": str(exc),
            },
        )
    return Response(
        content=xlsx,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


# --- Visor buffer (selección en mapa) ---


class VisorBufferBody(BaseModel):
    """POST /api/visor/buffer: buffer geodésico sobre un feature GeoJSON."""

    geojson: Dict[str, Any] = Field(..., description="Feature o Geometry seleccionado en el mapa")
    distance_m: float = Field(..., gt=0, le=500_000, description="Radio del buffer en metros")
    layer_id: Optional[str] = Field(
        None,
        description="Id de capa del catálogo visor (p. ej. hidro_cuerpos); usa geometría PostGIS por gid",
    )
    source_gid: Optional[str] = Field(None, description="gid del elemento en la capa temática")
    line_side: Optional[str] = Field(
        None,
        description="Inundación lateral en líneas: left, right o both (corredor)",
    )


_BUFFER_ERRORS = {
    "GEOMETRIA_INVALIDA": "Geometría no válida para buffer.",
    "DISTANCIA_INVALIDA": "Indica una distancia válida en metros (mayor que 0).",
    "BUFFER_FALLIDO": "PostGIS no pudo generar el área de influencia.",
    "CAPA_INVALIDA": "Capa no reconocida para buffer.",
    "GID_NO_DISPONIBLE": "No se pudo identificar el elemento en PostGIS (clic / gid).",
    "ELEMENTO_NO_ENCONTRADO": "No se encontró el elemento en PostGIS.",
    "POSTGIS_ERROR": "PostGIS no pudo procesar la geometría.",
    "LADO_INVALIDO": "Lado de inundación no válido (left, right o both).",
}


def _visor_buffer_http_error(exc: Exception) -> HTTPException:
    import logging

    logging.getLogger(__name__).exception("visor buffer failed: %s", exc)
    if isinstance(exc, ValueError):
        code = str(exc)
        return HTTPException(
            400,
            detail={
                "ok": False,
                "error": code,
                "message": _BUFFER_ERRORS.get(code, code),
            },
        )
    try:
        import psycopg
    except ImportError:
        psycopg = None  # type: ignore
    if psycopg is not None and isinstance(exc, psycopg.Error):
        return HTTPException(
            400,
            detail={
                "ok": False,
                "error": "POSTGIS_ERROR",
                "message": _BUFFER_ERRORS["POSTGIS_ERROR"],
            },
        )
    return HTTPException(
        500,
        detail={
            "ok": False,
            "error": "BUFFER_INTERNO",
            "message": "Error interno al generar el área de influencia.",
        },
    )


@router.post("/visor/buffer")
@router.post("/api/visor/buffer")
def visor_buffer(
    body: VisorBufferBody,
    _rl: None = Depends(enforce_public_api_rate_limit),
):
    try:
        with get_geo_db() as conn:
            feature = buffer_geometry_geojson(
                conn,
                body.geojson,
                body.distance_m,
                layer_id=body.layer_id,
                source_gid=body.source_gid,
                line_side=body.line_side,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise _visor_buffer_http_error(exc) from exc
    return {"ok": True, "feature": feature, "distance_m": body.distance_m}


@router.get("/visor/feature-geometry")
@router.get("/api/visor/feature-geometry")
def visor_feature_geometry(
    layer_id: str = Query(..., min_length=1),
    gid: str = Query(""),
    attrs: str = Query(""),
    lon: Optional[float] = Query(None),
    lat: Optional[float] = Query(None),
):
    """Geometría completa de un elemento (resaltado en mapa sin depender de tiles)."""
    props = None
    if attrs and str(attrs).strip():
        try:
            parsed = json.loads(attrs)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                400,
                detail={"ok": False, "error": "GEOMETRIA_INVALIDA", "message": "attrs no es JSON."},
            ) from exc
        if isinstance(parsed, dict):
            props = parsed
    try:
        with get_geo_db() as conn:
            feature = fetch_feature_geometry_geojson(
                conn,
                layer_id.strip().lower(),
                (gid or "").strip(),
                properties=props,
                lon=lon,
                lat=lat,
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise _visor_buffer_http_error(exc) from exc
    return {"ok": True, "feature": feature}


@router.get("/visor/feature-outline")
@router.get("/api/visor/feature-outline")
def visor_feature_outline(
    layer_id: str = Query(..., min_length=1),
    gid: str = Query(..., min_length=1),
):
    """Contorno simplificado de un polígono (resaltado sin artefactos de tiles)."""
    try:
        with get_geo_db() as conn:
            feature = fetch_feature_outline_geojson(conn, layer_id.strip().lower(), gid.strip())
    except HTTPException:
        raise
    except Exception as exc:
        raise _visor_buffer_http_error(exc) from exc
    return {"ok": True, "feature": feature}


# --- Visor export ---

@router.get("/visor/layers")
@router.get("/api/visor/layers")
def visor_layers_list():
    cat = layer_catalog()
    return {"ok": True, "layers": [{"id": k, **v} for k, v in cat.items()]}


@router.get("/visor/catalog")
@router.get("/api/visor/catalog")
def visor_catalog(cve_ent: Optional[str] = Query(None)):
    """Catálogo data-driven del visor geográfico (panel, identify, metadatos)."""
    try:
        payload = visor_catalog_payload(cve_ent=cve_ent)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "CATALOG_LOAD_FAILED", "message": str(exc)},
        ) from exc
    return {"ok": True, **payload}


@router.get("/indicators/catalog")
@router.get("/api/indicators/catalog")
def indicators_catalog(cve_ent: Optional[str] = Query(None)):
    """Catálogo data-driven de indicadores del dashboard (sociodemografía, vivienda, economía, gobierno).

    Fase 1: sirve el JSON validado. El menú y las vistas siguen usando el flujo legacy.
    """
    try:
        payload = indicators_catalog_payload(cve_ent)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "CATALOG_LOAD_FAILED", "message": str(exc)},
        ) from exc
    return {"ok": True, **payload}


@router.get("/indicators/presentation-presets")
@router.get("/api/indicators/presentation-presets")
def indicators_presentation_presets():
    """Catálogo de presets de presentación (Fase 7). Contrato de estilos de gráficas/tablas."""
    try:
        payload = presentation_presets_payload()
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "PRESETS_LOAD_FAILED", "message": str(exc)},
        ) from exc
    return {"ok": True, "presets_path": presentation_presets_path(), **payload}


@router.get("/indicators/validate")
@router.get("/api/indicators/validate")
def indicators_validate():
    """Cruza fields del catálogo con columnas reales en BD (information_schema).

    Fase 2: diagnóstico para ETL / normalización. No altera datos.
    """
    try:
        report = validate_indicators_catalog()
        report["catalog_path"] = indicators_catalog_path()
        return report
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "CATALOG_LOAD_FAILED", "message": str(exc)},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "VALIDATE_FAILED", "message": str(exc)},
        ) from exc


@router.get("/indicators/compare/enabled")
@router.get("/api/indicators/compare/enabled")
def indicators_compare_enabled():
    """Ids de indicadores con comparador municipal habilitado (catálogo + legacy)."""
    from amigo.indicator_compare import compare_enabled_payload

    return compare_enabled_payload()


@router.get("/indicators/{indicator_id}")
@router.get("/api/indicators/{indicator_id}")
def indicators_by_id(
    indicator_id: str,
    cve_mun: Optional[str] = None,
    nom_mun: Optional[str] = None,
    cve_ent: Optional[str] = None,
):
    """API unificada de indicadores del dashboard (Fase 2).

    Despacha por ``indicator_id`` del catálogo hacia el mismo builder que la ruta legacy.
    Respuesta = payload legacy + metadatos (``indicator_id``, ``response_profile``, ``template``, …).
    Las rutas ``/api/comparativas/*`` y ``/api/vistas/*`` siguen disponibles como alias.
    """
    # Segmentos estáticos ya tienen rutas propias; evitar capturarlos aquí.
    if indicator_id in ("catalog", "validate", "presentation-presets"):
        raise HTTPException(
            status_code=404,
            detail={"ok": False, "error": "UNKNOWN_INDICATOR", "message": f"Indicador desconocido: {indicator_id}"},
        )
    try:
        payload = build_indicator_payload(
            indicator_id, cve_mun, nom_mun, cve_ent=cve_ent
        )
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "QUERY_FAILED", "message": str(exc)},
        ) from exc
    try:
        from amigo.telemetry_service import track_event
        from amigo.territory_resolver import normalize_cve_ent

        ent = normalize_cve_ent(cve_ent)
        track_event(
            "INDICADOR_ABIERTO",
            cve_ent=ent,
            cve_mun=cve_mun,
            recurso_tipo="INDICADOR",
            recurso_clave=indicator_id,
            origen="api",
        )
    except Exception:
        pass
    return payload


@router.get("/indicators/{indicator_id}/export")
@router.get("/api/indicators/{indicator_id}/export")
def indicators_export(
    indicator_id: str,
    format: str = Query("xlsx"),
    cve_mun: Optional[str] = None,
    nom_mun: Optional[str] = None,
    cve_ent: Optional[str] = None,
    _rl: None = Depends(enforce_public_api_rate_limit),
):
    """Exporta un indicador a CSV o XLSX (openpyxl) — Fase 4.

    Misma fuente de datos que ``GET /api/indicators/{id}``. PNG sigue siendo
    captura en el cliente (html2canvas).
    """
    if indicator_id in ("catalog", "validate", "presentation-presets"):
        raise HTTPException(
            status_code=404,
            detail={"ok": False, "error": "UNKNOWN_INDICATOR", "message": f"Indicador desconocido: {indicator_id}"},
        )
    try:
        data, filename, media_type = export_indicator(
            indicator_id, format, cve_mun, nom_mun, cve_ent=cve_ent
        )
    except IndicatorError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"ok": False, "error": exc.code, "message": exc.message},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "EXPORT_FAILED", "message": str(exc)},
        ) from exc

    try:
        from amigo.telemetry_service import track_event
        from amigo.territory_resolver import normalize_cve_ent

        ent = normalize_cve_ent(cve_ent)
        fmt = (format or "xlsx").strip().lower() or "xlsx"
        track_event(
            "EXPORTACION",
            cve_ent=ent,
            cve_mun=cve_mun,
            recurso_tipo="INDICADOR",
            recurso_clave=indicator_id,
            metadata={"formato": fmt},
            origen="api",
        )
    except Exception:
        pass

    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/indicators/{indicator_id}/compare")
@router.get("/api/indicators/{indicator_id}/compare")
def indicators_compare(
    indicator_id: str,
    t: Optional[List[str]] = Query(
        None,
        description="Territorios 'cve_ent:cve_mun' (repetible). Mín 2, máx 5.",
    ),
    cve_ent: Optional[str] = None,
    cve_mun: Optional[List[str]] = Query(
        None,
        description="Alternativa: varios cve_mun con la misma cve_ent.",
    ),
):
    """Comparador municipal N-arios (piloto rankings AMIGO / población)."""
    from amigo.indicator_compare import (
        MAX_TERRITORIES,
        build_indicator_compare,
        parse_territory_token,
    )
    from amigo.settings import get_amigo_settings

    if indicator_id in ("catalog", "validate", "presentation-presets"):
        raise HTTPException(
            status_code=404,
            detail={
                "ok": False,
                "error": "UNKNOWN_INDICATOR",
                "message": f"Indicador desconocido: {indicator_id}",
            },
        )

    territories: list[dict] = []
    try:
        for raw in t or []:
            tok = parse_territory_token(raw)
            if not tok["cve_ent"]:
                tok["cve_ent"] = (cve_ent or "").strip()
            territories.append(tok)
        if not territories and cve_mun:
            ent = (cve_ent or "").strip()
            for m in cve_mun:
                territories.append({"cve_ent": ent, "cve_mun": m})
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "BAD_TERRITORY", "message": str(exc)},
        ) from exc

    if len(territories) < 2:
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": "NEED_TWO",
                "message": (
                    f"Indique al menos 2 territorios (t=12:029&t=12:001 "
                    f"o cve_ent + cve_mun repetido). Máximo {MAX_TERRITORIES}."
                ),
            },
        )

    try:
        settings = get_amigo_settings()
        data = build_indicator_compare(
            indicator_id,
            territories,
            default_ent=cve_ent or settings.get("default_ent"),
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=404,
            detail={"ok": False, "error": "COMPARE_UNSUPPORTED", "message": str(exc)},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "COMPARE_BAD_REQUEST", "message": str(exc)},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "COMPARE_FAILED", "message": str(exc)[:400]},
        ) from exc
    return data


@router.get("/indicators/{indicator_id}/compare/export")
@router.get("/api/indicators/{indicator_id}/compare/export")
def indicators_compare_export(
    indicator_id: str,
    format: str = Query("xlsx"),
    t: Optional[List[str]] = Query(None),
    cve_ent: Optional[str] = None,
    cve_mun: Optional[List[str]] = Query(None),
    _rl: None = Depends(enforce_public_api_rate_limit),
):
    """Exporta la comparación (CSV/XLSX)."""
    import io
    import re
    from datetime import datetime

    from amigo.indicator_compare import (
        build_indicator_compare,
        compare_export_rows,
        parse_territory_token,
    )
    from amigo.settings import get_amigo_settings

    territories: list[dict] = []
    try:
        for raw in t or []:
            tok = parse_territory_token(raw)
            if not tok["cve_ent"]:
                tok["cve_ent"] = (cve_ent or "").strip()
            territories.append(tok)
        if not territories and cve_mun:
            ent = (cve_ent or "").strip()
            for m in cve_mun:
                territories.append({"cve_ent": ent, "cve_mun": m})
        settings = get_amigo_settings()
        payload = build_indicator_compare(
            indicator_id,
            territories,
            default_ent=cve_ent or settings.get("default_ent"),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "COMPARE_EXPORT", "message": str(exc)[:400]},
        ) from exc

    rows = compare_export_rows(payload)
    names = "_".join(
        re.sub(r"[^a-zA-Z0-9]+", "", (x.get("nom_mun") or x.get("cve_mun") or "")[:20])
        for x in (payload.get("territories") or [])[:3]
    ) or "comp"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = f"Comparacion_{indicator_id}_{names}_{stamp}"

    fmt = (format or "xlsx").strip().lower()
    if fmt == "csv":
        import csv

        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        for r in rows:
            w.writerow(r)
        data = ("\ufeff" + buf.getvalue()).encode("utf-8")
        return Response(
            content=data,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{base}.csv"',
                "Cache-Control": "no-store",
            },
        )

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Comparacion"
    for r in rows:
        ws.append(list(r))
    bio = io.BytesIO()
    wb.save(bio)
    return Response(
        content=bio.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{base}.xlsx"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/visor/search")
@router.get("/api/visor/search")
def visor_search_config():
    """Fuentes del buscador geográfico (derivadas del catálogo)."""
    from visor_search_loader import search_config_for_api

    try:
        cfg = search_config_for_api()
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=500,
            detail={"ok": False, "error": "CATALOG_LOAD_FAILED", "message": str(exc)},
        ) from exc
    return {"ok": True, **cfg}


def _visor_tabular_http_error(exc: Exception) -> HTTPException:
    raw = str(exc)
    code = raw.split(":", 1)[0]
    if code in ("UNKNOWN_LAYER", "MISSING_CVE_MUN", "NO_ROWS", "NO_COLUMNS"):
        status = 404 if code == "NO_ROWS" else 400
        return HTTPException(
            status_code=status,
            detail={"ok": False, "error": code, "message": tabular_error_message(code)},
        )
    if code == "EXPORT_FAILED":
        return HTTPException(
            status_code=500,
            detail={"ok": False, "error": code, "message": tabular_error_message(code)},
        )
    return HTTPException(status_code=500, detail={"ok": False, "message": raw})


@router.get("/visor/tabla/capas")
@router.get("/api/visor/tabla/capas")
def visor_tabular_layers_list():
    """Catálogo de capas con consulta tabular en el visor."""
    return {"ok": True, "layers": list_tabular_layers()}


@router.get("/visor/tabla")
@router.get("/api/visor/tabla")
def visor_tabular_query(
    layer: str = Query(..., min_length=1),
    cve_mun: str = Query(..., min_length=1),
):
    """Datos tabulares de una capa del visor filtrados por municipio."""
    try:
        with get_geo_db() as conn:
            data = fetch_tabular_data(conn, layer.strip().lower(), cve_mun.strip())
    except HTTPException:
        raise
    except ValueError as exc:
        raise _visor_tabular_http_error(exc) from exc
    except Exception as exc:
        raise _visor_tabular_http_error(exc) from exc
    return {"ok": True, **data}


@router.get("/visor/tabla/export")
@router.get("/api/visor/tabla/export")
def visor_tabular_export(
    layer: str = Query(..., min_length=1),
    cve_mun: str = Query(..., min_length=1),
    format: str = Query("xlsx", alias="format"),
    _rl: None = Depends(enforce_public_api_rate_limit),
):
    """Exporta la consulta tabular a Excel (.xlsx)."""
    fmt = (format or "xlsx").strip().lower()
    if fmt not in ("xlsx", "excel"):
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": "INVALID_FORMAT",
                "message": "format debe ser xlsx",
            },
        )
    try:
        with get_geo_db() as conn:
            data = fetch_tabular_data(conn, layer.strip().lower(), cve_mun.strip())
            xlsx = build_tabular_xlsx(data)
    except HTTPException:
        raise
    except ValueError as exc:
        raise _visor_tabular_http_error(exc) from exc
    except Exception as exc:
        raise _visor_tabular_http_error(exc) from exc

    cve = norm_cve_mun(cve_mun) or "mun"
    nom = (data.get("nom_mun") or "municipio").replace(" ", "_")
    filename = f"localidades_{nom}_{cve}.xlsx"
    return Response(
        content=xlsx,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


def _visor_cluster_http_error(exc: Exception) -> HTTPException:
    raw = str(exc)
    code = raw if raw in ("UNKNOWN_LAYER", "MISSING_CVE_MUN", "NOT_POINT_LAYER", "CLUSTER_DISABLED", "NO_FEATURES") else "ERROR"
    if code != "ERROR":
        return HTTPException(
            status_code=400 if code in ("MISSING_CVE_MUN", "NOT_POINT_LAYER", "CLUSTER_DISABLED", "NO_FEATURES") else 404,
            detail={"ok": False, "error": code, "message": cluster_error_message(code)},
        )
    return HTTPException(status_code=500, detail={"ok": False, "message": raw})


@router.get("/visor/layers/{layer_id}/points")
@router.get("/api/visor/layers/{layer_id}/points")
def visor_layer_points_geojson(
    layer_id: str,
    cve_mun: Optional[str] = Query(None),
    scope: Optional[str] = Query(None),
):
    """Puntos GeoJSON para capas con clusters (municipio o vista estatal del visor)."""
    scope_key = (scope or "").strip().lower()
    state_wide = scope_key in ("estatal", "state", "statewide")
    cve = (cve_mun or "").strip()
    if not state_wide and not cve:
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": "MISSING_CVE_MUN",
                "message": cluster_error_message("MISSING_CVE_MUN"),
            },
        )
    try:
        with get_geo_db() as conn:
            fc = fetch_layer_points_geojson(
                conn,
                layer_id.strip().lower(),
                cve,
                state_wide=state_wide,
            )
    except HTTPException:
        raise
    except ValueError as exc:
        raise _visor_cluster_http_error(exc) from exc
    except Exception as exc:
        raise _visor_cluster_http_error(exc) from exc
    return {"ok": True, "featureCollection": fc}


@router.get("/visor/export")
@router.get("/api/visor/export")
@router.get("/api/visor_export.php")
def visor_export(
    layer: str = Query(...),
    format: str = Query(..., alias="format"),
    cve_mun: str = Query(...),
    nom_mun: Optional[str] = None,
    _rl: None = Depends(enforce_public_api_rate_limit),
):
    fmt = format.lower()
    if fmt not in ("kml", "shp"):
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error": "INVALID_FORMAT",
                "message": export_error_message("INVALID_FORMAT"),
            },
        )
    try:
        with get_geo_db() as conn:
            data, filename, mime = export_layer(conn, layer, fmt, cve_mun, nom_mun or "")
        return Response(
            content=data,
            media_type=mime,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )
    except ValueError as exc:
        raw = str(exc)
        code = raw.split(":", 1)[0]
        status = 404 if code in ("NO_FEATURES", "NO_GEOMETRIES") else 400
        if code.startswith("SHP_WRITE_FAILED"):
            status = 500
            code = "SHP_WRITE_FAILED"
        return JSONResponse(
            status_code=status,
            content={
                "ok": False,
                "error": code,
                "message": export_error_message(code),
            },
        )
    except Exception as exc:
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "error": "QUERY_FAILED",
                "message": str(exc),
            },
        )
