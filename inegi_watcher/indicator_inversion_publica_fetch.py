"""Dry-run + descarga cuadro 24.10 (México en Cifras, entidad activa)."""

from __future__ import annotations

import base64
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
from inegi_watcher.sources.indicadores_inversion_publica import API_BASE, FILE_BASE
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_thread: Optional[threading.Thread] = None
_YEAR_RE = re.compile(r"(20\d{2})")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def staging_inv_dir() -> Path:
    d = staging_root() / "inv_publica"
    d.mkdir(parents=True, exist_ok=True)
    return d


def active_cve(profile: Optional[Dict[str, Any]] = None) -> str:
    """Entidad de la instancia. No usa el default «12» de cve_ent_from_profile."""
    prof = profile or load_profile()
    terr = require_territory(prof)
    return str(terr["cve_ent"]).zfill(2)[-2:]


def area_id_from_cve(cve: str) -> str:
    """INEGI: «01» → «1», «12» → «12»."""
    raw = str(cve or "").zfill(2)[-2:]
    if raw.startswith("0"):
        return raw[1:]
    return raw


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent")
        or "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_inversion_publica)"
    )


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _http_json(
    url: str,
    *,
    profile: Dict[str, Any],
    body: Optional[Dict[str, Any]] = None,
    timeout: int = 60,
) -> Any:
    data = None
    headers = {"User-Agent": _ua(profile), "Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers, method="POST" if body is not None else "GET")
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8"))


def _carpetas(
    profile: Dict[str, Any], *, cve: str, titulo: str, timeout: int
) -> List[Dict[str, Any]]:
    body = {
        "sonProyectos": "2",
        "idClasificacion": "14",
        "idAreaGeografica": area_id_from_cve(cve),
        "titulo": _b64(titulo if titulo.endswith("|") else titulo + "|"),
        "tituloBuscar": _b64(""),
        "ingles": "0",
    }
    data = _http_json(
        f"{API_BASE}/obtenerproytemascarpetas",
        profile=profile,
        body=body,
        timeout=timeout,
    )
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def _archivos(
    profile: Dict[str, Any], *, cve: str, titulo: str, timeout: int
) -> List[Dict[str, Any]]:
    body = {
        "sonProyectos": "2",
        "idClasificacion": "14",
        "idAreaGeografica": area_id_from_cve(cve),
        "titulo": _b64(titulo if titulo.endswith("|") else titulo + "|"),
        "tituloBuscar": _b64(""),
        "ingles": "0",
    }
    data = _http_json(
        f"{API_BASE}/obtenerproytemasarchivos",
        profile=profile,
        body=body,
        timeout=timeout,
    )
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def _pick_child(rows: List[Dict[str, Any]], needle: str) -> Optional[Dict[str, Any]]:
    want = needle.casefold()
    for row in rows:
        title = str(row.get("titulo") or "")
        leaf = title.split("|")[-1].strip().casefold()
        if leaf == want or want in leaf:
            return row
    return None


def _data_year(title: str, folder_year: str) -> str:
    tail = str(title or "").split("|")[-1]
    years = _YEAR_RE.findall(tail)
    if years:
        return years[-1]
    return folder_year


def _cuadro_in_year(
    profile: Dict[str, Any],
    *,
    cve: str,
    folder_year: str,
    needle: str,
    timeout: int,
) -> Optional[Dict[str, Any]]:
    """Cuadro 24.10 dentro de una carpeta de integración, si ese año lo publicó."""
    try:
        gob_rows = _carpetas(
            profile, cve=cve, titulo=f"De integración|{folder_year}", timeout=timeout
        )
        gob = _pick_child(gob_rows, "gobierno")
        if not gob:
            return None
        fin_rows = _carpetas(
            profile, cve=cve, titulo=str(gob.get("titulo") or ""), timeout=timeout
        )
        fin = _pick_child(fin_rows, "finanzas")
        if not fin:
            return None
        files = _archivos(
            profile, cve=cve, titulo=str(fin.get("titulo") or ""), timeout=timeout
        )
    except Exception as exc:  # noqa: BLE001
        logger.info("24.10 integración %s: %s", folder_year, exc)
        return None
    chosen = None
    for row in files:
        title = str(row.get("titulo") or "")
        path = str(row.get("pathLogico") or "")
        leaf = title.split("|")[-1].casefold()
        if needle in leaf or path.rstrip("/").endswith("24.10"):
            chosen = row
            break
    if not chosen:
        return None
    path = str(chosen.get("pathLogico") or "").strip()
    if not path.startswith("/"):
        path = "/" + path
    abbr = ""
    parts = [p for p in path.split("/") if p]
    if "infxentidad" in parts:
        i = parts.index("infxentidad")
        if i + 1 < len(parts):
            abbr = parts[i + 1]
    data_year = _data_year(str(chosen.get("titulo") or ""), folder_year)
    title = str(chosen.get("titulo") or "").split("|")[-1].strip()
    return {
        "cve_ent": cve,
        "folder_year": folder_year,
        "data_year": data_year,
        "edition": data_year,
        "abbr": abbr,
        "title": title,
        "path_logico": path,
        "url": f"{FILE_BASE}{path}.xls",
        "upc": f"mec_{abbr or cve}_{folder_year}_24_10",
    }


def list_cuadros_24_10(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Todas las carpetas de integración de la entidad activa que publican el 24.10.

    El más nuevo queda primero. No hay tope de año: sale del catálogo de INEGI.
    """
    from concurrent.futures import ThreadPoolExecutor

    prof = profile or load_profile()
    cve = active_cve(prof)
    timeout = min(int(prof.get("timeout_seconds") or 60), 25)
    needle = str(
        prof.get("mec_title_needle")
        or "inversión pública ejercida por municipio según finalidad"
    ).casefold()

    years = _carpetas(prof, cve=cve, titulo="De integración", timeout=timeout)
    year_nums: List[int] = []
    for row in years:
        leaf = str(row.get("titulo") or "").split("|")[-1].strip()
        if leaf.isdigit() and len(leaf) == 4:
            year_nums.append(int(leaf))
    if not year_nums:
        return {
            "ok": False,
            "status": "catalog_empty",
            "message": f"Sin años de integración para cve_ent={cve}.",
            "cve_ent": cve,
            "editions": [],
        }

    found: List[Dict[str, Any]] = []
    workers = min(4, len(year_nums))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [
            pool.submit(
                _cuadro_in_year,
                prof,
                cve=cve,
                folder_year=str(year),
                needle=needle,
                timeout=timeout,
            )
            for year in year_nums
        ]
        for fut in futs:
            item = fut.result()
            if item:
                found.append(item)
    found.sort(
        key=lambda it: (int(it["folder_year"]), int(it.get("data_year") or 0)),
        reverse=True,
    )
    if not found:
        return {
            "ok": False,
            "status": "cuadro_missing",
            "message": (
                f"Ninguna carpeta de integración de cve_ent={cve} publica el cuadro 24.10."
            ),
            "cve_ent": cve,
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


def discover_cuadro_24_10(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Cuadro 24.10 más nuevo de la entidad activa, más el listado de ediciones."""
    return list_cuadros_24_10(profile)


def xls_dest(info: Dict[str, Any]) -> Path:
    abbr = str(info.get("abbr") or info.get("cve_ent") or "ent")
    year = str(info.get("folder_year") or "0000")
    return staging_inv_dir() / f"24_10_{abbr}_{year}.xls"


def latest_inv_xls_path(profile: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    prof = profile or load_profile()
    ld = prof.get("last_download") if isinstance(prof.get("last_download"), dict) else {}
    hint = ld.get("path")
    if hint and Path(str(hint)).is_file():
        return Path(str(hint))
    cand = sorted(staging_inv_dir().glob("24_10_*.xls"), key=lambda p: p.stat().st_mtime)
    return cand[-1] if cand else None


def _stream_to(url: str, dest: Path, *, profile: Dict[str, Any], timeout: int) -> Tuple[Optional[int], Optional[str]]:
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
                                f"Cuadro 24.10… {format_bytes(done)}"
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
            if len(data) < 64 or data[:2] not in {b"PK", b"\xd0\xcf"}:
                tmp.unlink(missing_ok=True)
                return None, f"bad_xls bytes={len(data or b'')}"
            tmp.replace(dest)
            return done, None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)[:300]


def _run_download_job(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    info = discover_cuadro_24_10(profile)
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
    dest = xls_dest(info)
    timeout = int(profile.get("download_timeout_seconds") or 180)
    url = str(info["url"])
    upc = str(info["upc"])
    if dest.is_file() and not force and dest.stat().st_size > 1000:
        write_progress(
            {
                "status": "downloaded",
                "phase": "done",
                "message": f"24.10 ya en staging ({format_bytes(dest.stat().st_size)}).",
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
            "message": f"Cuadro 24.10 ya presente: {dest.name}",
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "url": url,
            **{k: info.get(k) for k in ("cve_ent", "folder_year", "data_year", "edition", "abbr", "upc", "title")},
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
                "cve_ent": info.get("cve_ent"),
            }
        write_progress(
            {
                "status": "downloaded",
                "phase": "done",
                "message": f"24.10 descargado ({format_bytes(nbytes)}).",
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
            "message": f"Cuadro 24.10 descargado ({format_bytes(nbytes)}).",
            "path": str(dest),
            "bytes": nbytes,
            "url": url,
            "finished_at": _utc_now_iso(),
            **{k: info.get(k) for k in ("cve_ent", "folder_year", "data_year", "edition", "abbr", "upc", "title")},
        }
    profile = load_profile()
    profile["last_download"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": result.get("status"),
        "edition": result.get("data_year"),
        "folder_year": result.get("folder_year"),
        "upc": result.get("upc"),
        "path": result.get("path"),
        "bytes": result.get("bytes"),
        "url": url,
        "cve_ent": result.get("cve_ent"),
        "title": result.get("title"),
    }
    save_profile(profile)
    return {**result, "source_id": "indicadores_inversion_publica"}


def download_inversion_publica_xls(
    *, force: bool = False, background: bool = False
) -> Dict[str, Any]:
    global _thread
    sid = get_source_id() or "indicadores_inversion_publica"
    if not background:
        return _run_download_job(force=force)

    with _LOCK:
        cur = _thread
        if cur is not None and cur.is_alive():
            return {
                "ok": True,
                "status": "download_in_progress",
                "message": "Ya hay una descarga 24.10 en curso.",
                "source_id": sid,
                "progress": read_progress() or {},
                "ran_at": _utc_now_iso(),
            }

        def _worker() -> None:
            with source_context(sid):
                try:
                    _run_download_job(force=force)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("descarga 24.10")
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
                "message": "Buscando cuadro 24.10 de la entidad activa…",
                "progress": 3,
                "percent": 3,
                "source_id": sid,
            }
        )
        from inegi_watcher.context import context_thread

        th = context_thread(_worker, name="inv-publica-download", daemon=True)
        _thread = th
        th.start()
    return {
        "ok": True,
        "status": "download_started",
        "message": "Descarga 24.10 iniciada. El panel se actualiza solo.",
        "async": True,
        "source_id": sid,
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }


def run_inversion_publica_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    del force, accept_latest
    profile = load_profile()
    info = discover_cuadro_24_10(profile)
    ran_at = _utc_now_iso()
    if not info.get("ok"):
        profile["last_run"] = {
            "ran_at": ran_at,
            "ok": False,
            "status": info.get("status"),
            "message": info.get("message"),
            "cve_ent": info.get("cve_ent"),
            "items_count": 0,
            "items_preview": [],
        }
        save_profile(profile)
        return {**info, "ran_at": ran_at, "source_id": "indicadores_inversion_publica"}

    editions = [e for e in (info.get("editions") or []) if isinstance(e, dict)]
    preview = []
    for i, ed in enumerate(editions):
        preview.append(
            {
                "upc": ed.get("upc"),
                "edition": ed.get("data_year"),
                "folder_year": ed.get("folder_year"),
                "corte": ed.get("folder_year"),
                "title": ed.get("title"),
                "ficha_url": profile.get("catalog_url"),
                "xlsx_url": ed.get("url"),
                "state_zip_url": ed.get("url"),
                "latest_eligible": i == 0,
                "cve_ent": ed.get("cve_ent"),
                "abbr": ed.get("abbr"),
                "data_year": ed.get("data_year"),
            }
        )
    latest = preview[0]
    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    is_new = str(known.get("upc") or "") != str(info.get("upc") or "")
    span = ", ".join(
        f"{ed.get('folder_year')}→{ed.get('data_year')}" for ed in editions
    )
    message = (
        f"Integración {info.get('folder_year')} · dato {info.get('data_year')} · "
        f"{info.get('abbr') or info.get('cve_ent')} · "
        f"{len(editions)} cuadros 24.10 ({span})"
    )
    result = {
        "ok": True,
        "status": "ok",
        "message": message,
        "items_count": len(preview),
        "items": preview,
        "latest": latest,
        "is_new": is_new,
        "cve_ent": info.get("cve_ent"),
        "ran_at": ran_at,
        "source_id": "indicadores_inversion_publica",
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
        "folder_year": info.get("folder_year"),
    }
    save_profile(profile)
    return result
