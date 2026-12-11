"""Dry-run + descarga del tabulado CNGMD «Estructura organizacional y recursos»."""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.request import Request, urlopen

from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.download import format_bytes, read_progress, staging_root, write_progress
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_instituciones_admin import (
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
_YEAR_RE = re.compile(r"(20\d{2})")
_IDM_RE = re.compile(r'idm="(\d+)"', re.I)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def staging_inst_dir() -> Path:
    d = staging_root() / "inst_admin"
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
        or "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_instituciones_admin)"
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


def _seed_idm(profile: Dict[str, Any], timeout: int) -> str:
    url = str(profile.get("catalog_url") or CATALOG_URL).strip() or CATALOG_URL
    html = _http_text(url, profile=profile, timeout=timeout)
    match = _IDM_RE.search(html)
    if not match:
        raise ValueError(f"CNGMD_IDM_MISSING:{url}")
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
    if match and des == match.group(1):
        out.append(
            {
                "program_year": match.group(1),
                "idm": str(node.get("JERAR") or "").strip(),
                "page_url": "https://www.inegi.org.mx" + url if url.startswith("/") else url,
            }
        )
    _walk_years(node.get("RAMA") or [], out)


def _program_years(profile: Dict[str, Any], timeout: int) -> List[Dict[str, str]]:
    idm = _seed_idm(profile, timeout)
    menu = _http_json(MENU_URL.format(idm=idm), profile=profile, timeout=timeout)
    found: List[Dict[str, str]] = []
    _walk_years(menu, found)
    by_year = {row["program_year"]: row for row in found if row.get("idm")}
    return [by_year[y] for y in sorted(by_year, reverse=True)]


def _data_year(raw: Any, program_year: str) -> str:
    years = _YEAR_RE.findall(str(raw or ""))
    return years[-1] if years else program_year


def _file_url(row: Dict[str, Any]) -> str:
    path = str(row.get("pathLogico") or "").strip()
    if not path.startswith("/"):
        path = "/" + path
    ext = str(row.get("extension") or "xlsx").split("|")[0].strip().lstrip(".") or "xlsx"
    if path.lower().endswith("." + ext.lower()):
        return f"{FILE_BASE}{path}"
    return f"{FILE_BASE}{path}.{ext}"


def _tabulado_in_year(
    profile: Dict[str, Any], *, year: Dict[str, str], needle: str, timeout: int
) -> Optional[Dict[str, Any]]:
    idm = year.get("idm") or ""
    if not idm:
        return None
    try:
        data = _http_json(FILES_URL.format(idm=idm), profile=profile, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        logger.info("CNGMD %s archivos: %s", year.get("program_year"), exc)
        return None
    rows = data if isinstance(data, list) else []
    chosen = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("titulo") or "").strip()
        path = str(row.get("pathLogico") or "")
        folded = re.sub(r"\s+", " ", title).casefold()
        if folded == needle or path.rstrip("/").endswith("est_org_rec"):
            chosen = row
            break
    if not chosen:
        return None
    program_year = str(year["program_year"])
    data_year = _data_year(chosen.get("anioInformacion"), program_year)
    title = str(chosen.get("titulo") or "").strip()
    url = _file_url(chosen)
    return {
        "program_year": program_year,
        "data_year": data_year,
        "edition": data_year,
        "folder_year": program_year,
        "idm": idm,
        "title": title,
        "url": url,
        "path_logico": str(chosen.get("pathLogico") or ""),
        "page_url": year.get("page_url"),
        "upc": f"cngmd_{program_year}_est_org_rec",
    }


def list_tabulados(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Todos los años CNGMD que publican el tabulado. El más nuevo queda primero."""
    from concurrent.futures import ThreadPoolExecutor

    prof = profile or load_profile()
    timeout = min(int(prof.get("timeout_seconds") or 60), 25)
    needle = str(prof.get("tabulado_title_needle") or TITLE_NEEDLE).casefold()
    try:
        years = _program_years(prof, timeout)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "catalog_empty",
            "message": f"Sin menú de años CNGMD: {exc}",
            "editions": [],
        }
    if not years:
        return {
            "ok": False,
            "status": "catalog_empty",
            "message": "El menú de CNGMD no enlistó años del programa.",
            "editions": [],
        }
    found: List[Dict[str, Any]] = []
    workers = min(4, len(years))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [
            pool.submit(
                _tabulado_in_year, prof, year=year, needle=needle, timeout=timeout
            )
            for year in years
        ]
        for fut in futs:
            item = fut.result()
            if item:
                found.append(item)
    found.sort(
        key=lambda it: (int(it["program_year"]), int(it.get("data_year") or 0)),
        reverse=True,
    )
    if not found:
        return {
            "ok": False,
            "status": "cuadro_missing",
            "message": "Ningún año de CNGMD publica «Estructura organizacional y recursos».",
            "editions": [],
        }
    latest = found[0]
    return {
        "ok": True,
        "status": "ok",
        "editions": found,
        "editions_count": len(found),
        **latest,
    }


def discover_tabulado(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return list_tabulados(profile)


def xlsx_dest(info: Dict[str, Any]) -> Path:
    year = str(info.get("program_year") or "0000")
    return staging_inst_dir() / f"cngmd{year}_est_org_rec.xlsx"


def latest_inst_xlsx_path(profile: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    prof = profile or load_profile()
    ld = prof.get("last_download") if isinstance(prof.get("last_download"), dict) else {}
    hint = ld.get("path")
    if hint and Path(str(hint)).is_file():
        return Path(str(hint))
    cand = sorted(staging_inst_dir().glob("cngmd*_est_org_rec.xlsx"), key=lambda p: p.stat().st_mtime)
    return cand[-1] if cand else None


def _stream_to(
    url: str, dest: Path, *, profile: Dict[str, Any], timeout: int
) -> Tuple[Optional[int], Optional[str]]:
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
                    pct = int(5 + (90 * done / total)) if total else 50
                    write_progress(
                        {
                            "status": "downloading",
                            "phase": "download",
                            "message": (
                                f"Estructura organizacional… {format_bytes(done)}"
                                + (f" / {format_bytes(total)}" if total else "")
                            ),
                            "progress": min(94, pct),
                            "percent": min(94, pct),
                            "bytes_done": done,
                            "bytes_total": total,
                            "url": url,
                            "path": str(dest),
                            "source_id": get_source_id(),
                        }
                    )
            data = tmp.read_bytes()
            if len(data) < 64 or data[:2] != b"PK":
                tmp.unlink(missing_ok=True)
                return None, f"bad_xlsx bytes={len(data or b'')}"
            tmp.replace(dest)
            return done, None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)[:300]


def _run_download_job(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    info = discover_tabulado(profile)
    if not info.get("ok"):
        write_progress(
            {
                "status": "error",
                "phase": "discover",
                "message": info.get("message") or "discover_failed",
                "progress": 100,
                "percent": 100,
                "source_id": get_source_id(),
            }
        )
        return info
    dest = xlsx_dest(info)
    timeout = int(profile.get("download_timeout_seconds") or 300)
    url = str(info["url"])
    upc = str(info["upc"])
    if dest.is_file() and not force and dest.stat().st_size > 1000:
        write_progress(
            {
                "status": "downloaded",
                "phase": "done",
                "message": f"Tabulado ya en staging ({format_bytes(dest.stat().st_size)}).",
                "progress": 100,
                "percent": 100,
                "bytes_done": dest.stat().st_size,
                "bytes_total": dest.stat().st_size,
                "path": str(dest),
                "upc": upc,
                "source_id": get_source_id(),
            }
        )
        result = {
            "ok": True,
            "status": "already_present",
            "message": f"Tabulado ya presente: {dest.name}",
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "url": url,
        }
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
                    "source_id": get_source_id(),
                }
            )
            return {
                "ok": False,
                "status": "download_failed",
                "message": err or "download_failed",
                "url": url,
            }
        write_progress(
            {
                "status": "downloaded",
                "phase": "done",
                "message": f"Tabulado descargado ({format_bytes(nbytes)}).",
                "progress": 100,
                "percent": 100,
                "bytes_done": nbytes,
                "bytes_total": nbytes,
                "path": str(dest),
                "upc": upc,
                "source_id": get_source_id(),
            }
        )
        result = {
            "ok": True,
            "status": "downloaded",
            "message": f"Tabulado descargado ({format_bytes(nbytes)}).",
            "path": str(dest),
            "bytes": nbytes,
            "url": url,
            "finished_at": _utc_now_iso(),
        }
    result.update(
        {
            k: info.get(k)
            for k in (
                "program_year",
                "data_year",
                "edition",
                "upc",
                "title",
                "idm",
            )
        }
    )
    profile = load_profile()
    profile["last_download"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": result.get("status"),
        "edition": result.get("data_year"),
        "program_year": result.get("program_year"),
        "folder_year": result.get("program_year"),
        "upc": result.get("upc"),
        "path": result.get("path"),
        "bytes": result.get("bytes"),
        "url": url,
        "title": result.get("title"),
    }
    save_profile(profile)
    return {**result, "source_id": "indicadores_instituciones_admin"}


def download_instituciones_admin_xlsx(
    *, force: bool = False, background: bool = False
) -> Dict[str, Any]:
    global _thread
    sid = get_source_id() or "indicadores_instituciones_admin"
    if not background:
        return _run_download_job(force=force)

    with _LOCK:
        cur = _thread
        if cur is not None and cur.is_alive():
            return {
                "ok": True,
                "status": "download_in_progress",
                "message": "Ya hay una descarga del tabulado en curso.",
                "source_id": sid,
                "progress": read_progress() or {},
                "ran_at": _utc_now_iso(),
            }

        def _worker() -> None:
            with source_context(sid):
                try:
                    _run_download_job(force=force)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("descarga instituciones admin")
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
                "message": "Buscando el tabulado más nuevo de CNGMD…",
                "progress": 3,
                "percent": 3,
                "source_id": sid,
            }
        )
        from inegi_watcher.context import context_thread

        th = context_thread(_worker, name="inst-admin-download", daemon=True)
        _thread = th
        th.start()
    return {
        "ok": True,
        "status": "download_started",
        "message": "Descarga del tabulado iniciada. El panel se actualiza solo.",
        "async": True,
        "source_id": sid,
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }


def run_instituciones_admin_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    del force, accept_latest
    profile = load_profile()
    info = discover_tabulado(profile)
    ran_at = _utc_now_iso()
    cve = ""
    try:
        cve = active_cve(profile)
    except Exception:  # noqa: BLE001
        cve = ""
    if not info.get("ok"):
        profile["last_run"] = {
            "ran_at": ran_at,
            "ok": False,
            "status": info.get("status"),
            "message": info.get("message"),
            "cve_ent": cve,
            "items_count": 0,
            "items_preview": [],
        }
        save_profile(profile)
        return {**info, "ran_at": ran_at, "cve_ent": cve, "source_id": "indicadores_instituciones_admin"}

    editions = [e for e in (info.get("editions") or []) if isinstance(e, dict)]
    preview = []
    for i, ed in enumerate(editions):
        preview.append(
            {
                "upc": ed.get("upc"),
                "edition": ed.get("data_year"),
                "corte": ed.get("program_year"),
                "program_year": ed.get("program_year"),
                "data_year": ed.get("data_year"),
                "title": f"{ed.get('title')} · dato {ed.get('data_year')}",
                "ficha_url": ed.get("page_url") or profile.get("catalog_url"),
                "xlsx_url": ed.get("url"),
                "state_zip_url": ed.get("url"),
                "latest_eligible": i == 0,
                "cve_ent": cve,
            }
        )
    latest = preview[0]
    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    is_new = str(known.get("upc") or "") != str(info.get("upc") or "")
    span = ", ".join(
        f"{ed.get('program_year')}→{ed.get('data_year')}" for ed in editions
    )
    message = (
        f"CNGMD {info.get('program_year')} · dato {info.get('data_year')} · "
        f"cve_ent={cve or 'territorio'} · {len(editions)} tabulados ({span})"
    )
    result = {
        "ok": True,
        "status": "ok",
        "message": message,
        "items_count": len(preview),
        "items": preview,
        "latest": latest,
        "is_new": is_new,
        "cve_ent": cve,
        "ran_at": ran_at,
        "source_id": "indicadores_instituciones_admin",
    }
    profile["last_run"] = {
        "ran_at": ran_at,
        "ok": True,
        "status": "ok",
        "message": message,
        "items_count": len(preview),
        "items_preview": preview,
        "latest": latest,
        "is_new": is_new,
        "accepted_latest": False,
        "edition": info.get("data_year"),
        "periodo": info.get("data_year"),
        "program_year": info.get("program_year"),
        "folder_year": info.get("program_year"),
    }
    save_profile(profile)
    return result
