"""Deliver molde de marginación → explorador.municipio_resumen.grado_marginacion."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from data_refresh.resumen_refresh import apply_resumen_upload
from inegi_watcher.adapt import packages_root
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.explorador_marginacion import (
    CATALOG_URL,
    FALLBACK_YEAR,
    RESUMEN_FIELD,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cve(user: Optional[Dict[str, Any]], profile: Dict[str, Any], manifest: Dict[str, Any]) -> str:
    raw = str(
        (user or {}).get("cve_ent") or profile.get("cve_ent") or manifest.get("cve_ent") or ""
    ).strip()
    if not raw:
        raw = str(require_territory(profile)["cve_ent"])
    cve = raw.zfill(2)[-2:]
    if not cve.isdigit() or cve == "00":
        raise ValueError("CVE_ENT_REQUIRED")
    return cve


def deliver_explorador_marginacion(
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
    manifest: Dict[str, Any] = {}
    manifest_path = pkg_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            manifest = {}
    mold_name = str(manifest.get("mold_file") or f"molde_{TEMPLATE_ID}.xlsx")
    mold_path = pkg_dir / mold_name
    if not mold_path.is_file():
        raise ValueError(f"MOLD_NOT_FOUND:{pkg_dir}")

    periodo = str(
        manifest.get("periodo") or manifest.get("edition") or FALLBACK_YEAR
    ).strip()
    cve_ent = _cve(user, profile, manifest)
    applied = apply_resumen_upload(
        content=mold_path.read_bytes(),
        filename=mold_path.name,
        user=user,
        cve_ent=cve_ent,
    )
    fields = list(applied.get("fields_written") or [])
    if RESUMEN_FIELD not in fields:
        raise RuntimeError(
            f"MARGINACION_APPLY_SIN_CAMPO: se esperaba {RESUMEN_FIELD}, llegó {fields}"
        )

    cleanup_info = None
    if cleanup:
        try:
            shutil.rmtree(pkg_dir, ignore_errors=True)
            cleanup_info = {"ok": True, "status": "cleaned", "path": str(pkg_dir)}
        except Exception as exc:  # noqa: BLE001
            cleanup_info = {"ok": False, "status": "cleanup_failed", "error": str(exc)}

    known = {
        "title": manifest.get("title") or f"Grado de marginación {periodo}",
        "edition": periodo,
        "upc": manifest.get("upc"),
        "corte": periodo,
        "periodo": periodo,
        "cve_ent": cve_ent,
    }
    ran_at = _utc_now_iso()
    msg = (
        f"Marginación {periodo}: {RESUMEN_FIELD} aplicado "
        f"({applied.get('upserted')} municipios; cve_ent={cve_ent}). "
        "No se tocaron superficie, región ni rezago social."
    )
    result: Dict[str, Any] = {
        "ok": True,
        "status": "delivered",
        "kind": "resumen_mold",
        "message": msg,
        "package_id": pid,
        "package_dir": str(pkg_dir),
        "template_id": TEMPLATE_ID,
        "resumen_field": RESUMEN_FIELD,
        "periodo": periodo,
        "cve_ent": cve_ent,
        "source_url": CATALOG_URL,
        "apply": applied,
        "cleanup": cleanup_info,
        "last_known": known,
        "ran_at": ran_at,
        "finished_at": ran_at,
        "kpi_slots": ["panel.grad_marg", "kpi4"],
    }
    profile = load_profile()
    profile["last_deliver"] = {
        "ran_at": ran_at,
        "ok": True,
        "status": "delivered",
        "kind": "resumen_mold",
        "package_id": pid,
        "template_id": TEMPLATE_ID,
        "resumen_field": RESUMEN_FIELD,
        "edition": periodo,
        "periodo": periodo,
        "upc": known.get("upc") or manifest.get("upc"),
        "cve_ent": cve_ent,
        "upserted": applied.get("upserted"),
    }
    profile["last_known"] = known
    save_profile(profile)
    logger.info(
        "deliver marginacion %s upserted=%s",
        pid,
        applied.get("upserted"),
    )
    return result
