"""Diagnóstico 21×pipeline Martin → MVT → MapLibre (§20 doc reparación)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from amigo.martin.allowlist import collect_allowlist
from amigo.martin.attribute_validator import validate_table
from amigo.martin.mvt_smoke import smoke_table_mvt
from amigo.martin.publication_view_builder import (
    publication_logical_fields_for_table,
    publication_view_exists,
)
from amigo.martin.settings import admin_connect_kwargs, publication_mode, publication_schema


def _martin_catalog_ids() -> set[str]:
    try:
        from amigo.martin.martin_runtime import martin_catalog_url

        url = martin_catalog_url()
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tiles = data.get("tiles") or {}
        return set(tiles.keys())
    except Exception:
        return set()


def _pg_table_exists(table: str, *, kind: str = "impl") -> bool:
    tn = (table or "").strip().lower()
    try:
        from amigo.martin.attribute_validator import available_columns

        return bool(available_columns(tn))
    except Exception:
        return False


def _publication_view_exists(table: str, *, kind: str = "impl") -> bool:
    tn = (table or "").strip().lower()
    try:
        import psycopg

        kwargs = admin_connect_kwargs(kind)
        with psycopg.connect(**kwargs) as conn:
            return publication_view_exists(conn, tn)
    except Exception:
        return False


def diagnose_resource(
    table: str,
    *,
    kind: str = "impl",
    smoke: bool = True,
) -> dict[str, Any]:
    """Pipeline A/B/C por recurso."""
    tn = (table or "").strip().lower()
    checks: dict[str, Any] = {}

    checks["PG_TABLE"] = "PASS" if _pg_table_exists(tn, kind=kind) else "FAIL"
    vr = validate_table(tn)
    checks["CONTRACT"] = (
        "PASS"
        if vr.status in ("VALID", "VALID_WITH_WARNINGS")
        else f"FAIL ({vr.status})"
    )
    checks["PUBLICATION_VIEW"] = (
        "PASS" if _publication_view_exists(tn, kind=kind) else "FAIL"
    )

    catalog_ids = _martin_catalog_ids()
    checks["MARTIN_SOURCE"] = "PASS" if tn in catalog_ids else "FAIL"

    required = publication_logical_fields_for_table(tn)
    smoke_result = None
    if smoke:
        smoke_result = smoke_table_mvt(tn, required=required)
        code = smoke_result.get("http_code", 0)
        checks["TILE_HTTP"] = "PASS" if code in (200, 204) else f"FAIL (HTTP {code})"
        if smoke_result.get("status") == "EMPTY_TILE":
            checks["TILE_FEATURES"] = "SKIP (empty tile)"
            checks["REQUIRED_PROPS"] = "SKIP (empty tile)"
        elif smoke_result.get("ok"):
            checks["TILE_FEATURES"] = "PASS"
            checks["REQUIRED_PROPS"] = "PASS"
        elif smoke_result.get("status") == "MISSING_PROPERTIES":
            checks["TILE_FEATURES"] = "PASS"
            checks["REQUIRED_PROPS"] = f"FAIL missing: {', '.join(smoke_result.get('missing') or [])}"
        else:
            checks["TILE_FEATURES"] = "FAIL"
            checks["REQUIRED_PROPS"] = "FAIL"

    failed = [k for k, v in checks.items() if str(v).startswith("FAIL")]
    return {
        "resource": tn,
        "checks": checks,
        "validation": vr.to_dict(),
        "smoke": smoke_result,
        "ok": not failed,
        "failed_checks": failed,
    }


def diagnose_all(
    *,
    smoke: bool = True,
    include_core: bool = False,
) -> dict[str, Any]:
    gro, core = collect_allowlist()
    tables = sorted(gro)
    results = [diagnose_resource(t, kind="impl", smoke=smoke) for t in tables]

    summary = {
        "PG_TABLE": 0,
        "CONTRACT": 0,
        "PUBLICATION_VIEW": 0,
        "MARTIN_SOURCE": 0,
        "TILE_HTTP": 0,
        "TILE_FEATURES": 0,
        "REQUIRED_PROPS": 0,
    }
    for r in results:
        for key in summary:
            val = str(r["checks"].get(key, ""))
            if val.startswith("PASS") or val.startswith("SKIP"):
                summary[key] += 1

    total = len(results)
    all_ok = all(r["ok"] for r in results)
    status = "HEALTHY" if all_ok else "DEGRADED"

    out: dict[str, Any] = {
        "status": status,
        "publication_mode": publication_mode(),
        "publication_schema": publication_schema(),
        "gro_count": total,
        "summary": {k: f"{v}/{total}" for k, v in summary.items()},
        "results": results,
    }

    if include_core:
        core_results = [
            diagnose_resource(t, kind="core", smoke=False) for t in sorted(core)
        ]
        out["core_results"] = core_results

    return out


def format_diagnose_report(report: dict[str, Any]) -> str:
    lines = ["GRO MARTIN HEALTH", "─" * 24, ""]
    total = report.get("gro_count", 0)
    lines.append(f"{total} resources")
    lines.append("")
    for key, val in (report.get("summary") or {}).items():
        lines.append(f"{key:<18} {val}")
    lines.append("")
    lines.append(f"STATUS: {report.get('status', 'UNKNOWN')}")
    for r in report.get("results") or []:
        if r.get("ok"):
            continue
        lines.append("")
        lines.append(str(r.get("resource")))
        for ck, cv in (r.get("checks") or {}).items():
            if str(cv).startswith("FAIL"):
                lines.append(f"  {ck:<18} {cv}")
    return "\n".join(lines)
