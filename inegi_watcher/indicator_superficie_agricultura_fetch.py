"""Dry-run + descarga AMCA_2016_07 (XLSX) con barra de progreso."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.request import Request, urlopen

from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.cpv_abbr import cve_ent_from_profile
from inegi_watcher.download import (
    format_bytes,
    read_progress,
    staging_root,
    write_progress,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_superficie_agricultura import DEFAULT_XLSX_URL
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_AMCA_DOWNLOAD_LOCK = threading.Lock()
_amca_download_thread: Optional[threading.Thread] = None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def staging_amca_dir() -> Path:
    d = staging_root() / "amca_superficie"
    d.mkdir(parents=True, exist_ok=True)
    return d


def edition_from_profile(profile: Dict[str, Any]) -> str:
    raw = str(profile.get("amca_edition") or profile.get("edition") or "2016").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    return digits[:4] if len(digits) >= 4 else "2016"


def xlsx_url_from_profile(profile: Dict[str, Any]) -> str:
    tpl = str(profile.get("amca_xlsx_url_template") or "").strip()
    ed = edition_from_profile(profile)
    if tpl:
        try:
            return tpl.format(edition=ed, year=ed)
        except Exception:  # noqa: BLE001
            pass
    url = str(profile.get("amca_xlsx_url") or "").strip()
    return url or DEFAULT_XLSX_URL.replace("2016", ed)


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent")
        or "GroSIG-INEGI-Watcher/1.0 (+admin; indicadores_superficie_agricultura)"
    )


def _looks_like_xlsx(data: bytes) -> bool:
    # XLSX = ZIP (PK…); XLS legacy = OLE (D0 CF).
    if len(data) >= 2 and data[:2] == b"PK":
        return True
    if len(data) >= 4 and data[:4] == b"\xd0\xcf\x11\xe0":
        return True
    return False


def _stream_xlsx_to(
    url: str,
    dest: Path,
    *,
    profile: Dict[str, Any],
    timeout: int,
) -> Tuple[Optional[int], Optional[str]]:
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
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("wb") as fh:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if total and total > 0:
                        pct = int(5 + (90 * done / total))
                    else:
                        pct = 50
                    write_progress(
                        {
                            "status": "downloading",
                            "phase": "download",
                            "message": (
                                f"AMCA XLSX… {format_bytes(done)}"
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
            if not data or not _looks_like_xlsx(data):
                tmp.unlink(missing_ok=True)
                return None, f"bad_xlsx bytes={len(data or b'')}"
            tmp.replace(dest)
            return done, None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)[:300]


def latest_amca_xlsx_path(profile: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    prof = profile or load_profile()
    ld = prof.get("last_download") if isinstance(prof.get("last_download"), dict) else {}
    hint = ld.get("path")
    if hint and Path(str(hint)).is_file():
        return Path(str(hint))
    ed = edition_from_profile(prof)
    cand = staging_amca_dir() / f"amca_{ed}_07.xlsx"
    return cand if cand.is_file() else None


def _run_amca_download_job(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = cve_ent_from_profile(profile) or terr.get("cve_ent")
    ed = edition_from_profile(profile)
    url = xlsx_url_from_profile(profile)
    dest = staging_amca_dir() / f"amca_{ed}_07.xlsx"
    timeout = int(profile.get("download_timeout_seconds") or 1200)
    upc = f"amca_{ed}_07"

    if dest.is_file() and not force and dest.stat().st_size > 10_000:
        write_progress(
            {
                "status": "downloaded",
                "phase": "done",
                "message": f"AMCA {ed} ya en staging ({format_bytes(dest.stat().st_size)}).",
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
            "message": f"XLSX AMCA {ed} ya presente: {dest.name}",
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "url": url,
            "edition": ed,
            "upc": upc,
            "cve_ent": cve,
            "finished_at": _utc_now_iso(),
        }
    else:
        write_progress(
            {
                "status": "downloading",
                "phase": "download",
                "message": f"Descargando AMCA {ed} cuadro 07…",
                "progress": 5,
                "percent": 5,
                "bytes_done": 0,
                "bytes_total": None,
                "url": url,
                "path": str(dest),
                "upc": upc,
                "source_id": get_source_id(),
            }
        )
        nbytes, err = _stream_xlsx_to(url, dest, profile=profile, timeout=timeout)
        if err or nbytes is None:
            write_progress(
                {
                    "status": "error",
                    "message": f"Error descarga AMCA: {err}"[:400],
                    "error": err,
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
                "edition": ed,
                "cve_ent": cve,
            }
        result = {
            "ok": True,
            "status": "downloaded",
            "message": f"AMCA {ed} descargado ({format_bytes(nbytes)}).",
            "path": str(dest),
            "bytes": nbytes,
            "url": url,
            "edition": ed,
            "upc": upc,
            "cve_ent": cve,
            "finished_at": _utc_now_iso(),
        }
        write_progress(
            {
                "status": "downloaded",
                "phase": "done",
                "message": result["message"],
                "progress": 100,
                "percent": 100,
                "bytes_done": nbytes,
                "bytes_total": nbytes,
                "path": str(dest),
                "upc": upc,
                "source_id": get_source_id(),
            }
        )

    profile = load_profile()
    profile["last_download"] = {
        "ran_at": result.get("finished_at") or _utc_now_iso(),
        "ok": True,
        "status": result.get("status"),
        "edition": ed,
        "upc": upc,
        "path": result.get("path"),
        "bytes": result.get("bytes"),
        "url": url,
        "cve_ent": cve,
    }
    profile["amca_edition"] = ed
    save_profile(profile)
    return {**result, "source_id": "indicadores_superficie_agricultura"}


def download_amca_superficie_xlsx(
    *, force: bool = False, background: bool = False
) -> Dict[str, Any]:
    """Descarga XLSX AMCA. Con background=True responde al instante (barra Studio)."""
    global _amca_download_thread
    sid = get_source_id() or "indicadores_superficie_agricultura"

    if not background:
        return _run_amca_download_job(force=force)

    with _AMCA_DOWNLOAD_LOCK:
        cur = _amca_download_thread
        if cur is not None and cur.is_alive():
            return {
                "ok": True,
                "status": "download_in_progress",
                "message": "Ya hay una descarga AMCA en curso; consulte el progreso.",
                "source_id": sid,
                "progress": read_progress() or {},
                "ran_at": _utc_now_iso(),
            }

        write_progress(
            {
                "status": "starting",
                "phase": "download",
                "message": "Iniciando descarga AMCA cuadro 07…",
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
                    _run_amca_download_job(force=force)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("AMCA download worker")
                    write_progress(
                        {
                            "status": "error",
                            "message": f"Error AMCA: {exc}"[:400],
                            "error": str(exc)[:800],
                            "progress": 100,
                            "percent": 100,
                            "source_id": sid,
                        }
                    )

        from inegi_watcher.context import context_thread

        t = context_thread(
            _worker, name=f"inegi-watcher-amca-{sid}", daemon=True
        )
        _amca_download_thread = t
        t.start()

    return {
        "ok": True,
        "status": "download_started",
        "message": "Descarga AMCA iniciada. El panel se actualiza solo.",
        "async": True,
        "source_id": sid,
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }


def run_amca_superficie_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    profile = load_profile()
    require_territory(profile)
    cve = cve_ent_from_profile(profile)
    ed = edition_from_profile(profile)
    url = xlsx_url_from_profile(profile)
    upc = f"amca_{ed}_07"
    title = f"AMCA {ed} · cuadro 07 (cielo abierto / sembrada estimada)"
    latest = {
        "upc": upc,
        "edition": ed,
        "corte": ed,
        "title": title,
        "ficha_url": str(profile.get("catalog_url") or ""),
        "state_zip_url": url,
        "xlsx_url": url,
        "latest_eligible": True,
        "cve_ent": cve,
    }
    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    is_new = str(known.get("upc") or "") != upc
    result: Dict[str, Any] = {
        "ok": True,
        "status": "ok",
        "message": (
            f"AMCA {ed} cuadro 07 · URL {url}. "
            + ("NUEVO vs last_known." if is_new else "Igual a last_known.")
        ),
        "items_count": 1,
        "items": [latest],
        "items_preview": [latest],
        "latest": latest,
        "comparison": {"latest": latest, "is_new": is_new},
        "is_new": is_new,
        "accepted_latest": False,
        "ran_at": _utc_now_iso(),
        "source_id": "indicadores_superficie_agricultura",
        "pipeline_kind": "indicator_superficie_agricultura",
        "cve_ent": cve,
    }
    if accept_latest:
        profile["last_known"] = {
            "title": title,
            "edition": ed,
            "upc": upc,
            "corte": ed,
            "content_length": None,
            "last_modified": None,
            "published_at": f"AMCA {ed}",
            "periodo": ed,
        }
        result["accepted_latest"] = True
        result["message"] = f"last_known ← {upc}."
    profile["last_run"] = {
        "ran_at": result["ran_at"],
        "ok": True,
        "status": "ok",
        "message": result["message"],
        "items_count": 1,
        "items_preview": [latest],
        "latest": latest,
        "is_new": is_new,
        "accepted_latest": bool(result.get("accepted_latest")),
        "edition": ed,
        "periodo": ed,
    }
    profile["amca_edition"] = ed
    save_profile(profile)
    return result
