"""API REST del Cartography Engine (sin lógica de dibujo)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from auth.deps import require_admin_user
from auth.rate_limit import enforce_cartography_generate_rate_limit
from cartography_engine.models import (
    CartographyError,
    CustomCloneBody,
    CustomDraftBody,
    CustomPreviewBody,
    CustomPublishBody,
    DatasourceRegisterBody,
    DatasourceUpdateBody,
    GenerateMapRequest,
    HealthResponse,
    InstanceOverrideBody,
    ProductDraftBody,
    ProductPreviewBody,
    ProductPublishBody,
    ProductRestoreBody,
    ProductRestoreFactoryBody,
    ProductValidateBody,
    QgisSymbolRequest,
)
from http_errors import http_500, http_error

router = APIRouter(tags=["cartography"])


def _user_label(user: Any) -> Optional[str]:
    if user is None:
        return None
    for attr in ("username", "email", "sub", "id"):
        val = getattr(user, attr, None)
        if val:
            return str(val)
    if isinstance(user, dict):
        for key in ("username", "email", "sub", "id"):
            if user.get(key):
                return str(user[key])
    return None


@router.get("/cartography/health", response_model=HealthResponse)
@router.get("/api/cartography/health", response_model=HealthResponse)
def cartography_health():
    from cartography_engine.services import health_payload

    return health_payload()


@router.get("/api/cartography/contracts")
@router.get("/cartography/contracts")
def cartography_contracts(_user=Depends(require_admin_user)):
    from cartography_engine.engine_contracts import contracts_public_payload

    return {"ok": True, **contracts_public_payload()}


@router.get("/api/cartography/metrics")
@router.get("/cartography/metrics")
def cartography_metrics(
    limit: int = Query(20, ge=1, le=40),
    _user=Depends(require_admin_user),
):
    from cartography_engine.render_metrics import metrics_public_payload, recent_renders

    payload = metrics_public_payload()
    payload["recent"] = recent_renders(limit=limit)
    return {"ok": True, **payload}


@router.get("/api/cartography/datasources")
@router.get("/cartography/datasources")
def cartography_datasources(_user=Depends(require_admin_user)):
    from cartography_engine.data_source_registry import registry_public_payload

    return {"ok": True, **registry_public_payload()}


@router.get("/api/cartography/datasources/discover")
@router.get("/cartography/datasources/discover")
def cartography_datasources_discover(_user=Depends(require_admin_user)):
    """Combos Studio: schemas + tablas con geometría en BD cartography."""
    from cartography_engine.managed_datasources import discover_registerable_tables

    return discover_registerable_tables()


@router.get("/api/cartography/datasources/columns")
@router.get("/cartography/datasources/columns")
def cartography_datasources_columns(
    source_id: str = Query(..., min_length=1, max_length=130),
    _user=Depends(require_admin_user),
):
    """Columnas atributivas de una fuente (combo campo de etiqueta en Studio)."""
    try:
        from cartography_engine.managed_datasources import list_source_columns

        return list_source_columns(source_id)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


# --- P9 Data Ops (ciclo de datos propio de Cartography; ≠ Data Refresh portal) ---


class DataOpsRefreshBody(BaseModel):
    schema_name: str = Field(..., min_length=1, max_length=64)
    table: str = Field(..., min_length=1, max_length=64)


@router.get("/api/cartography/data-ops/status")
@router.get("/cartography/data-ops/status")
def cartography_data_ops_status(_user=Depends(require_admin_user)):
    from cartography_engine.cartography_data_ops import data_ops_snapshot

    return data_ops_snapshot()


@router.post("/api/cartography/data-ops/refresh")
@router.post("/cartography/data-ops/refresh")
def cartography_data_ops_refresh(
    body: DataOpsRefreshBody, _user=Depends(require_admin_user)
):
    """Rematerializa una capa atlas en GroSIG_Cartography (FDW). No toca Data Refresh."""
    try:
        from cartography_engine.cartography_data_ops import refresh_atlas_layer

        return refresh_atlas_layer(body.schema_name, body.table)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.post("/api/cartography/data-ops/upload")
@router.post("/cartography/data-ops/upload")
async def cartography_data_ops_upload(
    schema_name: str = Form(...),
    table: str = Form(...),
    file: UploadFile = File(...),
    dbf_encoding: Optional[str] = Form("auto"),
    _user=Depends(require_admin_user),
):
    """
    Sube SHP/ZIP y reemplaza (o crea) una capa del catálogo en GroSIG_Cartography.
    Independiente de Data Refresh / Visor.
    """
    try:
        from cartography_engine.cartography_data_ops import upload_replace_layer

        content = await file.read()
        enc = (dbf_encoding or "auto").strip()
        if enc.lower() in ("", "auto", "none"):
            enc_arg = None
        else:
            enc_arg = enc
        return upload_replace_layer(
            schema_name,
            table,
            content=content,
            filename=file.filename or "upload.zip",
            dbf_encoding=enc_arg,
        )
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc
    except Exception as exc:
        raise http_500(error="CARTOGRAPHY_UPLOAD_FAILED", log_exc=exc) from exc


@router.post("/api/cartography/datasources")
@router.post("/cartography/datasources")
def cartography_datasources_register(
    body: DatasourceRegisterBody, _user=Depends(require_admin_user)
):
    """Alta de fuente managed (o restaurar builtin soft-disabled)."""
    try:
        from cartography_engine.managed_datasources import register_managed_source

        return register_managed_source(
            body.source_id,
            label=body.label,
            backend=body.backend,
            geom_kind=body.geom_kind or "auto",
            notes=body.notes,
            enabled=bool(body.enabled),
            user=_user_label(_user),
            verify=bool(body.verify),
        )
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.put("/api/cartography/datasources/{source_id:path}")
@router.put("/cartography/datasources/{source_id:path}")
def cartography_datasources_update(
    source_id: str,
    body: DatasourceUpdateBody,
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.managed_datasources import update_managed_source

        return update_managed_source(
            source_id,
            label=body.label,
            enabled=body.enabled,
            geom_kind=body.geom_kind,
            notes=body.notes,
            user=_user_label(_user),
        )
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.delete("/api/cartography/datasources/{source_id:path}")
@router.delete("/cartography/datasources/{source_id:path}")
def cartography_datasources_delete(
    source_id: str, _user=Depends(require_admin_user)
):
    """Borra managed o soft-desactiva builtin."""
    try:
        from cartography_engine.managed_datasources import delete_or_disable_source

        return delete_or_disable_source(source_id)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.get("/api/cartography/instance-overrides")
@router.get("/cartography/instance-overrides")
def cartography_instance_overrides_list(_user=Depends(require_admin_user)):
    from cartography_engine.instance_overrides import (
        load_overrides_doc,
        overrides_public_summary,
    )

    doc = load_overrides_doc()
    return {
        "ok": True,
        "summary": overrides_public_summary(),
        "instances": doc.get("instances") or {},
    }


@router.get("/api/cartography/instance-overrides/{cve_ent}")
@router.get("/cartography/instance-overrides/{cve_ent}")
def cartography_instance_override_get(
    cve_ent: str, _user=Depends(require_admin_user)
):
    from cartography_engine.instance_overrides import get_instance_override

    return {"ok": True, "override": get_instance_override(cve_ent)}


@router.put("/api/cartography/instance-overrides/{cve_ent}")
@router.put("/cartography/instance-overrides/{cve_ent}")
def cartography_instance_override_put(
    cve_ent: str,
    body: InstanceOverrideBody,
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.instance_overrides import put_instance_override

        ov = put_instance_override(
            cve_ent,
            {
                "label": body.label,
                "disabled_sources": body.disabled_sources,
                "table_aliases": body.table_aliases,
            },
        )
        return {"ok": True, "override": ov}
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.delete("/api/cartography/instance-overrides/{cve_ent}")
@router.delete("/cartography/instance-overrides/{cve_ent}")
def cartography_instance_override_delete(
    cve_ent: str, _user=Depends(require_admin_user)
):
    try:
        from cartography_engine.instance_overrides import delete_instance_override

        return delete_instance_override(cve_ent)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.post("/cartography/generate")
@router.post("/api/cartography/generate")
def cartography_generate(
    body: GenerateMapRequest,
    request: Request,
    _user=Depends(require_admin_user),
):
    enforce_cartography_generate_rate_limit(request)
    try:
        from cartography_engine.services import generate_map

        payload, filename, media_type = generate_map(body)
    except CartographyError as exc:
        raise http_error(
            exc.status_code, exc.message, error=exc.code
        ) from exc
    except Exception as exc:
        raise http_500(error="GENERATE_FAILED", log_exc=exc) from exc

    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-GroSIG-Engine": "grosig-cartography",
            "X-GroSIG-Format": body.format,
        },
    )


@router.post("/cartography/symbols/from-qgis")
@router.post("/api/cartography/symbols/from-qgis")
def cartography_symbol_from_qgis(
    body: QgisSymbolRequest,
    _user=Depends(require_admin_user),
):
    """Importa un símbolo QGIS XML y lo convierte a GroSIG Symbol JSON."""
    try:
        from cartography_engine.qgis_parser import qgis_symbol_to_grosig

        symbol = qgis_symbol_to_grosig(body.xml)
        return {"ok": True, "symbol": symbol}
    except CartographyError as exc:
        raise http_error(
            exc.status_code, exc.message, error=exc.code
        ) from exc
    except Exception as exc:
        raise http_500(error="QGIS_PARSE_FAILED", log_exc=exc) from exc


# --- P2: Product Registry + Draft / Preview / Publish ---


@router.get("/api/cartography/products")
@router.get("/cartography/products")
def cartography_products_list(_user=Depends(require_admin_user)):
    from cartography_engine.product_store import list_products_store_summary

    return {"ok": True, "products": list_products_store_summary()}


@router.get("/api/cartography/products/{product_key}")
@router.get("/cartography/products/{product_key}")
def cartography_product_get(
    product_key: str,
    template_id: Optional[str] = Query(None),
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.product_store import product_status

        return product_status(product_key, template_id)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.get("/api/cartography/products/{product_key}/active")
@router.get("/cartography/products/{product_key}/active")
def cartography_product_active(
    product_key: str,
    template_id: Optional[str] = Query(None),
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.product_store import (
            load_active_template,
            resolve_template_id_for_product,
        )

        tid = resolve_template_id_for_product(product_key, template_id)
        tpl = load_active_template(tid)
        return {"ok": True, "template_id": tid, "template": tpl}
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.get("/api/cartography/products/{product_key}/draft")
@router.get("/cartography/products/{product_key}/draft")
def cartography_product_draft_get(
    product_key: str,
    template_id: Optional[str] = Query(None),
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.product_store import (
            get_or_create_draft,
            resolve_template_id_for_product,
        )

        tid = resolve_template_id_for_product(product_key, template_id)
        return get_or_create_draft(tid)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.put("/api/cartography/products/{product_key}/draft")
@router.put("/cartography/products/{product_key}/draft")
@router.post("/api/cartography/products/{product_key}/draft")
@router.post("/cartography/products/{product_key}/draft")
def cartography_product_draft_save(
    product_key: str,
    body: ProductDraftBody,
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.product_store import (
            resolve_template_id_for_product,
            save_draft,
        )

        tid = resolve_template_id_for_product(product_key, body.template_id)
        return save_draft(
            tid,
            body.template,
            comment=body.comment,
            user=_user_label(_user),
        )
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.delete("/api/cartography/products/{product_key}/draft")
@router.delete("/cartography/products/{product_key}/draft")
def cartography_product_draft_discard(
    product_key: str,
    template_id: Optional[str] = Query(None),
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.product_store import (
            discard_draft,
            resolve_template_id_for_product,
        )

        tid = resolve_template_id_for_product(product_key, template_id)
        return discard_draft(tid)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.post("/api/cartography/products/{product_key}/validate")
@router.post("/cartography/products/{product_key}/validate")
def cartography_product_validate(
    product_key: str,
    body: ProductValidateBody = ProductValidateBody(),
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.product_store import (
            get_or_create_draft,
            resolve_template_id_for_product,
            validate_template_payload,
        )

        tid = resolve_template_id_for_product(product_key, body.template_id)
        if body.template is not None:
            tpl = body.template
        else:
            tpl = get_or_create_draft(tid)["template"]
        return validate_template_payload(tpl, template_id=tid)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.post("/api/cartography/products/{product_key}/preview")
@router.post("/cartography/products/{product_key}/preview")
def cartography_product_preview(
    product_key: str,
    body: ProductPreviewBody,
    request: Request,
    _user=Depends(require_admin_user),
):
    """Preview PDF/SVG desde draft (o template inline). No modifica active."""
    enforce_cartography_generate_rate_limit(request)
    try:
        from cartography_engine.product_store import (
            get_or_create_draft,
            resolve_template_id_for_product,
        )
        from cartography_engine.services import generate_map

        tid = resolve_template_id_for_product(product_key, body.template_id)
        if body.template is not None:
            override = dict(body.template)
            override.setdefault("id", tid)
        else:
            override = get_or_create_draft(tid)["template"]

        gen_kwargs: Dict[str, Any] = {
            "template_id": tid,
            "params": body.params or {},
            "format": body.format or "pdf",
        }
        if body.paper:
            gen_kwargs["paper"] = body.paper
        if body.orientation:
            gen_kwargs["orientation"] = body.orientation

        from cartography_engine.render_diagnostics import collect, header_value

        with collect() as diag:
            payload, filename, media_type = generate_map(
                GenerateMapRequest(**gen_kwargs),
                template_override=override,
            )
        if not str(filename).startswith("preview_"):
            filename = f"preview_{filename}"
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc
    except Exception as exc:
        raise http_500(error="PREVIEW_FAILED", log_exc=exc) from exc

    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-GroSIG-Engine": "grosig-cartography",
        "X-GroSIG-Format": body.format or "pdf",
        "X-GroSIG-Preview": "1",
    }
    report = header_value(diag)
    if report:
        headers["X-GroSIG-Render-Report"] = report
        headers["Access-Control-Expose-Headers"] = "Content-Disposition, X-GroSIG-Render-Report"
    return Response(content=payload, media_type=media_type, headers=headers)


@router.get("/api/cartography/preview-territory")
@router.get("/cartography/preview-territory")
def cartography_preview_territory(
    cve_mun: Optional[str] = Query(None),
    _user=Depends(require_admin_user),
):
    """Combos del preview en el Studio: municipios, o localidades amanzanadas de ``cve_mun``."""
    try:
        from cartography_engine.datasource import list_preview_territory

        rows = list_preview_territory(cve_mun)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc
    except Exception as exc:
        raise http_500(error="TERRITORY_FAILED", log_exc=exc) from exc
    return {"ok": True, "count": len(rows), "rows": rows}


@router.post("/api/cartography/products/{product_key}/publish")
@router.post("/cartography/products/{product_key}/publish")
def cartography_product_publish(
    product_key: str,
    body: ProductPublishBody = ProductPublishBody(),
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.product_store import (
            publish_draft,
            resolve_template_id_for_product,
        )

        tid = resolve_template_id_for_product(product_key, body.template_id)
        return publish_draft(
            tid, comment=body.comment, user=_user_label(_user)
        )
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.post("/api/cartography/checklist/run")
@router.post("/cartography/checklist/run")
def cartography_checklist_run(
    request: Request,
    body: Dict[str, Any] = Body(default={}),
    _user=Depends(require_admin_user),
):
    """P11: checklist bajo demanda (valida, huellas, draft; preview real opcional)."""
    try:
        from cartography_engine.checklist import run_checklist

        include_preview = bool((body or {}).get("include_preview"))
        if include_preview:
            enforce_cartography_generate_rate_limit(request)
        params = (body or {}).get("params_by_template")
        return run_checklist(
            include_preview=include_preview,
            params_by_template=params if isinstance(params, dict) else None,
            user=_user_label(_user),
        )
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.get("/api/cartography/checklist/last")
@router.get("/cartography/checklist/last")
def cartography_checklist_last(_user=Depends(require_admin_user)):
    from cartography_engine.checklist import last_checklist

    return last_checklist()


@router.get("/api/cartography/products/{product_key}/versions")
@router.get("/cartography/products/{product_key}/versions")
def cartography_product_versions(
    product_key: str,
    template_id: Optional[str] = Query(None),
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.product_store import (
            list_versions,
            resolve_template_id_for_product,
        )

        tid = resolve_template_id_for_product(product_key, template_id)
        return list_versions(tid)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.get("/api/cartography/products/{product_key}/diff")
@router.get("/cartography/products/{product_key}/diff")
def cartography_product_diff(
    product_key: str,
    template_id: Optional[str] = Query(None),
    left: str = Query("active", max_length=16),
    right: str = Query("draft", max_length=16),
    _user=Depends(require_admin_user),
):
    """P10: cambios legibles entre draft | active | factory | vN (solo lectura)."""
    try:
        from cartography_engine.product_store import (
            diff_sides,
            resolve_template_id_for_product,
        )

        tid = resolve_template_id_for_product(product_key, template_id)
        return diff_sides(tid, left=left, right=right)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.post("/api/cartography/products/{product_key}/diff")
@router.post("/cartography/products/{product_key}/diff")
def cartography_product_diff_inline(
    product_key: str,
    body: Dict[str, Any] = Body(...),
    _user=Depends(require_admin_user),
):
    """P10: ``left`` (active | factory | vN | draft) → plantilla inline sin guardar."""
    try:
        from cartography_engine.product_store import (
            load_template_side,
            resolve_product_key,
            resolve_template_id_for_product,
        )
        from cartography_engine.template_diff import diff_templates

        tid = resolve_template_id_for_product(product_key, body.get("template_id"))
        tpl = body.get("template")
        if not isinstance(tpl, dict):
            raise CartographyError("INVALID_TEMPLATE", "template debe ser objeto", status_code=400)
        left = str(body.get("left") or "active")[:16]
        before, left_label = load_template_side(tid, left)
        result = diff_templates(before or {}, tpl)
        result.update(
            {
                "template_id": tid,
                "product_key": resolve_product_key(tid),
                "left": {"side": left, "label": left_label},
                "right": {"side": "editor", "label": "editor (sin guardar)"},
            }
        )
        if before is None:
            result["missing"] = left_label
        return result
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.post("/api/cartography/products/{product_key}/restore/{version}")
@router.post("/cartography/products/{product_key}/restore/{version}")
def cartography_product_restore(
    product_key: str,
    version: int,
    body: ProductRestoreBody = ProductRestoreBody(),
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.product_store import (
            resolve_template_id_for_product,
            restore_version,
        )

        tid = resolve_template_id_for_product(product_key, body.template_id)
        return restore_version(
            tid,
            version,
            comment=body.comment,
            user=_user_label(_user),
            as_draft=bool(body.as_draft),
        )
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.post("/api/cartography/products/{product_key}/restore-factory")
@router.post("/cartography/products/{product_key}/restore-factory")
def cartography_product_restore_factory(
    product_key: str,
    body: ProductRestoreFactoryBody = ProductRestoreFactoryBody(),
    _user=Depends(require_admin_user),
):
    """Vuelve al JSON canónico (fábrica). Por defecto solo draft."""
    try:
        from cartography_engine.product_store import (
            resolve_template_id_for_product,
            restore_to_factory,
        )

        tid = resolve_template_id_for_product(product_key, body.template_id)
        return restore_to_factory(
            tid,
            comment=body.comment,
            user=_user_label(_user),
            as_draft=bool(body.as_draft),
        )
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


# --- P6 Custom Product Builder (aislado de oficiales) ---


@router.get("/api/cartography/custom")
@router.get("/cartography/custom")
def cartography_custom_list(_user=Depends(require_admin_user)):
    from cartography_engine.custom_products import list_custom_products

    return {"ok": True, "customs": list_custom_products()}


@router.post("/api/cartography/custom/from-product/{product_key}")
@router.post("/cartography/custom/from-product/{product_key}")
def cartography_custom_clone(
    product_key: str,
    body: CustomCloneBody = CustomCloneBody(),
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.custom_products import clone_from_official

        return clone_from_official(
            product_key,
            template_id=body.template_id,
            name=body.name,
            custom_id=body.custom_id,
            user=_user_label(_user),
        )
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.get("/api/cartography/custom/{custom_id}")
@router.get("/cartography/custom/{custom_id}")
def cartography_custom_get(custom_id: str, _user=Depends(require_admin_user)):
    try:
        from cartography_engine.custom_products import get_custom_draft

        return get_custom_draft(custom_id)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.put("/api/cartography/custom/{custom_id}/draft")
@router.put("/cartography/custom/{custom_id}/draft")
@router.post("/api/cartography/custom/{custom_id}/draft")
@router.post("/cartography/custom/{custom_id}/draft")
def cartography_custom_save_draft(
    custom_id: str,
    body: CustomDraftBody,
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.custom_products import save_custom_draft

        return save_custom_draft(
            custom_id,
            body.template,
            comment=body.comment,
            user=_user_label(_user),
        )
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.post("/api/cartography/custom/{custom_id}/preview")
@router.post("/cartography/custom/{custom_id}/preview")
def cartography_custom_preview(
    custom_id: str,
    body: CustomPreviewBody,
    request: Request,
    _user=Depends(require_admin_user),
):
    """Preview PDF/SVG desde custom (draft/active). No toca templates oficiales."""
    enforce_cartography_generate_rate_limit(request)
    try:
        from cartography_engine.custom_products import (
            dispatch_template_id_for_custom,
            load_custom_template_for_generate,
        )
        from cartography_engine.services import generate_map

        if body.template is not None:
            override = dict(body.template)
            override.setdefault("id", custom_id)
            override["custom"] = True
        else:
            override = load_custom_template_for_generate(
                custom_id, prefer_draft=bool(body.prefer_draft)
            )
        dispatch_tid = dispatch_template_id_for_custom(override)
        gen_kwargs: Dict[str, Any] = {
            "template_id": dispatch_tid,
            "params": body.params or {},
            "format": body.format or "pdf",
        }
        if body.paper:
            gen_kwargs["paper"] = body.paper
        if body.orientation:
            gen_kwargs["orientation"] = body.orientation

        payload, filename, media_type = generate_map(
            GenerateMapRequest(**gen_kwargs),
            template_override=override,
        )
        if not str(filename).startswith("preview_"):
            filename = f"preview_{filename}"
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc
    except Exception as exc:
        raise http_500(error="CUSTOM_PREVIEW_FAILED", log_exc=exc) from exc

    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-GroSIG-Engine": "grosig-cartography",
            "X-GroSIG-Format": body.format or "pdf",
            "X-GroSIG-Preview": "1",
            "X-GroSIG-Custom": custom_id,
        },
    )


@router.post("/api/cartography/custom/{custom_id}/publish")
@router.post("/cartography/custom/{custom_id}/publish")
def cartography_custom_publish(
    custom_id: str,
    body: CustomPublishBody = CustomPublishBody(),
    _user=Depends(require_admin_user),
):
    try:
        from cartography_engine.custom_products import publish_custom

        return publish_custom(
            custom_id, comment=body.comment, user=_user_label(_user)
        )
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.post("/api/cartography/custom/{custom_id}/restore-factory")
@router.post("/cartography/custom/{custom_id}/restore-factory")
def cartography_custom_restore_factory(
    custom_id: str, _user=Depends(require_admin_user)
):
    try:
        from cartography_engine.custom_products import restore_custom_factory

        return restore_custom_factory(custom_id, user=_user_label(_user))
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


@router.delete("/api/cartography/custom/{custom_id}")
@router.delete("/cartography/custom/{custom_id}")
def cartography_custom_delete(custom_id: str, _user=Depends(require_admin_user)):
    try:
        from cartography_engine.custom_products import delete_custom

        return delete_custom(custom_id)
    except CartographyError as exc:
        raise http_error(exc.status_code, exc.message, error=exc.code) from exc


class BrandingBody(BaseModel):
    brand_line: Optional[str] = Field(None, max_length=200)
    engine_line: Optional[str] = Field(None, max_length=200)
    logos: Optional[List[str]] = None
    fallback_labels: Optional[List[str]] = None
    advertencia: Optional[str] = Field(None, max_length=4000)
    fecha_actualizacion: Optional[str] = Field(None, max_length=120)


@router.get("/api/cartography/admin/branding")
@router.get("/cartography/admin/branding")
def cartography_admin_branding_get(_user=Depends(require_admin_user)):
    from cartography_engine.branding_admin import branding_admin_snapshot

    return branding_admin_snapshot()


@router.put("/api/cartography/admin/branding")
@router.put("/cartography/admin/branding")
def cartography_admin_branding_put(
    body: BrandingBody, _user=Depends(require_admin_user)
):
    from cartography_engine.branding_admin import save_branding_admin

    try:
        payload: Dict[str, Any] = {
            k: v for k, v in body.model_dump().items() if v is not None
        }
        return save_branding_admin(payload)
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc


@router.get("/api/cartography/admin/panel-symbology/defaults")
@router.get("/cartography/admin/panel-symbology/defaults")
def cartography_admin_panel_symbology_defaults(
    kind: str = "croquis", _user=Depends(require_admin_user)
):
    """Simbología de fábrica del panel (croquis | condensado) para el editor del Studio."""
    from cartography_engine.pdf.panel_symbology import (
        SWATCH_KINDS,
        default_panel_symbology,
    )

    k = "condensado" if kind == "condensado" else "croquis"
    return {"ok": True, "kind": k, "sections": default_panel_symbology(k), "swatch_kinds": list(SWATCH_KINDS)}


@router.get("/api/cartography/admin/strip-symbology/defaults")
@router.get("/cartography/admin/strip-symbology/defaults")
def cartography_admin_strip_symbology_defaults(_user=Depends(require_admin_user)):
    """Columna LÍMITES de fábrica de la tira (planos de localidad) para el editor del Studio."""
    from cartography_engine.pdf.strip_symbology import STRIP_SWATCH_KINDS, default_strip_limits

    return {"ok": True, "limits": default_strip_limits(), "swatch_kinds": list(STRIP_SWATCH_KINDS)}


@router.post("/api/cartography/admin/panel-symbology/check")
@router.post("/cartography/admin/panel-symbology/check")
def cartography_admin_panel_symbology_check(
    body: Dict[str, Any] = Body(default={}), _user=Depends(require_admin_user)
):
    """Incongruencias simbología ↔ capas para ``{template}`` (draft del editor): panel o tira (``target``)."""
    from cartography_engine.panel_symbology_check import check_symbology

    template = (body or {}).get("template")
    if not isinstance(template, dict):
        raise http_error(400, "template (objeto) requerido", error="VALIDATION")
    return check_symbology(template)


@router.get("/api/cartography/admin/branding/profiles")
@router.get("/cartography/admin/branding/profiles")
def cartography_branding_profiles(_user=Depends(require_admin_user)):
    from cartography_engine.branding_admin import list_branding_profiles

    return list_branding_profiles()


@router.post("/api/cartography/admin/branding/profiles")
@router.post("/cartography/admin/branding/profiles")
def cartography_branding_profile_save(
    body: Dict[str, Any] = Body(...), _user=Depends(require_admin_user)
):
    """P12: guarda el branding vigente como perfil con nombre."""
    from cartography_engine.branding_admin import save_branding_profile

    try:
        return save_branding_profile(
            str(body.get("name") or ""),
            user=_user_label(_user),
            overwrite=bool(body.get("overwrite")),
        )
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc


@router.post("/api/cartography/admin/branding/profiles/{slug}/apply")
@router.post("/cartography/admin/branding/profiles/{slug}/apply")
def cartography_branding_profile_apply(slug: str, _user=Depends(require_admin_user)):
    from cartography_engine.branding_admin import apply_branding_profile

    try:
        return apply_branding_profile(slug, user=_user_label(_user))
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc


@router.delete("/api/cartography/admin/branding/profiles/{slug}")
@router.delete("/cartography/admin/branding/profiles/{slug}")
def cartography_branding_profile_delete(slug: str, _user=Depends(require_admin_user)):
    from cartography_engine.branding_admin import delete_branding_profile

    try:
        return delete_branding_profile(slug)
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc


@router.post("/api/cartography/admin/logos")
@router.post("/cartography/admin/logos")
async def cartography_admin_logo_upload(
    file: UploadFile = File(...),
    overwrite: bool = Form(False),
    _user=Depends(require_admin_user),
):
    from cartography_engine.branding_admin import save_logo_upload

    try:
        content = await file.read()
        return save_logo_upload(file.filename or "logo.png", content, overwrite=overwrite)
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc


@router.get("/api/cartography/admin/logos")
@router.get("/cartography/admin/logos")
def cartography_admin_logos_list(_user=Depends(require_admin_user)):
    """Galería de logos (huella sha256, dimensiones, en uso, duplicados)."""
    from cartography_engine.branding_admin import list_logo_files

    return list_logo_files()


@router.get("/api/cartography/admin/logos/{name}/file")
@router.get("/cartography/admin/logos/{name}/file")
def cartography_admin_logo_file(name: str, _user=Depends(require_admin_user)):
    from cartography_engine.branding_admin import logo_file

    try:
        path, media = logo_file(name)
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except FileNotFoundError as exc:
        raise http_error(404, f"Logo no encontrado: {exc}", error="NOT_FOUND") from exc
    return Response(content=path.read_bytes(), media_type=media)


@router.get("/api/cartography/admin/logos/{name}/preview")
@router.get("/cartography/admin/logos/{name}/preview")
def cartography_admin_logo_preview(
    name: str,
    variant: str = "croquis",
    bg_mode: Optional[str] = None,
    _user=Depends(require_admin_user),
):
    """Logo tratado como se dibuja en el PDF (tira | croquis), reducido para vista previa."""
    from io import BytesIO

    from PIL import Image

    from cartography_engine.branding_admin import logo_file
    from cartography_engine.logo_processing import processed_logo_png

    try:
        path, _media = logo_file(name)
        png = processed_logo_png(path, variant, bg_mode)
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except FileNotFoundError as exc:
        raise http_error(404, f"Logo no encontrado: {exc}", error="NOT_FOUND") from exc
    with Image.open(BytesIO(png)) as im:
        if max(im.size) > 480:
            im.thumbnail((480, 480))
            buf = BytesIO()
            im.save(buf, format="PNG")
            png = buf.getvalue()
    return Response(content=png, media_type="image/png")


@router.post("/api/cartography/admin/logos/settings")
@router.post("/cartography/admin/logos/settings")
def cartography_admin_logo_settings(
    body: Dict[str, Any] = Body(default={}), _user=Depends(require_admin_user)
):
    """``{primary_logo?, bg_mode?}`` — logo principal y modo de quitar fondo."""
    from cartography_engine.branding_admin import update_logo_settings

    body = body or {}
    try:
        return update_logo_settings(
            primary_logo=body.get("primary_logo") if "primary_logo" in body else None,
            bg_mode=body.get("bg_mode") if "bg_mode" in body else None,
        )
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except FileNotFoundError as exc:
        raise http_error(404, f"Logo no encontrado: {exc}", error="NOT_FOUND") from exc


@router.post("/api/cartography/admin/logos/{name}/use")
@router.post("/cartography/admin/logos/{name}/use")
def cartography_admin_logo_use(
    name: str, body: Dict[str, Any] = Body(default={}), _user=Depends(require_admin_user)
):
    from cartography_engine.branding_admin import set_logo_in_use

    try:
        return set_logo_in_use(name, bool((body or {}).get("in_use", True)))
    except ValueError as exc:
        raise http_error(400, str(exc), error="VALIDATION") from exc
    except FileNotFoundError as exc:
        raise http_error(404, f"Logo no encontrado: {exc}", error="NOT_FOUND") from exc
