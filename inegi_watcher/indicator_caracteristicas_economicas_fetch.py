"""Dry-run + descarga CE latest: ZIP entidad + ZIP nacional (datos abiertos)."""

from __future__ import annotations

import json
import logging
import threading
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.request import Request, urlopen

from inegi_watcher.ce_abbr import abbr_ce, abbr_ce_variants
from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.cpv_abbr import cve_ent_from_profile
from inegi_watcher.download import (
    format_bytes,
    read_progress,
    staging_root,
    write_progress,
)
from inegi_watcher.profile import load_profile, save_profile

logger = logging.getLogger(__name__)

_CE_DOWNLOAD_LOCK = threading.Lock()
_ce_download_thread: Optional[threading.Thread] = None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def staging_ce_dir() -> Path:
    root = staging_root() / "ce_caracteristicas_economicas"
    root.mkdir(parents=True, exist_ok=True)
    return root


def edition_fingerprint(program_year: int, data_year: int) -> str:
    return f"{int(program_year)}|{int(data_year)}"


def _quinquenal_years(profile: Dict[str, Any]) -> List[int]:
    raw = profile.get("ce_program_years_fallback") or [2024, 2019, 2014, 2009, 2004]
    out: List[int] = []
    for y in raw:
        try:
            yi = int(y)
        except (TypeError, ValueError):
            continue
        if yi >= 1999 and (yi % 10 in (4, 9)):
            out.append(yi)
    # También generar hacia atrás desde el más reciente si la lista está vacía
    if not out:
        now = datetime.now(timezone.utc).year
        y = now if now % 10 in (4, 9) else now - ((now % 10 - 4) % 5)
        while y >= 2004:
            out.append(y)
            y -= 5
    # únicos, desc
    seen = set()
    ordered: List[int] = []
    for y in sorted(out, reverse=True):
        if y not in seen:
            seen.add(y)
            ordered.append(y)
    return ordered


def data_year_for_program(program_year: int) -> int:
    """CE 2024 → datos 2023; CE 2019 → 2018; etc."""
    return int(program_year) - 1


def _ent_urls(profile: Dict[str, Any], year: int) -> List[str]:
    y = int(year)
    primary = str(
        profile.get("ce_ent_zip_url_template")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ce/{year}/datosabiertos/"
            "conjunto_de_datos_ce_{abbr}_{year}_csv.zip"
        )
    )
    alts = list(profile.get("ce_ent_zip_url_alternates") or [])
    out: List[str] = []
    for abbr in abbr_ce_variants(profile):
        for tpl in [primary, *alts]:
            u = str(tpl).format(year=y, abbr=abbr, Abbr=abbr[:1].upper() + abbr[1:])
            if u not in out:
                out.append(u)
    return out


def _nac_urls(profile: Dict[str, Any], year: int) -> List[str]:
    y = int(year)
    primary = str(
        profile.get("ce_nac_zip_url_template")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ce/{year}/datosabiertos/"
            "conjunto_de_datos_ce_nac_{year}_csv.zip"
        )
    )
    alts = list(profile.get("ce_nac_zip_url_alternates") or [])
    out: List[str] = []
    for tpl in [primary, *alts]:
        u = str(tpl).format(year=y, abbr="nac")
        if u not in out:
            out.append(u)
    return out


def _write_bytes(path: Path, data: bytes, *, meta: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.with_suffix(path.suffix + ".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _zip_has_csv(data: bytes) -> Tuple[bool, List[str]]:
    try:
        with zipfile.ZipFile(BytesIO(data)) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        return bool(names), names[:40]
    except Exception:  # noqa: BLE001
        return False, []


def _probe_zip_ok(url: str, *, profile: Dict[str, Any], timeout: int) -> bool:
    """Range GET: ZIP real (PK), no soft-404 HTML."""
    import urllib.request

    ua = str(profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0 (+ce_probe)")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": ua,
            "Accept": "*/*",
            "Range": "bytes=0-3",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=min(int(timeout), 45)) as resp:
            data = resp.read(4)
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    except Exception:  # noqa: BLE001
        return False
    if not data or data[:2] != b"PK":
        return False
    if "html" in ctype:
        return False
    return True


def discover_ce_program_years(profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Olfatea latest CE por existencia del ZIP nacional en CDN."""
    timeout = int(profile.get("timeout_seconds") or 60)
    items: List[Dict[str, Any]] = []
    for y in _quinquenal_years(profile):
        urls = _nac_urls(profile, y)
        ok = False
        hit = None
        for u in urls:
            if _probe_zip_ok(u, profile=profile, timeout=timeout):
                ok = True
                hit = u
                break
        items.append(
            {
                "year": y,
                "program_year": y,
                "data_year": data_year_for_program(y),
                "edition": str(y),
                "title": f"Censos Económicos {y}",
                "href": f"https://www.inegi.org.mx/programas/ce/{y}/",
                "available": ok,
                "nac_url": hit or (urls[0] if urls else None),
                "latest_eligible": ok,
            }
        )
    # Preferir años con ZIP disponible; si ninguno probea (red), caer al fallback ordenado
    available = [i for i in items if i.get("available")]
    return available or items


def select_latest_ce(items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for it in items:
        if it.get("available") or it.get("latest_eligible"):
            return it
    return items[0] if items else None


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent")
        or "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_caracteristicas_economicas)"
    )


def _stream_zip_to(
    url: str,
    dest: Path,
    *,
    profile: Dict[str, Any],
    timeout: int,
    label: str,
    progress_base: int,
    progress_span: int,
) -> Tuple[Optional[bytes], Optional[str]]:
    """Descarga con write_progress; devuelve (bytes|None, error)."""
    ua = _ua(profile)
    req = Request(
        url,
        headers={
            "User-Agent": ua,
            "Accept": "*/*",
            "Referer": str(profile.get("catalog_url") or ""),
        },
    )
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
            chunks: List[bytes] = []
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("wb") as fh:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    fh.write(chunk)
                    chunks.append(chunk)
                    done += len(chunk)
                    if total and total > 0:
                        pct = int(progress_base + (progress_span * done / total))
                    else:
                        pct = progress_base + max(1, progress_span // 2)
                    write_progress(
                        {
                            "status": "downloading",
                            "phase": "download",
                            "message": f"{label}… {format_bytes(done)}"
                            + (f" / {format_bytes(total)}" if total else ""),
                            "progress": min(progress_base + progress_span - 1, pct),
                            "percent": min(progress_base + progress_span - 1, pct),
                            "bytes_done": done,
                            "bytes_total": total,
                            "url": url,
                            "path": str(dest),
                            "source_id": get_source_id(),
                        }
                    )
            data = b"".join(chunks)
            if not data or data[:2] != b"PK":
                tmp.unlink(missing_ok=True)
                return None, f"bad_payload bytes={len(data)}"
            ok_csv, _members = _zip_has_csv(data)
            if not ok_csv:
                tmp.unlink(missing_ok=True)
                return None, "ZIP sin CSV interno"
            tmp.replace(dest)
            return data, None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)[:300]


def download_ce_zip(
    profile: Dict[str, Any],
    year: int,
    *,
    kind: str,
    force: bool = False,
    progress_base: int = 5,
    progress_span: int = 40,
) -> Dict[str, Any]:
    timeout = int(profile.get("download_timeout_seconds") or 1200)
    y = int(year)
    cve = cve_ent_from_profile(profile)
    abbr = abbr_ce(profile)
    label = "CE nacional" if kind == "nac" else f"CE entidad {abbr}"
    if kind == "nac":
        urls = _nac_urls(profile, y)
        dest = staging_ce_dir() / f"conjunto_de_datos_ce_nac_{y}_csv.zip"
    else:
        urls = _ent_urls(profile, y)
        dest = staging_ce_dir() / f"conjunto_de_datos_ce_{abbr}_{y}_csv.zip"

    if dest.is_file() and not force and dest.stat().st_size > 50_000:
        write_progress(
            {
                "status": "downloading",
                "phase": "download",
                "message": f"{label} ya en staging",
                "progress": progress_base + progress_span,
                "percent": progress_base + progress_span,
                "bytes_done": dest.stat().st_size,
                "bytes_total": dest.stat().st_size,
                "url": urls[0] if urls else None,
                "path": str(dest),
                "source_id": get_source_id(),
            }
        )
        return {
            "ok": True,
            "status": "already_present",
            "year": y,
            "kind": kind,
            "cve_ent": cve,
            "abbr": abbr,
            "url": urls[0] if urls else None,
            "path": str(dest),
            "bytes": dest.stat().st_size,
        }

    last_err: Optional[str] = None
    for url in urls:
        write_progress(
            {
                "status": "downloading",
                "phase": "download",
                "message": f"Descargando {label}…",
                "progress": progress_base,
                "percent": progress_base,
                "bytes_done": 0,
                "bytes_total": None,
                "url": url,
                "path": str(dest),
                "source_id": get_source_id(),
            }
        )
        data, err = _stream_zip_to(
            url,
            dest,
            profile=profile,
            timeout=timeout,
            label=f"Descargando {label}",
            progress_base=progress_base,
            progress_span=progress_span,
        )
        if err or not data:
            last_err = err or "download_failed"
            continue
        members: List[str] = []
        ok_csv, members = _zip_has_csv(data)
        if not ok_csv:
            last_err = "ZIP sin CSV interno"
            continue
        meta = {
            "year": y,
            "kind": kind,
            "cve_ent": cve,
            "abbr": abbr,
            "url": url,
            "bytes": len(data),
            "downloaded_at": _utc_now_iso(),
            "path": str(dest),
            "csv_members": members,
        }
        dest.with_suffix(dest.suffix + ".meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return {
            "ok": True,
            "status": "downloaded",
            "year": y,
            "kind": kind,
            "cve_ent": cve,
            "abbr": abbr,
            "url": url,
            "path": str(dest),
            "bytes": len(data),
            "csv_members": members,
        }
    return {
        "ok": False,
        "status": f"{kind}_download_failed",
        "year": y,
        "kind": kind,
        "urls_tried": urls,
        "message": last_err or "No se pudo descargar ZIP CE",
    }


def _run_ce_pair_job(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    items = discover_ce_program_years(profile)
    latest = select_latest_ce(items)
    if not latest:
        write_progress(
            {
                "status": "error",
                "message": "No se descubrió año CE.",
                "progress": 100,
                "percent": 100,
                "source_id": get_source_id(),
            }
        )
        return {"ok": False, "status": "no_years", "message": "No se descubrió año CE."}
    y = int(latest.get("program_year") or latest.get("year") or 0)
    if y < 1999:
        return {"ok": False, "status": "bad_year", "message": f"Año CE inválido: {y}"}
    data_year = int(latest.get("data_year") or data_year_for_program(y))
    fp = edition_fingerprint(y, data_year)
    cve = cve_ent_from_profile(profile)

    write_progress(
        {
            "status": "downloading",
            "phase": "download",
            "message": f"CE {y}: descargando ZIP entidad…",
            "progress": 5,
            "percent": 5,
            "upc": fp,
            "source_id": get_source_id(),
        }
    )
    ent = download_ce_zip(
        profile, y, kind="ent", force=force, progress_base=5, progress_span=45
    )
    if not ent.get("ok"):
        write_progress(
            {
                "status": "error",
                "message": ent.get("message") or "Falló ZIP entidad CE",
                "progress": 100,
                "percent": 100,
                "source_id": get_source_id(),
            }
        )
        return {"ok": False, "status": "entidad_failed", "entidad": ent, "year": y}

    write_progress(
        {
            "status": "downloading",
            "phase": "download",
            "message": f"CE {y}: descargando ZIP nacional…",
            "progress": 55,
            "percent": 55,
            "upc": fp,
            "source_id": get_source_id(),
        }
    )
    nac = download_ce_zip(
        profile, y, kind="nac", force=force, progress_base=55, progress_span=40
    )
    if not nac.get("ok"):
        write_progress(
            {
                "status": "error",
                "message": nac.get("message") or "Falló ZIP nacional CE",
                "progress": 100,
                "percent": 100,
                "source_id": get_source_id(),
            }
        )
        return {
            "ok": False,
            "status": "nacional_failed",
            "entidad": ent,
            "nacional": nac,
            "year": y,
        }

    result = {
        "ok": True,
        "status": "downloaded",
        "year": y,
        "program_year": y,
        "data_year": data_year,
        "edition": fp,
        "upc": fp,
        "corte": fp,
        "cve_ent": cve,
        "abbr": abbr_ce(profile),
        "entidad": ent,
        "nacional": nac,
        "message": (
            f"CE {y} (datos {data_year}): ZIP entidad {cve}/{abbr_ce(profile)} + nacional."
        ),
        "finished_at": _utc_now_iso(),
        "progress": {
            "status": "downloaded",
            "message": f"CE {y} listo",
            "progress": 100,
            "percent": 100,
        },
    }
    profile = load_profile()
    profile["last_download"] = {
        "ran_at": result["finished_at"],
        "ok": True,
        "status": result["status"],
        "edition": fp,
        "program_year": y,
        "data_year": data_year,
        "upc": fp,
        "cve_ent": cve,
        "entidad_path": ent.get("path"),
        "nacional_path": nac.get("path"),
        "entidad_url": ent.get("url"),
        "nacional_url": nac.get("url"),
        "bytes": int(ent.get("bytes") or 0) + int(nac.get("bytes") or 0),
    }
    save_profile(profile)
    write_progress(
        {
            "status": "downloaded",
            "phase": "done",
            "message": result["message"],
            "progress": 100,
            "percent": 100,
            "bytes_done": profile["last_download"]["bytes"],
            "bytes_total": profile["last_download"]["bytes"],
            "upc": fp,
            "path": ent.get("path"),
            "source_id": get_source_id(),
        }
    )
    return result


def download_ce_caracteristicas_pair(
    *, force: bool = False, background: bool = False
) -> Dict[str, Any]:
    """Descarga par CE. Con background=True responde al instante y actualiza barra."""
    global _ce_download_thread
    sid = get_source_id() or "indicadores_caracteristicas_economicas"

    if not background:
        return _run_ce_pair_job(force=force)

    with _CE_DOWNLOAD_LOCK:
        cur = _ce_download_thread
        if cur is not None and cur.is_alive():
            prog = read_progress() or {}
            return {
                "ok": True,
                "status": "download_in_progress",
                "message": "Ya hay una descarga CE en curso; consulte el progreso.",
                "source_id": sid,
                "progress": prog,
                "ran_at": _utc_now_iso(),
            }

        write_progress(
            {
                "status": "starting",
                "phase": "download",
                "message": "Iniciando descarga CE (entidad + nacional)…",
                "progress": 1,
                "percent": 1,
                "bytes_done": 0,
                "bytes_total": None,
                "source_id": sid,
            }
        )

        def _worker() -> None:
            with source_context(sid):
                try:
                    _run_ce_pair_job(force=force)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("CE download worker")
                    write_progress(
                        {
                            "status": "error",
                            "message": f"Error CE: {exc}"[:400],
                            "error": str(exc)[:800],
                            "progress": 100,
                            "percent": 100,
                            "source_id": sid,
                        }
                    )

        from inegi_watcher.context import context_thread

        t = context_thread(
            _worker, name=f"inegi-watcher-ce-{sid}", daemon=True
        )
        _ce_download_thread = t
        t.start()

    return {
        "ok": True,
        "status": "download_started",
        "message": "Descarga CE iniciada (entidad + nacional). El panel se actualiza solo.",
        "async": True,
        "source_id": sid,
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }


def run_ce_caracteristicas_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    profile = load_profile()
    items = discover_ce_program_years(profile)
    latest = select_latest_ce(items)
    items_preview = []
    for it in items[:8]:
        y = it.get("year")
        items_preview.append(
            {
                "upc": str(y or ""),
                "title": it.get("title") or f"CE {y}",
                "edition": str(y or ""),
                "ficha_url": it.get("href")
                or f"https://www.inegi.org.mx/programas/ce/{y}/",
                "latest_eligible": bool(it.get("available") or it.get("latest_eligible")),
                "data_year": it.get("data_year"),
                "available": bool(it.get("available")),
            }
        )

    if not latest:
        result = {
            "ok": False,
            "status": "no_years",
            "message": "Sin años CE descubiertos.",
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

    y = int(latest.get("program_year") or latest.get("year") or 0)
    data_year = int(latest.get("data_year") or data_year_for_program(y))
    fp = edition_fingerprint(y, data_year)
    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    known_ed = str(known.get("edition") or known.get("upc") or "").strip()
    is_new = force or (fp != known_ed)
    status = "new_edition" if is_new else "ok"
    ent_urls = _ent_urls(profile, y)
    nac_urls = _nac_urls(profile, y)

    if accept_latest and is_new:
        profile["last_known"] = {
            "title": f"CE {y} (datos {data_year})",
            "edition": fp,
            "upc": fp,
            "corte": fp,
            "content_length": None,
            "last_modified": None,
            "published_at": None,
            "program_year": y,
            "data_year": data_year,
        }

    result = {
        "ok": True,
        "status": status,
        "message": (
            f"Latest CE program={y} (datos {data_year}). "
            f"Entidad: {ent_urls[0] if ent_urls else 'n/d'}. "
            f"Nacional: {nac_urls[0] if nac_urls else 'n/d'}."
            + (" NUEVO vs last_known." if is_new else " Ya conocido.")
        ),
        "ran_at": _utc_now_iso(),
        "items": items_preview,
        "items_count": len(items),
        "latest": {
            "upc": fp,
            "edition": fp,
            "corte": fp,
            "title": f"CE {y} (datos {data_year})",
            "year": y,
            "program_year": y,
            "data_year": data_year,
            "entidad_url": ent_urls[0] if ent_urls else None,
            "nacional_url": nac_urls[0] if nac_urls else None,
        },
        "is_new": is_new,
        "accepted_latest": bool(accept_latest and is_new),
        "edition": fp,
        "periodo": str(data_year),
    }
    profile["last_run"] = {
        "ran_at": result["ran_at"],
        "ok": True,
        "status": status,
        "message": result["message"],
        "items_count": len(items),
        "items_preview": items_preview,
        "latest": result["latest"],
        "is_new": is_new,
        "accepted_latest": result["accepted_latest"],
        "edition": fp,
        "periodo": str(data_year),
    }
    save_profile(profile)
    return result


def latest_ce_paths() -> Dict[str, Optional[Path]]:
    profile = load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    ent = Path(str(ld.get("entidad_path") or "")) if ld.get("entidad_path") else None
    nac = Path(str(ld.get("nacional_path") or "")) if ld.get("nacional_path") else None
    y = int(ld.get("program_year") or ld.get("year") or 0)
    abbr = abbr_ce(profile)
    if (not ent or not ent.is_file()) and y >= 1999:
        cand = staging_ce_dir() / f"conjunto_de_datos_ce_{abbr}_{y}_csv.zip"
        if cand.is_file():
            ent = cand
    if (not nac or not nac.is_file()) and y >= 1999:
        cand = staging_ce_dir() / f"conjunto_de_datos_ce_nac_{y}_csv.zip"
        if cand.is_file():
            nac = cand
    return {
        "entidad": ent if ent and ent.is_file() else None,
        "nacional": nac if nac and nac.is_file() else None,
    }
