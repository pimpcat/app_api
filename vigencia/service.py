"""Lógica de negocio SVTI: resumen, recompute, revisiones, gate de refresh."""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from vigencia.engine import (
    FreshnessStatus,
    build_alert_key,
    calculate_review_date,
    evaluate_freshness,
)
from vigencia import store

logger = logging.getLogger(__name__)

ALERT_BANNER_STATUSES = {
    FreshnessStatus.REVIEW_REQUIRED.value,
    FreshnessStatus.NEW_EDITION_RECORDED.value,
    FreshnessStatus.TEMPORALITY_MISSING.value,
}


def recompute_source(source_key: str, *, now: Optional[date] = None) -> Dict[str, Any]:
    src = store.get_source(source_key)
    if not src:
        raise ValueError(f"SOURCE_NOT_FOUND:{source_key}")
    policy = store.get_policy(source_key) or {}
    active = src.get("active_edition")
    pending = store.list_pending_editions(source_key)
    # Excluir de "pending" la edición activa si ya está marcada pending por error.
    active_id = int(active["id"]) if active and active.get("id") else None
    pending_later = any(
        p.get("pending_incorporation") and int(p.get("id") or 0) != active_id
        for p in pending
    )
    last_rev = None
    if src.get("last_reviewed_at"):
        try:
            last_rev = store.parse_date(str(src["last_reviewed_at"])[:10])
        except ValueError:
            last_rev = None

    result = evaluate_freshness(
        policy,
        active,
        now=now,
        pending_later_edition=pending_later,
        last_reviewed_at=last_rev,
        manual_next_review=None,
        requires_temporality=bool(src.get("requires_temporality", True)),
    )

    alert = build_alert_key(
        source_key,
        result.status,
        edition_id=active_id,
        next_review_at=result.next_review_at,
    )
    store.upsert_state(
        source_key,
        status=result.status.value,
        status_reason=result.reason,
        alert_key=alert,
        next_review_at=result.next_review_at,
        active_edition_id=active_id,
    )
    refreshed = store.get_source(source_key) or src
    refreshed["freshness"] = {
        "status": result.status.value,
        "reason": result.reason,
        "review_date": result.review_date.isoformat() if result.review_date else None,
        "next_review_at": (
            result.next_review_at.isoformat() if result.next_review_at else None
        ),
        "alert_key": alert,
    }
    return refreshed


def recompute_all(*, now: Optional[date] = None) -> List[Dict[str, Any]]:
    out = []
    for src in store.list_sources(enabled_only=True):
        try:
            out.append(recompute_source(src["source_key"], now=now))
        except Exception as exc:  # noqa: BLE001
            logger.warning("recompute %s: %s", src.get("source_key"), exc)
    return out


def summary(*, user_id: Optional[int] = None, now: Optional[date] = None) -> Dict[str, Any]:
    """Resumen para el banner: recalcula en memoria desde un snapshot (sin N+1)."""
    today = now or date.today()
    rows, pending_later = store.fetch_summary_snapshot()
    dismissed: set[str] = set()
    if user_id is not None:
        dismissed = set(store.list_dismissed_keys(int(user_id)))

    alerts = []
    sources_out = []
    state_updates = []

    for row in rows:
        sk = str(row.get("source_key") or "")
        if not sk:
            continue
        policy = {
            "frequency_type": row.get("frequency_type"),
            "policy_mode": row.get("policy_mode"),
            "expected_release_month": row.get("expected_release_month"),
            "expected_release_day": row.get("expected_release_day"),
            "grace_period_days": row.get("grace_period_days"),
            "upcoming_window_days": row.get("upcoming_window_days"),
            "review_interval_days": row.get("review_interval_days"),
        }
        active = None
        active_id = None
        if row.get("edition_id") or row.get("active_edition_id"):
            active_id = int(row.get("edition_id") or row.get("active_edition_id") or 0) or None
            if row.get("edition_label") or row.get("publication_date") or row.get("loaded_at"):
                active = {
                    "id": active_id,
                    "edition_label": row.get("edition_label"),
                    "reference_period_label": row.get("reference_period_label"),
                    "publication_date": row.get("publication_date"),
                    "loaded_at": row.get("loaded_at"),
                    "pending_incorporation": row.get("pending_incorporation"),
                }
            elif active_id:
                active = {"id": active_id}

        last_rev = None
        if row.get("last_reviewed_at"):
            try:
                last_rev = store.parse_date(str(row["last_reviewed_at"])[:10])
            except ValueError:
                last_rev = None

        result = evaluate_freshness(
            policy,
            active,
            now=today,
            pending_later_edition=sk in pending_later,
            last_reviewed_at=last_rev,
            manual_next_review=None,
            requires_temporality=bool(row.get("requires_temporality", True)),
        )
        alert_key = build_alert_key(
            sk,
            result.status,
            edition_id=active_id,
            next_review_at=result.next_review_at,
        )
        st = result.status.value
        reason = result.reason
        next_at = result.next_review_at

        # Persistir solo si cambió (evita writes innecesarios en cada cambio de entidad).
        prev_st = (row.get("status") or "").upper()
        prev_alert = row.get("alert_key") or ""
        prev_next = row.get("next_review_at")
        prev_next_s = (
            prev_next.isoformat()[:10]
            if hasattr(prev_next, "isoformat")
            else (str(prev_next)[:10] if prev_next else "")
        )
        new_next_s = next_at.isoformat() if next_at else ""
        if prev_st != st or prev_alert != alert_key or prev_next_s != new_next_s:
            state_updates.append(
                {
                    "source_key": sk,
                    "active_edition_id": active_id,
                    "status": st,
                    "status_reason": reason,
                    "next_review_at": next_at,
                    "alert_key": alert_key,
                }
            )

        sources_out.append(
            {
                "source_key": sk,
                "source_name": row.get("source_name"),
                "status": st,
                "status_reason": reason,
                "alert_key": alert_key,
                "next_review_at": new_next_s or None,
            }
        )

        if st not in ALERT_BANNER_STATUSES:
            continue
        if alert_key and alert_key in dismissed:
            continue
        alerts.append(
            {
                "source_key": sk,
                "source_name": row.get("source_name"),
                "status": st,
                "reason": reason,
                "alert_key": alert_key,
                "edition_label": (active or {}).get("edition_label"),
                "reference_period_label": (active or {}).get("reference_period_label"),
                "publication_date": (active or {}).get("publication_date"),
                "next_review_at": new_next_s or None,
                "publisher": row.get("publisher"),
                "source_url": row.get("source_url"),
            }
        )

    try:
        store.batch_upsert_states(state_updates)
    except Exception as exc:  # noqa: BLE001
        logger.warning("summary batch_upsert_states: %s", exc)

    territory = territory_meta()
    banner_cfg = store.get_banner_settings()
    return {
        "ok": True,
        "alert_count": len(alerts),
        "has_alerts": bool(alerts),
        "alerts": alerts,
        "banner": {
            "title": banner_cfg.get("title"),
            "text": banner_cfg.get("text"),
            "detail_hint": banner_cfg.get("detail_hint"),
            "visible": bool(alerts),
        },
        "territory": territory,
        "cve_ent": territory.get("cve_ent"),
        "connection_key": territory.get("connection_key"),
        "sources": sources_out,
    }


def get_banner_settings() -> Dict[str, Any]:
    return {"ok": True, "banner": store.get_banner_settings(), "territory": territory_meta()}


def save_banner_settings(
    *,
    title: str,
    text: str,
    detail_hint: str,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    cfg = store.upsert_banner_settings(
        title=title, text=text, detail_hint=detail_hint, user_id=user_id
    )
    return {"ok": True, "banner": cfg, "territory": territory_meta()}


def territory_meta() -> Dict[str, Any]:
    """Instancia AMIGO de la petición (middleware: JWT o cve_ent público)."""
    try:
        from amigo.session_instance import ent_from_connection_key, get_instance_key

        key = (get_instance_key() or "").strip() or None
        ent = ent_from_connection_key(key) if key else ""
        return {
            "cve_ent": ent or None,
            "connection_key": key,
            "resolved": bool(key),
        }
    except Exception:  # noqa: BLE001
        return {"cve_ent": None, "connection_key": None, "resolved": False}


def source_detail(source_key: str, *, now: Optional[date] = None) -> Dict[str, Any]:
    src = recompute_source(source_key, now=now)
    return {"ok": True, "source": src}


def confirm_no_newer(
    source_key: str,
    *,
    user_id: Optional[int] = None,
    comment: Optional[str] = None,
    evidence_url: Optional[str] = None,
    now: Optional[date] = None,
) -> Dict[str, Any]:
    src = store.get_source(source_key)
    if not src:
        raise ValueError(f"SOURCE_NOT_FOUND:{source_key}")
    policy = store.get_policy(source_key) or {}
    today = now or date.today()
    active = src.get("active_edition")
    # Próxima revisión = siguiente ciclo calendario desde hoy.
    nxt = calculate_review_date(policy, active, last_reviewed_at=today)
    if nxt is None or nxt <= today:
        month = int(policy.get("expected_release_month") or today.month)
        day = int(policy.get("expected_release_day") or 1)
        year = today.year + 1
        try:
            nxt = date(year, month, min(day, 28))
        except ValueError:
            nxt = date(year, month, 1)

    store.insert_review(
        source_key=source_key,
        action="confirmed_no_newer",
        comment=comment,
        evidence_url=evidence_url,
        edition_id=int(active["id"]) if active and active.get("id") else None,
        next_review_at=nxt,
        user_id=user_id,
    )
    store.upsert_state(
        source_key,
        status=FreshnessStatus.CURRENT.value,
        status_reason="Revisión confirmada: no hay edición más reciente disponible",
        alert_key=build_alert_key(
            source_key,
            FreshnessStatus.CURRENT,
            edition_id=int(active["id"]) if active and active.get("id") else None,
            next_review_at=nxt,
        ),
        next_review_at=nxt,
        active_edition_id=int(active["id"]) if active and active.get("id") else None,
        last_reviewed_at=datetime.now(timezone.utc),
        last_reviewed_by=user_id,
    )
    return {
        "ok": True,
        "source": recompute_source(source_key, now=now),
        "next_review_at": nxt.isoformat(),
    }


def register_edition(
    source_key: str,
    *,
    edition_label: str,
    reference_period_label: Optional[str] = None,
    publication_date: Optional[str] = None,
    reference_period_start: Optional[str] = None,
    reference_period_end: Optional[str] = None,
    source_url: Optional[str] = None,
    temporal_notes: Optional[str] = None,
    pending_incorporation: bool = False,
    activate: bool = True,
    refresh_version_id: Optional[int] = None,
    user_id: Optional[int] = None,
    now: Optional[date] = None,
) -> Dict[str, Any]:
    src = store.get_source(source_key)
    if not src:
        raise ValueError(f"SOURCE_NOT_FOUND:{source_key}")
    label = (edition_label or "").strip()
    if not label:
        raise ValueError("EDITION_LABEL_REQUIRED")

    edition = store.insert_edition(
        source_key=source_key,
        edition_label=label,
        reference_period_label=(reference_period_label or "").strip() or None,
        reference_period_start=store.parse_date(reference_period_start),
        reference_period_end=store.parse_date(reference_period_end),
        publication_date=store.parse_date(publication_date),
        refresh_version_id=refresh_version_id,
        source_url_at_load=source_url,
        temporal_notes=temporal_notes,
        pending_incorporation=bool(pending_incorporation) and not activate,
        created_by=user_id,
    )
    eid = int(edition["id"])
    store.insert_review(
        source_key=source_key,
        action="registered_edition" if pending_incorporation and not activate else "activated_edition",
        edition_id=eid,
        comment=temporal_notes,
        evidence_url=source_url,
        user_id=user_id,
    )
    if activate:
        store.set_active_edition(source_key, eid)
        # Marcar otras pending como ya no relevantes no es necesario; pending_later
        # solo mira pending_incorporation=True distintas de la activa.
    return {"ok": True, "edition": edition, "source": recompute_source(source_key, now=now)}


def resolve_temporality_requirement(
    *,
    target_table: Optional[str] = None,
    template_id: Optional[str] = None,
    layer_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Si el destino exige temporalidad, devuelve la fuente; si no, None."""
    found = None
    if target_table:
        found = store.find_source_for_consumer("table", target_table)
    if not found and template_id:
        found = store.find_source_for_consumer("indicator", template_id)
    if not found and layer_id:
        found = store.find_source_for_consumer("layer", layer_id)
    if not found:
        return None
    if not found.get("requires_temporality"):
        return None
    return found


def sync_layer_consumers(
    *,
    layer_id: str,
    table_name: Optional[str] = None,
    source_key: Optional[str] = None,
) -> Optional[str]:
    """
    Vincula capa (y tabla) a una fuente SVTI.
    - Si viene source_key, se usa.
    - Si no, hereda la fuente ya asociada a la tabla (p. ej. c_denue → denue).
    No falla el alta de capa si SVTI no está disponible.
    """
    lid = (layer_id or "").strip()
    table = (table_name or "").strip()
    key = (source_key or "").strip() or None
    if not key and table:
        inherited = store.find_source_for_consumer("table", table)
        if inherited:
            key = inherited.get("source_key")
    if not key and lid:
        inherited = store.find_source_for_consumer("layer", lid)
        if inherited:
            key = inherited.get("source_key")
    if not key or not lid:
        return None
    store.link_consumer(key, "layer", lid)
    if table:
        store.link_consumer(key, "table", table)
    return key


def sync_indicator_consumer(
    *,
    indicator_id: str,
    source_key: Optional[str] = None,
) -> Optional[str]:
    """Vincula indicador a fuente SVTI si se indica source_key (o ya existía)."""
    iid = (indicator_id or "").strip()
    key = (source_key or "").strip() or None
    if not key and iid:
        inherited = store.find_source_for_consumer("indicator", iid)
        if inherited:
            key = inherited.get("source_key")
    if not key or not iid:
        return None
    store.link_consumer(key, "indicator", iid)
    return key


def validate_temporality_payload(
    payload: Optional[Dict[str, Any]],
    *,
    source: Dict[str, Any],
) -> Dict[str, Any]:
    """Valida metadatos temporales para apply. Lanza ValueError con mensaje claro."""
    data = payload or {}
    edition_label = str(data.get("edition_label") or data.get("edition") or "").strip()
    period = str(
        data.get("reference_period_label") or data.get("periodo") or ""
    ).strip()
    if not edition_label and not period:
        raise ValueError(
            "TEMPORALIDAD_REQUERIDA: esta carga alimenta la fuente "
            f"«{source.get('source_name') or source.get('source_key')}». "
            "Indica edición/corte y periodo de referencia antes de aplicar."
        )
    if not edition_label:
        edition_label = period
    pub = data.get("publication_date") or data.get("fecha_publicacion")
    pub_date = None
    if pub not in (None, ""):
        try:
            pub_date = store.parse_date(pub)
        except ValueError as exc:
            raise ValueError(
                "TEMPORALIDAD_INVALIDA: fecha de publicación no válida (use AAAA-MM-DD)."
            ) from exc
    return {
        "edition_label": edition_label,
        "reference_period_label": period or edition_label,
        "publication_date": pub_date.isoformat() if pub_date else None,
        "source_url": (data.get("source_url") or data.get("url") or "").strip() or None,
        "temporal_notes": (data.get("temporal_notes") or data.get("notes") or "").strip()
        or None,
        "reference_period_start": data.get("reference_period_start"),
        "reference_period_end": data.get("reference_period_end"),
    }


def apply_temporality_after_refresh(
    *,
    source_key: str,
    temporality: Dict[str, Any],
    refresh_version_id: Optional[int] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    result = register_edition(
        source_key,
        edition_label=temporality["edition_label"],
        reference_period_label=temporality.get("reference_period_label"),
        publication_date=temporality.get("publication_date"),
        reference_period_start=temporality.get("reference_period_start"),
        reference_period_end=temporality.get("reference_period_end"),
        source_url=temporality.get("source_url"),
        temporal_notes=temporality.get("temporal_notes"),
        pending_incorporation=False,
        activate=True,
        refresh_version_id=refresh_version_id,
        user_id=user_id,
    )
    if refresh_version_id:
        try:
            store.attach_version_meta(
                int(refresh_version_id),
                {
                    "vigencia": {
                        "source_key": source_key,
                        "edition_id": result["edition"].get("id"),
                        "edition_label": temporality["edition_label"],
                        "reference_period_label": temporality.get(
                            "reference_period_label"
                        ),
                        "publication_date": temporality.get("publication_date"),
                    }
                },
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("No se adjuntó meta de vigencia a versión %s: %s", refresh_version_id, exc)
    return result
