"""Deliver molde viv_servicios_vivh → Data Refresh + resumen Studio."""

from __future__ import annotations

import json
import logging
import re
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
from inegi_watcher.sources.indicadores_servicios_vivh import TEMPLATE_ID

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


def _year_from_edition(edition: str) -> int:
    m = re.search(r"(20\d{2}|19\d{2})", str(edition or ""))
    return int(m.group(1)) if m else 2020


def _temporality(edition: str, *, profile: Dict[str, Any]) -> Dict[str, Any]:
    y = str(_year_from_edition(edition))
    url = str(profile.get("catalog_url") or "").strip()
    if not url:
        url = f"https://www.inegi.org.mx/programas/ccpv/{y}/"
    return {
        "edition_label": f"CPV {y} (servicios vivh / ITER)",
        "reference_period_label": f"Censo {y}",
        "source_url": url or None,
        "temporal_notes": (
            f"Watcher indicadores_servicios_vivh; ITER VPH_*/VIVPARH_CV; edition={y}"
        ),
    }


def _patch_catalog(*, data_year: int, user_id: Optional[int] = None) -> Dict[str, Any]:
    """Actualiza labels/fuente del indicador portal + refresh_mold."""
    from indicators_catalog_loader import load_indicators_catalog_raw
    from indicators_catalog_writer import save_indicators_catalog, validate_indicator_entry

    iid = TEMPLATE_ID
    year = int(data_year)
    fuente = (
        f"INEGI. Censo de Población y Vivienda {year}. "
        "Principales resultados por localidad (ITER). Datos abiertos."
    )
    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        return {"ok": False, "error": f"Indicador no encontrado: {iid}"}
    entry = json.loads(json.dumps(indicators[idx]))
    entry["subtitle"] = f"Electricidad, agua entubada y drenaje (INEGI {year})"
    pres = entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    title = (
        "Porcentaje de viviendas particulares habitadas según disponibilidad "
        f"de principales servicios {year}"
    )
    pres["title"] = title
    pres["footer"] = f"Fuente: {fuente}"
    entry["presentation"] = pres
    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["fuente"] = fuente
    md["fecha_final"] = str(year)
    md["periodicidad"] = md.get("periodicidad") or "Decenal"
    entry["metadata"] = md
    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = f"Fuente: {fuente}"
    entry["export"] = export
    entry["core_indicator_key"] = entry.get("core_indicator_key") or "servicios_viviendas"
    amigo = entry.get("amigo") if isinstance(entry.get("amigo"), dict) else {}
    amigo["core_clave"] = "servicios_viviendas"
    entry["amigo"] = amigo
    entry["refresh_mold"] = {
        "core_clave": "servicios_viviendas",
        "metrics": {
            "por_redo_ener": {
                "periodo": str(year),
                "metrica_clave": "por_redo_ener",
                "nombre": "Electricidad",
                "niveles": ["NACIONAL", "ENTIDAD", "MUNICIPIO"],
            },
            "por_redo_agua": {
                "periodo": str(year),
                "metrica_clave": "por_redo_agua",
                "nombre": "Agua entubada",
                "niveles": ["NACIONAL", "ENTIDAD", "MUNICIPIO"],
            },
            "por_redo_drenaje": {
                "periodo": str(year),
                "metrica_clave": "por_redo_drenaje",
                "nombre": "Drenaje",
                "niveles": ["NACIONAL", "ENTIDAD", "MUNICIPIO"],
            },
        },
    }
    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["periodo"] = str(year)
    result["data_year"] = year
    result["presentation_title"] = title
    _ = user_id
    return result


def deliver_indicator_servicios_vivh(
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
        cands = list(pkg_dir.glob("molde_*.xlsx"))
        if not cands:
            raise ValueError(f"MOLD_NOT_FOUND:{pkg_dir}")
        mold_path = cands[0]

    template_id = str(manifest.get("template_id") or TEMPLATE_ID)
    content = mold_path.read_bytes()
    try:
        from inegi_watcher.territory import require_territory

        cve_ent = str(require_territory(profile).get("cve_ent") or "").zfill(2)
    except Exception:  # noqa: BLE001
        cve_ent = str(profile.get("cve_ent") or manifest.get("cve_ent") or "").zfill(2)
    if not cve_ent or cve_ent == "00":
        raise ValueError("CVE_ENT_REQUIRED: configure territorio de la instancia")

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

    edition = str(manifest.get("edition") or manifest.get("data_year") or "").strip()
    if not edition:
        last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
        edition = str(last_dl.get("edition") or last_dl.get("year") or "2020").strip()
    data_year = _year_from_edition(edition)
    temporality = _temporality(edition, profile=profile)

    applied = apply_indicator_job(
        job_id,
        user_id=_user_id(user),
        user=user,
        temporality=temporality,
    )
    mun_result = {
        "template_id": template_id,
        "job_id": job_id,
        "job": job,
        "apply": applied,
        "mold_path": str(mold_path),
        "status": "delivered",
    }

    catalog_patch: Dict[str, Any]
    try:
        catalog_patch = _patch_catalog(data_year=data_year, user_id=_user_id(user))
    except Exception as exc:  # noqa: BLE001
        logger.warning("patch catálogo servicios vivh: %s", exc)
        catalog_patch = {"ok": False, "error": str(exc)}

    cleanup_info = None
    if cleanup:
        try:
            shutil.rmtree(pkg_dir, ignore_errors=True)
            cleanup_info = {
                "ok": True,
                "status": "deleted",
                "deleted": [str(pkg_dir)],
                "path": str(pkg_dir),
                "upc": edition,
            }
        except Exception as exc:  # noqa: BLE001
            cleanup_info = {"ok": False, "status": "cleanup_failed", "error": str(exc)}

    known = {
        "title": f"CPV Servicios vivh {edition}",
        "edition": edition,
        "upc": edition,
        "corte": edition,
        "content_length": None,
        "last_modified": None,
    }
    msg = (
        f"CPV {edition}: molde {template_id} aplicado "
        f"(ITER {cve_ent}+00 → energía/agua/drenaje; job {job_id})."
    )
    summary = build_indicator_deliver_summary(
        package_id=pid,
        scopes=[extract_scope_metrics(mun_result, scope="municipal")],
        template_id=TEMPLATE_ID,
        template_id_nacional=None,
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
    result["cve_ent"] = cve_ent
    result["municipios"] = manifest.get("municipios")
    result["metric_keys"] = manifest.get("metric_keys")

    profile = load_profile()
    profile["cve_ent"] = cve_ent
    profile["last_deliver"] = {
        "ran_at": result.get("ran_at") or result.get("finished_at") or _utc_now_iso(),
        "ok": True,
        "status": "delivered",
        "kind": "indicator_mold",
        "package_id": pid,
        "job_id": job_id,
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "data_year": data_year,
        "cve_ent": cve_ent,
        "report_path": result.get("report_path"),
        "totals": result.get("totals"),
        "scopes": result.get("scopes"),
        "layers_applied": result.get("layers_applied"),
        "catalog_patch": catalog_patch,
        "cleanup": cleanup_info,
        "message": msg,
        "accepted_as_last_known": True,
        "last_known": known,
    }
    profile["last_known"] = known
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
            "title": known["title"],
            "latest_eligible": True,
            "cve_ent": cve_ent,
        },
    }
    save_profile(profile)
    return result
