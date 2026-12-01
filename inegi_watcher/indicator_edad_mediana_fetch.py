"""Dry-run + descarga CPV latest (solo) para indicador Edad mediana."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.cpv_abbr import abbr_lower, abbr_url_variants, cve_ent_from_profile
from inegi_watcher.download import staging_root
from inegi_watcher.indicator_poblacion_fetch import (
    _http_get_bytes,
    discover_cpv_years,
)
from inegi_watcher.profile import load_profile, save_profile

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0 (+indicadores_edad_mediana)"
    )


def staging_cpv_dir() -> Path:
    root = staging_root() / "cpv_edad_mediana"
    root.mkdir(parents=True, exist_ok=True)
    return root


def edition_fingerprint(latest_year: int) -> str:
    return str(int(latest_year))


def select_latest_census(
    years: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    censos = [y for y in years if not y.get("is_conteo")]
    pool = censos or list(years)
    return pool[0] if pool else None


def build_cpv_download_url(
    profile: Dict[str, Any], year: int, *, abbr: Optional[str] = None
) -> str:
    cve = cve_ent_from_profile(profile)
    a = (abbr or abbr_lower(profile)).strip()
    y = int(year)
    if y >= 2020:
        tpl = str(
            profile.get("cpv_xlsx_url_template_2020")
            or (
                "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
                "cpv{year}_b_{abbr}_01_poblacion.xlsx"
            )
        )
        return tpl.format(year=y, abbr=a, Abbr=a[:1].upper() + a[1:], cve_ent=cve)
    tpl = str(
        profile.get("cpv_xls_url_template_2010")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/Basico/"
            "01_02B_MUNICIPAL_{cve_ent}.xls"
        )
    )
    return tpl.format(year=y, abbr=a, Abbr=a[:1].upper() + a[1:], cve_ent=cve)


def _url_candidates(profile: Dict[str, Any], year: int) -> List[str]:
    y = int(year)
    if y < 2020:
        return [build_cpv_download_url(profile, y)]
    out: List[str] = []
    for a in abbr_url_variants(profile):
        u = build_cpv_download_url(profile, y, abbr=a)
        if u not in out:
            out.append(u)
    return out


def _try_reuse_sibling(year: int, cve: str, dest: Path) -> Optional[Path]:
    """Reusa tabulado ya bajado por población/crecimiento (mismo cve_ent)."""
    # staging_root = …/indicadores_edad_mediana/staging → parent.parent = inegi_watcher
    data_root = staging_root().parent.parent
    candidates = [
        data_root
        / "indicadores_poblacion"
        / "staging"
        / "cpv_poblacion"
        / f"cpv{year}_poblacion_{cve}.xlsx",
        data_root
        / "indicadores_crecimiento"
        / "staging"
        / "cpv_crecimiento"
        / f"cpv{year}_poblacion_{cve}.xlsx",
        data_root
        / "indicadores_poblacion"
        / "staging"
        / "cpv_poblacion"
        / f"cpv{year}_poblacion_{cve}.xls",
    ]
    for src in candidates:
        if src.is_file() and src.stat().st_size > 1000:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            return src
    return None


def download_year_file(
    profile: Dict[str, Any], year: int, *, force: bool = False
) -> Dict[str, Any]:
    timeout = int(profile.get("download_timeout_seconds") or 600)
    y = int(year)
    cve = cve_ent_from_profile(profile)
    ext = ".xls" if 2010 <= y < 2020 else ".xlsx"
    dest = staging_cpv_dir() / f"cpv{y}_poblacion_{cve}{ext}"
    meta_path = dest.with_suffix(dest.suffix + ".meta.json")

    if dest.is_file() and not force and dest.stat().st_size > 1000:
        return {
            "ok": True,
            "status": "already_present",
            "year": y,
            "url": build_cpv_download_url(profile, y),
            "path": str(dest),
            "bytes": dest.stat().st_size,
        }

    reused = None if force else _try_reuse_sibling(y, cve, dest)
    if reused is not None:
        meta = {
            "year": y,
            "url": f"reuse:{reused}",
            "bytes": dest.stat().st_size,
            "downloaded_at": _utc_now_iso(),
            "path": str(dest),
            "reused_from": str(reused),
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return {
            "ok": True,
            "status": "reused",
            "year": y,
            "url": meta["url"],
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "reused_from": str(reused),
        }

    urls = _url_candidates(profile, y)
    last_err: Optional[Exception] = None
    data: Optional[bytes] = None
    ctype = ""
    used = urls[0]
    for url in urls:
        try:
            data, ctype = _http_get_bytes(url, profile=profile, timeout=timeout)
            used = url
            break
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            logger.info("CPV edad_mediana %s falló %s: %s", y, url, exc)
    if data is None:
        raise RuntimeError(f"DOWNLOAD_FAILED:{y}:{last_err}")

    dest.write_bytes(data)
    meta = {
        "year": y,
        "url": used,
        "bytes": len(data),
        "content_type": ctype,
        "downloaded_at": _utc_now_iso(),
        "path": str(dest),
        "abbr": abbr_lower(profile),
        "candidates_tried": urls,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": True,
        "status": "downloaded",
        "year": y,
        "url": used,
        "path": str(dest),
        "bytes": len(data),
        "content_type": ctype,
    }


def run_cpv_edad_mediana_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    profile = load_profile()
    if not profile.get("enabled") and not force:
        return {
            "ok": True,
            "skipped": True,
            "status": "disabled",
            "message": "Watcher deshabilitado (enabled=false).",
            "ran_at": _utc_now_iso(),
            "items": [],
            "comparison": {
                "latest": None,
                "last_known": profile.get("last_known") or {},
                "is_new": False,
                "items": [],
            },
        }

    years = discover_cpv_years(profile)
    latest = select_latest_census(years)
    if not latest:
        result = {
            "ok": False,
            "status": "empty",
            "message": "No se pudo determinar el latest de CPV.",
            "ran_at": _utc_now_iso(),
            "items": years,
            "comparison": {
                "latest": None,
                "last_known": profile.get("last_known") or {},
                "is_new": False,
                "items": years,
            },
        }
        profile["last_run"] = {
            "ran_at": result["ran_at"],
            "ok": False,
            "status": "empty",
            "message": result["message"],
            "items_count": len(years),
            "is_new": False,
        }
        save_profile(profile)
        return result

    ly = int(latest["year"])
    fp = edition_fingerprint(ly)
    known = profile.get("last_known") or {}
    known_fp = str(known.get("upc") or known.get("edition") or "").strip()
    is_new = bool(fp and fp != known_fp)

    latest_item = {
        "upc": fp,
        "title": f"CPV Edad mediana {ly}",
        "edition": fp,
        "corte": fp,
        "year_latest": ly,
        "ficha_url": f"https://www.inegi.org.mx/programas/ccpv/{ly}/",
        "state_zip_url": build_cpv_download_url(profile, ly),
        "latest_eligible": True,
        "role": "latest",
    }

    items_out = []
    for y in years:
        yi = int(y["year"])
        items_out.append(
            {
                "upc": str(yi),
                "title": f"CPV {yi}" + (" (conteo)" if y.get("is_conteo") else ""),
                "edition": str(yi),
                "ficha_url": y.get("href"),
                "latest_eligible": yi == ly,
                "latest_skip_reason": None
                if yi == ly
                else ("conteo" if y.get("is_conteo") else "no es latest"),
                "is_conteo": bool(y.get("is_conteo")),
                "role": "latest" if yi == ly else None,
            }
        )

    comparison = {
        "latest": latest_item,
        "last_known": known,
        "is_new": is_new,
        "new_upc": fp if is_new else None,
        "items": items_out,
        "year_latest": ly,
        "latest_rules": {
            "prefer_census_over_conteo": True,
            "pair": "latest_only",
        },
    }

    accepted = False
    if accept_latest:
        profile["last_known"] = {
            "title": latest_item["title"],
            "edition": fp,
            "upc": fp,
            "corte": fp,
            "content_length": None,
            "last_modified": None,
        }
        accepted = True
        is_new = False
        comparison["is_new"] = False
        comparison["new_upc"] = None
        comparison["last_known"] = profile["last_known"]

    status = "new_edition" if is_new else "ok"
    result = {
        "ok": True,
        "status": status,
        "message": (
            f"CPV edad mediana: latest={ly} "
            + (
                "(aceptado como last_known)."
                if accepted
                else ("(novedad)." if is_new else "(sin cambio vs last_known).")
            )
        ),
        "ran_at": _utc_now_iso(),
        "items": items_out,
        "comparison": comparison,
        "latest": latest_item,
    }
    profile["last_run"] = {
        "ran_at": result["ran_at"],
        "ok": True,
        "status": status,
        "message": result["message"],
        "items_count": len(items_out),
        "items_preview": items_out[:8],
        "latest": latest_item,
        "is_new": bool(is_new),
        "accepted_latest": accepted,
    }
    save_profile(profile)
    return result


def download_cpv_latest(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    dry = run_cpv_edad_mediana_dry_run(force=True, accept_latest=False)
    comp = dry.get("comparison") or {}
    latest = comp.get("latest") or {}
    ly = latest.get("year_latest") or comp.get("year_latest")
    if not ly:
        return {
            "ok": False,
            "status": "missing_years",
            "message": "Falta año latest; ejecute dry-run primero.",
            "dry_run": dry,
        }

    try:
        file_info = download_year_file(profile, int(ly), force=force)
    except Exception as exc:  # noqa: BLE001
        logger.exception("download CPV edad_mediana %s", ly)
        return {
            "ok": False,
            "status": "download_failed",
            "message": f"Falló descarga CPV {ly}: {exc}",
            "year": int(ly),
        }

    edition = edition_fingerprint(int(ly))
    payload = {
        "ok": True,
        "status": "downloaded",
        "message": f"Descargado CPV {ly} (edad mediana / hoja 04).",
        "year_latest": int(ly),
        "edition": edition,
        "files": [file_info],
        "artifact": {
            "path": file_info.get("path"),
            "files": [file_info],
            "bytes": int(file_info.get("bytes") or 0),
            "url": file_info.get("url"),
            "edition": edition,
            "status": file_info.get("status") or "downloaded",
        },
    }
    profile = load_profile()
    profile["last_download"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "downloaded",
        "edition": edition,
        "files": [
            {
                "year": file_info.get("year"),
                "path": file_info.get("path"),
                "bytes": file_info.get("bytes"),
            }
        ],
    }
    save_profile(profile)
    return payload
