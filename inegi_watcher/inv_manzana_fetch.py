"""Dry-run + descarga del SHP de manzanas INV (Descarga masiva, entidad activa)."""

from __future__ import annotations

import base64
import json
import logging
import re
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.request import Request, urlopen

from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.download import read_progress, staging_root, write_progress
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.inv_manzanas import (
    CATALOG_URL,
    CONTENT_BASE,
    LIST_URL,
    TINFO_INV,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_thread: Optional[threading.Thread] = None
_YEAR_RE = re.compile(r"(?:19|20)\d{2}")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def staging_inv_dir() -> Path:
    d = staging_root() / "inv_manzanas"
    d.mkdir(parents=True, exist_ok=True)
    return d


def active_cve(profile: Optional[Dict[str, Any]] = None) -> str:
    """Entidad de la instancia, a dos dígitos. No usa el default «12»."""
    prof = profile or load_profile()
    terr = require_territory(prof)
    return str(terr["cve_ent"]).zfill(2)[-2:]


def area_code(cve_ent: str) -> str:
    """El filtro de área de Descarga masiva va sin cero a la izquierda (1, no 01)."""
    return str(int(str(cve_ent).strip()))


def title_leaf(titulo: Any) -> str:
    parts = [p.strip() for p in str(titulo or "").split("|") if p.strip()]
    return parts[-1].casefold() if parts else ""


def is_manzanas_row(row: Dict[str, Any], cve_ent: str) -> bool:
    """Solo la fila «Manzanas» de esa entidad. Descarta frentes y SCINCE."""
    leaf = title_leaf(row.get("titulo"))
    if leaf != "manzanas":
        return False
    blob = " ".join(
        str(row.get(k) or "") for k in ("titulo", "pathLogico", "path")
    ).casefold()
    if "frente" in blob or "scince" in blob:
        return False
    path = str(row.get("pathLogico") or row.get("path") or "")
    needle = f"/{str(cve_ent).zfill(2)[-2:]}_manzanas_"
    return needle in path.casefold()


def shp_suffix(extensiones: Any) -> Optional[str]:
    """De «_shp.zip&17.1 MB&SIN_ESTANDAR|» se queda con el ZIP del shape."""
    for part in str(extensiones or "").split("|"):
        piece = part.split("&", 1)[0].strip()
        low = piece.lower()
        if low.endswith(".zip") and "shp" in low:
            return piece
    return None


def year_of(anio: Any) -> Optional[int]:
    found = [int(y) for y in _YEAR_RE.findall(str(anio or ""))]
    return max(found) if found else None


def file_url(path_logico: str, suffix: str) -> str:
    path = str(path_logico or "").strip()
    if not path.startswith("/"):
        path = "/" + path
    return f"{CONTENT_BASE}{path}{suffix}"


def pick_manzanas(rows: List[Dict[str, Any]], cve_ent: str) -> Optional[Dict[str, Any]]:
    """La manzana SHP más reciente de la entidad. None si no hay."""
    best: Optional[Dict[str, Any]] = None
    best_year = -1
    for row in rows:
        if not isinstance(row, dict) or not is_manzanas_row(row, cve_ent):
            continue
        suffix = shp_suffix(row.get("extensiones") or row.get("ext"))
        if not suffix:
            continue
        year = year_of(row.get("anioInfo") or row.get("anio") or row.get("pathLogico"))
        if year is None:
            continue
        if year > best_year:
            best_year = year
            path = str(row.get("pathLogico") or row.get("path") or "")
            best = {
                "title": "Manzanas",
                "year": year,
                "edition": str(year),
                "path": path,
                "suffix": suffix,
                "url": file_url(path, suffix),
                "upc": f"inv_mza_{str(cve_ent).zfill(2)[-2:]}_{year}",
                "cve_ent": str(cve_ent).zfill(2)[-2:],
            }
    return best


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0 (+admin; inv_manzanas)"
    )


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def list_manzanas(profile: Dict[str, Any], cve_ent: str) -> Dict[str, Any]:
    """POST al listado INV de la entidad y elige la fila Manzanas."""
    timeout = int(profile.get("timeout_seconds") or 60)
    payload = {
        "tinfo": TINFO_INV,
        "ag": area_code(cve_ent),
        "prog": "0",
        "cc": "0",
        "subtema": "0",
        "anio": "0",
        "formato": "0",
        "datosAbiertos": "3",
        "titulo": _b64("Otros|INV|"),
        "textoBuscar": _b64(""),
        "ingles": "0",
        "tipoInfo": "OTROS",
    }
    req = Request(
        LIST_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "User-Agent": _ua(profile),
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Referer": str(profile.get("catalog_url") or CATALOG_URL),
        },
        method="POST",
    )
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = json.loads(raw)
    rows = data if isinstance(data, list) else []
    chosen = pick_manzanas(rows, cve_ent)
    return {"rows": rows, "chosen": chosen, "cve_ent": cve_ent}


def latest_inv_zip_path(profile: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    prof = profile or load_profile()
    ld = prof.get("last_download") if isinstance(prof.get("last_download"), dict) else {}
    raw = str(ld.get("path") or "").strip()
    if raw:
        path = Path(raw)
        if path.is_file():
            return path
    folder = staging_inv_dir()
    zips = sorted(folder.glob("*_Manzanas_INV*_shp.zip"), key=lambda p: p.stat().st_mtime)
    return zips[-1] if zips else None


def _dest_for(cve: str, year: int) -> Path:
    return staging_inv_dir() / f"{cve}_Manzanas_INV{year}_shp.zip"


def _run_download_job(*, force: bool) -> Dict[str, Any]:
    sid = get_source_id() or "inv_manzanas"
    profile = load_profile()
    try:
        cve = active_cve(profile)
        listed = list_manzanas(profile, cve)
    except Exception as exc:  # noqa: BLE001
        message = str(exc)[:300]
        write_progress(
            {
                "status": "error",
                "phase": "discover",
                "progress": 100,
                "percent": 100,
                "message": message,
                "source_id": sid,
            }
        )
        return {
            "ok": False,
            "status": "error",
            "message": message,
            "source_id": sid,
            "ran_at": _utc_now_iso(),
        }

    chosen = listed.get("chosen")
    if not isinstance(chosen, dict):
        message = f"No hay SHP de manzanas INV para la entidad {cve}."
        write_progress(
            {
                "status": "error",
                "phase": "discover",
                "progress": 100,
                "percent": 100,
                "message": message,
                "source_id": sid,
            }
        )
        return {
            "ok": False,
            "status": "not_found",
            "message": message,
            "cve_ent": cve,
            "source_id": sid,
            "ran_at": _utc_now_iso(),
        }

    dest = _dest_for(cve, int(chosen["year"]))
    if dest.is_file() and not force:
        try:
            with zipfile.ZipFile(dest, "r") as zf:
                zf.namelist()
            artifact = {
                "path": str(dest),
                "bytes": dest.stat().st_size,
                "url": chosen.get("url"),
                "edition": chosen.get("edition"),
                "upc": chosen.get("upc"),
                "cve_ent": cve,
            }
            profile["last_download"] = {
                "status": "already_present",
                "path": str(dest),
                "bytes": dest.stat().st_size,
                "url": chosen.get("url"),
                "upc": chosen.get("upc"),
                "edition": chosen.get("edition"),
                "year": chosen.get("year"),
                "cve_ent": cve,
                "finished_at": _utc_now_iso(),
            }
            save_profile(profile)
            write_progress(
                {
                    "status": "already_present",
                    "phase": "done",
                    "progress": 100,
                    "percent": 100,
                    "message": f"SHP de manzanas ya en staging ({dest.name}).",
                    "path": str(dest),
                    "source_id": sid,
                }
            )
            return {
                "ok": True,
                "status": "already_present",
                "message": f"SHP de manzanas ya en staging ({dest.name}).",
                "path": str(dest),
                "artifact": artifact,
                "source_id": sid,
                "ran_at": _utc_now_iso(),
            }
        except zipfile.BadZipFile:
            dest.unlink(missing_ok=True)

    url = str(chosen["url"])
    timeout = int(profile.get("download_timeout_seconds") or 7200)
    write_progress(
        {
            "status": "downloading",
            "phase": "download",
            "label": f"Descargando manzanas INV {cve} {chosen.get('year')}…",
            "message": f"Descargando manzanas INV {cve}…",
            "progress": 5,
            "percent": 5,
            "bytes_done": 0,
            "url": url,
            "source_id": sid,
        }
    )
    tmp = dest.with_suffix(".zip.part")
    try:
        req = Request(
            url,
            headers={
                "User-Agent": _ua(profile),
                "Accept": "*/*",
                "Referer": str(profile.get("catalog_url") or CATALOG_URL),
            },
        )
        with urlopen(req, timeout=timeout) as resp:
            total = None
            cl = resp.headers.get("Content-Length")
            if cl:
                try:
                    total = int(cl)
                except ValueError:
                    total = None
            done = 0
            with tmp.open("wb") as fh:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    pct = int(5 + (90 * done / total)) if total else 50
                    write_progress(
                        {
                            "status": "downloading",
                            "phase": "download",
                            "label": f"Descargando manzanas INV… {done}",
                            "progress": min(95, pct),
                            "percent": min(95, pct),
                            "bytes_done": done,
                            "bytes_total": total,
                            "url": url,
                            "source_id": sid,
                        }
                    )
        if tmp.stat().st_size < 64:
            tmp.unlink(missing_ok=True)
            raise RuntimeError("La descarga de manzanas INV quedó vacía.")
        with tmp.open("rb") as fh:
            sig = fh.read(2)
        if sig != b"PK":
            tmp.unlink(missing_ok=True)
            raise RuntimeError("La descarga de manzanas INV no es un ZIP.")
        with zipfile.ZipFile(tmp, "r") as zf:
            if not any(n.lower().endswith(".shp") for n in zf.namelist()):
                raise RuntimeError("El ZIP de manzanas INV no trae .shp.")
        tmp.replace(dest)
    except Exception as exc:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        message = str(exc)[:300]
        logger.warning("download inv manzanas: %s", exc)
        write_progress(
            {
                "status": "error",
                "phase": "download",
                "progress": 100,
                "percent": 100,
                "message": message,
                "source_id": sid,
            }
        )
        return {
            "ok": False,
            "status": "error",
            "message": message,
            "source_id": sid,
            "ran_at": _utc_now_iso(),
        }

    profile = load_profile()
    profile["last_download"] = {
        "status": "downloaded",
        "path": str(dest),
        "bytes": dest.stat().st_size,
        "url": url,
        "upc": chosen.get("upc"),
        "edition": chosen.get("edition"),
        "year": chosen.get("year"),
        "cve_ent": cve,
        "finished_at": _utc_now_iso(),
    }
    save_profile(profile)
    write_progress(
        {
            "status": "downloaded",
            "phase": "done",
            "progress": 100,
            "percent": 100,
            "message": f"Manzanas INV listas: {dest.name}",
            "path": str(dest),
            "source_id": sid,
        }
    )
    return {
        "ok": True,
        "status": "downloaded",
        "message": f"Manzanas INV listas: {dest.name}",
        "path": str(dest),
        "edition": chosen.get("edition"),
        "artifact": {
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "url": url,
            "upc": chosen.get("upc"),
            "cve_ent": cve,
        },
        "source_id": sid,
        "ran_at": _utc_now_iso(),
    }


def download_inv_manzanas(*, force: bool = False, background: bool = False) -> Dict[str, Any]:
    global _thread
    sid = get_source_id() or "inv_manzanas"
    if not background:
        return _run_download_job(force=force)

    with _LOCK:
        cur = _thread
        if cur is not None and cur.is_alive():
            return {
                "ok": True,
                "status": "download_in_progress",
                "message": "Ya hay una descarga de manzanas INV en curso.",
                "source_id": sid,
                "progress": read_progress() or {},
                "ran_at": _utc_now_iso(),
            }

        def _worker() -> None:
            with source_context(sid):
                try:
                    _run_download_job(force=force)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("descarga manzanas INV")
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
                "message": "Buscando el shape de manzanas INV de la entidad activa…",
                "progress": 3,
                "percent": 3,
                "source_id": sid,
            }
        )
        from inegi_watcher.context import context_thread

        th = context_thread(_worker, name="inv-manzana-download", daemon=True)
        _thread = th
        th.start()
    return {
        "ok": True,
        "status": "download_started",
        "message": "Descarga de manzanas INV iniciada. El panel se actualiza solo.",
        "async": True,
        "source_id": sid,
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }


def run_inv_manzanas_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    del force
    profile = load_profile()
    ran_at = _utc_now_iso()
    sid = "inv_manzanas"
    try:
        cve = active_cve(profile)
        listed = list_manzanas(profile, cve)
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

    chosen = listed.get("chosen") if isinstance(listed.get("chosen"), dict) else None
    preview: List[Dict[str, Any]] = []
    if chosen:
        preview.append(
            {
                "upc": chosen.get("upc"),
                "edition": chosen.get("edition"),
                "corte": chosen.get("edition"),
                "title": "Manzanas INV",
                "url": chosen.get("url"),
                "state_zip_url": chosen.get("url"),
                "ficha_url": profile.get("catalog_url") or CATALOG_URL,
                "latest_eligible": True,
                "cve_ent": cve,
            }
        )
    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    upc = str((chosen or {}).get("upc") or "")
    is_new = bool(upc) and str(known.get("upc") or "") != upc
    if accept_latest and chosen:
        profile["last_known"] = {
            "title": "Manzanas INV",
            "edition": chosen.get("edition"),
            "upc": chosen.get("upc"),
            "corte": chosen.get("edition"),
            "cve_ent": cve,
        }
        is_new = False
    if chosen:
        message = (
            f"INV manzanas · cve_ent={cve} · {chosen.get('year')} · {chosen.get('url')}"
        )
    else:
        message = f"INV manzanas · cve_ent={cve} · sin SHP de manzanas en la pestaña INV."
    if accept_latest and chosen:
        message += " (aceptado como last_known)."
    result = {
        "ok": bool(chosen),
        "status": "new_edition" if is_new else ("ok" if chosen else "empty"),
        "message": message,
        "items_count": len(preview),
        "items": preview,
        "latest": preview[0] if preview else None,
        "is_new": is_new,
        "cve_ent": cve,
        "ran_at": ran_at,
        "source_id": sid,
        "comparison": {
            "latest": preview[0] if preview else None,
            "is_new": is_new,
            "items": preview,
        },
    }
    profile["last_run"] = {
        "ran_at": ran_at,
        "ok": bool(chosen),
        "status": result["status"],
        "message": message,
        "items_count": len(preview),
        "items_preview": preview,
        "latest": preview[0] if preview else None,
        "is_new": is_new,
        "accepted_latest": bool(accept_latest and chosen),
        "edition": (chosen or {}).get("edition") if chosen else None,
        "cve_ent": cve,
    }
    save_profile(profile)
    return result
