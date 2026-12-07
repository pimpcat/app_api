"""Deliver molde gov_habitantes_por_policia → Data Refresh + ficha."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from data_refresh.indicator_refresh import apply_indicator_job, create_indicator_job_from_csv
from inegi_watcher.adapt import packages_root
from inegi_watcher.indicator_deliver_report import (
    build_indicator_deliver_summary,
    extract_scope_metrics,
    finalize_indicator_deliver,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_habitantes_por_policia import (
    CATALOG_URL,
    CORE_CLAVE,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _user_id(user: Optional[Dict[str, Any]]) -> Optional[int]:
    if not user or user.get("id") is None:
        return None
    try:
        uid = int(user["id"])
        return uid if uid > 0 else None
    except (TypeError, ValueError):
        return None


def _cve(user: Optional[Dict[str, Any]], profile: Dict[str, Any], manifest: Dict[str, Any]) -> str:
    raw = str(
        (user or {}).get("cve_ent") or profile.get("cve_ent") or manifest.get("cve_ent") or ""
    ).strip()
    if not raw:
        raw = str(require_territory(profile)["cve_ent"])
    cve = raw.zfill(2)[-2:]
    if cve == "00":
        raise ValueError("CVE_ENT_REQUIRED")
    return cve


def deliver_indicator_habitantes_por_policia(
    *,
    package_id: Optional[str] = None,
    confirm: bool = True,
    cleanup: bool = False,
    user: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if not confirm:
        raise ValueError("CONFIRM_REQUIRED: pase confirm=true para aplicar el molde")

    profile = load_profile()
    pid = (package_id or "").strip()
    if not pid:
        last = profile.get("last_package") if isinstance(profile.get("last_package"), dict) else {}
        pid = str(last.get("package_id") or "").strip()
    if not pid:
        raise ValueError("PACKAGE_ID_REQUIRED")

    pkg_dir = packages_root() / pid
    manifest_path = pkg_dir / "manifest.json"
    manifest: Dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            manifest = {}
    mold_name = str(manifest.get("mold_file") or f"molde_{TEMPLATE_ID}.xlsx")
    mold_path = pkg_dir / mold_name
    if not mold_path.is_file():
        raise ValueError(f"MOLD_NOT_FOUND:{pkg_dir}")

    periodo = str(manifest.get("periodo") or manifest.get("edition") or "").strip()
    program_year = str(manifest.get("program_year") or manifest.get("folder_year") or "").strip()
    census_year = str(manifest.get("census_year") or "").strip()
    cve_ent = _cve(user, profile, manifest)
    temporality = {
        "edition_label": f"CNGMD {program_year}",
        "reference_period_label": f"INEGI {periodo}",
        "periodo": periodo,
        "source_url": CATALOG_URL,
        "published_at": f"CNGMD {program_year}",
        "temporal_notes": (
            f"Watcher indicadores_habitantes_por_policia; sexostt; "
            f"dato {periodo}; programa {program_year}; población CPV {census_year}; "
            f"cve_ent={cve_ent}"
        ),
    }
    content = mold_path.read_bytes()
    job = create_indicator_job_from_csv(
        content=content,
        filename=mold_path.name,
        template_id=str(manifest.get("template_id") or TEMPLATE_ID),
        user_id=_user_id(user),
        cve_ent=cve_ent,
    )
    job_id = str(
        job.get("id") or job.get("job_id") or (job.get("report") or {}).get("job_id") or ""
    ).strip()
    if not job_id:
        raise RuntimeError(f"JOB_CREATE_FAILED:{TEMPLATE_ID}:{job}")

    applied = apply_indicator_job(
        job_id,
        user_id=_user_id(user),
        user=user,
        temporality=temporality,
    )
    mun_result = {
        "template_id": TEMPLATE_ID,
        "job_id": job_id,
        "job": job,
        "apply": applied,
        "mold_path": str(mold_path),
    }
    try:
        from indicators_admin_service import patch_indicator_habitantes_por_policia_presentation

        catalog_patch = patch_indicator_habitantes_por_policia_presentation(
            TEMPLATE_ID,
            periodo=periodo,
            program_year=program_year,
            census_year=census_year,
            user_id=_user_id(user),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("patch catálogo habitantes por policía: %s", exc)
        catalog_patch = {"ok": False, "error": str(exc)}

    cleanup_info = None
    if cleanup:
        try:
            shutil.rmtree(pkg_dir, ignore_errors=True)
            cleanup_info = {"ok": True, "status": "cleaned", "path": str(pkg_dir)}
        except Exception as exc:  # noqa: BLE001
            cleanup_info = {"ok": False, "status": "cleanup_failed", "error": str(exc)}

    known = {
        "title": manifest.get("title") or f"Habitantes por policía {periodo}",
        "edition": periodo,
        "upc": manifest.get("upc"),
        "corte": program_year,
        "published_at": f"CNGMD {program_year}",
        "periodo": periodo,
        "census_year": census_year,
    }
    msg = (
        f"Habitantes por policía {periodo}: molde {TEMPLATE_ID} aplicado "
        f"(job {job_id}; CNGMD {program_year}; población CPV {census_year}; cve_ent={cve_ent})."
    )
    summary = build_indicator_deliver_summary(
        package_id=pid,
        scopes=[extract_scope_metrics(mun_result, scope="municipal")],
        template_id=TEMPLATE_ID,
        data_year=int(periodo) if periodo.isdigit() else None,
        published_at=f"CNGMD {program_year}",
        catalog_patch=catalog_patch,
        cleanup=cleanup_info,
        message=msg,
        package_dir=str(pkg_dir),
        last_known=known,
    )
    result = finalize_indicator_deliver(summary)
    result["municipal"] = mun_result
    result["job_id"] = job_id
    result["core_clave"] = CORE_CLAVE
    result["catalog_patch"] = catalog_patch

    profile = load_profile()
    profile["last_deliver"] = {
        "ran_at": result.get("ran_at") or result.get("finished_at") or _utc_now_iso(),
        "ok": True,
        "status": "delivered",
        "kind": "indicator_mold",
        "package_id": pid,
        "job_id": job_id,
        "template_id": TEMPLATE_ID,
        "edition": periodo,
        "periodo": periodo,
        "program_year": program_year,
        "census_year": census_year,
        "cve_ent": cve_ent,
        "report_path": result.get("report_path"),
    }
    profile["last_known"] = known
    prev_run = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    profile["last_run"] = {
        **(prev_run or {}),
        "status": "ok",
        "is_new": False,
        "accepted_latest": False,
        "edition": periodo,
        "periodo": periodo,
    }
    save_profile(profile)
    return result
