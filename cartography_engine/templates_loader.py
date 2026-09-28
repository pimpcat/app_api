"""Carga de plantillas JSON data-driven (+ validación Schema v1 en P1)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from cartography_engine.config import get_cartography_settings
from cartography_engine.models import CartographyError

log = logging.getLogger("cartography_engine.templates")


def list_template_ids() -> list[str]:
    root: Path = get_cartography_settings()["templates_dir"]
    if not root.is_dir():
        return []
    return sorted(p.stem for p in root.glob("*.json"))


def _schema_strict() -> bool:
    """Si true, warnings de schema también bloquean la carga (solo labs)."""
    return str(os.getenv("CARTOGRAPHY_SCHEMA_STRICT", "")).strip().lower() in (
        "1",
        "true",
        "yes",
    )


def _apply_schema_validation(data: dict[str, Any], template_id: str) -> dict[str, Any]:
    """
    Valida contra Template Schema v1.
    - Errores → CartographyError (no se genera con plantilla rota)
    - Warnings → log (+ opcional fail si CARTOGRAPHY_SCHEMA_STRICT)
    No altera el contrato consumido por generate (solo metadatos _schema_*).
    """
    from cartography_engine.product_registry import NON_OFFICIAL_TEMPLATE_IDS
    from cartography_engine.template_schema_v1 import validate_template_v1

    strict_official = template_id not in NON_OFFICIAL_TEMPLATE_IDS
    report = validate_template_v1(
        data,
        template_id=template_id,
        strict_official=strict_official,
    )
    errors = [i for i in report.issues if i.level == "error"]
    warnings = [i for i in report.issues if i.level == "warning"]
    if warnings:
        log.warning(
            "template %s schema warnings (%s): %s",
            template_id,
            len(warnings),
            "; ".join(w.message for w in warnings[:8]),
        )
    if errors:
        msg = "; ".join(e.message for e in errors[:12])
        raise CartographyError(
            "TEMPLATE_SCHEMA_INVALID",
            f"Plantilla {template_id} no cumple Schema v1: {msg}",
            status_code=400,
        )
    if _schema_strict() and warnings:
        msg = "; ".join(w.message for w in warnings[:12])
        raise CartographyError(
            "TEMPLATE_SCHEMA_STRICT",
            f"Plantilla {template_id} tiene warnings (STRICT): {msg}",
            status_code=400,
        )
    # Metadatos no persistidos en disco; útiles para preview/Studio (P2+)
    data["_schema_version"] = report.schema_version
    data["_schema_ok"] = True
    data["_schema_warnings"] = [w.message for w in warnings]
    if report.product_key:
        data.setdefault("_product_key", report.product_key)
    return data


def load_template(template_id: str, *, validate: bool = True) -> dict[str, Any]:
    safe = str(template_id or "").strip()
    if not safe or "/" in safe or "\\" in safe or ".." in safe:
        raise CartographyError("INVALID_TEMPLATE", f"Plantilla inválida: {template_id}")

    root: Path = get_cartography_settings()["templates_dir"]
    path = root / f"{safe}.json"
    if not path.is_file():
        raise CartographyError(
            "TEMPLATE_NOT_FOUND",
            f"Plantilla no encontrada: {safe}",
            status_code=404,
        )
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        raise CartographyError(
            "TEMPLATE_INVALID_JSON",
            f"JSON inválido en plantilla {safe}: {exc}",
        ) from exc
    if not isinstance(data, dict):
        raise CartographyError("TEMPLATE_INVALID", f"Plantilla {safe} debe ser un objeto JSON")
    data.setdefault("id", safe)
    if validate:
        data = _apply_schema_validation(data, safe)
    return data
