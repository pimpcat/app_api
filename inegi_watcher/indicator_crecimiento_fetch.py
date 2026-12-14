"""Dry-run + descarga CPV (latest / prev / prev_prev) para indicador Crecimiento."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.download import staging_root
from inegi_watcher.indicator_poblacion_fetch import (
    discover_cpv_years,
    _http_get_bytes,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_crecimiento import (
    CVE_ENT_ABBR,
    CVE_ENT_ABBR_2000,
)

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cve_ent(profile: Dict[str, Any]) -> str:
    from inegi_watcher.cpv_abbr import cve_ent_from_profile

    return cve_ent_from_profile(profile)


def _abbr(profile: Dict[str, Any]) -> str:
    cve = _cve_ent(profile)
    return str(CVE_ENT_ABBR.get(cve) or profile.get("slug") or "").strip().lower()


def _abbr_2000(profile: Dict[str, Any]) -> str:
    cve = _cve_ent(profile)
    mapped = CVE_ENT_ABBR_2000.get(cve)
    if mapped:
        return str(mapped)
    # Fallback TitleCase sobre abbr 2020
    base = _abbr(profile)
    return base[:1].upper() + base[1:] if base else ""


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0 (+indicadores_crecimiento)"
    )


def staging_cpv_dir() -> Path:
    root = staging_root() / "cpv_crecimiento"
    root.mkdir(parents=True, exist_ok=True)
    return root


def edition_fingerprint(latest: int, prev: int, prev_prev: int) -> str:
    return f"{latest}|{prev}|{prev_prev}"


def select_latest_prev_prev_prev_census(
    years: List[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Tres censos (no conteo): latest, prev_latest, prev_prev_latest."""
    censos = [y for y in years if not y.get("is_conteo")]
    pool = censos or list(years)
    if len(pool) < 3:
        return (
            pool[0] if pool else None,
            pool[1] if len(pool) > 1 else None,
            pool[2] if len(pool) > 2 else None,
        )
    return pool[0], pool[1], pool[2]


def build_cpv_download_url(profile: Dict[str, Any], year: int) -> str:
    """URL primaria del tabulado según familia de año."""
    cve = _cve_ent(profile)
    abbr = _abbr(profile)
    abbr2000 = _abbr_2000(profile)
    y = int(year)
    if y >= 2020:
        tpl = str(
            profile.get("cpv_xlsx_url_template_2020")
            or (
                "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
                "cpv{year}_b_{abbr}_01_poblacion.xlsx"
            )
        )
        return tpl.format(year=y, abbr=abbr, Abbr=abbr2000, cve_ent=cve)
    if y >= 2010:
        tpl = str(
            profile.get("cpv_xls_url_template_2010")
            or (
                "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/Basico/"
                "01_02B_MUNICIPAL_{cve_ent}.xls"
            )
        )
        return tpl.format(year=y, abbr=abbr, Abbr=abbr2000, cve_ent=cve)
    # ≤2000: libro estatal CPyV{year}_{Abbr}_Poblacion.xlsx
    tpl = str(
        profile.get("cpv_xlsx_url_template_2000")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "CPyV{year}_{Abbr}_Poblacion.xlsx"
        )
    )
    return tpl.format(year=y, abbr=abbr, Abbr=abbr2000, cve_ent=cve)


def _url_candidates_2000(profile: Dict[str, Any], year: int) -> List[str]:
    """Estatales (variantes de Abbr; ``cpv_url_variants`` agrega el infijo _D)."""
    cve = _cve_ent(profile)
    abbr = _abbr(profile)
    abbr2000 = _abbr_2000(profile)
    y = int(year)
    tpl = str(
        profile.get("cpv_xlsx_url_template_2000")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "CPyV{year}_{Abbr}_Poblacion.xlsx"
        )
    )
    variants = []
    for a in (abbr2000, abbr2000.upper(), abbr2000.lower(), abbr.capitalize(), abbr.upper()):
        if a and a not in variants:
            variants.append(a)
    out: List[str] = []
    for a in variants:
        out.append(tpl.format(year=y, abbr=abbr, Abbr=a, cve_ent=cve))
    # dedupe preserve order
    seen = set()
    uniq: List[str] = []
    for u in out:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq


def download_year_file(
    profile: Dict[str, Any], year: int, *, force: bool = False
) -> Dict[str, Any]:
    timeout = int(profile.get("download_timeout_seconds") or 600)
    y = int(year)
    ext = ".xls" if 2010 <= y < 2020 else ".xlsx"
    dest = staging_cpv_dir() / f"cpv{y}_poblacion_{_cve_ent(profile)}{ext}"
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

    from inegi_watcher.cpv_abbr import cpv_url_variants

    urls = cpv_url_variants(
        _url_candidates_2000(profile, y)
        if y < 2010
        else [build_cpv_download_url(profile, y)]
    )
    last_err: Optional[Exception] = None
    data: Optional[bytes] = None
    ctype = ""
    used_url = urls[0]
    for url in urls:
        try:
            data, ctype = _http_get_bytes(url, profile=profile, timeout=timeout)
            used_url = url
            break
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            logger.info("CPV %s candidato falló %s: %s", y, url, exc)
            continue
    if data is None:
        raise RuntimeError(f"DOWNLOAD_FAILED:{y}:{last_err}")

    dest.write_bytes(data)
    meta = {
        "year": y,
        "url": used_url,
        "bytes": len(data),
        "content_type": ctype,
        "downloaded_at": _utc_now_iso(),
        "path": str(dest),
        "candidates_tried": urls,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": True,
        "status": "downloaded",
        "year": y,
        "url": used_url,
        "path": str(dest),
        "bytes": len(data),
        "content_type": ctype,
    }


def run_cpv_crecimiento_dry_run(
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
    latest, prev, prev_prev = select_latest_prev_prev_prev_census(years)
    if not latest or not prev or not prev_prev:
        result = {
            "ok": False,
            "status": "empty",
            "message": (
                "No se pudieron determinar latest, prev y prev_prev de CPV "
                f"(hallados: {len([x for x in (latest, prev, prev_prev) if x])}/3)."
            ),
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
        }
        save_profile(profile)
        return result

    ly, py, ppy = int(latest["year"]), int(prev["year"]), int(prev_prev["year"])
    fp = edition_fingerprint(ly, py, ppy)
    known = profile.get("last_known") or {}
    known_fp = str(known.get("upc") or known.get("edition") or "").strip()
    is_new = bool(fp and fp != known_fp)

    latest_item = {
        "upc": fp,
        "title": f"CPV Crecimiento {ly} / {py} / {ppy}",
        "edition": fp,
        "year_latest": ly,
        "year_prev": py,
        "year_prev_prev": ppy,
        "ficha_url": f"https://www.inegi.org.mx/programas/ccpv/{ly}/",
        "state_zip_url": build_cpv_download_url(profile, ly),
        "prev_url": build_cpv_download_url(profile, py),
        "prev_prev_url": build_cpv_download_url(profile, ppy),
        "latest_eligible": True,
        "roles": {
            "latest": ly,
            "prev_latest": py,
            "prev_prev_latest": ppy,
        },
    }

    triple = {ly, py, ppy}
    items_out = []
    for y in years:
        yi = int(y["year"])
        role = None
        if yi == ly:
            role = "latest"
        elif yi == py:
            role = "prev_latest"
        elif yi == ppy:
            role = "prev_prev_latest"
        items_out.append(
            {
                "upc": str(yi),
                "title": f"CPV {yi}" + (" (conteo)" if y.get("is_conteo") else ""),
                "edition": str(yi),
                "ficha_url": y.get("href"),
                "latest_eligible": yi in triple,
                "latest_skip_reason": None
                if yi in triple
                else ("conteo" if y.get("is_conteo") else "fuera del triple"),
                "is_conteo": bool(y.get("is_conteo")),
                "role": role,
            }
        )

    comparison = {
        "latest": latest_item,
        "last_known": known,
        "is_new": is_new,
        "new_upc": fp if is_new else None,
        "items": items_out,
        "year_latest": ly,
        "year_prev": py,
        "year_prev_prev": ppy,
        "latest_rules": {
            "prefer_census_over_conteo": True,
            "triple": "latest_prev_prev_prev_census_years",
        },
        "period_years": {
            "prev_prev_to_prev": profile.get("period_years_prev_prev_to_prev"),
            "prev_to_latest": profile.get("period_years_prev_to_latest"),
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
            f"CPV crecimiento: latest={ly}, prev={py}, prev_prev={ppy} "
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


def download_cpv_triple(*, force: bool = False) -> Dict[str, Any]:
    """Descarga tabulados latest + prev + prev_prev a staging."""
    profile = load_profile()
    dry = run_cpv_crecimiento_dry_run(force=True, accept_latest=False)
    comp = dry.get("comparison") or {}
    latest = comp.get("latest") or {}
    ly = latest.get("year_latest") or comp.get("year_latest")
    py = latest.get("year_prev") or comp.get("year_prev")
    ppy = latest.get("year_prev_prev") or comp.get("year_prev_prev")
    if not ly or not py or not ppy:
        return {
            "ok": False,
            "status": "missing_years",
            "message": "Faltan años latest/prev/prev_prev; ejecute dry-run primero.",
            "dry_run": dry,
        }

    providers = [
        str(p) for p in (profile.get("municipal_pop_providers") or ["cpv_tabulado"])
    ]
    files = []
    for year in (int(ly), int(py), int(ppy)):
        try:
            files.append(download_year_file(profile, year, force=force))
        except Exception as exc:  # noqa: BLE001
            if "iter_csv" in providers:
                logger.warning(
                    "CPV %s no descargó (%s); el adaptador usará ITER", year, exc
                )
                files.append(
                    {
                        "ok": True,
                        "status": "deferred_iter",
                        "year": year,
                        "path": None,
                        "url": None,
                        "bytes": 0,
                    }
                )
                continue
            logger.exception("download CPV crecimiento %s", year)
            return {
                "ok": False,
                "status": "download_failed",
                "message": f"Falló descarga CPV {year}: {exc}",
                "year": year,
                "files": files,
            }

    edition = edition_fingerprint(int(ly), int(py), int(ppy))
    payload = {
        "ok": True,
        "status": "downloaded",
        "message": f"Descargados CPV {ly}, {py} y {ppy}.",
        "year_latest": int(ly),
        "year_prev": int(py),
        "year_prev_prev": int(ppy),
        "edition": edition,
        "files": files,
        "artifact": {
            "path": files[0].get("path") if files else None,
            "files": files,
            "bytes": sum(int(f.get("bytes") or 0) for f in files),
            "url": files[0].get("url") if files else None,
            "edition": edition,
            "status": "downloaded",
        },
    }
    profile = load_profile()
    profile["last_download"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "downloaded",
        "edition": edition,
        "files": [
            {"year": f.get("year"), "path": f.get("path"), "bytes": f.get("bytes")}
            for f in files
        ],
    }
    save_profile(profile)
    return payload
