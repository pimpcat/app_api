"""Dry-run + descarga CPV latest: Características económicas entidad + EUM."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from inegi_watcher.cpv_abbr import abbr_url_variants, cpv_url_variants, cve_ent_from_profile
from inegi_watcher.download import staging_root
from inegi_watcher.indicator_poblacion_fetch import (
    _http_get_bytes,
    discover_cpv_years,
)
from inegi_watcher.profile import load_profile, save_profile

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def staging_cpv_dir() -> Path:
    root = staging_root() / "cpv_poblacion_ocupada"
    root.mkdir(parents=True, exist_ok=True)
    return root


def edition_fingerprint(latest_year: int) -> str:
    return str(int(latest_year))


def select_latest_census(years: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    censos = [y for y in years if not y.get("is_conteo")]
    pool = censos or list(years)
    return pool[0] if pool else None


def economia_eum_url(profile: Dict[str, Any], year: int) -> str:
    y = int(year)
    tpl = str(
        profile.get("cpv_economia_eum_url_template")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_eum_08_caracteristicas_economicas.xlsx"
        )
    )
    return tpl.format(year=y)


def economia_entidad_urls(profile: Dict[str, Any], year: int) -> List[str]:
    y = int(year)
    tpl = str(
        profile.get("cpv_economia_ent_url_template")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_{abbr}_08_caracteristicas_economicas.xlsx"
        )
    )
    out: List[str] = []
    for abbr in abbr_url_variants(profile):
        u = tpl.format(year=y, abbr=abbr, Abbr=abbr[:1].upper() + abbr[1:])
        if u not in out:
            out.append(u)
    return cpv_url_variants(out)


def _write_bytes(path: Path, data: bytes, *, meta: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.with_suffix(path.suffix + ".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def download_economia_eum(
    profile: Dict[str, Any], year: int, *, force: bool = False
) -> Dict[str, Any]:
    timeout = int(profile.get("download_timeout_seconds") or 1200)
    y = int(year)
    url = economia_eum_url(profile, y)
    dest = staging_cpv_dir() / f"cpv{y}_eum_08_caracteristicas_economicas.xlsx"
    if dest.is_file() and not force and dest.stat().st_size > 50_000:
        return {
            "ok": True,
            "status": "already_present",
            "year": y,
            "url": url,
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "kind": "economia_eum",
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
        "kind": "economia_eum",
    }
    _write_bytes(dest, data, meta=meta)
    return {
        "ok": True,
        "status": "downloaded",
        "year": y,
        "url": url,
        "path": str(dest),
        "bytes": len(data),
        "kind": "economia_eum",
    }


def download_economia_entidad(
    profile: Dict[str, Any], year: int, *, force: bool = False
) -> Dict[str, Any]:
    timeout = int(profile.get("download_timeout_seconds") or 1200)
    y = int(year)
    cve = cve_ent_from_profile(profile)
    dest = staging_cpv_dir() / f"cpv{y}_{cve}_08_caracteristicas_economicas.xlsx"
    urls = economia_entidad_urls(profile, y)
    if dest.is_file() and not force and dest.stat().st_size > 50_000:
        return {
            "ok": True,
            "status": "already_present",
            "year": y,
            "cve_ent": cve,
            "url": urls[0] if urls else None,
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "kind": "economia_entidad",
        }
    last_err: Optional[str] = None
    for url in urls:
        try:
            data, ctype = _http_get_bytes(url, profile=profile, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)[:300]
            continue
        if not data or data[:2] != b"PK":
            last_err = f"bad_payload ctype={ctype} bytes={len(data or b'')}"
            continue
        meta = {
            "year": y,
            "cve_ent": cve,
            "url": url,
            "bytes": len(data),
            "downloaded_at": _utc_now_iso(),
            "path": str(dest),
            "kind": "economia_entidad",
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
            "kind": "economia_entidad",
        }
    return {
        "ok": False,
        "status": "economia_entidad_failed",
        "year": y,
        "cve_ent": cve,
        "urls_tried": urls,
        "message": last_err or "No se pudo descargar Características económicas entidad",
    }


def download_cpv_poblacion_ocupada_pair(*, force: bool = False) -> Dict[str, Any]:
    """Descarga Características económicas entidad activa + EUM."""
    profile = load_profile()
    years = discover_cpv_years(profile)
    latest = select_latest_census(years)
    if not latest:
        return {"ok": False, "status": "no_years", "message": "No se descubrió año CPV."}
    y = int(latest.get("year") or latest.get("edition") or 0)
    if y < 1990:
        return {"ok": False, "status": "bad_year", "message": f"Año CPV inválido: {y}"}

    ent = download_economia_entidad(profile, y, force=force)
    if not ent.get("ok"):
        return {"ok": False, "status": "entidad_failed", "entidad": ent, "year": y}

    eum = download_economia_eum(profile, y, force=force)
    if not eum.get("ok"):
        return {
            "ok": False,
            "status": "eum_failed",
            "entidad": ent,
            "eum": eum,
            "year": y,
        }

    fp = edition_fingerprint(y)
    cve = cve_ent_from_profile(profile)
    result = {
        "ok": True,
        "status": "downloaded",
        "year": y,
        "edition": fp,
        "upc": fp,
        "corte": fp,
        "cve_ent": cve,
        "entidad": ent,
        "eum": eum,
        "message": (
            f"CPV {y}: Características económicas entidad {cve} + EUM (hoja 04)."
        ),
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
        "cve_ent": cve,
        "entidad_path": ent.get("path"),
        "eum_path": eum.get("path"),
        "entidad_url": ent.get("url"),
        "eum_url": eum.get("url"),
    }
    save_profile(profile)
    return result


def run_cpv_poblacion_ocupada_dry_run(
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
    ent_urls = economia_entidad_urls(profile, y)
    eum_url = economia_eum_url(profile, y)

    if accept_latest and is_new:
        profile["last_known"] = {
            "title": f"CPV Población ocupada {y}",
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
            f"Latest CPV={y} (censo). Economía entidad: {ent_urls[0] if ent_urls else 'n/d'}. "
            f"EUM: {eum_url}."
            + (" NUEVO vs last_known." if is_new else " Ya conocido.")
        ),
        "ran_at": _utc_now_iso(),
        "items": items_preview,
        "items_count": len(years),
        "latest": {
            "upc": fp,
            "edition": fp,
            "corte": fp,
            "title": f"CPV Población ocupada {y}",
            "year": y,
            "entidad_url": ent_urls[0] if ent_urls else None,
            "eum_url": eum_url,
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


def latest_poblacion_ocupada_paths() -> Dict[str, Optional[Path]]:
    profile = load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    ent = Path(str(ld.get("entidad_path") or "")) if ld.get("entidad_path") else None
    eum = Path(str(ld.get("eum_path") or "")) if ld.get("eum_path") else None
    y = int(ld.get("data_year") or ld.get("edition") or 0)
    cve = cve_ent_from_profile(profile)
    if (not ent or not ent.is_file()) and y >= 1990:
        cand = staging_cpv_dir() / f"cpv{y}_{cve}_08_caracteristicas_economicas.xlsx"
        if cand.is_file():
            ent = cand
    if (not eum or not eum.is_file()) and y >= 1990:
        cand = staging_cpv_dir() / f"cpv{y}_eum_08_caracteristicas_economicas.xlsx"
        if cand.is_file():
            eum = cand
    return {
        "entidad": ent if ent and ent.is_file() else None,
        "eum": eum if eum and eum.is_file() else None,
    }
