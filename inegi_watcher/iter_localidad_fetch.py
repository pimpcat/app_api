"""Dry-run + descarga del ITER por localidad (microdatos CPV, XLSX de la entidad)."""

from __future__ import annotations

import json
import logging
import re
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.request import Request, urlopen

from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.download import format_bytes, read_progress, staging_root, write_progress
from inegi_watcher.iter_localidad_rows import workbook_kind
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.iter_localidades import (
    CATALOG_URL,
    FILE_BASE,
    FILES_URL,
    MENU_URL,
    PROGRAM_SLUG,
    TITLE_NEEDLE,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_thread: Optional[threading.Thread] = None
_IDM_RE = re.compile(r'idm="(\d+)"', re.I)
_YEAR_RE = re.compile(r"(20\d{2}|19\d{2})")
_CONTEO_RE = re.compile(r"conteo", re.I)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def staging_iter_dir() -> Path:
    d = staging_root() / "iter_localidades"
    d.mkdir(parents=True, exist_ok=True)
    return d


def active_cve(profile: Optional[Dict[str, Any]] = None) -> str:
    """Entidad de la instancia. No usa el default «12» de cve_ent_from_profile."""
    prof = profile or load_profile()
    terr = require_territory(prof)
    return str(terr["cve_ent"]).zfill(2)[-2:]


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent")
        or "GroSIG-INEGI-Watcher/1.0 (+admin; iter_localidades)"
    )


def _http_text(url: str, *, profile: Dict[str, Any], timeout: int) -> str:
    req = Request(url, headers={"User-Agent": _ua(profile), "Accept": "*/*"})
    with urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _http_json(url: str, *, profile: Dict[str, Any], timeout: int) -> Any:
    raw = _http_text(url, profile=profile, timeout=timeout).strip()
    data = json.loads(raw)
    if isinstance(data, str):
        data = json.loads(data)
    return data


def xlsx_zip_suffix(formato: Any) -> Optional[str]:
    """De «_csv.zip&…|_xlsx.zip&…|» se queda con el ZIP de Excel."""
    for part in str(formato or "").split("|"):
        piece = part.split("&", 1)[0].strip()
        low = piece.lower()
        if "xlsx" in low and low.endswith(".zip"):
            return piece
    return None


def path_matches_entity(path: Any, cve_ent: str) -> bool:
    name = str(path or "").replace("\\", "/").rstrip("/").split("/")[-1].lower()
    if "nal" in name:
        return False
    cve = str(cve_ent or "").zfill(2)[-2:]
    return bool(re.search(rf"iter_{re.escape(cve)}(?:_|$)", name))


def file_url(path_logico: str, suffix: str) -> str:
    path = str(path_logico or "").strip()
    if not path.startswith("/"):
        path = "/" + path
    extra = str(suffix or "").strip()
    if path.lower().endswith(extra.lower()):
        return f"{FILE_BASE}{path}"
    return f"{FILE_BASE}{path}{extra}"


def _seed_idm(profile: Dict[str, Any], timeout: int) -> str:
    url = str(profile.get("catalog_url") or CATALOG_URL).strip() or CATALOG_URL
    html = _http_text(url, profile=profile, timeout=timeout)
    match = _IDM_RE.search(html)
    if not match:
        raise ValueError(f"CPV_IDM_MISSING:{url}")
    return match.group(1)


def _walk_years(node: Any, out: List[Dict[str, str]]) -> None:
    if isinstance(node, list):
        for kid in node:
            _walk_years(kid, out)
        return
    if not isinstance(node, dict):
        return
    url = str(node.get("URL") or "")
    match = re.search(rf"/programas/{PROGRAM_SLUG}/(\d{{4}})/", url, re.I)
    des = str(node.get("DES") or "").strip()
    if match:
        out.append(
            {
                "program_year": match.group(1),
                "idm": str(node.get("JERAR") or "").strip(),
                "label": des or match.group(1),
                "is_conteo": bool(_CONTEO_RE.search(des)),
                "page_url": "https://www.inegi.org.mx" + url if url.startswith("/") else url,
            }
        )
    _walk_years(node.get("RAMA") or [], out)


def _program_years(profile: Dict[str, Any], timeout: int) -> List[Dict[str, str]]:
    idm = _seed_idm(profile, timeout)
    menu = _http_json(MENU_URL.format(idm=idm), profile=profile, timeout=timeout)
    found: List[Dict[str, str]] = []
    _walk_years(menu, found)
    by_year: Dict[str, Dict[str, str]] = {}
    for row in found:
        year = row.get("program_year")
        if year and row.get("idm") and year not in by_year:
            by_year[year] = row
    return [by_year[y] for y in sorted(by_year, reverse=True)]


def _pick_entity_file(
    rows: Any, *, cve: str, needle: str
) -> Optional[Dict[str, Any]]:
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("titulo") or "")
        path = str(row.get("pathLogico") or "")
        folded = re.sub(r"\s+", " ", title).casefold()
        if needle not in folded or "iter" not in folded:
            continue
        if not path_matches_entity(path, cve):
            continue
        return row
    return None


def _edition_from_row(
    row: Dict[str, Any], *, year: Dict[str, str], cve: str
) -> Dict[str, Any]:
    program_year = str(year["program_year"])
    raw_info = str(row.get("anioInformacion") or "")
    years = _YEAR_RE.findall(raw_info)
    data_year = years[-1] if years else program_year
    suffix = xlsx_zip_suffix(row.get("formato"))
    path = str(row.get("pathLogico") or "")
    url = file_url(path, suffix) if suffix else ""
    title = str(row.get("titulo") or "").replace("|", " · ")
    return {
        "program_year": program_year,
        "data_year": data_year,
        "edition": data_year,
        "corte": program_year,
        "idm": year.get("idm"),
        "title": title,
        "url": url,
        "xlsx": bool(suffix),
        "path_logico": path,
        "formato": row.get("formato"),
        "page_url": year.get("page_url"),
        "cve_ent": cve,
        "upc": f"iter_{cve}_{program_year}",
        "is_conteo": False,
        "latest_skip_reason": None if suffix else "sin xlsx para la entidad",
    }


def _files_for_year(
    profile: Dict[str, Any], year: Dict[str, str], *, cve: str, needle: str, timeout: int
) -> Dict[str, Any]:
    if year.get("is_conteo"):
        program_year = str(year["program_year"])
        return {
            "program_year": program_year,
            "data_year": program_year,
            "edition": program_year,
            "corte": program_year,
            "title": f"CPV {year.get('label') or program_year}",
            "url": "",
            "xlsx": False,
            "cve_ent": cve,
            "upc": f"iter_{cve}_{program_year}",
            "is_conteo": True,
            "latest_skip_reason": "conteo",
            "page_url": year.get("page_url"),
        }
    idm = year.get("idm") or ""
    try:
        data = _http_json(FILES_URL.format(idm=idm), profile=profile, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        logger.info("ITER %s archivos: %s", year.get("program_year"), exc)
        program_year = str(year["program_year"])
        return {
            "program_year": program_year,
            "edition": program_year,
            "corte": program_year,
            "title": f"CPV {program_year}",
            "url": "",
            "xlsx": False,
            "cve_ent": cve,
            "upc": f"iter_{cve}_{program_year}",
            "is_conteo": False,
            "latest_skip_reason": f"listado no disponible ({str(exc)[:80]})",
            "page_url": year.get("page_url"),
        }
    chosen = _pick_entity_file(data, cve=cve, needle=needle)
    if not chosen:
        program_year = str(year["program_year"])
        return {
            "program_year": program_year,
            "data_year": program_year,
            "edition": program_year,
            "corte": program_year,
            "title": f"CPV {program_year} · sin ITER de la entidad",
            "url": "",
            "xlsx": False,
            "cve_ent": cve,
            "upc": f"iter_{cve}_{program_year}",
            "is_conteo": False,
            "latest_skip_reason": "sin archivo ITER de la entidad",
            "page_url": year.get("page_url"),
        }
    return _edition_from_row(chosen, year=year, cve=cve)


def list_editions(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    prof = profile or load_profile()
    timeout = int(prof.get("timeout_seconds") or 60)
    cve = active_cve(prof)
    needle = str(prof.get("title_needle") or TITLE_NEEDLE).casefold()
    years = _program_years(prof, timeout)
    editions: List[Dict[str, Any]] = []
    workers = min(6, max(1, len(years)))
    by_year: Dict[str, Dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(
                _files_for_year,
                prof,
                year,
                cve=cve,
                needle=needle,
                timeout=timeout,
            ): year
            for year in years
        }
        for fut in as_completed(futures):
            year = futures[fut]
            try:
                by_year[str(year["program_year"])] = fut.result()
            except Exception as exc:  # noqa: BLE001
                logger.info("ITER año %s: %s", year.get("program_year"), exc)
    for year in years:
        item = by_year.get(str(year["program_year"]))
        if item:
            editions.append(item)
    latest_set = False
    for item in editions:
        if not latest_set and item.get("xlsx") and not item.get("is_conteo"):
            item["latest_eligible"] = True
            item["latest_skip_reason"] = None
            latest_set = True
        else:
            item["latest_eligible"] = False
            if not item.get("latest_skip_reason"):
                item["latest_skip_reason"] = "no es latest"
    return {"ok": True, "cve_ent": cve, "editions": editions}


def zip_dest(edition: Dict[str, Any]) -> Path:
    year = str(edition.get("program_year") or edition.get("edition") or "x")
    cve = str(edition.get("cve_ent") or "xx").zfill(2)[-2:]
    return staging_iter_dir() / f"iter_{cve}_{year}_xlsx.zip"


def _settle_download(path: Path) -> Path:
    """Si INEGI entregó el libro directo (aunque la URL diga _xlsx.zip), lo deja como .xlsx."""
    if not path.is_file() or not zipfile.is_zipfile(path):
        return path
    with zipfile.ZipFile(path) as zf:
        kind = workbook_kind(zf.namelist())
    if kind != "ooxml" or path.suffix.lower() == ".xlsx":
        return path
    dest = path.with_suffix(".xlsx")
    if dest.exists():
        dest.unlink()
    path.replace(dest)
    return dest


def _stream_to(
    url: str, dest: Path, *, profile: Dict[str, Any], timeout: int
) -> tuple[Optional[int], Optional[str]]:
    req = Request(url, headers={"User-Agent": _ua(profile), "Accept": "*/*"})
    try:
        with urlopen(req, timeout=timeout) as resp:
            total = None
            cl = resp.headers.get("Content-Length")
            if cl:
                try:
                    total = int(cl)
                except ValueError:
                    total = None
            done = 0
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("wb") as fh:
                while True:
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    pct = int(5 + (85 * done / total)) if total else 40
                    write_progress(
                        {
                            "status": "downloading",
                            "phase": "download",
                            "message": (
                                f"ITER XLSX… {format_bytes(done)}"
                                + (f" / {format_bytes(total)}" if total else "")
                            ),
                            "progress": min(90, pct),
                            "percent": min(90, pct),
                            "bytes_done": done,
                            "bytes_total": total,
                            "url": url,
                            "path": str(dest),
                            "source_id": get_source_id(),
                        }
                    )
            with tmp.open("rb") as fh:
                magic = fh.read(2)
            if tmp.stat().st_size < 64 or magic != b"PK":
                size = tmp.stat().st_size
                tmp.unlink(missing_ok=True)
                return None, f"bad_zip bytes={size}"
            tmp.replace(dest)
            return done, None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)[:300]


def _latest_edition(editions: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for item in editions:
        if item.get("latest_eligible") and item.get("url"):
            return item
    return None


def _run_download_job(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    try:
        listed = list_editions(profile)
    except Exception as exc:  # noqa: BLE001
        message = str(exc)[:300]
        write_progress(
            {
                "status": "error",
                "phase": "discover",
                "message": message,
                "progress": 100,
                "percent": 100,
                "source_id": get_source_id(),
            }
        )
        return {"ok": False, "status": "error", "message": message}
    edition = _latest_edition(list(listed.get("editions") or []))
    if not edition:
        message = "No hay XLSX de ITER por localidad para la entidad activa."
        write_progress(
            {
                "status": "error",
                "phase": "discover",
                "message": message,
                "progress": 100,
                "percent": 100,
                "source_id": get_source_id(),
            }
        )
        return {"ok": False, "status": "empty", "message": message, **listed}

    dest = zip_dest(edition)
    xlsx_alt = dest.with_suffix(".xlsx")
    timeout = int(profile.get("download_timeout_seconds") or 900)
    url = str(edition["url"])
    if not dest.is_file() and xlsx_alt.is_file():
        dest = xlsx_alt
    if dest.is_file() and not force and dest.stat().st_size > 1000:
        dest = _settle_download(dest)
        nbytes = dest.stat().st_size
        status = "already_present"
        message = f"ITER XLSX ya en staging ({format_bytes(nbytes)})."
    else:
        nbytes, err = _stream_to(url, dest, profile=profile, timeout=timeout)
        if err or not nbytes:
            write_progress(
                {
                    "status": "error",
                    "phase": "download",
                    "message": err or "download_failed",
                    "progress": 100,
                    "percent": 100,
                    "url": url,
                    "source_id": get_source_id(),
                }
            )
            return {
                "ok": False,
                "status": "error",
                "message": err or "download_failed",
                "url": url,
            }
        dest = _settle_download(dest)
        nbytes = dest.stat().st_size
        status = "downloaded"
        message = f"ITER {edition.get('program_year')} XLSX descargado ({format_bytes(nbytes)})."

    result = {
        "ok": True,
        "status": status,
        "message": message,
        "path": str(dest),
        "bytes": nbytes,
        "url": url,
        "upc": edition.get("upc"),
        "edition": edition.get("data_year"),
        "program_year": edition.get("program_year"),
        "cve_ent": edition.get("cve_ent"),
        "title": edition.get("title"),
    }
    profile["last_download"] = {
        "at": _utc_now_iso(),
        "status": status,
        "path": str(dest),
        "bytes": nbytes,
        "url": url,
        "upc": edition.get("upc"),
        "edition": edition.get("data_year"),
        "program_year": edition.get("program_year"),
        "cve_ent": edition.get("cve_ent"),
        "title": edition.get("title"),
    }
    save_profile(profile)
    write_progress(
        {
            "status": status,
            "phase": "done",
            "message": message,
            "progress": 100,
            "percent": 100,
            "bytes_done": nbytes,
            "bytes_total": nbytes,
            "path": str(dest),
            "url": url,
            "source_id": get_source_id(),
        }
    )
    return {**result, "source_id": "iter_localidades"}


def download_iter_localidades(
    *, force: bool = False, background: bool = False
) -> Dict[str, Any]:
    global _thread
    sid = get_source_id() or "iter_localidades"
    if not background:
        return _run_download_job(force=force)

    with _LOCK:
        cur = _thread
        if cur is not None and cur.is_alive():
            return {
                "ok": True,
                "status": "download_in_progress",
                "message": "Ya hay una descarga de ITER en curso.",
                "source_id": sid,
                "progress": read_progress() or {},
                "ran_at": _utc_now_iso(),
            }

        def _worker() -> None:
            with source_context(sid):
                try:
                    _run_download_job(force=force)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("descarga ITER localidades")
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
                "message": "Buscando ITER por localidad de la entidad activa…",
                "progress": 3,
                "percent": 3,
                "source_id": sid,
            }
        )
        from inegi_watcher.context import context_thread

        th = context_thread(_worker, name="iter-localidad-download", daemon=True)
        _thread = th
        th.start()
    return {
        "ok": True,
        "status": "download_started",
        "message": "Descarga de ITER iniciada. El panel se actualiza solo.",
        "async": True,
        "source_id": sid,
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }


def run_iter_localidades_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    del force
    profile = load_profile()
    ran_at = _utc_now_iso()
    try:
        cve = active_cve(profile)
        listed = list_editions(profile)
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
            "source_id": "iter_localidades",
        }

    editions = [e for e in (listed.get("editions") or []) if isinstance(e, dict)]
    preview = []
    for ed in editions:
        preview.append(
            {
                "upc": ed.get("upc"),
                "edition": ed.get("data_year") or ed.get("edition"),
                "corte": ed.get("program_year"),
                "program_year": ed.get("program_year"),
                "title": ed.get("title"),
                "ficha_url": ed.get("page_url") or profile.get("catalog_url"),
                "url": ed.get("url"),
                "xlsx_url": ed.get("url"),
                "state_zip_url": ed.get("url"),
                "latest_eligible": bool(ed.get("latest_eligible")),
                "latest_skip_reason": ed.get("latest_skip_reason"),
                "cve_ent": cve,
            }
        )
    latest = next((item for item in preview if item.get("latest_eligible")), None)
    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    upc = str((latest or {}).get("upc") or "")
    is_new = bool(upc) and str(known.get("upc") or "") != upc
    if accept_latest and latest:
        profile["last_known"] = {
            "title": latest.get("title"),
            "edition": latest.get("edition"),
            "upc": latest.get("upc"),
            "corte": latest.get("corte"),
            "cve_ent": cve,
        }
        is_new = False
    xlsx_years = [ed.get("program_year") for ed in editions if ed.get("url")]
    message = (
        f"ITER localidad · cve_ent={cve} · "
        f"latest={ (latest or {}).get('program_year') or 'ninguno' } · "
        f"con XLSX: {', '.join(str(y) for y in xlsx_years) or 'ninguno'}"
    )
    if accept_latest and latest:
        message += " (aceptado como last_known)."
    result = {
        "ok": True,
        "status": "new_edition" if is_new else "ok",
        "message": message,
        "items_count": len(preview),
        "items": preview,
        "latest": latest,
        "is_new": is_new,
        "cve_ent": cve,
        "ran_at": ran_at,
        "source_id": "iter_localidades",
        "comparison": {"latest": latest, "is_new": is_new, "items": preview},
    }
    profile["last_run"] = {
        "ran_at": ran_at,
        "ok": True,
        "status": result["status"],
        "message": message,
        "items_count": len(preview),
        "items_preview": preview,
        "latest": latest,
        "is_new": is_new,
        "accepted_latest": bool(accept_latest and latest),
        "edition": (latest or {}).get("edition"),
        "cve_ent": cve,
    }
    save_profile(profile)
    return result
