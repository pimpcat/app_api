"""Dry-run CPV latest + descarga ITER (entidad activa + nacional) para servicios vivh.

Mismos totales/porcentajes que el OLAP Viviendas (universo particulares habitadas),
sin intervención del usuario: datos abiertos ITER CSV.
"""

from __future__ import annotations

import json
import logging
import re
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, Optional

from inegi_watcher.cpv_abbr import cve_ent_from_profile
from inegi_watcher.download import staging_root
from inegi_watcher.indicator_poblacion_fetch import (
    _http_get_bytes,
    discover_cpv_years,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_servicios_vivh import (
    OLAP_VIVIENDAS_URL,
    SERVICE_SLUGS,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_SERVICE_RE = re.compile(r"^(energia|agua|drenaje)$", re.I)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sync_territory(profile: Dict[str, Any]) -> str:
    terr = require_territory(profile)
    cve = str(terr.get("cve_ent") or "").zfill(2)
    profile["cve_ent"] = cve
    if terr.get("slug"):
        profile["slug"] = terr["slug"]
    return cve


def staging_servicios_dir(profile: Optional[Dict[str, Any]] = None) -> Path:
    p = profile if isinstance(profile, dict) else load_profile()
    year = (
        (p.get("last_run") or {}).get("year")
        or (p.get("last_download") or {}).get("year")
        or (p.get("last_download") or {}).get("data_year")
        or (p.get("last_known") or {}).get("edition")
        or "2020"
    )
    y = re.sub(r"\D", "", str(year))[:4] or "2020"
    root = staging_root() / "cpv_servicios_vivh" / y
    root.mkdir(parents=True, exist_ok=True)
    return root


def expected_service_paths(
    profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Path]:
    """Rutas legacy (upload OLAP opcional). El pipe principal usa ITER."""
    p = profile if isinstance(profile, dict) else load_profile()
    root = staging_servicios_dir(p)
    names = p.get("service_files") if isinstance(p.get("service_files"), dict) else {}
    out: Dict[str, Path] = {}
    for slug in SERVICE_SLUGS:
        fname = str(names.get(slug) or f"{slug}.csv").strip() or f"{slug}.csv"
        out[slug] = root / fname
    return out


def _resolve_existing(path: Path) -> Optional[Path]:
    if path.is_file() and path.stat().st_size > 0:
        return path
    parent = path.parent
    stem = path.stem
    for ext in (".csv", ".txt", ".tsv"):
        cand = parent / f"{stem}{ext}"
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    return None


def staging_inventory(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    paths = expected_service_paths(profile)
    files = {}
    missing = []
    for slug, path in paths.items():
        found = _resolve_existing(path)
        ok = found is not None
        files[slug] = {
            "path": str(found or path),
            "present": ok,
            "bytes": found.stat().st_size if found else 0,
        }
        if not ok:
            missing.append(slug)
    return {
        "dir": str(paths["energia"].parent),
        "files": files,
        "complete": len(missing) == 0,
        "missing": missing,
    }


def iter_zip_url(
    profile: Dict[str, Any], year: int, *, cve_ent: str
) -> str:
    y = int(year)
    cve = str(cve_ent).zfill(2)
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


def download_iter_zip(
    profile: Dict[str, Any],
    year: int,
    *,
    cve_ent: str,
    force: bool = False,
    min_bytes: int = 50_000,
) -> Dict[str, Any]:
    timeout = int(profile.get("download_timeout_seconds") or 1200)
    y = int(year)
    cve = str(cve_ent).zfill(2)
    url = iter_zip_url(profile, y, cve_ent=cve)
    dest = staging_servicios_dir(profile) / f"iter_{cve}_cpv{y}_csv.zip"
    if dest.is_file() and not force and dest.stat().st_size > min_bytes:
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


def save_uploaded_servicios_csv(
    *,
    service: str,
    filename: str,
    content: bytes,
) -> Dict[str, Any]:
    """Fallback opcional (OLAP CSV). El flujo normal es ITER automático."""
    slug = str(service or "").strip().lower()
    if not _SERVICE_RE.match(slug):
        raise ValueError("SERVICE_INVALID: use energia|agua|drenaje")
    if not content:
        raise ValueError("EMPTY_UPLOAD")
    profile = load_profile()
    paths = expected_service_paths(profile)
    dest = paths[slug]
    dest.parent.mkdir(parents=True, exist_ok=True)
    suf = Path(filename or "").suffix.lower()
    if suf in (".txt", ".tsv", ".csv"):
        dest = dest.with_suffix(suf)
    dest.write_bytes(content)
    inv = staging_inventory(profile)
    profile["last_upload"] = {
        "ran_at": _utc_now_iso(),
        "service": slug,
        "path": str(dest),
        "bytes": len(content),
        "filename": filename,
        "inventory": inv,
    }
    save_profile(profile)
    return {
        "ok": True,
        "status": "uploaded",
        "service": slug,
        "path": str(dest),
        "bytes": len(content),
        "inventory": inv,
        "message": (
            f"CSV «{slug}» guardado (fallback OLAP). "
            "Preferible Correr todo con descarga ITER automática."
        ),
    }


def run_cpv_servicios_vivh_dry_run(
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

    cve_ent = _sync_territory(profile)
    years = discover_cpv_years(profile)
    census = [y for y in years if not y.get("is_conteo")]
    latest = census[0] if census else (years[0] if years else None)
    if not latest:
        return {
            "ok": False,
            "status": "no_years",
            "message": "No se descubrió año CPV.",
            "ran_at": _utc_now_iso(),
            "items": [],
            "comparison": {
                "latest": None,
                "last_known": profile.get("last_known") or {},
                "is_new": False,
                "items": [],
            },
        }
    ly = int(latest["year"])
    ent_url = iter_zip_url(profile, ly, cve_ent=cve_ent)
    nac_url = iter_zip_url(profile, ly, cve_ent="00")
    edition = str(ly)
    last_known = (
        profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    )
    known_fp = str(last_known.get("edition") or last_known.get("upc") or "").strip()
    is_new = bool(edition and edition != known_fp)

    items_out = []
    for y in years:
        yi = int(y.get("year") or 0)
        is_latest = yi == ly and not y.get("is_conteo")
        items_out.append(
            {
                "upc": str(yi),
                "edition": str(yi),
                "corte": str(yi),
                "title": (
                    f"CPV {yi} · ITER servicios vivh"
                    + (" (conteo)" if y.get("is_conteo") else "")
                ),
                "ficha_url": y.get("href")
                or f"https://www.inegi.org.mx/programas/ccpv/{yi}/",
                "iter_ent_url": iter_zip_url(profile, yi, cve_ent=cve_ent)
                if not y.get("is_conteo")
                else None,
                "iter_nac_url": iter_zip_url(profile, yi, cve_ent="00")
                if not y.get("is_conteo")
                else None,
                "latest_eligible": is_latest,
                "latest_skip_reason": None
                if is_latest
                else ("conteo" if y.get("is_conteo") else "no es latest"),
                "is_conteo": bool(y.get("is_conteo")),
                "role": "latest" if is_latest else None,
            }
        )

    latest_obj = {
        "upc": edition,
        "edition": edition,
        "corte": edition,
        "year": ly,
        "title": f"CPV Servicios vivh {ly} (ITER {cve_ent}+00)",
        "ficha_url": f"https://www.inegi.org.mx/programas/ccpv/{ly}/",
        "iter_ent_url": ent_url,
        "iter_nac_url": nac_url,
        "state_zip_url": ent_url,
        "latest_eligible": True,
        "cve_ent": cve_ent,
    }

    accepted = False
    if accept_latest:
        profile["last_known"] = {
            "title": latest_obj["title"],
            "edition": edition,
            "upc": edition,
            "corte": edition,
        }
        last_known = profile["last_known"]
        is_new = False
        accepted = True

    status = "new_edition" if is_new else "ok"
    msg = (
        f"CPV latest={ly} · entidad={cve_ent}. "
        f"ITER auto: entidad + nacional (VPH_*/VIVPARH_CV). "
        f"{ent_url}"
        + (
            " (aceptado como last_known)."
            if accepted
            else (" (novedad)." if is_new else " (sin cambio vs last_known).")
        )
    )
    comparison = {
        "latest": latest_obj,
        "last_known": last_known,
        "is_new": is_new,
        "new_upc": edition if is_new else None,
        "items": items_out,
        "cve_ent": cve_ent,
        "iter_ent_url": ent_url,
        "iter_nac_url": nac_url,
    }
    result = {
        "ok": True,
        "status": status,
        "message": msg,
        "ran_at": _utc_now_iso(),
        "year": ly,
        "edition": edition,
        "cve_ent": cve_ent,
        "iter_ent_url": ent_url,
        "iter_nac_url": nac_url,
        "template_id": TEMPLATE_ID,
        "comparison": comparison,
        "items": items_out,
        "items_count": len(items_out),
        "latest": latest_obj,
        "is_new": is_new,
        "accepted_latest": accepted,
        "last_known": last_known,
    }
    profile["last_run"] = {
        "ran_at": result["ran_at"],
        "ok": True,
        "status": status,
        "year": ly,
        "edition": edition,
        "cve_ent": cve_ent,
        "is_new": is_new,
        "message": msg,
        "latest": latest_obj,
        "items_count": len(items_out),
        "items_preview": items_out[:12],
        "iter_ent_url": ent_url,
        "iter_nac_url": nac_url,
        "accepted_latest": accepted,
    }
    save_profile(profile)
    return result


def download_cpv_servicios_iter_pair(*, force: bool = False) -> Dict[str, Any]:
    """Descarga ITER de la entidad activa + ITER nacional (00)."""
    profile = load_profile()
    cve_ent = _sync_territory(profile)
    years = discover_cpv_years(profile)
    census = [y for y in years if not y.get("is_conteo")]
    latest = census[0] if census else (years[0] if years else None)
    if not latest:
        return {"ok": False, "status": "no_years", "message": "No se descubrió año CPV."}
    y = int(latest.get("year") or 0)
    if y < 1990:
        return {"ok": False, "status": "bad_year", "message": f"Año CPV inválido: {y}"}

    # Asegurar staging bajo el año descubierto
    profile.setdefault("last_run", {})
    if isinstance(profile.get("last_run"), dict):
        profile["last_run"]["year"] = y
    save_profile(profile)
    profile = load_profile()

    ent = download_iter_zip(profile, y, cve_ent=cve_ent, force=force)
    if not ent.get("ok"):
        return {"ok": False, "status": "iter_ent_failed", "iter_ent": ent, "year": y}

    # Nacional ~36 MB; umbral más bajo aceptable si ya está en caché parcial
    nac = download_iter_zip(
        profile, y, cve_ent="00", force=force, min_bytes=500_000
    )
    if not nac.get("ok"):
        return {
            "ok": False,
            "status": "iter_nac_failed",
            "iter_ent": ent,
            "iter_nac": nac,
            "year": y,
        }

    fp = str(y)
    files = [
        {
            "year": y,
            "role": "iter_ent",
            "cve_ent": cve_ent,
            "path": ent.get("path"),
            "url": ent.get("url"),
            "bytes": ent.get("bytes"),
            "status": ent.get("status"),
        },
        {
            "year": y,
            "role": "iter_nac",
            "cve_ent": "00",
            "path": nac.get("path"),
            "url": nac.get("url"),
            "bytes": nac.get("bytes"),
            "status": nac.get("status"),
        },
    ]
    result = {
        "ok": True,
        "status": "downloaded",
        "year": y,
        "edition": fp,
        "upc": fp,
        "corte": fp,
        "cve_ent": cve_ent,
        "iter_ent": ent,
        "iter_nac": nac,
        "files": files,
        "path": ent.get("path"),
        "url": ent.get("url"),
        "bytes": (ent.get("bytes") or 0) + (nac.get("bytes") or 0),
        "message": (
            f"CPV {y}: ITER {cve_ent} + ITER 00 (nacional) listos para "
            "energía/agua/drenaje."
        ),
        "finished_at": _utc_now_iso(),
    }
    profile = load_profile()
    profile["cve_ent"] = cve_ent
    profile["last_download"] = {
        "ran_at": result["finished_at"],
        "ok": True,
        "status": result["status"],
        "edition": fp,
        "data_year": y,
        "year": y,
        "upc": fp,
        "cve_ent": cve_ent,
        "iter_ent_path": ent.get("path"),
        "iter_nac_path": nac.get("path"),
        "iter_ent_url": ent.get("url"),
        "iter_nac_url": nac.get("url"),
        "path": ent.get("path"),
        "url": ent.get("url"),
        "bytes": result["bytes"],
        "files": files,
        "message": result["message"],
    }
    save_profile(profile)
    try:
        meta_path = staging_servicios_dir(profile) / "meta.json"
        meta_path.write_text(
            json.dumps(profile["last_download"], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass
    return result


def ensure_servicios_staging_ready() -> Dict[str, Any]:
    """Paso «download» del pipe: descarga ITER automática (sin upload)."""
    return download_cpv_servicios_iter_pair(force=False)


def latest_servicios_iter_paths() -> Dict[str, Optional[Path]]:
    profile = load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    cve = str(ld.get("cve_ent") or cve_ent_from_profile(profile) or "").zfill(2)
    y = int(ld.get("data_year") or ld.get("year") or ld.get("edition") or 0)
    ent = Path(str(ld.get("iter_ent_path") or "")) if ld.get("iter_ent_path") else None
    nac = Path(str(ld.get("iter_nac_path") or "")) if ld.get("iter_nac_path") else None
    root = staging_servicios_dir(profile)
    if (not ent or not ent.is_file()) and y >= 1990 and cve:
        cand = root / f"iter_{cve}_cpv{y}_csv.zip"
        if cand.is_file():
            ent = cand
    if (not nac or not nac.is_file()) and y >= 1990:
        cand = root / f"iter_00_cpv{y}_csv.zip"
        if cand.is_file():
            nac = cand
    return {
        "iter_ent": ent if ent and ent.is_file() else None,
        "iter_nac": nac if nac and nac.is_file() else None,
        "year": y if y >= 1990 else None,
        "cve_ent": cve if cve and cve != "00" else None,
    }
