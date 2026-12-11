"""Dry-run y descarga de la base municipal de marginación (CONAPO)."""

from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.download import read_progress, staging_root, write_progress
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.explorador_marginacion import (
    CATALOG_URL,
    FALLBACK_XLS_URL,
    FALLBACK_YEAR,
    SOURCE_ID,
    URL_TEMPLATES,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_thread: Optional[threading.Thread] = None
_YEAR_IN_TEXT = re.compile(
    r"base\s+de\s+datos\s+por\s+municipio[^\d]{0,40}((?:19|20)\d{2})",
    re.I,
)
_IMM_HREF = re.compile(
    r"""(?:href|src)\s*=\s*["']([^"']*IMM_((?:19|20)\d{2})\.(?:xls|xlsx))["']""",
    re.I,
)
_IMM_BARE = re.compile(r"(https?://[^\s\"'<>]*IMM_((?:19|20)\d{2})\.(?:xls|xlsx))", re.I)
_PROBE_YEARS = tuple(range(2030, 2009, -1))


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent")
        or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    )


def _timeout(profile: Dict[str, Any], *, download: bool = False) -> int:
    key = "download_timeout_seconds" if download else "timeout_seconds"
    try:
        return max(15, int(profile.get(key) or (180 if download else 60)))
    except (TypeError, ValueError):
        return 180 if download else 60


def _staging_dir() -> Path:
    d = staging_root() / "marginacion"
    d.mkdir(parents=True, exist_ok=True)
    return d


def xls_path(*, year: int | str | None = None) -> Path:
    y = str(year or FALLBACK_YEAR)
    return _staging_dir() / f"IMM_{y}.xls"


def _get_bytes(url: str, profile: Dict[str, Any], *, download: bool = False) -> bytes:
    req = Request(
        url,
        headers={
            "User-Agent": _ua(profile),
            "Accept": "*/*",
            "Referer": str(profile.get("catalog_url") or CATALOG_URL),
        },
    )
    with urlopen(req, timeout=_timeout(profile, download=download)) as resp:
        return resp.read()


def _head_meta(url: str, profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    req = Request(
        url,
        method="HEAD",
        headers={
            "User-Agent": _ua(profile),
            "Accept": "*/*",
            "Referer": str(profile.get("catalog_url") or CATALOG_URL),
        },
    )
    try:
        with urlopen(req, timeout=_timeout(profile)) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            return {
                "url": url,
                "status": getattr(resp, "status", 200),
                "length": headers.get("content-length"),
                "last_modified": headers.get("last-modified"),
                "content_type": headers.get("content-type"),
            }
    except TypeError:
        # urllib Request(method=...) no en todas las builds: GET Range.
        pass
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        logger.debug("HEAD marginacion %s: %s", url, exc)
        return None
    req = Request(
        url,
        headers={
            "User-Agent": _ua(profile),
            "Accept": "*/*",
            "Range": "bytes=0-0",
            "Referer": str(profile.get("catalog_url") or CATALOG_URL),
        },
    )
    try:
        with urlopen(req, timeout=_timeout(profile)) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            return {
                "url": url,
                "status": getattr(resp, "status", 200),
                "length": headers.get("content-length") or headers.get("content-range"),
                "last_modified": headers.get("last-modified"),
                "content_type": headers.get("content-type"),
            }
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        logger.debug("probe marginacion %s: %s", url, exc)
        return None


def _urls_for_year(year: int, profile: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    preferred = str(profile.get("xls_url") or "").strip()
    if preferred and str(year) in preferred:
        out.append(preferred)
    for tpl in URL_TEMPLATES:
        url = tpl.format(year=year)
        if url not in out:
            out.append(url)
    return out


def _discover_from_catalog(profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    catalog = str(profile.get("catalog_url") or CATALOG_URL)
    found: Dict[int, Dict[str, Any]] = {}
    try:
        html = _get_bytes(catalog, profile).decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        logger.warning("catalogo marginacion: %s", exc)
        return []

    for match in _IMM_HREF.finditer(html):
        href, year_s = match.group(1), match.group(2)
        year = int(year_s)
        url = urljoin(catalog, href)
        prev = found.get(year)
        if prev is None or "segob" in url and "segob" not in str(prev.get("url") or ""):
            found[year] = {
                "year": year,
                "url": url,
                "title": f"Base de datos por municipio {year}",
                "source": "catalog_href",
            }
    for match in _IMM_BARE.finditer(html):
        url, year_s = match.group(1), match.group(2)
        year = int(year_s)
        if year not in found:
            found[year] = {
                "year": year,
                "url": url,
                "title": f"Base de datos por municipio {year}",
                "source": "catalog_bare",
            }
    for match in _YEAR_IN_TEXT.finditer(html):
        year = int(match.group(1))
        if year in found:
            continue
        for url in _urls_for_year(year, profile):
            found[year] = {
                "year": year,
                "url": url,
                "title": f"Base de datos por municipio {year}",
                "source": "catalog_text",
            }
            break
    return [found[y] for y in sorted(found, reverse=True)]


def _probe_year(year: int, profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for url in _urls_for_year(year, profile):
        meta = _head_meta(url, profile)
        if not meta:
            continue
        return {
            "year": year,
            "url": url,
            "title": f"Base de datos por municipio {year}",
            "source": "probe",
            "bytes": meta.get("length"),
            "last_modified": meta.get("last_modified"),
            "upc": f"IMM_{year}|{meta.get('last_modified') or ''}|{meta.get('length') or ''}",
        }
    return None


def discover_latest(profile: Dict[str, Any]) -> Dict[str, Any]:
    """Elige la base municipal más reciente (página CONAPO + probe de URL)."""
    candidates = _discover_from_catalog(profile)
    for cand in candidates:
        year = int(cand["year"])
        # Si el catálogo solo dio el año, confirma URL; si ya trae URL, pruébala.
        urls = [str(cand.get("url") or "")] if cand.get("url") else []
        urls.extend(u for u in _urls_for_year(year, profile) if u not in urls)
        for url in urls:
            meta = _head_meta(url, profile)
            if not meta:
                continue
            return {
                "year": year,
                "url": url,
                "urls": urls,
                "title": cand.get("title") or f"Base de datos por municipio {year}",
                "edition": str(year),
                "corte": str(year),
                "bytes": meta.get("length"),
                "last_modified": meta.get("last_modified"),
                "upc": f"IMM_{year}|{meta.get('last_modified') or ''}|{meta.get('length') or ''}",
                "ficha_url": profile.get("catalog_url") or CATALOG_URL,
                "source": cand.get("source") or "catalog",
            }

    for year in _PROBE_YEARS:
        hit = _probe_year(year, profile)
        if hit:
            hit["edition"] = str(year)
            hit["corte"] = str(year)
            hit["urls"] = _urls_for_year(year, profile)
            hit["ficha_url"] = profile.get("catalog_url") or CATALOG_URL
            return hit

    # Último recurso: 2020 conocido (aunque HEAD falle; la GET puede pasar).
    return {
        "year": FALLBACK_YEAR,
        "url": str(profile.get("xls_url") or FALLBACK_XLS_URL),
        "urls": _urls_for_year(FALLBACK_YEAR, profile),
        "title": f"Base de datos por municipio {FALLBACK_YEAR}",
        "edition": str(FALLBACK_YEAR),
        "corte": str(FALLBACK_YEAR),
        "upc": f"IMM_{FALLBACK_YEAR}|fallback",
        "ficha_url": profile.get("catalog_url") or CATALOG_URL,
        "source": "fallback",
    }


def describe_resource(profile: Dict[str, Any]) -> Dict[str, Any]:
    return discover_latest(profile)


def _download_file(url: str, dest: Path, profile: Dict[str, Any]) -> Path:
    data = _get_bytes(url, profile, download=True)
    if len(data) < 64:
        raise ValueError("MARGINACION_XLS_EMPTY")
    # OLE (.xls) empieza con D0 CF; OOXML (.xlsx) con PK.
    sig = data[:8]
    if not (sig.startswith(b"\xd0\xcf\x11\xe0") or sig.startswith(b"PK")):
        head = data[:200].decode("utf-8", errors="replace").lower()
        if "<html" in head or "not found" in head:
            raise ValueError("MARGINACION_XLS_HTML: la URL no entregó el Excel")
        raise ValueError("MARGINACION_XLS_FORMAT")
    out = dest.with_suffix(".xlsx") if sig.startswith(b"PK") else dest.with_suffix(".xls")
    tmp = out.with_suffix(out.suffix + ".partial")
    tmp.write_bytes(data)
    tmp.replace(out)
    return out


def _download_first(urls: List[str], dest: Path, profile: Dict[str, Any]) -> Tuple[int, str, Path]:
    errors: List[str] = []
    for url in urls:
        try:
            saved = _download_file(url, dest, profile)
            return saved.stat().st_size, url, saved
        except HTTPError as exc:
            errors.append(f"{exc.code} {url}")
            logger.warning("descarga marginacion %s: %s", exc.code, url)
        except (URLError, ValueError, TimeoutError, OSError) as exc:
            errors.append(f"{exc} {url}")
            logger.warning("descarga marginacion falló %s: %s", url, exc)
    raise ValueError("MARGINACION_DESCARGA: " + " | ".join(errors[:4]))


def _run_download_job(*, force: bool) -> Dict[str, Any]:
    profile = load_profile()
    sid = get_source_id() or SOURCE_ID
    info = describe_resource(profile)
    year = int(info.get("year") or FALLBACK_YEAR)
    dest = xls_path(year=year)
    # También considera .xlsx ya presente.
    alt = dest.with_suffix(".xlsx")
    present = None
    for cand in (dest, alt):
        if cand.is_file() and cand.stat().st_size > 64:
            present = cand
            break
    if present is not None and not force:
        profile["last_download"] = {
            "status": "already_present",
            "path": str(present),
            "url": info.get("url"),
            "upc": info.get("upc"),
            "edition": info.get("edition"),
            "year": year,
            "finished_at": _utc_now_iso(),
        }
        save_profile(profile)
        return {
            "ok": True,
            "status": "already_present",
            "message": "La base de marginación ya está en staging. Use force para bajarla de nuevo.",
            "path": str(present),
            "edition": info.get("edition"),
            "source_id": sid,
            "ran_at": _utc_now_iso(),
        }

    write_progress(
        {
            "status": "downloading",
            "phase": "download",
            "message": f"Descargando IMM_{year} (base municipal CONAPO)…",
            "url": info.get("url"),
            "progress": 15,
            "percent": 15,
            "source_id": sid,
        }
    )
    urls = list(info.get("urls") or [])
    if info.get("url") and info["url"] not in urls:
        urls.insert(0, str(info["url"]))
    size, used, saved = _download_first([str(u) for u in urls if u], dest, profile)
    profile = load_profile()
    profile["last_download"] = {
        "status": "downloaded",
        "path": str(saved),
        "bytes": size,
        "url": used,
        "upc": info.get("upc"),
        "edition": info.get("edition"),
        "year": year,
        "finished_at": _utc_now_iso(),
    }
    profile["xls_url"] = used
    save_profile(profile)
    write_progress(
        {
            "status": "downloaded",
            "phase": "done",
            "message": f"Base de marginación {year} lista ({size} bytes).",
            "path": str(saved),
            "progress": 100,
            "percent": 100,
            "source_id": sid,
        }
    )
    return {
        "ok": True,
        "status": "downloaded",
        "message": f"Base de marginación {year} lista ({size} bytes).",
        "path": str(saved),
        "edition": info.get("edition"),
        "bytes": size,
        "source_id": sid,
        "ran_at": _utc_now_iso(),
    }


def download_marginacion(*, force: bool = False, background: bool = False) -> Dict[str, Any]:
    global _thread
    sid = get_source_id() or SOURCE_ID
    if not background:
        return _run_download_job(force=force)
    with _LOCK:
        cur = _thread
        if cur is not None and cur.is_alive():
            return {
                "ok": True,
                "status": "download_in_progress",
                "message": "Ya hay una descarga de marginación en curso.",
                "source_id": sid,
                "progress": read_progress() or {},
                "ran_at": _utc_now_iso(),
            }

        def _worker() -> None:
            with source_context(sid):
                try:
                    _run_download_job(force=force)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("descarga marginacion")
                    write_progress(
                        {
                            "status": "error",
                            "phase": "download",
                            "message": str(exc)[:300],
                            "progress": 100,
                            "percent": 100,
                            "source_id": sid,
                        }
                    )

        write_progress(
            {
                "status": "downloading",
                "phase": "discover",
                "message": "Buscando la base municipal de marginación más reciente…",
                "progress": 3,
                "percent": 3,
                "source_id": sid,
            }
        )
        from inegi_watcher.context import context_thread

        th = context_thread(
            _worker, name="explorador-marginacion-download", daemon=True
        )
        _thread = th
        th.start()
    return {
        "ok": True,
        "status": "download_started",
        "message": "Descarga de marginación iniciada.",
        "async": True,
        "source_id": sid,
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }


def run_marginacion_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    del force
    profile = load_profile()
    ran_at = _utc_now_iso()
    sid = get_source_id() or SOURCE_ID
    try:
        terr = require_territory(profile)
        cve = str(terr["cve_ent"]).zfill(2)[-2:]
        chosen = describe_resource(profile)
    except Exception as exc:  # noqa: BLE001
        message = str(exc)[:300]
        profile["last_run"] = {
            "ran_at": ran_at,
            "ok": False,
            "status": "error",
            "message": message,
            "items_count": 0,
            "items_preview": [],
        }
        save_profile(profile)
        return {
            "ok": False,
            "status": "error",
            "message": message,
            "ran_at": ran_at,
            "source_id": sid,
        }

    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    upc = str(chosen.get("upc") or "")
    is_new = bool(upc) and str(known.get("upc") or "") != upc
    if accept_latest and upc:
        profile["last_known"] = {
            "title": chosen.get("title"),
            "edition": chosen.get("edition"),
            "upc": upc,
            "corte": chosen.get("corte"),
            "cve_ent": cve,
        }
        is_new = False
    year = chosen.get("year") or chosen.get("edition")
    message = (
        f"Marginación municipal {year} · base nacional CONAPO · cve_ent={cve}. "
        f"Al armar se deja GM_{year} (grado) de esa entidad."
    )
    if accept_latest:
        message += " Latest aceptado."
    preview = [
        {
            "upc": upc,
            "edition": chosen.get("edition"),
            "corte": chosen.get("corte"),
            "title": chosen.get("title"),
            "url": chosen.get("url"),
            "state_zip_url": chosen.get("url"),
            "ficha_url": chosen.get("ficha_url"),
            "latest_eligible": True,
            "cve_ent": cve,
            "year": year,
        }
    ]
    profile["last_run"] = {
        "ran_at": ran_at,
        "ok": True,
        "status": "new" if is_new else "unchanged",
        "message": message,
        "items_count": 1,
        "items_preview": preview,
        "latest": chosen,
        "is_new": is_new,
        "comparison": {"is_new": is_new, "latest": chosen},
    }
    save_profile(profile)
    return {
        "ok": True,
        "status": "new" if is_new else "unchanged",
        "message": message,
        "ran_at": ran_at,
        "source_id": sid,
        "items": preview,
        "items_count": 1,
        "latest": chosen,
        "comparison": {"is_new": is_new, "latest": chosen},
        "last_known": profile.get("last_known"),
        "last_run": profile.get("last_run"),
    }
