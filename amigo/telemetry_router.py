"""Ingestión pública de eventos de telemetría (catálogo cerrado)."""

from __future__ import annotations

from typing import Any, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from amigo.telemetry_service import ALLOWED_TIPOS_PUBLIC, track_event
from auth.rate_limit import SlidingWindowRateLimiter, _env_int, client_ip

router = APIRouter(tags=["telemetry"])

_telemetry_limiter = SlidingWindowRateLimiter(
    max_attempts=_env_int("TELEMETRY_RATE_LIMIT", 180),
    window_seconds=float(_env_int("TELEMETRY_RATE_WINDOW_SEC", 60)),
)


class TerritoryBody(BaseModel):
    cve_ent: str = ""
    cve_mun: str = ""


class ResourceBody(BaseModel):
    type: str = ""
    key: str = ""


class TelemetryEventBody(BaseModel):
    type: str = Field(..., min_length=2, max_length=60)
    session_id: str = Field("", max_length=40)
    territory: Optional[TerritoryBody] = None
    resource: Optional[ResourceBody] = None
    metadata: Optional[dict[str, Any]] = None
    duration_ms: Optional[int] = Field(None, ge=0, le=3_600_000)
    status_code: Optional[int] = Field(None, ge=100, le=599)


class TelemetryBatchBody(BaseModel):
    events: List[TelemetryEventBody] = Field(default_factory=list, max_length=20)
    # Alternativa: un solo evento en la raíz (compat)
    type: str = ""
    session_id: str = ""
    territory: Optional[TerritoryBody] = None
    resource: Optional[ResourceBody] = None
    metadata: Optional[dict[str, Any]] = None


def _enforce_telemetry_rate(request: Request) -> None:
    ip = client_ip(request)
    if _telemetry_limiter.allow(ip):
        return
    raise HTTPException(
        status_code=429,
        detail={
            "ok": False,
            "error": "RATE_LIMITED",
            "message": "Demasiados eventos de telemetría. Espere un momento.",
        },
    )


def _ua(request: Request) -> str:
    return (request.headers.get("user-agent") or "")[:120]


def _ingest_one(ev: TelemetryEventBody, request: Request) -> bool:
    tipo = (ev.type or "").strip().upper()
    if tipo not in ALLOWED_TIPOS_PUBLIC:
        return False
    terr = ev.territory
    res = ev.resource
    meta = ev.metadata if isinstance(ev.metadata, dict) else None
    if meta and len(json_dumps_safe(meta)) > 2000:
        meta = {"truncated": True}
    return track_event(
        tipo,
        sesion_id=(ev.session_id or "").strip() or None,
        cve_ent=(terr.cve_ent if terr else None),
        cve_mun=(terr.cve_mun if terr else None),
        recurso_tipo=(res.type if res else None),
        recurso_clave=(res.key if res else None),
        metadata=meta,
        duracion_ms=ev.duration_ms,
        status_code=ev.status_code,
        origen="portal",
        user_agent=_ua(request),
    )


def json_dumps_safe(obj: dict) -> str:
    try:
        import json

        return json.dumps(obj, ensure_ascii=False)
    except Exception:
        return ""


@router.post("/api/telemetry/events")
def post_telemetry_events(body: TelemetryBatchBody, request: Request) -> dict[str, Any]:
    """Público: batch pequeño de eventos de uso (sin PII)."""
    _enforce_telemetry_rate(request)
    events: list[TelemetryEventBody] = list(body.events or [])
    if not events and (body.type or "").strip():
        events = [
            TelemetryEventBody(
                type=body.type,
                session_id=body.session_id,
                territory=body.territory,
                resource=body.resource,
                metadata=body.metadata,
            )
        ]
    if not events:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "EMPTY", "message": "Sin eventos"},
        )
    if len(events) > 20:
        raise HTTPException(
            status_code=400,
            detail={"ok": False, "error": "BATCH_TOO_LARGE", "message": "Máximo 20 eventos"},
        )
    accepted = 0
    rejected = 0
    for ev in events:
        if _ingest_one(ev, request):
            accepted += 1
        else:
            rejected += 1
    return {"ok": True, "accepted": accepted, "rejected": rejected}
