"""Deliver molde eco_caracteristicas_economicas → Data Refresh + patch ficha."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from data_refresh.indicator_refresh import apply_indicator_job, create_indicator_job_from_csv
from inegi_watcher.adapt import packages_root
from inegi_watcher.indicator_deliver_report import (
    build_indicator_deliver_summary,
    extract_scope_metrics,
    finalize_indicator_deliver,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.territory import default_watcher_cve_ent
from inegi_watcher.sources.indicadores_caracteristicas_economicas import (
    CORE_CLAVE,
    TEMPLATE_ID,
)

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


def _temporality(
    *,
    program_year: int,
    data_year: int,
    profile: Dict[str, Any],
) -> Dict[str, Any]:
    url = str(
        profile.get("catalog_url")
        or f"https://www.inegi.org.mx/programas/ce/{int(program_year)}/"
    ).strip()
    return {
        "edition_label": f"CE {int(program_year)}",
        "reference_period_label": f"Censos Económicos {int(program_year)} (datos {int(data_year)})",
        "periodo": str(int(data_year)),
        "source_url": url or None,
        "temporal_notes": (
            f"Watcher indicadores_caracteristicas_economicas; "
            f"program_year={program_year}; data_year={data_year}"
        ),
    }


def _patch_catalog(
    *,
    program_year: int,
    data_year: int,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    from indicators_admin_service import patch_indicator_caracteristicas_economicas_presentation

    return patch_indicator_caracteristicas_economicas_presentation(
        TEMPLATE_ID,
        program_year=int(program_year),
        data_year=int(data_year),
        user_id=user_id,
    )


def deliver_indicator_caracteristicas_economicas(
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
    if not pkg_dir.is_dir():
        raise ValueError(f"PACKAGE_DIR_NOT_FOUND:{pkg_dir}")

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
        cands = list(pkg_dir.glob("molde_eco_caracteristicas_economicas.xlsx"))
        if not cands:
            raise ValueError(f"MOLD_NOT_FOUND:{pkg_dir}")
        mold_path = cands[0]

    program_year = int(manifest.get("program_year") or 0)
    data_year = int(manifest.get("data_year") or manifest.get("periodo") or 0)
    if program_year < 1999 or data_year < 1990:
        last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
        program_year = int(last_dl.get("program_year") or last_dl.get("year") or program_year or 0)
        data_year = int(last_dl.get("data_year") or data_year or 0)
    if program_year < 1999 or data_year < 1990:
        raise ValueError("DATA_YEAR_REQUIRED")

    cve_ent = str(
        (user or {}).get("cve_ent")
        or profile.get("cve_ent")
        or manifest.get("cve_ent")
        or default_watcher_cve_ent()
    ).zfill(2)

    temporality = _temporality(
        program_year=program_year, data_year=data_year, profile=profile
    )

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

    catalog_patch: Dict[str, Any]
    try:
        catalog_patch = _patch_catalog(
            program_year=program_year,
            data_year=data_year,
            user_id=_user_id(user),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("patch catálogo características económicas falló: %s", exc)
        catalog_patch = {"ok": False, "error": str(exc)}

    cleanup_info = None
    if cleanup:
        try:
            shutil.rmtree(pkg_dir, ignore_errors=True)
            cleanup_info = {"ok": True, "status": "cleaned", "path": str(pkg_dir)}
        except Exception as exc:  # noqa: BLE001
            cleanup_info = {"ok": False, "status": "cleanup_failed", "error": str(exc)}

    known = {
        "title": f"CE {program_year} (datos {data_year})",
        "edition": f"{program_year}|{data_year}",
        "upc": f"{program_year}|{data_year}",
        "corte": f"{program_year}|{data_year}",
        "content_length": None,
        "last_modified": None,
        "published_at": None,
        "periodo": str(data_year),
        "program_year": program_year,
        "data_year": data_year,
    }
    msg = (
        f"CE {program_year} (datos {data_year}): molde {TEMPLATE_ID} aplicado "
        f"(job {job_id}; snapshot indicadores.valor para rollback)."
    )
    summary = build_indicator_deliver_summary(
        package_id=pid,
        scopes=[extract_scope_metrics(mun_result, scope="municipal")],
        template_id=TEMPLATE_ID,
        data_year=data_year,
        published_at=None,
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

    profile = load_profile()
    profile["last_deliver"] = {
        "ran_at": result.get("ran_at") or result.get("finished_at") or _utc_now_iso(),
        "ok": True,
        "status": "delivered",
        "kind": "indicator_mold",
        "package_id": pid,
        "job_id": job_id,
        "template_id": TEMPLATE_ID,
        "edition": known["edition"],
        "periodo": str(data_year),
        "program_year": program_year,
        "data_year": data_year,
        "report_path": result.get("report_path"),
    }
    profile["last_known"] = known
    prev_run = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    profile["last_run"] = {
        **(prev_run or {}),
        "status": "ok",
        "is_new": False,
        "accepted_latest": False,
        "edition": known["edition"],
        "periodo": str(data_year),
    }
    save_profile(profile)
    return result
