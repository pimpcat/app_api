"""Deliver molde socio_crecimiento → Data Refresh indicadores (prepare+apply)."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from data_refresh.indicator_refresh import apply_indicator_job, create_indicator_job_from_csv
from inegi_watcher.adapt import packages_root
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.territory import default_watcher_cve_ent
from inegi_watcher.sources.indicadores_crecimiento import TEMPLATE_ID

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
    """Metadatos SVTI a partir del fingerprint latest|prev|prev_prev."""
    parts = [p.strip() for p in str(edition or "").split("|") if p.strip()]
    latest = parts[0] if parts else ""
    if len(parts) >= 3:
        edition_label = f"CPV {parts[0]} (crecimiento {parts[2]}–{parts[0]})"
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
            f"Watcher indicadores_crecimiento; edition={edition or 'n/d'}"
        ),
    }


def deliver_indicator_crecimiento(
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
            "title": f"CPV Crecimiento {edition}",
            "edition": edition,
            "upc": edition,
            # corte = fingerprint (mismo que upc/edition) para comparar novedad.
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
                "title": f"CPV Crecimiento {edition}",
            },
        }
    save_profile(profile)
    return result
