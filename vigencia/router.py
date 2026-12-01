"""API pública y admin del SVTI."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from auth.deps import optional_admin_user, require_admin_user
from http_errors import http_500, http_error
from vigencia import service
from vigencia.schema import ensure_schema

router = APIRouter(tags=["vigencia"])


def _uid(user: Optional[Dict[str, Any]]) -> Optional[int]:
    if not user:
        return None
    try:
        return int(user.get("id"))
    except (TypeError, ValueError):
        return None


class ReviewBody(BaseModel):
    source_key: str = Field(..., min_length=1)
    comment: Optional[str] = None
    evidence_url: Optional[str] = None


class EditionBody(BaseModel):
    source_key: str = Field(..., min_length=1)
    edition_label: str = Field(..., min_length=1)
    reference_period_label: Optional[str] = None
    publication_date: Optional[str] = None
    reference_period_start: Optional[str] = None
    reference_period_end: Optional[str] = None
    source_url: Optional[str] = None
    temporal_notes: Optional[str] = None
    pending_incorporation: bool = False
    activate: bool = True


class DismissBody(BaseModel):
    alert_key: str = Field(..., min_length=1)
    source_key: Optional[str] = None


@router.get("/api/vigencia/summary")
def vigencia_summary(user: Optional[Dict[str, Any]] = Depends(optional_admin_user)):
    try:
        ensure_schema()
        return service.summary(user_id=_uid(user))
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


@router.get("/api/vigencia/sources")
def vigencia_sources(_user: Optional[Dict[str, Any]] = Depends(optional_admin_user)):
    try:
        ensure_schema()
        sources = service.recompute_all()
        territory = service.territory_meta()
        return {
            "ok": True,
            "sources": sources,
            "territory": territory,
            "cve_ent": territory.get("cve_ent"),
            "connection_key": territory.get("connection_key"),
        }
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


@router.get("/api/vigencia/sources/{source_key}")
def vigencia_source_get(
    source_key: str,
    _user: Optional[Dict[str, Any]] = Depends(optional_admin_user),
):
    try:
        ensure_schema()
        return service.source_detail(source_key)
    except ValueError as exc:
        raise http_error(404, str(exc), error="SOURCE_NOT_FOUND") from exc
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


@router.post("/api/vigencia/dismiss")
def vigencia_dismiss(
    body: DismissBody,
    user: Optional[Dict[str, Any]] = Depends(optional_admin_user),
):
    """Persiste el cierre si hay sesión admin; si no, el cliente usa localStorage."""
    try:
        ensure_schema()
        uid = _uid(user)
        if uid is not None:
            from vigencia import store

            store.dismiss_alert(uid, body.alert_key, body.source_key)
        return {"ok": True, "persisted": uid is not None, "alert_key": body.alert_key}
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


@router.post("/api/admin/vigencia/reviews")
def admin_vigencia_review(
    body: ReviewBody, user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        ensure_schema()
        return service.confirm_no_newer(
            body.source_key,
            user_id=_uid(user),
            comment=body.comment,
            evidence_url=body.evidence_url,
        )
    except ValueError as exc:
        msg = str(exc)
        code = 404 if msg.startswith("SOURCE_NOT_FOUND") else 400
        raise http_error(code, msg, error="VIGENCIA_REVIEW_FAILED") from exc
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


@router.post("/api/admin/vigencia/editions")
def admin_vigencia_edition(
    body: EditionBody, user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        ensure_schema()
        return service.register_edition(
            body.source_key,
            edition_label=body.edition_label,
            reference_period_label=body.reference_period_label,
            publication_date=body.publication_date,
            reference_period_start=body.reference_period_start,
            reference_period_end=body.reference_period_end,
            source_url=body.source_url,
            temporal_notes=body.temporal_notes,
            pending_incorporation=body.pending_incorporation,
            activate=body.activate,
            user_id=_uid(user),
        )
    except ValueError as exc:
        msg = str(exc)
        code = 404 if msg.startswith("SOURCE_NOT_FOUND") else 400
        raise http_error(code, msg, error="VIGENCIA_EDITION_FAILED") from exc
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


@router.get("/api/admin/vigencia/history")
def admin_vigencia_history(
    source_key: Optional[str] = None,
    limit: int = 50,
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        ensure_schema()
        from vigencia import store

        return {"ok": True, "reviews": store.list_reviews(source_key=source_key, limit=limit)}
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


@router.get("/api/admin/vigencia/requirement")
def admin_vigencia_requirement(
    target_table: Optional[str] = None,
    template_id: Optional[str] = None,
    layer_id: Optional[str] = None,
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    """Indica si un destino de Refresh / capa exige metadatos temporales."""
    try:
        from vigencia import store

        ensure_schema()
        # Vínculo real (aunque la fuente sea exempt / sin exigir temporalidad).
        linked = None
        if target_table:
            linked = store.find_source_for_consumer("table", target_table)
        if not linked and template_id:
            linked = store.find_source_for_consumer("indicator", template_id)
        if not linked and layer_id:
            linked = store.find_source_for_consumer("layer", layer_id)
        src = service.resolve_temporality_requirement(
            target_table=target_table, template_id=template_id, layer_id=layer_id
        )
        return {
            "ok": True,
            "required": bool(src),
            "source": src or linked,
            "linked_source": linked,
        }
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


class LinkConsumerBody(BaseModel):
    source_key: str = Field(..., min_length=1)
    consumer_type: str = Field(..., pattern="^(layer|indicator|table)$")
    consumer_id: str = Field(..., min_length=1)


class UpsertSourceBody(BaseModel):
    source_key: str = Field(..., min_length=2, max_length=64)
    source_name: str = Field(..., min_length=2, max_length=200)
    source_type: str = Field(default="OTHER", max_length=32)
    publisher: Optional[str] = Field(default=None, max_length=120)
    source_url: Optional[str] = None
    requires_temporality: bool = True
    enabled: bool = True
    policy_mode: str = Field(default="calendar", pattern="^(calendar|irregular|exempt|manual)$")
    frequency_type: str = Field(default="ANNUAL", max_length=32)
    expected_release_month: Optional[int] = Field(default=None, ge=1, le=12)
    expected_release_day: Optional[int] = Field(default=1, ge=1, le=31)
    grace_period_days: int = Field(default=14, ge=0, le=365)
    upcoming_window_days: int = Field(default=30, ge=0, le=365)


class BannerSettingsBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    text: str = Field(..., min_length=1, max_length=800)
    detail_hint: str = Field(..., min_length=1, max_length=2000)


@router.get("/api/admin/vigencia/banner-settings")
def admin_vigencia_get_banner(_user: Dict[str, Any] = Depends(require_admin_user)):
    """Textos del aviso del portal para la instancia actual."""
    try:
        ensure_schema()
        return service.get_banner_settings()
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


@router.put("/api/admin/vigencia/banner-settings")
def admin_vigencia_put_banner(
    body: BannerSettingsBody, user: Dict[str, Any] = Depends(require_admin_user)
):
    """Actualiza título, texto y ayuda del detalle del banner (por instancia)."""
    try:
        ensure_schema()
        return service.save_banner_settings(
            title=body.title,
            text=body.text,
            detail_hint=body.detail_hint,
            user_id=_uid(user),
        )
    except ValueError as exc:
        raise http_error(400, str(exc), error="VIGENCIA_BANNER_FAILED") from exc
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


@router.post("/api/admin/vigencia/sources")
def admin_vigencia_upsert_source(
    body: UpsertSourceBody, _user: Dict[str, Any] = Depends(require_admin_user)
):
    """Crea o actualiza una fuente SVTI y su política temporal."""
    try:
        ensure_schema()
        from vigencia import store

        src = store.upsert_source(
            source_key=body.source_key,
            source_name=body.source_name,
            source_type=body.source_type,
            publisher=body.publisher,
            source_url=body.source_url,
            requires_temporality=body.requires_temporality,
            enabled=body.enabled,
            frequency_type=body.frequency_type,
            policy_mode=body.policy_mode,
            expected_release_month=body.expected_release_month,
            expected_release_day=body.expected_release_day,
            grace_period_days=body.grace_period_days,
            upcoming_window_days=body.upcoming_window_days,
        )
        return {"ok": True, "source": src}
    except ValueError as exc:
        raise http_error(400, str(exc), error="VIGENCIA_SOURCE_FAILED") from exc
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


@router.post("/api/admin/vigencia/consumers")
def admin_vigencia_link_consumer(
    body: LinkConsumerBody, _user: Dict[str, Any] = Depends(require_admin_user)
):
    """Asocia manualmente un consumidor (capa/indicador/tabla) a una fuente."""
    try:
        ensure_schema()
        from vigencia import store

        store.link_consumer(body.source_key, body.consumer_type, body.consumer_id)
        return {
            "ok": True,
            "source_key": body.source_key,
            "consumer_type": body.consumer_type,
            "consumer_id": body.consumer_id,
        }
    except ValueError as exc:
        msg = str(exc)
        code = 404 if msg.startswith("SOURCE_NOT_FOUND") else 400
        raise http_error(code, msg, error="VIGENCIA_LINK_FAILED") from exc
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc


@router.delete("/api/admin/vigencia/consumers")
def admin_vigencia_unlink_consumer(
    body: LinkConsumerBody, _user: Dict[str, Any] = Depends(require_admin_user)
):
    """Quita el vínculo fuente↔producto."""
    try:
        ensure_schema()
        from vigencia import store

        removed = store.unlink_consumer(
            body.source_key, body.consumer_type, body.consumer_id
        )
        return {
            "ok": True,
            "removed": removed,
            "source_key": body.source_key,
            "consumer_type": body.consumer_type,
            "consumer_id": body.consumer_id,
        }
    except Exception as exc:
        raise http_500(error="VIGENCIA_FAILED", log_exc=exc) from exc
