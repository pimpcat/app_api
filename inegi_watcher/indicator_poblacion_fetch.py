"""Dry-run + descarga CPV (años latest/prev) para indicador Población."""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.cpv_abbr import (
    abbr_lower,
    abbr_url_variants,
    cpv_url_variants,
    cve_ent_from_profile,
)
from inegi_watcher.download import staging_root
from inegi_watcher.profile import load_profile, save_profile

logger = logging.getLogger(__name__)

_YEAR_HREF_RE = re.compile(
    r"""href=["']([^"']*/programas/ccpv/(?:ccpv/)?(\d{4})/?)["']""",
    re.I,
)
_CONTEO_RE = re.compile(r"conteo", re.I)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cve_ent(profile: Dict[str, Any]) -> str:
    return cve_ent_from_profile(profile)


def _abbr(profile: Dict[str, Any]) -> str:
    return abbr_lower(profile)


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0 (+indicadores_poblacion)"
    )


def staging_cpv_dir() -> Path:
    root = staging_root() / "cpv_poblacion"
    root.mkdir(parents=True, exist_ok=True)
    return root


def edition_fingerprint(latest_year: int, prev_year: int) -> str:
    return f"{latest_year}|{prev_year}"


def discover_cpv_years(profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Lista años publicados en el menú CPV (HTML del portal)."""
    url = str(
        profile.get("catalog_fetch_url")
        or profile.get("catalog_url")
        or "https://www.inegi.org.mx/programas/ccpv/2020/"
    ).strip()
    timeout = int(profile.get("timeout_seconds") or 60)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _ua(profile),
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "es-MX,es;q=0.9",
        },
        method="GET",
    )
    years: Dict[int, Dict[str, Any]] = {}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            try:
                html = raw.decode(charset, errors="replace")
            except LookupError:
                html = raw.decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        logger.warning("discover_cpv_years HTML falló (%s); fallback", exc)
        html = ""

    for m in _YEAR_HREF_RE.finditer(html or ""):
        year = int(m.group(2))
        href = m.group(1)
        if year < 1895 or year > 2100:
            continue
        # Conteo en el texto cercano → marcar, no usar como latest censal si hay censos.
        start = max(0, m.start() - 80)
        end = min(len(html), m.end() + 80)
        snippet = html[start:end]
        is_conteo = bool(_CONTEO_RE.search(snippet))
        prev = years.get(year)
        if prev and not is_conteo:
            prev["is_conteo"] = False
        years[year] = {
            "year": year,
            "href": href if href.startswith("http") else f"https://www.inegi.org.mx{href}",
            "is_conteo": is_conteo if not prev else bool(prev.get("is_conteo") and is_conteo),
        }

    if not years:
        for y in profile.get("cpv_census_years_fallback") or [2020, 2010, 2000, 1990]:
            try:
                yi = int(y)
            except (TypeError, ValueError):
                continue
            years[yi] = {
                "year": yi,
                "href": f"https://www.inegi.org.mx/programas/ccpv/{yi}/",
                "is_conteo": False,
                "fallback": True,
            }

    return sorted(years.values(), key=lambda it: int(it["year"]), reverse=True)


def select_latest_prev_census(
    years: List[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Prefiere años de censo (no conteo) para latest y el anterior."""
    censos = [y for y in years if not y.get("is_conteo")]
    pool = censos or list(years)
    if not pool:
        return None, None
    latest = pool[0]
    prev = pool[1] if len(pool) > 1 else None
    return latest, prev


def build_cpv_download_url(
    profile: Dict[str, Any], year: int, *, abbr: Optional[str] = None
) -> str:
    """Arma URL de tabulado población según familia de años."""
    cve = _cve_ent(profile)
    a = (abbr or _abbr(profile)).strip()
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
    # 2010 y patrones Basico MUNICIPAL
    tpl = str(
        profile.get("cpv_xls_url_template_2010")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/Basico/"
            "01_02B_MUNICIPAL_{cve_ent}.xls"
        )
    )
    return tpl.format(year=y, abbr=a, Abbr=a[:1].upper() + a[1:], cve_ent=cve)


def _url_candidates(profile: Dict[str, Any], year: int) -> List[str]:
    """≥2020: variantes de {abbr} (gro/Gro/GRO) + infijo _m_ + EUM por multi-instancia/CDN."""
    y = int(year)
    if y < 2020:
        return cpv_url_variants([build_cpv_download_url(profile, y)])
    out: List[str] = []
    for a in abbr_url_variants(profile):
        u = build_cpv_download_url(profile, y, abbr=a)
        if u not in out:
            out.append(u)
    return cpv_url_variants(out)


def _http_get_bytes(url: str, *, profile: Dict[str, Any], timeout: int) -> Tuple[bytes, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _ua(profile),
            "Accept": "*/*",
            "Accept-Language": "es-MX,es;q=0.9",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        # Soft-404 HTML
        if data[:50].lstrip().lower().startswith((b"<!doctype", b"<html")):
            raise ValueError(f"SOFT_404_HTML:{url}")
        if "html" in ctype and not (
            data[:4] == b"PK\x03\x04" or data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
        ):
            raise ValueError(f"UNEXPECTED_HTML:{url}")
        return data, ctype


def download_year_file(
    profile: Dict[str, Any], year: int, *, force: bool = False
) -> Dict[str, Any]:
    timeout = int(profile.get("download_timeout_seconds") or 600)
    y = int(year)
    ext = ".xlsx" if y >= 2020 else ".xls"
    dest = staging_cpv_dir() / f"cpv{y}_poblacion_{_cve_ent(profile)}{ext}"
    meta_path = dest.with_suffix(dest.suffix + ".meta.json")
    urls = _url_candidates(profile, y)

    if dest.is_file() and not force and dest.stat().st_size > 1000:
        return {
            "ok": True,
            "status": "already_present",
            "year": y,
            "url": urls[0],
            "path": str(dest),
            "bytes": dest.stat().st_size,
        }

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
            logger.info("CPV poblacion %s falló %s: %s", y, url, exc)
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
        "abbr": _abbr(profile),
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


def run_cpv_poblacion_dry_run(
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
    latest, prev = select_latest_prev_census(years)
    if not latest or not prev:
        result = {
            "ok": False,
            "status": "empty",
            "message": "No se pudieron determinar latest y año anterior de CPV.",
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

    ly = int(latest["year"])
    py = int(prev["year"])
    fp = edition_fingerprint(ly, py)
    known = profile.get("last_known") or {}
    known_fp = str(known.get("upc") or known.get("edition") or "").strip()
    is_new = bool(fp and fp != known_fp)

    latest_item = {
        "upc": fp,
        "title": f"CPV Población {ly} vs {py}",
        "edition": fp,
        "year_latest": ly,
        "year_prev": py,
        "ficha_url": f"https://www.inegi.org.mx/programas/ccpv/{ly}/",
        "state_zip_url": build_cpv_download_url(profile, ly),
        "prev_url": build_cpv_download_url(profile, py),
        "latest_eligible": True,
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
                "latest_eligible": yi in (ly, py),
                "latest_skip_reason": None
                if yi in (ly, py)
                else ("conteo" if y.get("is_conteo") else "no es latest/prev"),
                "is_conteo": bool(y.get("is_conteo")),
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
        "latest_rules": {
            "prefer_census_over_conteo": True,
            "pair": "latest_and_previous_census_year",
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
            f"CPV: latest={ly}, prev={py} "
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


def download_cpv_pair(*, force: bool = False) -> Dict[str, Any]:
    """Descarga tabulados latest + prev a staging."""
    profile = load_profile()
    dry = run_cpv_poblacion_dry_run(force=True, accept_latest=False)
    comp = dry.get("comparison") or {}
    latest = comp.get("latest") or {}
    ly = latest.get("year_latest") or comp.get("year_latest")
    py = latest.get("year_prev") or comp.get("year_prev")
    if not ly or not py:
        return {
            "ok": False,
            "status": "missing_years",
            "message": "Faltan años latest/prev; ejecute dry-run primero.",
            "dry_run": dry,
        }

    files = []
    for year in (int(ly), int(py)):
        try:
            files.append(download_year_file(profile, year, force=force))
        except Exception as exc:  # noqa: BLE001
            logger.exception("download CPV %s", year)
            return {
                "ok": False,
                "status": "download_failed",
                "message": f"Falló descarga CPV {year}: {exc}",
                "year": year,
                "files": files,
            }

    payload = {
        "ok": True,
        "status": "downloaded",
        "message": f"Descargados CPV {ly} y {py}.",
        "year_latest": int(ly),
        "year_prev": int(py),
        "edition": edition_fingerprint(int(ly), int(py)),
        "files": files,
        "artifact": {
            "path": files[0].get("path") if files else None,
            "files": files,
            "bytes": sum(int(f.get("bytes") or 0) for f in files),
            "url": files[0].get("url") if files else None,
            "edition": edition_fingerprint(int(ly), int(py)),
            "status": "downloaded",
        },
    }
    profile = load_profile()
    profile["last_download"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "downloaded",
        "edition": payload["edition"],
        "files": [
            {"year": f.get("year"), "path": f.get("path"), "bytes": f.get("bytes")}
            for f in files
        ],
    }
    save_profile(profile)
    return payload
