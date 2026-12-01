"""Resumen de entrega para indicadores (molde → Data Refresh), análogo a deliver_reports SHP."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from inegi_watcher.context import get_source_id
from inegi_watcher.deliver import save_deliver_report


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _int_or_none(v: Any) -> Optional[int]:
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def extract_scope_metrics(
    mold_result: Dict[str, Any], *, scope: str = "municipal"
) -> Dict[str, Any]:
    """Extrae métricas legibles del apply Data Refresh (amigo_write / checks)."""
    apply = mold_result.get("apply") if isinstance(mold_result.get("apply"), dict) else {}
    # apply_indicator_job a veces anida el job en result/report
    report = apply.get("report") if isinstance(apply.get("report"), dict) else apply
    if not isinstance(report, dict):
        report = {}
    # A veces el apply es el job completo
    if not report.get("apply_summary") and isinstance(apply.get("apply_summary"), dict):
        report = apply
    apply_summary = (
        report.get("apply_summary") if isinstance(report.get("apply_summary"), dict) else {}
    )
    amigo = (
        apply_summary.get("amigo_write")
        if isinstance(apply_summary.get("amigo_write"), dict)
        else {}
    )
    checks = apply_summary.get("checks") if isinstance(apply_summary.get("checks"), list) else []
    cells_written = None
    for c in checks:
        if not isinstance(c, dict):
            continue
        label = str(c.get("label") or "")
        m = re.search(r"Celdas AMIGO escritas:\s*(\d+)", label, re.I)
        if m:
            cells_written = int(m.group(1))
            break
        m = re.search(r"AMIGO valor[^:]*:\s*\+(\d+)\s*nuevas,\s*(\d+)\s*actualizadas", label, re.I)
        if m and cells_written is None:
            cells_written = int(m.group(1)) + int(m.group(2))

    inserted = _int_or_none(amigo.get("upserts_inserted"))
    updated = _int_or_none(amigo.get("upserts_updated"))
    rows_in = _int_or_none(amigo.get("rows_in"))
    if cells_written is None and inserted is not None and updated is not None:
        cells_written = inserted + updated

    template_id = str(
        mold_result.get("template_id")
        or amigo.get("template_id")
        or report.get("template_id")
        or ""
    ).strip()
    job_id = str(mold_result.get("job_id") or apply.get("id") or report.get("job_id") or "").strip()

    return {
        "scope": scope,
        "amigo_key": template_id or scope,
        "template_id": template_id or None,
        "job_id": job_id or None,
        "mold_path": mold_result.get("mold_path"),
        "job_status": apply.get("status") or report.get("status") or mold_result.get("status"),
        "rows_in": rows_in,
        "upserts_inserted": inserted,
        "upserts_updated": updated,
        "cells_written": cells_written,
        "metrics": list(amigo.get("metrics") or report.get("mapped_metrics") or [])[:12],
        "periodo": amigo.get("periodo_override")
        or (
            (report.get("vigencia") or {}).get("periodo")
            if isinstance(report.get("vigencia"), dict)
            else None
        ),
        "summary_line": report.get("summary_line") or apply_summary.get("summary_line"),
        "connection_key": amigo.get("connection_key") or apply_summary.get("connection_key"),
        "core_clave": amigo.get("core_clave"),
        # Compat tabla SHP (UI puede mapear)
        "production_count": updated,  # actualizadas ≈ «antes tocadas»
        "staging_count": rows_in,
        "delta_count": inserted,
        "final_count": cells_written,
    }


def build_indicator_deliver_summary(
    *,
    package_id: str,
    scopes: List[Dict[str, Any]],
    template_id: str,
    template_id_nacional: Optional[str] = None,
    data_year: Optional[int] = None,
    published_at: Optional[str] = None,
    catalog_patch: Optional[Dict[str, Any]] = None,
    cleanup: Optional[Dict[str, Any]] = None,
    message: Optional[str] = None,
    package_dir: Optional[str] = None,
    last_known: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    finished = _utc_now_iso()
    scope_rows = [s for s in scopes if isinstance(s, dict)]
    cells = sum(int(s.get("cells_written") or 0) for s in scope_rows)
    inserted = sum(int(s.get("upserts_inserted") or 0) for s in scope_rows)
    updated = sum(int(s.get("upserts_updated") or 0) for s in scope_rows)
    return {
        "ok": True,
        "kind": "indicator_mold",
        "status": "delivered",
        "package_id": package_id,
        "package_dir": package_dir,
        "source_id": get_source_id(),
        "template_id": template_id,
        "template_id_nacional": template_id_nacional,
        "data_year": data_year,
        "published_at": published_at,
        "scopes": scope_rows,
        # Para el modal SHP: una fila por scope con conteos reinterpretados
        "layers_applied": [
            {
                "amigo_key": s.get("template_id") or s.get("scope"),
                "target_table": s.get("template_id"),
                "job_id": s.get("job_id"),
                "production_count": s.get("upserts_updated"),
                "staging_count": s.get("rows_in"),
                "delta_count": s.get("upserts_inserted"),
                "final_count": s.get("cells_written"),
                "scope": s.get("scope"),
                "metrics": s.get("metrics"),
                "warnings": [],
            }
            for s in scope_rows
        ],
        "layers_count": len(scope_rows),
        "totals": {
            "scopes": len(scope_rows),
            "cells_written": cells,
            "upserts_inserted": inserted,
            "upserts_updated": updated,
        },
        "catalog_patch": catalog_patch,
        "cleanup": cleanup,
        "message": message,
        "finished_at": finished,
        "ran_at": finished,
        "accepted_as_last_known": bool(last_known),
        "last_known": last_known,
        "reconcile_ok": None,
    }


def finalize_indicator_deliver(
    summary: Dict[str, Any],
) -> Dict[str, Any]:
    """Persiste deliver_report y devuelve el resumen enriquecido."""
    saved = save_deliver_report(summary)
    return saved
