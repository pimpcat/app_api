"""Dual deliver moldes socio_analfabetismo (+ __nacional) y patch ficha/fuente."""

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
from inegi_watcher.sources.indicadores_analfabetismo import (
    TEMPLATE_ID,
    TEMPLATE_ID_NACIONAL,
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
    data_year: int,
    prev_year: int,
    *,
    profile: Dict[str, Any],
    published_at: Optional[str],
) -> Dict[str, Any]:
    year = str(int(data_year))
    prev = str(int(prev_year)) if prev_year >= 1990 else ""
    url = str(
        profile.get("catalog_url")
        or f"https://www.inegi.org.mx/programas/ccpv/{year}/"
    ).strip()
    years_label = f"{prev} y {year}" if prev else year
    return {
        "edition_label": f"CPV {years_label}",
        "reference_period_label": f"Censos {years_label}",
        "periodo": year,
        "source_url": url or None,
        "published_at": published_at,
        "temporal_notes": (
            f"Watcher indicadores_analfabetismo; latest={year}; prev_latest={prev or 'n/d'}; "
            f"ultima_actualizacion={published_at or 'n/d'}"
        ),
    }


def _patch_catalog(
    *,
    data_year: int,
    prev_year: int,
    published_at: Optional[str],
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    from indicators_admin_service import patch_indicator_analfabetismo_presentation

    return patch_indicator_analfabetismo_presentation(
        TEMPLATE_ID,
        data_year=int(data_year),
        prev_year=int(prev_year) if prev_year >= 1990 else None,
        published_at=published_at,
        user_id=user_id,
    )


def _apply_one_mold(
    *,
    mold_path: Path,
    template_id: str,
    cve_ent: str,
    user: Optional[Dict[str, Any]],
    temporality: Dict[str, Any],
) -> Dict[str, Any]:
    content = mold_path.read_bytes()
    job = create_indicator_job_from_csv(
        content=content,
        filename=mold_path.name,
        template_id=template_id,
        user_id=_user_id(user),
        cve_ent=cve_ent,
    )
    job_id = str(
        job.get("id") or job.get("job_id") or (job.get("report") or {}).get("job_id") or ""
    ).strip()
    if not job_id:
        raise RuntimeError(f"JOB_CREATE_FAILED:{template_id}:{job}")

    applied = apply_indicator_job(
        job_id,
        user_id=_user_id(user),
        user=user,
        temporality=temporality,
    )
    return {
        "template_id": template_id,
        "job_id": job_id,
        "job": job,
        "apply": applied,
        "mold_path": str(mold_path),
    }


def deliver_indicator_analfabetismo(
    *,
    package_id: Optional[str] = None,
    confirm: bool = True,
    cleanup: bool = False,
    user: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if not confirm:
        raise ValueError("CONFIRM_REQUIRED: pase confirm=true para aplicar los moldes")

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

    mold_mun_name = str(manifest.get("mold_file") or f"molde_{TEMPLATE_ID}.xlsx")
    mold_nat_name = str(
        manifest.get("mold_file_nacional") or f"molde_{TEMPLATE_ID_NACIONAL}.xlsx"
    )
    mold_mun = pkg_dir / mold_mun_name
    mold_nat = pkg_dir / mold_nat_name
    if not mold_mun.is_file():
        cands = list(pkg_dir.glob("molde_socio_analfabetismo.xlsx"))
        if not cands:
            raise ValueError(f"MOLD_MUN_NOT_FOUND:{pkg_dir}")
        mold_mun = cands[0]
    if not mold_nat.is_file():
        cands = list(pkg_dir.glob("molde_socio_analfabetismo__nacional.xlsx"))
        if not cands:
            raise ValueError(f"MOLD_NAT_NOT_FOUND:{pkg_dir}")
        mold_nat = cands[0]

    data_year = int(manifest.get("latest_year") or manifest.get("data_year") or 0)
    prev_year = int(manifest.get("prev_year") or 0)
    if data_year < 1990:
        last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
        data_year = int(last_dl.get("latest_year") or last_dl.get("data_year") or 0)
        prev_year = int(last_dl.get("prev_year") or prev_year or 0)
    if data_year < 1990:
        raise ValueError("DATA_YEAR_REQUIRED")

    published_at = (
        manifest.get("published_at")
        or (
            (profile.get("last_download") or {}).get("published_at")
            if isinstance(profile.get("last_download"), dict)
            else None
        )
    )
    published_at = str(published_at).strip() if published_at else None

    cve_ent = str(
        (user or {}).get("cve_ent")
        or profile.get("cve_ent")
        or manifest.get("cve_ent")
        or default_watcher_cve_ent()
    ).zfill(2)

    temporality = _temporality(
        data_year, prev_year, profile=profile, published_at=published_at
    )

    mun_result = _apply_one_mold(
        mold_path=mold_mun,
        template_id=str(manifest.get("template_id") or TEMPLATE_ID),
        cve_ent=cve_ent,
        user=user,
        temporality=temporality,
    )
    nat_result = _apply_one_mold(
        mold_path=mold_nat,
        template_id=str(manifest.get("template_id_nacional") or TEMPLATE_ID_NACIONAL),
        cve_ent=cve_ent,
        user=user,
        temporality=temporality,
    )

    catalog_patch: Dict[str, Any]
    try:
        catalog_patch = _patch_catalog(
            data_year=data_year,
            prev_year=prev_year,
            published_at=published_at,
            user_id=_user_id(user),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("patch catálogo analfabetismo falló: %s", exc)
        catalog_patch = {"ok": False, "error": str(exc)}

    cleanup_info = None
    if cleanup:
        try:
            shutil.rmtree(pkg_dir, ignore_errors=True)
            cleanup_info = {"ok": True, "status": "cleaned", "path": str(pkg_dir)}
        except Exception as exc:  # noqa: BLE001
            cleanup_info = {"ok": False, "status": "cleanup_failed", "error": str(exc)}

    ed = f"{data_year}|{prev_year}" if prev_year >= 1990 else str(data_year)
    known = {
        "title": f"CPV Analfabetismo {ed}",
        "edition": ed,
        "upc": ed,
        "corte": ed,
        "content_length": None,
        "last_modified": None,
        "published_at": published_at,
        "periodo": str(data_year),
    }
    msg = (
        f"CPV {ed}: moldes socio_analfabetismo (+ nacional) aplicados "
        f"(jobs {mun_result.get('job_id')}, {nat_result.get('job_id')}; "
        "snapshot indicadores.valor para rollback)."
    )
    summary = build_indicator_deliver_summary(
        package_id=pid,
        scopes=[
            extract_scope_metrics(mun_result, scope="municipal"),
            extract_scope_metrics(nat_result, scope="nacional"),
        ],
        template_id=TEMPLATE_ID,
        template_id_nacional=TEMPLATE_ID_NACIONAL,
        data_year=data_year,
        published_at=published_at,
        catalog_patch=catalog_patch,
        cleanup=cleanup_info,
        message=msg,
        package_dir=str(pkg_dir),
        last_known=known,
    )
    result = finalize_indicator_deliver(summary)
    result["municipal"] = mun_result
    result["nacional"] = nat_result
    result["job_id"] = mun_result.get("job_id")

    profile = load_profile()
    profile["last_deliver"] = {
        "ran_at": result.get("ran_at") or result.get("finished_at") or _utc_now_iso(),
        "ok": True,
        "status": "delivered",
        "kind": "indicator_mold_dual",
        "package_id": pid,
        "job_id": mun_result.get("job_id"),
        "job_id_nacional": nat_result.get("job_id"),
        "template_id": TEMPLATE_ID,
        "template_id_nacional": TEMPLATE_ID_NACIONAL,
        "edition": ed,
        "periodo": str(data_year),
        "published_at": published_at,
        "report_path": result.get("report_path"),
    }
    profile["last_known"] = known
    prev_run = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    profile["last_run"] = {
        **(prev_run or {}),
        "status": "ok",
        "is_new": False,
        "accepted_latest": True,
        "message": f"Entrega OK; last_known={ed}.",
        "latest": {
            "upc": known.get("upc"),
            "edition": ed,
            "corte": ed,
            "title": known.get("title"),
        },
        "published_at": published_at,
        "edition": ed,
        "periodo": str(data_year),
    }
    save_profile(profile)
    return result
