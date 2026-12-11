"""Dry-run y descarga del CSV nacional de pobreza municipal (datos.gob.mx)."""

from __future__ import annotations

import csv
import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.download import read_progress, staging_root, write_progress
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.explorador_pobreza import (
    CATALOG_URL,
    DATASTORE_URLS,
    FALLBACK_CSV_URL,
    RESOURCE_API,
    RESOURCE_ID,
    SOURCE_ID,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_thread: Optional[threading.Thread] = None
CSV_NAME = "pobreza_municipal.csv"
CSV_COLUMNS = (
    "clave_entidad",
    "entidad_federativa",
    "clave_municipio",
    "municipio",
    "pobreza_poblacion",
    "periodo",
)
_PAGE_LIMIT = 1000
_PAGE_CAP = 30


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ua(profile: Dict[str, Any]) -> str:
    return str(profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0")


def _timeout(profile: Dict[str, Any], *, download: bool = False) -> int:
    key = "download_timeout_seconds" if download else "timeout_seconds"
    try:
        return max(15, int(profile.get(key) or (180 if download else 60)))
    except (TypeError, ValueError):
        return 180 if download else 60


def _staging_dir() -> Path:
    d = staging_root() / "pobreza"
    d.mkdir(parents=True, exist_ok=True)
    return d


def csv_path() -> Path:
    return _staging_dir() / CSV_NAME


def _get_json(url: str, profile: Dict[str, Any]) -> Dict[str, Any]:
    req = Request(url, headers={"User-Agent": _ua(profile), "Accept": "application/json"})
    with urlopen(req, timeout=_timeout(profile)) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    if not isinstance(payload, dict) or not payload.get("success"):
        raise ValueError("POBREZA_RESOURCE_UNAVAILABLE")
    result = payload.get("result")
    if not isinstance(result, dict):
        raise ValueError("POBREZA_RESOURCE_EMPTY")
    return result


def _candidate_urls(meta: Dict[str, Any], profile: Dict[str, Any]) -> List[str]:
    """El espejo repodatos responde 403 al watcher. Primero el CSV de datos.gob.mx."""
    ordered = [
        str(meta.get("original_url") or ""),
        str(profile.get("csv_url") or ""),
        FALLBACK_CSV_URL,
        str(meta.get("url") or ""),
    ]
    out: List[str] = []
    for raw in ordered:
        url = raw.strip()
        if url.lower().startswith("https://") and url not in out:
            out.append(url)
    datos = [u for u in out if "datos.gob.mx" in u]
    otros = [u for u in out if "datos.gob.mx" not in u]
    return datos + otros


def describe_resource(profile: Dict[str, Any]) -> Dict[str, Any]:
    """Metadatos del recurso. La descarga es el CSV completo, no un filtro."""
    try:
        meta = _get_json(str(profile.get("catalog_fetch_url") or RESOURCE_API), profile)
    except Exception as exc:  # noqa: BLE001
        logger.warning("resource_show pobreza: %s", exc)
        meta = {}
    urls = _candidate_urls(meta, profile)
    url = urls[0]
    fingerprint = str(meta.get("hash") or meta.get("last_modified") or "").strip()
    return {
        "title": str(meta.get("name") or "Pobreza municipal"),
        "url": url,
        "urls": urls,
        "upc": fingerprint or url,
        "edition": str(meta.get("last_modified") or "")[:10] or None,
        "corte": str(meta.get("last_modified") or "")[:10] or None,
        "bytes": meta.get("size"),
        "ficha_url": profile.get("catalog_url") or CATALOG_URL,
    }


def _download_headers(profile: Dict[str, Any]) -> Dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "text/csv,application/octet-stream,*/*;q=0.8",
        "Referer": str(profile.get("catalog_url") or CATALOG_URL),
    }


def _download_file(url: str, dest: Path, profile: Dict[str, Any]) -> int:
    tmp = dest.with_suffix(".partial")
    req = Request(url, headers=_download_headers(profile))
    written = 0
    with urlopen(req, timeout=_timeout(profile, download=True)) as resp, tmp.open("wb") as out:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            written += len(chunk)
    if written < 64:
        tmp.unlink(missing_ok=True)
        raise ValueError("POBREZA_CSV_EMPTY")
    head = tmp.read_bytes()[:800].decode("utf-8-sig", errors="replace").lower()
    if "pobreza_poblacion" not in head or "clave_municipio" not in head:
        tmp.unlink(missing_ok=True)
        raise ValueError("POBREZA_CSV_HEADER: el archivo no trae clave_municipio y pobreza_poblacion")
    tmp.replace(dest)
    return written


def _datastore_page(base: str, profile: Dict[str, Any], offset: int) -> Dict[str, Any]:
    query = urlencode(
        {
            "resource_id": RESOURCE_ID,
            "limit": _PAGE_LIMIT,
            "offset": offset,
            "fields": ",".join(CSV_COLUMNS),
        }
    )
    return _get_json(f"{base}?{query}", profile)


def _download_via_datastore(dest: Path, profile: Dict[str, Any], sid: str) -> tuple[int, str]:
    """El CSV directo responde 403. La API pública entrega el recurso completo."""
    last_error = "sin respuesta"
    used = ""
    for base in DATASTORE_URLS:
        try:
            first = _datastore_page(base, profile, 0)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            last_error = f"{exc} {base}"
            logger.warning("datastore pobreza %s: %s", base, exc)
            continue
        total = int(first.get("total") or 0)
        records: List[Dict[str, Any]] = list(first.get("records") or [])
        offset = len(records)
        used = base
        pages = 1
        while records and offset < total and pages < _PAGE_CAP:
            write_progress(
                {
                    "status": "downloading",
                    "phase": "download",
                    "message": f"API de datos: {offset} de {total} registros…",
                    "url": base,
                    "progress": min(90, 10 + int(80 * offset / max(total, 1))),
                    "percent": min(90, 10 + int(80 * offset / max(total, 1))),
                    "source_id": sid,
                }
            )
            page = _datastore_page(base, profile, offset)
            batch = list(page.get("records") or [])
            if not batch:
                break
            records.extend(batch)
            offset += len(batch)
            pages += 1
        if not records:
            last_error = f"POBREZA_API_VACIA {base}"
            continue
        tmp = dest.with_suffix(".partial")
        with tmp.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(CSV_COLUMNS)
            for rec in records:
                writer.writerow(["" if rec.get(col) is None else rec.get(col) for col in CSV_COLUMNS])
        size = tmp.stat().st_size
        tmp.replace(dest)
        return size, used
    raise ValueError("POBREZA_API: " + last_error)


def _download_first(urls: List[str], dest: Path, profile: Dict[str, Any]) -> tuple[int, str]:
    errors: List[str] = []
    for url in urls:
        try:
            return _download_file(url, dest, profile), url
        except HTTPError as exc:
            errors.append(f"{exc.code} {url}")
            logger.warning("descarga pobreza %s: %s", exc.code, url)
        except (URLError, ValueError, TimeoutError, OSError) as exc:
            errors.append(f"{exc} {url}")
            logger.warning("descarga pobreza falló %s: %s", url, exc)
    raise ValueError("POBREZA_DESCARGA: " + " | ".join(errors[:4]))


def _run_download_job(*, force: bool) -> Dict[str, Any]:
    profile = load_profile()
    sid = get_source_id() or SOURCE_ID
    info = describe_resource(profile)
    dest = csv_path()
    if dest.is_file() and dest.stat().st_size > 64 and not force:
        profile["last_download"] = {
            "status": "already_present",
            "path": str(dest),
            "url": info.get("url"),
            "upc": info.get("upc"),
            "edition": info.get("edition"),
            "finished_at": _utc_now_iso(),
        }
        save_profile(profile)
        return {
            "ok": True,
            "status": "already_present",
            "message": "El CSV de pobreza ya está en staging. Use force para bajarlo de nuevo.",
            "path": str(dest),
            "edition": info.get("edition"),
            "source_id": sid,
            "ran_at": _utc_now_iso(),
        }
    write_progress(
        {
            "status": "downloading",
            "phase": "download",
            "message": "Consultando la API de datos.gob.mx (el CSV directo responde 403)…",
            "url": DATASTORE_URLS[0],
            "progress": 10,
            "percent": 10,
            "source_id": sid,
        }
    )
    try:
        size, used = _download_via_datastore(dest, profile, sid)
    except Exception as api_exc:  # noqa: BLE001
        urls = info.get("urls") if isinstance(info.get("urls"), list) else [str(info.get("url") or "")]
        try:
            size, used = _download_first([str(u) for u in urls if u], dest, profile)
        except ValueError as file_exc:
            raise ValueError(str(api_exc) + " | " + str(file_exc)) from file_exc
    info["url"] = used
    profile = load_profile()
    profile["last_download"] = {
        "status": "downloaded",
        "path": str(dest),
        "bytes": size,
        "url": info.get("url"),
        "upc": info.get("upc"),
        "edition": info.get("edition"),
        "finished_at": _utc_now_iso(),
    }
    save_profile(profile)
    write_progress(
        {
            "status": "downloaded",
            "phase": "done",
            "message": f"CSV de pobreza listo ({size} bytes).",
            "path": str(dest),
            "progress": 100,
            "percent": 100,
            "source_id": sid,
        }
    )
    return {
        "ok": True,
        "status": "downloaded",
        "message": f"CSV de pobreza listo ({size} bytes).",
        "path": str(dest),
        "edition": info.get("edition"),
        "bytes": size,
        "source_id": sid,
        "ran_at": _utc_now_iso(),
    }


def download_pobreza(*, force: bool = False, background: bool = False) -> Dict[str, Any]:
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
                "message": "Ya hay una descarga de pobreza en curso.",
                "source_id": sid,
                "progress": read_progress() or {},
                "ran_at": _utc_now_iso(),
            }

        def _worker() -> None:
            with source_context(sid):
                try:
                    _run_download_job(force=force)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("descarga pobreza")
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
                "message": "Buscando el CSV completo de pobreza municipal…",
                "progress": 3,
                "percent": 3,
                "source_id": sid,
            }
        )
        from inegi_watcher.context import context_thread

        th = context_thread(_worker, name="explorador-pobreza-download", daemon=True)
        _thread = th
        th.start()
    return {
        "ok": True,
        "status": "download_started",
        "message": "Descarga del CSV de pobreza iniciada.",
        "async": True,
        "source_id": sid,
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }


def run_pobreza_dry_run(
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
    message = (
        f"Pobreza municipal · CSV completo · cve_ent={cve}. "
        "Al armar se deja el año más reciente y pobreza_poblacion de esa entidad."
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
