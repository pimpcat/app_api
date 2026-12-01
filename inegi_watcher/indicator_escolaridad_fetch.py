"""Dry-run + descarga CPV latest: tabulado Educación (EUM) + ITER entidad."""

from __future__ import annotations

import json
import logging
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional

from inegi_watcher.cpv_abbr import cve_ent_from_profile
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
        profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0 (+indicadores_escolaridad)"
    )


def staging_cpv_dir() -> Path:
    root = staging_root() / "cpv_escolaridad"
    root.mkdir(parents=True, exist_ok=True)
    return root


def edition_fingerprint(latest_year: int) -> str:
    return str(int(latest_year))


def select_latest_census(years: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Latest = censo más reciente (ignora conteos si hay censos)."""
    censos = [y for y in years if not y.get("is_conteo")]
    pool = censos or list(years)
    return pool[0] if pool else None


def educacion_xlsx_url(profile: Dict[str, Any], year: int) -> str:
    y = int(year)
    tpl = str(
        profile.get("cpv_educacion_xlsx_url_template")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_eum_07_educacion.xlsx"
        )
    )
    return tpl.format(year=y)


def iter_zip_url(profile: Dict[str, Any], year: int, *, cve_ent: Optional[str] = None) -> str:
    y = int(year)
    cve = (cve_ent or cve_ent_from_profile(profile) or "12").zfill(2)
    tpl = str(
        profile.get("cpv_iter_zip_url_template")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/datosabiertos/iter/"
            "iter_{cve_ent}_cpv{year}_csv.zip"
        )
    )
    return tpl.format(year=y, cve_ent=cve)


def _write_bytes(path: Path, data: bytes, *, meta: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.with_suffix(path.suffix + ".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def download_educacion_xlsx(
    profile: Dict[str, Any], year: int, *, force: bool = False
) -> Dict[str, Any]:
    timeout = int(profile.get("download_timeout_seconds") or 1200)
    y = int(year)
    url = educacion_xlsx_url(profile, y)
    dest = staging_cpv_dir() / f"cpv{y}_eum_07_educacion.xlsx"
    if dest.is_file() and not force and dest.stat().st_size > 50_000:
        return {
            "ok": True,
            "status": "already_present",
            "year": y,
            "url": url,
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "kind": "educacion_xlsx",
        }
    data, ctype = _http_get_bytes(url, profile=profile, timeout=timeout)
    if not data or data[:2] != b"PK":
        return {
            "ok": False,
            "status": "bad_payload",
            "year": y,
            "url": url,
            "message": f"Respuesta no es XLSX (ctype={ctype}, bytes={len(data or b'')})",
        }
    meta = {
        "year": y,
        "url": url,
        "bytes": len(data),
        "downloaded_at": _utc_now_iso(),
        "path": str(dest),
        "kind": "educacion_xlsx",
    }
    _write_bytes(dest, data, meta=meta)
    return {
        "ok": True,
        "status": "downloaded",
        "year": y,
        "url": url,
        "path": str(dest),
        "bytes": len(data),
        "kind": "educacion_xlsx",
    }


def download_iter_zip(
    profile: Dict[str, Any], year: int, *, force: bool = False
) -> Dict[str, Any]:
    timeout = int(profile.get("download_timeout_seconds") or 1200)
    y = int(year)
    cve = cve_ent_from_profile(profile)
    url = iter_zip_url(profile, y, cve_ent=cve)
    dest = staging_cpv_dir() / f"iter_{cve}_cpv{y}_csv.zip"
    if dest.is_file() and not force and dest.stat().st_size > 50_000:
        return {
            "ok": True,
            "status": "already_present",
            "year": y,
            "cve_ent": cve,
            "url": url,
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "kind": "iter_zip",
        }
    data, ctype = _http_get_bytes(url, profile=profile, timeout=timeout)
    if not data or data[:2] != b"PK":
        return {
            "ok": False,
            "status": "bad_payload",
            "year": y,
            "cve_ent": cve,
            "url": url,
            "message": f"Respuesta no es ZIP (ctype={ctype}, bytes={len(data or b'')})",
        }
    # Validar que el ZIP trae CSV
    try:
        with zipfile.ZipFile(BytesIO(data)) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not names:
            return {
                "ok": False,
                "status": "no_csv_in_zip",
                "year": y,
                "url": url,
                "message": "ZIP ITER sin CSV interno",
            }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "zip_error",
            "year": y,
            "url": url,
            "message": str(exc)[:300],
        }
    meta = {
        "year": y,
        "cve_ent": cve,
        "url": url,
        "bytes": len(data),
        "downloaded_at": _utc_now_iso(),
        "path": str(dest),
        "kind": "iter_zip",
        "csv_members": names[:20],
    }
    _write_bytes(dest, data, meta=meta)
    return {
        "ok": True,
        "status": "downloaded",
        "year": y,
        "cve_ent": cve,
        "url": url,
        "path": str(dest),
        "bytes": len(data),
        "kind": "iter_zip",
        "csv_members": names[:20],
    }


def download_cpv_escolaridad_pair(*, force: bool = False) -> Dict[str, Any]:
    """Descarga Educación (nacional) + ITER (entidad activa)."""
    profile = load_profile()
    years = discover_cpv_years(profile)
    latest = select_latest_census(years)
    if not latest:
        return {"ok": False, "status": "no_years", "message": "No se descubrió año CPV."}
    y = int(latest.get("year") or latest.get("edition") or 0)
    if y < 1990:
        return {"ok": False, "status": "bad_year", "message": f"Año CPV inválido: {y}"}

    edu = download_educacion_xlsx(profile, y, force=force)
    if not edu.get("ok"):
        return {"ok": False, "status": "educacion_failed", "educacion": edu, "year": y}

    it = download_iter_zip(profile, y, force=force)
    if not it.get("ok"):
        return {
            "ok": False,
            "status": "iter_failed",
            "educacion": edu,
            "iter": it,
            "year": y,
        }

    fp = edition_fingerprint(y)
    result = {
        "ok": True,
        "status": "downloaded",
        "year": y,
        "edition": fp,
        "upc": fp,
        "corte": fp,
        "cve_ent": cve_ent_from_profile(profile),
        "educacion": edu,
        "iter": it,
        "message": f"CPV {y}: Educación EUM + ITER {cve_ent_from_profile(profile)}.",
        "finished_at": _utc_now_iso(),
    }
    profile = load_profile()
    profile["last_download"] = {
        "ran_at": result["finished_at"],
        "ok": True,
        "status": result["status"],
        "edition": fp,
        "data_year": y,
        "upc": fp,
        "cve_ent": result["cve_ent"],
        "educacion_path": edu.get("path"),
        "iter_path": it.get("path"),
        "educacion_url": edu.get("url"),
        "iter_url": it.get("url"),
    }
    save_profile(profile)
    return result


def run_cpv_escolaridad_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    profile = load_profile()
    years = discover_cpv_years(profile)
    latest = select_latest_census(years)
    items_preview = []
    for y in years[:8]:
        items_preview.append(
            {
                "upc": str(y.get("year") or y.get("edition") or ""),
                "title": y.get("title") or f"CPV {y.get('year')}",
                "edition": str(y.get("year") or ""),
                "ficha_url": y.get("href")
                or f"https://www.inegi.org.mx/programas/ccpv/{y.get('year')}/",
                "latest_eligible": not bool(y.get("is_conteo")),
                "is_conteo": bool(y.get("is_conteo")),
            }
        )

    if not latest:
        result = {
            "ok": False,
            "status": "no_years",
            "message": "Sin años CPV descubiertos.",
            "ran_at": _utc_now_iso(),
            "items": items_preview,
            "is_new": False,
        }
        profile["last_run"] = {
            "ran_at": result["ran_at"],
            "ok": False,
            "status": "no_years",
            "message": result["message"],
            "items_count": 0,
            "latest": None,
            "is_new": False,
        }
        save_profile(profile)
        return result

    y = int(latest.get("year") or 0)
    fp = edition_fingerprint(y)
    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    known_ed = str(known.get("edition") or known.get("upc") or "").strip()
    is_new = force or (fp != known_ed)
    status = "new_edition" if is_new else "ok"
    edu_url = educacion_xlsx_url(profile, y)
    it_url = iter_zip_url(profile, y)

    if accept_latest and is_new:
        profile["last_known"] = {
            "title": f"CPV Escolaridad {y}",
            "edition": fp,
            "upc": fp,
            "corte": fp,
            "content_length": None,
            "last_modified": None,
            "published_at": None,
        }

    result = {
        "ok": True,
        "status": status,
        "message": (
            f"Latest CPV={y} (censo). Educación: {edu_url}. ITER: {it_url}."
            + (" NUEVO vs last_known." if is_new else " Ya conocido.")
        ),
        "ran_at": _utc_now_iso(),
        "items": items_preview,
        "items_count": len(years),
        "latest": {
            "upc": fp,
            "edition": fp,
            "corte": fp,
            "title": f"CPV Escolaridad {y}",
            "year": y,
            "educacion_url": edu_url,
            "iter_url": it_url,
        },
        "is_new": is_new,
        "accepted_latest": bool(accept_latest and is_new),
        "edition": fp,
        "periodo": str(y),
    }
    profile["last_run"] = {
        "ran_at": result["ran_at"],
        "ok": True,
        "status": status,
        "message": result["message"],
        "items_count": len(years),
        "items_preview": items_preview,
        "latest": result["latest"],
        "is_new": is_new,
        "accepted_latest": result["accepted_latest"],
        "edition": fp,
        "periodo": str(y),
    }
    save_profile(profile)
    return result


def latest_escolaridad_paths() -> Dict[str, Optional[Path]]:
    """Rutas locales Educación + ITER del last_download / staging."""
    profile = load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    edu = Path(str(ld.get("educacion_path") or "")) if ld.get("educacion_path") else None
    it = Path(str(ld.get("iter_path") or "")) if ld.get("iter_path") else None
    y = int(ld.get("data_year") or ld.get("edition") or 0)
    cve = cve_ent_from_profile(profile)
    if (not edu or not edu.is_file()) and y >= 1990:
        cand = staging_cpv_dir() / f"cpv{y}_eum_07_educacion.xlsx"
        if cand.is_file():
            edu = cand
    if (not it or not it.is_file()) and y >= 1990:
        cand = staging_cpv_dir() / f"iter_{cve}_cpv{y}_csv.zip"
        if cand.is_file():
            it = cand
    return {"educacion": edu if edu and edu.is_file() else None, "iter": it if it and it.is_file() else None}
