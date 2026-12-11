"""Deliver molde viv_participacion_vivh → Data Refresh indicadores."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from data_refresh.indicator_refresh import apply_indicator_job, create_indicator_job_from_csv
from inegi_watcher.adapt import packages_root
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.territory import default_watcher_cve_ent
from inegi_watcher.sources.indicadores_participacion_vivh import TEMPLATE_ID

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


def _temporality_from_cpv_edition(
    edition: str, *, profile: Dict[str, Any]
) -> Dict[str, Any]:
    parts = [p.strip() for p in str(edition or "").split("|") if p.strip()]
    latest = parts[0] if parts else ""
    if len(parts) >= 3:
        edition_label = f"CPV {parts[0]} (viviendas {parts[2]}–{parts[0]})"
        period = f"Censos {parts[2]}, {parts[1]} y {parts[0]}"
    elif len(parts) == 2:
        edition_label = f"CPV {parts[0]}"
        period = f"Censos {parts[1]} y {parts[0]}"
    else:
        edition_label = f"CPV {latest}" if latest else "CPV"
        period = f"Censo {latest}" if latest else "CPV"
    url = str(profile.get("catalog_url") or "").strip()
    if not url and latest:
        url = f"https://www.inegi.org.mx/programas/ccpv/{latest}/"
    return {
        "edition_label": edition_label,
        "reference_period_label": period,
        "source_url": url or None,
        "temporal_notes": (
            f"Watcher indicadores_participacion_vivh; edition={edition or 'n/d'}"
        ),
    }


def _years_from_edition_or_manifest(
    edition: str, manifest: Dict[str, Any], profile: Dict[str, Any]
) -> tuple[int, int, int]:
    """latest, prev, prev_prev desde edition `YYYY|YYYY|YYYY` o manifest/profile."""
    parts = [p.strip() for p in str(edition or "").split("|") if p.strip()]
    ly = py = ppy = 0
    if len(parts) >= 3:
        try:
            ly, py, ppy = int(parts[0]), int(parts[1]), int(parts[2])
        except (TypeError, ValueError):
            ly = py = ppy = 0
    if ly < 1990 or py < 1990 or ppy < 1990:
        try:
            ly = int(manifest.get("latest_year") or manifest.get("data_year") or ly or 0)
            py = int(manifest.get("year_prev") or py or 0)
            ppy = int(manifest.get("year_prev_prev") or ppy or 0)
        except (TypeError, ValueError):
            pass
    if ly < 1990 or py < 1990 or ppy < 1990:
        last_dl = (
            profile.get("last_download")
            if isinstance(profile.get("last_download"), dict)
            else {}
        )
        try:
            ly = int(last_dl.get("year") or last_dl.get("latest_year") or ly or 0)
            py = int(last_dl.get("year_prev") or py or 0)
            ppy = int(last_dl.get("year_prev_prev") or ppy or 0)
        except (TypeError, ValueError):
            pass
    return ly, py, ppy


def _patch_catalog(
    *,
    latest_year: int,
    prev_year: int,
    prev_prev_year: int,
    published_at: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    from indicators_admin_service import patch_indicator_participacion_vivh_presentation

    return patch_indicator_participacion_vivh_presentation(
        TEMPLATE_ID,
        latest_year=int(latest_year),
        prev_year=int(prev_year),
        prev_prev_year=int(prev_prev_year),
        published_at=published_at,
        user_id=user_id,
    )


def deliver_indicator_participacion_vivh(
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
        cands = list(pkg_dir.glob("molde_*.xlsx"))
        if not cands:
            raise ValueError(f"MOLD_NOT_FOUND:{pkg_dir}")
        mold_path = cands[0]

    template_id = str(manifest.get("template_id") or TEMPLATE_ID)
    content = mold_path.read_bytes()
    cve_ent = str(
        (user or {}).get("cve_ent")
        or profile.get("cve_ent")
        or manifest.get("cve_ent")
        or default_watcher_cve_ent()
    ).zfill(2)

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
        raise RuntimeError(f"JOB_CREATE_FAILED:{job}")

    edition = str(manifest.get("edition") or "").strip()
    if not edition:
        last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
        edition = str(last_dl.get("edition") or "").strip()
    temporality = _temporality_from_cpv_edition(edition, profile=profile)

    applied = apply_indicator_job(
        job_id,
        user_id=_user_id(user),
        user=user,
        temporality=temporality,
    )

    ly, py, ppy = _years_from_edition_or_manifest(edition, manifest, profile)
    published_at = (
        manifest.get("published_at")
        or (
            (profile.get("last_download") or {}).get("published_at")
            if isinstance(profile.get("last_download"), dict)
            else None
        )
    )
    catalog_patch: Dict[str, Any]
    if ly >= 1990 and py >= 1990 and ppy >= 1990:
        try:
            catalog_patch = _patch_catalog(
                latest_year=ly,
                prev_year=py,
                prev_prev_year=ppy,
                published_at=str(published_at) if published_at else None,
                user_id=_user_id(user),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("patch catálogo participación vivh falló: %s", exc)
            catalog_patch = {"ok": False, "error": str(exc)}
    else:
        catalog_patch = {
            "ok": False,
            "error": f"YEARS_INCOMPLETE:latest={ly},prev={py},prev_prev={ppy}",
        }

    cleanup_info = None
    if cleanup:
        try:
            shutil.rmtree(pkg_dir, ignore_errors=True)
            cleanup_info = {"ok": True, "status": "cleaned", "path": str(pkg_dir)}
        except Exception as exc:  # noqa: BLE001
            cleanup_info = {"ok": False, "status": "cleanup_failed", "error": str(exc)}

    result = {
        "ok": True,
        "status": "delivered",
        "package_id": pid,
        "template_id": template_id,
        "job_id": job_id,
        "job": job,
        "apply": applied,
        "catalog_patch": catalog_patch,
        "cleanup": cleanup_info,
        "message": f"Indicador {template_id} aplicado (job {job_id}).",
        "ran_at": _utc_now_iso(),
    }
    profile = load_profile()
    profile["last_deliver"] = {
        "ran_at": result["ran_at"],
        "ok": True,
        "status": "delivered",
        "package_id": pid,
        "job_id": job_id,
        "template_id": template_id,
    }
    if edition:
        profile["last_known"] = {
            "title": f"CPV Participación vivh {edition}",
            "edition": edition,
            "upc": edition,
            "corte": edition,
            "content_length": None,
            "last_modified": None,
        }
        prev_run = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
        profile["last_run"] = {
            **(prev_run or {}),
            "status": "ok",
            "is_new": False,
            "accepted_latest": True,
            "message": f"Entrega OK; last_known={edition}.",
            "latest": {
                "upc": edition,
                "edition": edition,
                "corte": edition,
                "title": f"CPV Participación vivh {edition}",
            },
        }
    save_profile(profile)
    return result
