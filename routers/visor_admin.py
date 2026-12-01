"""API admin del catálogo del Visor geográfico (Fase 1–3)."""

from typing import Any, Dict, List, Optional, Tuple, Union

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from visor_icon_upload import register_custom_icon
from visor_shp_import import build_shp_import_summary, discover_uploads, import_shapefile, import_shapefile_batch
from auth.deps import require_admin_user
from upload_limits import read_upload_limited, visor_shp_max_batch_files, visor_shp_max_bytes
from visor_layer_lifecycle import (
    public_payload as lifecycle_public_payload,
    record_after_shp_import,
    record_configuring,
)
from visor_catalog_admin_service import (
    admin_meta,
    create_group_from_payload,
    create_layer_from_payload,
    delete_catalog_group,
    delete_managed_layer,
    drop_orphan_postgis_table,
    get_layer_admin_detail,
    list_catalog_audit,
    list_catalog_groups,
    list_managed_layers,
    list_publishable_tables,
    list_publishable_tables_with_meta,
    list_table_columns,
    list_column_distinct_values,
    record_indexes_audit,
    record_shp_import_audit,
    run_geo_table_discovery,
    table_publish_status,
    update_catalog_group_label,
    update_layer_from_payload,
    validate_new_layer,
    wait_table_in_martin,
)
from visor_table_indexes import (
    apply_table_indexes,
    build_index_plan,
    diagnose_search_sources,
    ensure_search_trgm_indexes,
    list_table_indexes,
)

router = APIRouter(prefix="/api/visor/admin", tags=["visor-admin"])


class LayerStyleBody(BaseModel):
    color: Optional[str] = None
    halo_color: Optional[str] = None
    width: Optional[float] = None
    halo_width: Optional[float] = None
    opacity: Optional[float] = None
    icon_key: Optional[str] = None


class DataFilterBody(BaseModel):
    field: Optional[str] = Field(None, max_length=128)
    values: Optional[List[str]] = None
    codigo_act: Optional[List[int]] = None


class LayerDataBody(BaseModel):
    table: str = Field(..., min_length=1, max_length=128)
    mun_filter: Union[str, bool] = "cve_mun"
    export_columns: Optional[List[str]] = None
    filter: Optional[DataFilterBody] = None


class LayerCapabilitiesBody(BaseModel):
    export: List[str] = Field(default_factory=list)
    tabular: bool = False
    spatial_analysis: bool = False


class IdentifyFieldBody(BaseModel):
    column: str = Field(..., min_length=1, max_length=128)
    label: Optional[str] = Field(None, max_length=200)


class IdentifyBody(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    fields: List[Union[str, IdentifyFieldBody]] = Field(default_factory=list)


class LabelPartBody(BaseModel):
    type: str = Field(..., pattern="^(text|field|newline|nl)$")
    value: Optional[str] = Field(None, max_length=500)
    column: Optional[str] = Field(None, max_length=128)
    field: Optional[str] = Field(None, max_length=128)


class LabelsBody(BaseModel):
    enabled: Optional[bool] = True
    field: Optional[str] = Field(None, max_length=128)
    parts: Optional[List[LabelPartBody]] = None
    minzoom: Optional[float] = Field(None, ge=8, le=20)
    above_icon: Optional[bool] = True
    color: Optional[str] = Field(None, max_length=32)
    color_claro: Optional[str] = Field(None, max_length=32)
    offset: Optional[List[float]] = None
    source: Optional[str] = Field(None, max_length=32)


class StyleClassBody(BaseModel):
    value: str = Field(..., min_length=1, max_length=64)
    color: str = Field(..., min_length=4, max_length=32)
    label: Optional[str] = Field(None, max_length=120)


class ClusterStyleBody(BaseModel):
    enabled: Optional[bool] = False
    preset: Optional[str] = Field(None, max_length=32)


class LayerStyleBodyExtended(BaseModel):
    color: Optional[str] = None
    halo_color: Optional[str] = None
    width: Optional[float] = None
    halo_width: Optional[float] = None
    opacity: Optional[float] = None
    icon_key: Optional[str] = None
    field: Optional[str] = Field(None, max_length=128)
    default_color: Optional[str] = Field(None, max_length=32)
    classes: Optional[List[StyleClassBody]] = None
    outline_color: Optional[str] = Field(None, max_length=32)
    outline_width: Optional[float] = None
    outline_opacity: Optional[float] = None
    radius: Optional[float] = None
    stroke_color: Optional[str] = Field(None, max_length=32)
    stroke_width: Optional[float] = None
    line_dash: Optional[List[float]] = None
    icon_scale: Optional[float] = None
    icon_offset: Optional[List[float]] = None
    minzoom: Optional[float] = Field(None, ge=0, le=22)
    cluster: Optional[ClusterStyleBody] = None


class DenueBody(BaseModel):
    codigo_act: List[int] = Field(default_factory=list)
    use_template: bool = True


class SearchBody(BaseModel):
    enabled: bool = False
    tipo: Optional[str] = Field(None, max_length=120)
    name_column: Optional[str] = Field(None, max_length=128)
    id_column: Optional[str] = Field(None, max_length=128)
    search_columns: Optional[List[str]] = None
    scope: Optional[str] = Field(None, max_length=32)
    geom_mode: Optional[str] = Field(None, max_length=32)
    highlight: Optional[bool] = True


class SpatialFieldBody(BaseModel):
    columna: str = Field(..., min_length=1, max_length=128)
    etiqueta: Optional[str] = Field(None, max_length=200)
    agregacion: Optional[str] = Field("sum", pattern="^(sum|avg)$")


class SpatialDetailColumnBody(BaseModel):
    columna: str = Field(..., min_length=1, max_length=128)
    etiqueta: Optional[str] = Field(None, max_length=200)


class SpatialUiBody(BaseModel):
    unidad_registro: Optional[str] = Field(None, max_length=120)
    empty_msg: Optional[str] = Field(None, max_length=300)


class SpatialSectionBody(BaseModel):
    titulo: Optional[str] = Field(None, max_length=120)
    campos: List[SpatialFieldBody] = Field(default_factory=list)


class SpatialAnalysisBody(BaseModel):
    modo: Optional[str] = Field(None, pattern="^(agregacion|conteo)$")
    geom_column: Optional[str] = Field(None, max_length=128)
    grupo: Optional[str] = Field(None, max_length=64)
    detail_table: bool = False
    sections: Optional[List[SpatialSectionBody]] = None
    detail_columns: Optional[List[SpatialDetailColumnBody]] = None
    ui: Optional[SpatialUiBody] = None


class TabularColumnBody(BaseModel):
    field: str = Field(..., min_length=1, max_length=128)
    label: Optional[str] = Field(None, max_length=200)
    candidates: Optional[List[str]] = None


class TabularBody(BaseModel):
    preset: Optional[str] = Field(None, max_length=32)
    columns: Optional[List[TabularColumnBody]] = None


class ApplyIndexItemBody(BaseModel):
    column: str = Field(..., min_length=1, max_length=128)
    method: str = Field("btree", pattern="^(gist|btree|gin_trgm)$")
    index_name: Optional[str] = Field(None, max_length=128)
    reason: Optional[str] = Field(None, max_length=300)


class ApplyIndexesBody(BaseModel):
    items: List[ApplyIndexItemBody] = Field(default_factory=list)
    only_missing: bool = True


class CreateGroupBody(BaseModel):
    label: str = Field(..., min_length=2, max_length=120)
    group_id: Optional[str] = Field(None, min_length=2, max_length=64)


class UpdateGroupBody(BaseModel):
    label: str = Field(..., min_length=2, max_length=120)


class PublicationBody(BaseModel):
    """Estrategia de publicación MVT (Fase D Studio)."""

    tile_strategy: str = Field(default="shared", pattern="^(shared|filtered)$")
    published_id: Optional[str] = Field(None, max_length=64)


class MartinReconcileBody(BaseModel):
    """Motivo opcional del reconcile (auditoría / mensaje UI)."""

    reason: Optional[str] = Field(
        None,
        max_length=64,
        description="shp_import | data_refresh | manual",
    )


class CreateLayerBody(BaseModel):
    layer_id: str = Field(..., min_length=2, max_length=64)
    label: str = Field(..., min_length=2, max_length=200)
    group_id: str = Field(..., min_length=2, max_length=64)
    geometry: str = Field(..., pattern="^(point|line|polygon)$")
    style_preset: str = Field(..., min_length=2, max_length=64)
    style: LayerStyleBodyExtended = Field(default_factory=LayerStyleBodyExtended)
    data: LayerDataBody
    capabilities: LayerCapabilitiesBody = Field(default_factory=LayerCapabilitiesBody)
    identify: Optional[IdentifyBody] = None
    hover: Optional[IdentifyBody] = None
    labels: Optional[LabelsBody] = None
    denue: Optional[DenueBody] = None
    search: Optional[SearchBody] = None
    spatial_analysis: Optional[SpatialAnalysisBody] = None
    tabular: Optional[TabularBody] = None
    overlay_key: Optional[str] = None
    checkbox_id: Optional[str] = None
    publication: Optional[PublicationBody] = None
    vigencia_source_key: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Fuente SVTI (denue, marco_geoestadistico, …). Opcional; si la tabla ya tiene fuente, se hereda.",
    )


def _http_from_value_error(exc: ValueError) -> HTTPException:
    raw = str(exc)
    if raw.startswith("VALIDATION:"):
        return HTTPException(
            status_code=400,
            detail={"ok": False, "error": "VALIDATION", "message": raw.split(":", 1)[1]},
        )
    if raw.startswith("LAYER_EXISTS:"):
        return HTTPException(
            status_code=409,
            detail={"ok": False, "error": "LAYER_EXISTS", "message": raw.split(":", 1)[1]},
        )
    if raw.startswith("LAYER_NOT_FOUND"):
        lid = raw.split(":", 1)[1] if ":" in raw else ""
        return HTTPException(
            status_code=404,
            detail={
                "ok": False,
                "error": "LAYER_NOT_FOUND",
                "message": f"Capa no encontrada{f' ({lid})' if lid else ''}",
            },
        )
    if raw == "LAYER_NOT_MANAGED":
        return HTTPException(
            status_code=403,
            detail={
                "ok": False,
                "error": "LAYER_NOT_MANAGED",
                "message": "Esta capa no se puede editar en Visor Studio",
            },
        )
    if raw == "MARCO_LOCKED":
        return HTTPException(
            status_code=403,
            detail={
                "ok": False,
                "error": "MARCO_LOCKED",
                "message": "El marco nacional (entidad/municipio) no se edita ni se quita desde Visor Studio",
            },
        )
    if raw == "SEED_DROP_FORBIDDEN":
        return HTTPException(
            status_code=403,
            detail={
                "ok": False,
                "error": "SEED_DROP_FORBIDDEN",
                "message": "Las capas del kit de la entidad se pueden despublicar, pero no borrar la tabla",
            },
        )
    if raw.startswith("UNKNOWN_GROUP:"):
        return HTTPException(
            status_code=400,
            detail={"ok": False, "error": "UNKNOWN_GROUP", "message": raw.split(":", 1)[1]},
        )
    if raw.startswith("GROUP_EXISTS:"):
        return HTTPException(
            status_code=409,
            detail={
                "ok": False,
                "error": "GROUP_EXISTS",
                "message": f"Ya existe un grupo con id «{raw.split(':', 1)[1]}»",
            },
        )
    if raw.startswith("GROUP_NOT_FOUND:"):
        return HTTPException(
            status_code=404,
            detail={
                "ok": False,
                "error": "GROUP_NOT_FOUND",
                "message": f"Grupo «{raw.split(':', 1)[1]}» no encontrado",
            },
        )
    if raw.startswith("GROUP_NOT_EMPTY:"):
        parts = raw.split(":")
        count = parts[2] if len(parts) > 2 else "?"
        return HTTPException(
            status_code=409,
            detail={
                "ok": False,
                "error": "GROUP_NOT_EMPTY",
                "message": f"El grupo aún tiene {count} capa(s). Muévalas a otro grupo o despublíquelas antes de eliminarlo.",
            },
        )
    if raw in ("INVALID_GROUP_ID", "INVALID_GROUP_LABEL"):
        messages = {
            "INVALID_GROUP_ID": "Identificador de grupo inválido (mín. 2 caracteres, minúsculas, números y _)",
            "INVALID_GROUP_LABEL": "Etiqueta del grupo inválida (mín. 2 caracteres)",
        }
        return HTTPException(
            status_code=400,
            detail={"ok": False, "error": raw, "message": messages.get(raw, raw)},
        )
    if raw.startswith("MARTIN_UNAVAILABLE:"):
        return HTTPException(
            status_code=503,
            detail={"ok": False, "error": "MARTIN_UNAVAILABLE", "message": "El servicio de mapa no está disponible"},
        )
    if raw == "INVALID_TABLE" or raw == "TABLE_NOT_FOUND":
        return HTTPException(
            status_code=404,
            detail={"ok": False, "error": raw, "message": "Tabla no encontrada en la base de datos"},
        )
    if raw.startswith("INVALID_TABLE:"):
        return HTTPException(
            status_code=400,
            detail={"ok": False, "error": "INVALID_TABLE", "message": raw.split(":", 1)[1]},
        )
    if raw.startswith("PROTECTED_TABLE:"):
        return HTTPException(
            status_code=403,
            detail={"ok": False, "error": "PROTECTED_TABLE", "message": raw.split(":", 1)[1]},
        )
    if raw.startswith("TABLE_IN_CATALOG:"):
        return HTTPException(
            status_code=409,
            detail={"ok": False, "error": "TABLE_IN_CATALOG", "message": raw.split(":", 1)[1]},
        )
    if raw == "TABLE_NOT_PUBLISHABLE":
        return HTTPException(
            status_code=403,
            detail={
                "ok": False,
                "error": raw,
                "message": "La tabla no está disponible para el mapa ni en el catálogo del visor",
            },
        )
    if raw == "INVALID_IDENTIFIER":
        return HTTPException(
            status_code=400,
            detail={"ok": False, "error": raw, "message": "Identificador SQL inválido"},
        )
    if raw == "INVALID_COLUMN" or raw == "COLUMN_NOT_FOUND":
        return HTTPException(
            status_code=404,
            detail={"ok": False, "error": raw, "message": "Columna no encontrada en la tabla"},
        )
    if raw.startswith("TABLE_EXISTS:"):
        return HTTPException(
            status_code=409,
            detail={"ok": False, "error": "TABLE_EXISTS", "message": f"La tabla {raw.split(':', 1)[1]} ya existe"},
        )
    if raw.startswith("MISSING_SIDECARS:"):
        missing = raw.split(":", 1)[1] if ":" in raw else ""
        return HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": "MISSING_SIDECARS",
                "message": f"Faltan archivos del shapefile: {missing or '.dbf/.shx'}",
            },
        )
    if raw.startswith("ICON_EXISTS:"):
        return HTTPException(
            status_code=409,
            detail={"ok": False, "error": "ICON_EXISTS", "message": f"El icono {raw.split(':', 1)[1]} ya existe"},
        )
    if raw in (
        "UNSUPPORTED_FORMAT",
        "ZIP_WITHOUT_SHP",
        "ZIP_PATH_TRAVERSAL",
        "SHP_NOT_FOUND",
        "EMPTY_FILE",
        "INVALID_SVG",
        "INVALID_SVG_SIZE",
        "INVALID_PNG",
        "INVALID_JPG",
        "INVALID_ICON_SIZE",
        "UNSUPPORTED_ICON_FORMAT",
        "INVALID_ICON_KEY",
        "EMPTY_BATCH",
        "INVALID_TABLE_NAME",
    ):
        messages = {
            "UNSUPPORTED_FORMAT": "Use .shp o .zip con shapefile",
            "ZIP_WITHOUT_SHP": "El ZIP no contiene archivo .shp",
            "ZIP_PATH_TRAVERSAL": "El ZIP contiene rutas no permitidas",
            "SHP_NOT_FOUND": "No se encontró .shp",
            "EMPTY_FILE": "Archivo vacío",
            "EMPTY_BATCH": "No hay capas para importar",
            "INVALID_TABLE_NAME": "Nombre de tabla inválido (use letras, números y _)",
            "INVALID_SVG": "El archivo debe ser SVG válido",
            "INVALID_SVG_SIZE": "SVG demasiado grande (máx. 512 KB)",
            "INVALID_PNG": "El archivo PNG no es válido",
            "INVALID_JPG": "El archivo JPG no es válido",
            "INVALID_ICON_SIZE": "Icono demasiado grande (máx. 2 MB)",
            "UNSUPPORTED_ICON_FORMAT": "Use SVG, PNG o JPG",
            "INVALID_ICON_KEY": "Clave inválida (minúsculas, números y _, empieza con letra)",
        }
        return HTTPException(
            status_code=400,
            detail={"ok": False, "error": raw, "message": messages.get(raw, raw)},
        )
    return HTTPException(status_code=400, detail={"ok": False, "error": "BAD_REQUEST", "message": raw})


def _http_from_layer_save_exc(exc: BaseException) -> HTTPException:
    """Mapea fallos de create/update capa a HTTP con mensaje usable en el wizard."""
    from http_errors import STABLE_500, http_500, http_write_failed

    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, ValueError):
        return _http_from_value_error(exc)
    if isinstance(exc, OSError):
        return http_write_failed(exc)
    try:
        from amigo.territory_resolver import TerritoryNotFoundError

        if isinstance(exc, TerritoryNotFoundError):
            return HTTPException(
                status_code=400,
                detail={
                    "ok": False,
                    "error": "TERRITORY",
                    "message": str(exc) or "Territorio / instancia no resuelto",
                },
            )
    except ImportError:
        pass
    hint = f"{type(exc).__name__}: {str(exc).strip()}"[:240]
    return http_500(
        error="LAYER_SAVE_FAILED",
        message=f"{STABLE_500} {hint}".strip(),
        log_exc=exc,
    )


def _http_from_runtime_error(exc: RuntimeError) -> HTTPException:
    from http_errors import STABLE_500, http_error

    raw = str(exc)
    if raw.startswith("OGR2OGR:"):
        return http_error(
            400, raw.split(":", 1)[1], error="SHP_IMPORT_FAILED"
        )
    return http_error(500, STABLE_500, error="SERVER_ERROR")


def _identify_fields_to_payload(fields: List[Union[str, IdentifyFieldBody]]) -> List[Any]:
    out: List[Any] = []
    for item in fields or []:
        if isinstance(item, str):
            col = item.strip()
            if col:
                out.append(col)
        else:
            col = (item.column or "").strip()
            if col:
                label = (item.label or "").strip()
                out.append({"column": col, "label": label or col})
    return out


def _body_to_payload(body: CreateLayerBody) -> Dict[str, Any]:
    style = {k: v for k, v in body.style.model_dump().items() if v is not None}
    data = {k: v for k, v in body.data.model_dump().items() if v is not None}
    if data.get("export_columns") == []:
        data.pop("export_columns", None)
    payload: Dict[str, Any] = {
        "layer_id": body.layer_id,
        "label": body.label,
        "group_id": body.group_id,
        "geometry": body.geometry,
        "style_preset": body.style_preset,
        "style": style,
        "data": data,
        "capabilities": body.capabilities.model_dump(),
    }
    if body.identify:
        identify: Dict[str, Any] = {}
        title = (body.identify.title or "").strip()
        if title:
            identify["title"] = title
        fields = _identify_fields_to_payload(body.identify.fields)
        if fields:
            identify["fields"] = fields
        if identify:
            payload["identify"] = identify
    if body.hover:
        hover: Dict[str, Any] = {}
        htitle = (body.hover.title or "").strip()
        if htitle:
            hover["title"] = htitle
        hfields = _identify_fields_to_payload(body.hover.fields)
        if hfields:
            hover["fields"] = hfields
        if hover:
            payload["hover"] = hover
    has_parts = bool(body.labels and body.labels.parts)
    has_field = bool(body.labels and (body.labels.field or "").strip())
    if body.labels and body.labels.enabled is not False and (has_parts or has_field):
        payload["labels"] = {
            "enabled": True,
            "minzoom": body.labels.minzoom,
            "above_icon": body.labels.above_icon,
            "color": body.labels.color,
        }
        if body.labels.color_claro:
            payload["labels"]["color_claro"] = body.labels.color_claro
        if has_field:
            payload["labels"]["field"] = body.labels.field.strip()
        if has_parts:
            parts_out = []
            for p in body.labels.parts or []:
                item: Dict[str, Any] = {"type": p.type}
                if p.type in ("newline", "nl"):
                    item["type"] = "newline"
                    item["value"] = "\n"
                elif p.type == "text":
                    item["value"] = p.value if p.value is not None else ""
                else:
                    col = (p.column or p.field or "").strip()
                    if not col:
                        continue
                    item["column"] = col
                parts_out.append(item)
            if parts_out:
                payload["labels"]["parts"] = parts_out
                if not payload["labels"].get("field"):
                    for pp in parts_out:
                        if pp.get("type") == "field" and pp.get("column"):
                            payload["labels"]["field"] = pp["column"]
                            break
        if body.labels.offset is not None and len(body.labels.offset) >= 2:
            payload["labels"]["offset"] = [
                float(body.labels.offset[0]),
                float(body.labels.offset[1]),
            ]
        if body.labels.source:
            payload["labels"]["source"] = body.labels.source.strip()
    if body.denue and str((body.data.table or "")).lower() == "c_denue":
        payload["denue"] = body.denue.model_dump()
    if body.search and body.search.enabled:
        search = {k: v for k, v in body.search.model_dump().items() if v is not None}
        if search.get("name_column"):
            payload["search"] = search
    if body.spatial_analysis and body.capabilities.spatial_analysis:
        spatial = {k: v for k, v in body.spatial_analysis.model_dump().items() if v is not None}
        if spatial:
            payload["spatial_analysis"] = spatial
    if body.tabular and body.capabilities.tabular:
        tabular = {k: v for k, v in body.tabular.model_dump().items() if v is not None}
        if tabular:
            payload["tabular"] = tabular
    if body.overlay_key:
        payload["overlay_key"] = body.overlay_key
    if body.checkbox_id:
        payload["checkbox_id"] = body.checkbox_id
    if body.publication is not None:
        pub = {
            k: v
            for k, v in body.publication.model_dump().items()
            if v is not None and str(v).strip() != ""
        }
        if pub:
            payload["publication"] = pub
    vsk = (body.vigencia_source_key or "").strip()
    if vsk:
        payload["vigencia_source_key"] = vsk
    return payload


@router.get("/meta")
def visor_admin_meta(_user: Dict[str, Any] = Depends(require_admin_user)) -> Dict[str, Any]:
    return {"ok": True, **admin_meta()}


@router.get("/tables")
def visor_admin_tables(_user: Dict[str, Any] = Depends(require_admin_user)) -> Dict[str, Any]:
    try:
        payload = list_publishable_tables_with_meta()
    except RuntimeError as exc:
        raise _http_from_value_error(ValueError(str(exc))) from exc
    return {"ok": True, **payload}


@router.post("/tables/discover")
def visor_admin_discover_tables(
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Fase C: reescanea geo.c_* no catalogadas y registra DETECTED/INVALID."""
    try:
        uid = int(user["id"])
    except (KeyError, TypeError, ValueError):
        uid = None
    result = run_geo_table_discovery(user_id=uid)
    created = int(result.get("created") or 0)
    invalid = int(result.get("invalid") or 0)
    if created and not invalid:
        msg = f"Se registraron {created} capa(s) detectada(s)."
    elif created:
        msg = (
            f"Se registraron {created} capa(s); {invalid} inválida(s) "
            "(sin gid, geometría o SRID)."
        )
    else:
        msg = "No había tablas nuevas que registrar."
    return {"ok": True, **result, "message": msg}


@router.get("/tables/{table_name}/columns")
def visor_admin_table_columns(
    table_name: str, user: Dict[str, Any] = Depends(require_admin_user)
) -> Dict[str, Any]:
    try:
        columns = list_table_columns(table_name)
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    try:
        record_configuring(table_name, user_id=int(user["id"]))
    except (KeyError, TypeError, ValueError):
        pass
    return {"ok": True, "table": table_name, "columns": columns}


@router.get("/tables/{table_name}/columns/{column_name}/distinct")
def visor_admin_column_distinct(
    table_name: str,
    column_name: str,
    limit: int = 32,
    _user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    try:
        result = list_column_distinct_values(table_name, column_name, limit=limit)
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    return {"ok": True, **result}


@router.get("/tables/{table_name}/status")
def visor_admin_table_status(table_name: str, _user: Dict[str, Any] = Depends(require_admin_user)) -> Dict[str, Any]:
    try:
        status = table_publish_status(table_name)
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    return {"ok": True, **status}


@router.post("/tables/{table_name}/wait-martin")
async def visor_admin_wait_martin(
    table_name: str,
    timeout_s: Optional[float] = None,
    _user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Espera a que Martin descubra la tabla (reload_interval); no reinicia el contenedor."""
    import asyncio

    try:
        result = await asyncio.to_thread(wait_table_in_martin, table_name, timeout_s)
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    if result.get("in_martin"):
        msg = f"Capa lista para el mapa ({result.get('waited_ms', 0)} ms)."
    elif not result.get("martin_available"):
        msg = "El servicio de mapa no está disponible. Espere unos segundos y compruebe de nuevo."
    else:
        from visor_martin_status import martin_publication_flags

        hint = int(martin_publication_flags().get("reload_interval_hint_s") or 10)
        msg = (
            f"La capa aún se está preparando para el mapa (~{hint} s). "
            "Pulse Comprobar de nuevo si hace falta."
        )
    return {"ok": bool(result.get("in_martin")), **result, "message": msg}


@router.get("/audit")
def visor_admin_audit_log(
    limit: int = 50,
    offset: int = 0,
    action: Optional[str] = None,
    layer_id: Optional[str] = None,
    table: Optional[str] = None,
    _user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    try:
        result = list_catalog_audit(
            limit=limit,
            offset=offset,
            action=action,
            layer_id=layer_id,
            table=table,
        )
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    return {"ok": True, **result}


@router.get("/tables/{table_name}/indexes")
def visor_admin_table_indexes(table_name: str, _user: Dict[str, Any] = Depends(require_admin_user)) -> Dict[str, Any]:
    try:
        result = list_table_indexes(table_name)
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    return {"ok": True, **result}


@router.get("/search/health")
def visor_admin_search_health(_user: Dict[str, Any] = Depends(require_admin_user)) -> Dict[str, Any]:
    """Diagnóstico de fuentes del buscador vs geo de la instancia activa.

    Códigos por fuente: ok | relation_missing | trgm_index_missing.
    Reparable desde Studio (cargar tabla / crear gin_trgm / desactivar search).
    """
    try:
        result = diagnose_search_sources()
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    return {"ok": True, **result}


def _compact_reconcile_payload(meta: Dict[str, Any], *, reason: str = "") -> Dict[str, Any]:
    """Respuesta corta para UI (sin validation.results completo)."""
    pv = meta.get("publication_views") if isinstance(meta.get("publication_views"), dict) else {}
    filtered = pv.get("filtered_layers") if isinstance(pv.get("filtered_layers"), dict) else {}
    federated = pv.get("filtered_layers_federated")
    if not isinstance(federated, list):
        federated = []
    fed_ok = sum(1 for f in federated if isinstance(f, dict) and f.get("ok"))
    fed_fail = sum(
        1
        for f in federated
        if isinstance(f, dict) and f.get("ok") is False and not f.get("skipped")
    )
    validation = meta.get("validation") if isinstance(meta.get("validation"), dict) else {}
    return {
        "ok": bool(meta.get("ok", True)),
        "status": meta.get("status"),
        "reason": reason or None,
        "message": meta.get("message"),
        "gro_count": meta.get("gro_count"),
        "core_count": meta.get("core_count"),
        "validation_ok": validation.get("ok"),
        "validation_invalid_count": validation.get("invalid_count"),
        "publication_views": {
            "ok": pv.get("ok"),
            "gro_created": pv.get("gro_created"),
            "core_created": pv.get("core_created"),
            "core_failed": pv.get("core_failed"),
            "filtered_layers": {
                "ok": filtered.get("ok"),
                "created_count": len(filtered.get("created") or []),
                "failed_count": len(filtered.get("failed") or []),
                "failed": (filtered.get("failed") or [])[:12],
            },
            "filtered_layers_federated": {
                "targets": len(federated),
                "ok_count": fed_ok,
                "failed_count": fed_fail,
                "items": [
                    {
                        "cve_ent": f.get("cve_ent"),
                        "database_name": f.get("database_name"),
                        "ok": f.get("ok"),
                        "created_count": len(f.get("created") or []),
                        "failed_count": len(f.get("failed") or []),
                        "error": f.get("error"),
                    }
                    for f in federated
                    if isinstance(f, dict)
                ],
            },
        },
        "bootstrap": {
            "status": (meta.get("bootstrap") or {}).get("status"),
            "needs_martin_reload": (meta.get("bootstrap") or {}).get("needs_martin_reload"),
            "needs_martin_restart": (meta.get("bootstrap") or {}).get("needs_martin_restart"),
        },
    }


@router.post("/martin/reconcile")
def visor_admin_martin_reconcile(
    body: Optional[MartinReconcileBody] = None,
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Reconcile Martin confirmado desde Studio (SHP / Data Refresh / bandeja / manual).

    Regenera vistas tiles.* shared + filtered (catálogo) y federadas.
    """
    reason = str((body.reason if body else None) or "").strip().lower() or "manual"
    try:
        from amigo.martin.tile_publication import reconcile_all

        meta = reconcile_all(validate_pg=True, smoke=False, apply_grants=True)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={
                "ok": False,
                "error": "MARTIN_RECONCILE_FAILED",
                "message": str(exc),
                "reason": reason,
            },
        ) from exc
    try:
        from visor_catalog_admin_service import record_audit

        record_audit(
            int(user["id"]),
            "martin_reconcile",
            None,
            None,
            {"reason": reason, "status": meta.get("status"), "ok": meta.get("ok")},
        )
    except Exception:
        pass
    return _compact_reconcile_payload(meta, reason=reason)


@router.post("/search/ensure-indexes")
def visor_admin_search_ensure_indexes(
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Crea índices gin_trgm faltantes para todas las fuentes search de la instancia."""
    try:
        result = ensure_search_trgm_indexes(only_missing=True)
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    try:
        record_indexes_audit(
            int(user["id"]),
            "search_ensure",
            {
                "created": result.get("tables") or [],
                "skipped": [],
                "errors": [
                    {"message": f"{result.get('error_total', 0)} error(es) en ensure"}
                ]
                if result.get("error_total")
                else [],
            },
        )
    except Exception:
        pass
    return {
        "ok": bool(result.get("ok")),
        "message": (
            f"Índices buscador: {result.get('created_total', 0)} creado(s), "
            f"{result.get('skipped_total', 0)} omitido(s), "
            f"{result.get('error_total', 0)} error(es)."
        ),
        **result,
    }


@router.post("/tables/{table_name}/indexes/plan")
def visor_admin_table_index_plan(
    table_name: str,
    body: CreateLayerBody,
    _user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    try:
        payload = _body_to_payload(body)
        if (payload.get("data") or {}).get("table", "").lower() != table_name.strip().lower():
            raise ValueError("VALIDATION:La tabla del cuerpo no coincide con la URL")
        result = build_index_plan(table_name, payload)
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    return {"ok": True, **result}


@router.post("/tables/{table_name}/indexes")
def visor_admin_apply_table_indexes(
    table_name: str,
    body: ApplyIndexesBody,
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    if not body.items:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "EMPTY_ITEMS", "message": "Indique al menos un índice a crear"},
        )
    try:
        items = [item.model_dump() for item in body.items]
        result = apply_table_indexes(table_name, items, only_missing=body.only_missing)
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    try:
        record_indexes_audit(int(user["id"]), table_name.strip(), result)
    except (KeyError, TypeError, ValueError):
        pass
    created_n = len(result.get("created") or [])
    skipped_n = len(result.get("skipped") or [])
    err_n = len(result.get("errors") or [])
    if created_n:
        msg = f"Se crearon {created_n} índice(s)."
    elif err_n:
        msg = "No se pudo crear ningún índice."
    else:
        msg = f"No hubo cambios ({skipped_n} ya existían)."
    return {"ok": err_n == 0, **result, "message": msg}


async def _read_shp_upload_files(
    request: Request,
    files: List[UploadFile],
) -> Dict[str, Tuple[bytes, str]]:
    if not files:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "EMPTY_UPLOAD", "message": "Seleccione al menos un archivo"},
        )
    max_files = visor_shp_max_batch_files()
    if len(files) > max_files:
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": "TOO_MANY_FILES",
                "message": f"Máximo {max_files} archivos por carga",
            },
        )
    from pathlib import Path

    uploads: Dict[str, Tuple[bytes, str]] = {}
    for upload in files:
        content = await read_upload_limited(
            upload,
            max_bytes=visor_shp_max_bytes(),
            label="shapefile",
            request=request,
        )
        name = Path(upload.filename or "upload.shp").name
        key = name
        if key in uploads:
            stem = Path(name).stem
            ext = Path(name).suffix
            n = 2
            while f"{stem}_{n}{ext}" in uploads:
                n += 1
            key = f"{stem}_{n}{ext}"
        uploads[key] = (content, key)
    return uploads


async def _publish_shp_table_only(tbl: str) -> Dict[str, Any]:
    import asyncio

    bootstrap: Dict[str, Any] = {}
    if not tbl:
        return bootstrap
    try:
        from amigo.martin.settings import is_manifest_mode, uses_tiles_hot_reload

        if uses_tiles_hot_reload():
            from amigo.martin.tile_publication import publish_resource

            pub = await asyncio.to_thread(
                publish_resource,
                tbl,
                validate_pg=True,
                smoke=False,
                apply_grants=True,
            )
            if pub.get("status") == "PUBLISHED":
                bootstrap = pub.get("bootstrap") if isinstance(pub.get("bootstrap"), dict) else {}
        elif is_manifest_mode():
            from amigo.martin.publisher import publish_table_to_martin

            bootstrap = await asyncio.to_thread(
                publish_table_to_martin, tbl, None, apply_grants=True
            )
    except Exception:
        pass
    return bootstrap


def _shp_martin_wait_timeout(*, table_count: int = 1) -> float:
    from visor_martin_status import martin_publication_flags

    hint = int(martin_publication_flags().get("reload_interval_hint_s") or 10)
    if table_count <= 1:
        return min(25.0, float(hint) + 8.0)
    return min(45.0, float(hint) + 4.0 + table_count * 1.5)


async def _martin_status_batch(
    tables: List[str],
    bootstraps: Dict[str, Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """Espera compartida tras batch: un solo ciclo de poll, no timeout × N."""
    import asyncio
    import time

    from visor_martin_ready import martin_has_table
    from visor_martin_status import martin_publication_flags, martin_status_from_wait

    if not tables:
        return {}

    flags = martin_publication_flags()
    if not flags.get("uses_hot_reload"):
        out: Dict[str, Dict[str, Any]] = {}
        for tbl in tables:
            wait = await asyncio.to_thread(wait_table_in_martin, tbl, timeout_s=8)
            out[tbl] = martin_status_from_wait(wait, bootstrap=bootstraps.get(tbl))
        return out

    timeout = _shp_martin_wait_timeout(table_count=len(tables))
    interval = 1.5
    started = time.monotonic()
    statuses: Dict[str, Dict[str, Any]] = {}
    pending = set(tables)

    while pending and (time.monotonic() - started) < timeout:
        for tbl in list(pending):
            try:
                found = await asyncio.to_thread(martin_has_table, tbl)
            except Exception:
                found = False
            if found:
                wait = {
                    "table": tbl,
                    "in_martin": True,
                    "martin_available": True,
                    "timed_out": False,
                    "waited_ms": int((time.monotonic() - started) * 1000),
                    "attempts": 1,
                }
                statuses[tbl] = martin_status_from_wait(wait, bootstrap=bootstraps.get(tbl))
                pending.discard(tbl)
        if pending:
            await asyncio.sleep(interval)

    for tbl in pending:
        wait = {
            "table": tbl,
            "in_martin": False,
            "martin_available": True,
            "timed_out": True,
            "waited_ms": int((time.monotonic() - started) * 1000),
            "attempts": 1,
        }
        statuses[tbl] = martin_status_from_wait(wait, bootstrap=bootstraps.get(tbl))

    return statuses


async def _martin_status_immediate(
    tables: List[str],
    bootstraps: Dict[str, Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """Estado Martin sin bloquear: comprobación puntual tras publicar."""
    import asyncio

    from visor_martin_ready import martin_has_table
    from visor_martin_status import martin_status_from_wait

    out: Dict[str, Dict[str, Any]] = {}
    for tbl in tables:
        try:
            found = await asyncio.to_thread(martin_has_table, tbl)
        except Exception:
            found = False
        wait = {
            "table": tbl,
            "in_martin": found,
            "martin_available": True,
            "timed_out": False,
            "waited_ms": 0,
        }
        out[tbl] = martin_status_from_wait(wait, bootstrap=bootstraps.get(tbl))
    return out


async def _martin_after_shp_import(tbl: str) -> Dict[str, Any]:
    bootstrap = await _publish_shp_table_only(tbl)
    result: Dict[str, Any] = {"table": tbl, "bootstrap": bootstrap}
    if not tbl:
        return result

    import asyncio

    timeout = _shp_martin_wait_timeout(table_count=1)
    wait = await asyncio.to_thread(wait_table_in_martin, tbl, timeout_s=timeout)
    from visor_martin_status import martin_status_from_wait

    martin_status = martin_status_from_wait(wait, bootstrap=bootstrap or None)
    result.update(martin_status)
    result["martin_attempts"] = martin_status.get("attempts")
    result["martin_timed_out"] = bool(martin_status.get("timed_out"))
    return result


def _shp_import_user_message(result: Dict[str, Any]) -> str:
    if result.get("in_martin"):
        return "Shapefile importado y listo para el mapa. Puede publicar la capa."
    if result.get("needs_martin_restart"):
        return (
            "Shapefile importado y catálogo Martin regenerado. "
            "Reinicie martin_thematic: docker compose restart martin_thematic"
        )
    if result.get("needs_martin_reload") or result.get("pending_martin"):
        return str(
            result.get("message")
            or "Shapefile importado. La capa se preparará para el mapa en unos segundos."
        )
    if not result.get("martin_available"):
        return (
            "Shapefile importado, pero el servicio de mapa no está disponible. "
            "Use Comprobar de nuevo en el asistente."
        )
    return (
        "Shapefile importado. La capa aún se está preparando para el mapa; "
        "el asistente seguirá comprobando automáticamente."
    )


@router.post("/upload/shp/discover")
async def visor_admin_discover_shp(
    request: Request,
    files: List[UploadFile] = File(...),
    _user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    import asyncio

    uploads = await _read_shp_upload_files(request, files)
    try:
        items = await asyncio.to_thread(discover_uploads, list(uploads.values()))
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    return {
        "ok": True,
        "items": items,
        "count": len(items),
        "source_files": sorted(uploads.keys()),
        "message": f"Se detectaron {len(items)} shapefile(s). Revise los nombres de tabla antes de importar.",
    }


@router.post("/upload/shp/batch")
async def visor_admin_batch_upload_shp(
    request: Request,
    files: List[UploadFile] = File(...),
    assignments: str = Form(...),
    wait_martin: bool = Form(False),
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    import asyncio
    import json

    uploads = await _read_shp_upload_files(request, files)
    try:
        payload = json.loads(assignments or "[]")
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "INVALID_JSON", "message": "Asignaciones inválidas"},
        ) from exc
    if not isinstance(payload, list):
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "INVALID_JSON", "message": "Asignaciones debe ser un arreglo"},
        )

    try:
        batch = await asyncio.to_thread(import_shapefile_batch, uploads, payload)
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc

    import time

    ok_tables = [
        str(row.get("table"))
        for row in (batch.get("results") or [])
        if row.get("ok") and row.get("table")
    ]
    bootstraps: Dict[str, Dict[str, Any]] = {}
    for tbl in ok_tables:
        bootstraps[tbl] = await _publish_shp_table_only(tbl)

    martin_started = time.monotonic()
    if wait_martin:
        martin_by_table = await _martin_status_batch(ok_tables, bootstraps)
    else:
        martin_by_table = await _martin_status_immediate(ok_tables, bootstraps)
    martin_waited_ms = int((time.monotonic() - martin_started) * 1000)

    enriched: List[Dict[str, Any]] = []
    for row in batch.get("results") or []:
        item = dict(row)
        if item.get("ok") and item.get("table"):
            tbl = str(item["table"])
            martin = martin_by_table.get(tbl) or {}
            item.update(
                {
                    k: martin.get(k)
                    for k in (
                        "in_martin",
                        "pending_martin",
                        "needs_martin_restart",
                        "needs_martin_reload",
                        "martin_available",
                        "martin_message",
                        "message",
                        "martin_bootstrap_warning",
                        "martin_timed_out",
                        "waited_ms",
                    )
                    if k in martin
                }
            )
            item["user_message"] = _shp_import_user_message({**item, **martin})
            try:
                record_shp_import_audit(
                    int(user["id"]),
                    table=tbl,
                    filename=str(item.get("source_file") or ""),
                    feature_count=int(item.get("feature_count") or 0),
                    geometry=str(item.get("geometry") or ""),
                )
                lc = record_after_shp_import(
                    tbl,
                    user_id=int(user["id"]),
                    filename=str(item.get("source_file") or ""),
                    feature_count=int(item.get("feature_count") or 0),
                    geometry=str(item.get("geometry") or ""),
                )
                if lc:
                    item["lifecycle"] = lifecycle_public_payload(lc)
            except (KeyError, TypeError, ValueError):
                pass
        enriched.append(item)

    ok_count = sum(1 for r in enriched if r.get("ok"))
    err_count = len(enriched) - ok_count
    summary = build_shp_import_summary(enriched, waited_ms=martin_waited_ms)
    if ok_count and not err_count:
        if wait_martin:
            msg = (
                f"Importadas {ok_count} capa(s) · {summary.get('total_features', 0)} elementos. "
                f"Listas en mapa: {summary.get('in_martin', 0)} · "
                f"preparando: {summary.get('pending_martin', 0)}."
            )
        else:
            from visor_martin_status import martin_publication_flags

            hint = int(martin_publication_flags().get("reload_interval_hint_s") or 10)
            msg = (
                f"Importadas {ok_count} capa(s) · {summary.get('total_features', 0)} elementos en PostGIS. "
                f"El mapa las incorpora en ~{hint} s (comprobación en segundo plano)."
            )
    elif ok_count:
        msg = f"Importadas {ok_count} capa(s); {err_count} con error. Revise la tabla de resultados."
    else:
        msg = "No se importó ninguna capa. Revise los errores."

    return {
        "ok": ok_count > 0,
        "results": enriched,
        "summary": summary,
        "ok_count": ok_count,
        "error_count": err_count,
        "total": len(enriched),
        "message": msg,
        "postgis_done": True,
        "martin_waited_ms": martin_waited_ms,
    }


@router.post("/upload/shp")
async def visor_admin_upload_shp(
    request: Request,
    file: UploadFile = File(...),
    table_name: Optional[str] = Form(None),
    dbf_encoding: Optional[str] = Form("auto"),
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    import asyncio

    content = await read_upload_limited(
        file,
        max_bytes=visor_shp_max_bytes(),
        label="shapefile",
        request=request,
    )
    try:
        result = await asyncio.to_thread(
            import_shapefile,
            content,
            file.filename or "upload.shp",
            table_name,
            dbf_encoding,
        )
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    except RuntimeError as exc:
        raise _http_from_runtime_error(exc) from exc
    tbl = str(result.get("table") or "")
    merged = await _martin_after_shp_import(tbl)
    result = {**result, **merged}
    try:
        record_shp_import_audit(
            int(user["id"]),
            table=str(result.get("table") or table_name or ""),
            filename=file.filename or "upload.shp",
            feature_count=int(result.get("feature_count") or 0),
            geometry=str(result.get("geometry") or ""),
        )
        lc = record_after_shp_import(
            str(result.get("table") or table_name or ""),
            user_id=int(user["id"]),
            filename=file.filename or "upload.shp",
            feature_count=int(result.get("feature_count") or 0),
            geometry=str(result.get("geometry") or ""),
        )
        if lc:
            result["lifecycle"] = lifecycle_public_payload(lc)
    except (KeyError, TypeError, ValueError):
        pass
    return {
        "ok": True,
        **result,
        "message": _shp_import_user_message(result),
    }


@router.post("/upload/icon")
async def visor_admin_upload_icon(
    file: UploadFile = File(...),
    icon_key: str = Form(...),
    label: Optional[str] = Form(None),
    overwrite: bool = Form(False),
    _user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    content = await file.read()
    try:
        result = register_custom_icon(
            icon_key,
            label or icon_key,
            content,
            overwrite=overwrite,
            filename=file.filename or "",
        )
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail={"ok": False, "error": "ICON_SAVE_FAILED", "message": str(exc)}) from exc
    return {"ok": True, **result, "message": "Icono registrado. Recargue el visor (Ctrl+F5)."}


@router.post("/validate")
def visor_admin_validate(body: CreateLayerBody, _user: Dict[str, Any] = Depends(require_admin_user)) -> Dict[str, Any]:
    result = validate_new_layer(_body_to_payload(body))
    return {"ok": True, **result}


@router.get("/groups")
def visor_admin_list_groups(_user: Dict[str, Any] = Depends(require_admin_user)) -> Dict[str, Any]:
    return {"ok": True, "groups": list_catalog_groups()}


@router.post("/groups")
def visor_admin_create_group(
    body: CreateGroupBody,
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    try:
        result = create_group_from_payload(body.model_dump(), int(user["id"]))
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    return {
        "ok": True,
        **result,
        "message": "Grupo creado. Ya puede asignar capas a este apartado al publicar o editar.",
    }


@router.patch("/groups/{group_id}")
def visor_admin_update_group(
    group_id: str,
    body: UpdateGroupBody,
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    try:
        result = update_catalog_group_label(group_id, body.label, int(user["id"]))
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    return {"ok": True, **result, "message": "Nombre del grupo actualizado."}


@router.delete("/groups/{group_id}")
def visor_admin_delete_group(
    group_id: str,
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    try:
        result = delete_catalog_group(group_id, int(user["id"]))
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    return {"ok": True, **result, "message": "Grupo eliminado del catálogo."}


@router.get("/layers")
def visor_admin_list_layers(_user: Dict[str, Any] = Depends(require_admin_user)) -> Dict[str, Any]:
    return {"ok": True, "layers": list_managed_layers()}


@router.get("/layers/{layer_id}")
def visor_admin_get_layer(layer_id: str, _user: Dict[str, Any] = Depends(require_admin_user)) -> Dict[str, Any]:
    try:
        detail = get_layer_admin_detail(layer_id)
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    return {"ok": True, **detail}


@router.put("/layers/{layer_id}")
def visor_admin_update_layer(
    layer_id: str,
    body: CreateLayerBody,
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    try:
        result = update_layer_from_payload(layer_id, _body_to_payload(body), int(user["id"]))
    except Exception as exc:
        raise _http_from_layer_save_exc(exc) from exc
    return {"ok": True, **result, "message": "Capa actualizada. Recargue el visor (Ctrl+F5)."}


@router.delete("/layers/{layer_id}")
async def visor_admin_delete_layer(
    layer_id: str,
    drop_table: bool = False,
    wait_martin: bool = False,
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    import asyncio

    try:
        result = await asyncio.to_thread(
            delete_managed_layer,
            layer_id,
            int(user["id"]),
            drop_table=drop_table,
            wait_martin=wait_martin,
        )
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    if drop_table:
        gone = (result.get("martin") or {}).get("gone_from_martin")
        if gone:
            msg = "Capa eliminada del visor y de la base de datos."
        else:
            msg = (
                "Capa eliminada del visor y de la base de datos. "
                "El mapa dejará de mostrarla en unos segundos."
            )
    else:
        msg = "Capa quitada del visor (los datos se conservan)."
    return {"ok": True, **result, "message": msg}


@router.delete("/tables/{table_name}")
async def visor_admin_drop_table(
    table_name: str,
    wait_martin: bool = False,
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    """Borra una tabla huérfana (no publicada en catalog.json)."""
    import asyncio

    try:
        result = await asyncio.to_thread(
            drop_orphan_postgis_table,
            table_name,
            int(user["id"]),
            wait_martin=wait_martin,
        )
    except ValueError as exc:
        raise _http_from_value_error(exc) from exc
    gone = (result.get("martin") or {}).get("gone_from_martin")
    msg = (
        "Tabla eliminada de la base de datos."
        + (
            " Ya no aparece en el mapa."
            if gone
            else " El mapa dejará de mostrarla en unos segundos."
        )
    )
    return {**result, "message": msg}


@router.post("/layers")
def visor_admin_create_layer(
    body: CreateLayerBody,
    user: Dict[str, Any] = Depends(require_admin_user),
) -> Dict[str, Any]:
    try:
        result = create_layer_from_payload(_body_to_payload(body), int(user["id"]))
    except Exception as exc:
        raise _http_from_layer_save_exc(exc) from exc
    return {"ok": True, **result, "message": "Capa publicada. Recargue el visor (Ctrl+F5)."}
