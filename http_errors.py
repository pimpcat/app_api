"""Contrato HTTP unificado de errores GroSIG API (Fase 2).

Shape estable (FastAPI ``detail``):

  ``{ "ok": false, "message": "...", "error"?: "CODE", ...extra }``

El front lee ``detail.message`` / ``detail.error`` (visorAdminAuth, Studios).
En 500 genéricos el cliente recibe mensaje estable; el detalle va a logs.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import HTTPException

logger = logging.getLogger("grosig.api")

STABLE_500 = "Error interno del servidor. Revise los logs del API."

WRITE_FAILED_MSG = (
    "No se pudo escribir el archivo de configuración "
    "(¿volumen de config en modo rw?)."
)


def http_error(
    status: int,
    message: str,
    *,
    error: Optional[str] = None,
    **extra: Any,
) -> HTTPException:
    """Construye HTTPException con detail canónico."""
    # Código al inicio del mensaje → (status, error) estables para el front.
    for code, mapped in (
        ("TERRITORY_MISMATCH", 409),
        ("INSTANCE_MISMATCH", 409),
        ("WATCHER_PROFILE_STORE_UNAVAILABLE", 503),
    ):
        if str(message or "").startswith(code):
            status, error = mapped, code
    detail: Dict[str, Any] = {"ok": False, "message": message}
    if error:
        detail["error"] = error
    for key, value in extra.items():
        if value is not None:
            detail[key] = value
    return HTTPException(status_code=status, detail=detail)


def http_500(
    *,
    error: str = "SERVER_ERROR",
    message: str = STABLE_500,
    log_exc: Optional[BaseException] = None,
    **extra: Any,
) -> HTTPException:
    """500 con mensaje estable; registra ``log_exc`` si se pasa."""
    if log_exc is not None:
        logger.exception("API 500 [%s]: %s", error, log_exc)
    else:
        logger.error("API 500 [%s]", error)
    return http_error(500, message, error=error, **extra)


def http_write_failed(log_exc: Optional[BaseException] = None) -> HTTPException:
    """Fallo de escritura de catálogo/config (OSError tipico)."""
    return http_500(
        error="CATALOG_WRITE_FAILED",
        message=WRITE_FAILED_MSG,
        log_exc=log_exc,
    )
