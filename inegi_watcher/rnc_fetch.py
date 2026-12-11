"""RNC: staging / upload / descarga artefacto nacional (GPKG o ZIP/SHP)."""

from __future__ import annotations

import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.request import Request, urlopen

from inegi_watcher.context import get_source_id, source_context
from inegi_watcher.download import (
    format_bytes,
    read_progress,
    staging_root,
    write_progress,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.territory import require_territory


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rnc_staging_dir(profile: Optional[Dict[str, Any]] = None) -> Path:
    profile = profile or load_profile()
    terr = require_territory(profile)
    return staging_root() / "rnc" / f"{terr['cve_ent']}_{terr['slug']}"


def latest_rnc_artifact_path(
    profile: Optional[Dict[str, Any]] = None,
) -> Optional[Path]:
    profile = profile or load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    path_hint = ld.get("path")
    if path_hint and Path(str(path_hint)).is_file():
        return Path(str(path_hint))
    d = rnc_staging_dir(profile)
    if not d.is_dir():
        return None
    cands = sorted(
        list(d.glob("*.gpkg")) + list(d.glob("*.zip")) + list(d.glob("*.GPKG")) + list(d.glob("*.ZIP")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return cands[0] if cands else None


def save_uploaded_rnc_artifact(
    *,
    filename: str,
    data: bytes,
    profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Operador sube GPKG o ZIP (SHP/GPKG) de la RNC nacional."""
    profile = profile or load_profile()
    sid = get_source_id()
    terr = require_territory(profile)
    if not data:
        return {"ok": False, "status": "empty", "message": "Archivo vacío"}
    low = (filename or "").lower()
    is_zip = data[:2] == b"PK"
    is_gpkg = low.endswith(".gpkg") or data[0:4] == b"SQLi"  # SQLite header
    if not (is_zip or is_gpkg or low.endswith(".gpkg")):
        return {
            "ok": False,
            "status": "bad_format",
            "message": "Se espera GPKG o ZIP (SHP/GPKG) de la RNC.",
        }
    out_dir = rnc_staging_dir(profile)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", filename or "rnc_upload")
    if is_gpkg and not safe.lower().endswith(".gpkg"):
        safe += ".gpkg"
    elif is_zip and not safe.lower().endswith(".zip"):
        safe += ".zip"
    dest = out_dir / safe
    dest.write_bytes(data)
    upc = f"rnc-upload-{len(data)}"
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    edition = str(latest.get("edition") or "").strip() or None
    profile["last_download"] = {
        "status": "uploaded",
        "path": str(dest),
        "upc": upc,
        "edition": edition,
        "bytes": len(data),
        "url": None,
        "finished_at": _utc_now_iso(),
        "source_id": sid,
        "original_filename": filename,
        "format": "gpkg" if dest.suffix.lower() == ".gpkg" else "zip",
        "cve_ent": terr["cve_ent"],
    }
    profile.setdefault("last_run", {})
    if isinstance(profile.get("last_run"), dict):
        profile["last_run"]["latest"] = {
            "upc": upc,
            "edition": edition,
            "title": f"RNC upload {filename}",
            "state_zip_url": None,
        }
    save_profile(profile, source_id=sid)
    return {
        "ok": True,
        "status": "uploaded",
        "message": f"RNC subido ({len(data)} bytes → {dest.name})",
        "artifact": {
            "path": str(dest),
            "bytes": len(data),
            "upc": upc,
            "format": profile["last_download"]["format"],
        },
        "ran_at": _utc_now_iso(),
    }


# Ficha INEGI 2025 (UPC latest): …/caminos/2025/{upc}_gpk.zip (~910 MB, ZIP con GPKG).
_INEGI_CAMINOS_GPK_ZIP = (
    "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
    "espanol/bvinegi/productos/geografia/caminos/{edition}/{upc}_gpk.zip"
)
_INEGI_CAMINOS_S_ZIP = (
    "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
    "espanol/bvinegi/productos/geografia/caminos/{edition}/{upc}_s.zip"
)
_INEGI_CAMINOS_GPKG = (
    "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/"
    "espanol/bvinegi/productos/geografia/caminos/{edition}/{upc}.gpkg"
)


def scrape_inegi_ficha_download_urls(
    upc: str,
    *,
    profile: Optional[Dict[str, Any]] = None,
) -> list:
    """Lee la ficha biblioteca y extrae hrefs .zip/.gpkg (p. ej. *_gpk.zip)."""
    profile = profile or load_profile()
    upc = str(upc or "").strip()
    if not upc.isdigit():
        return []
    from inegi_watcher.scrape import build_ficha_url

    ficha = build_ficha_url(profile, upc)
    if not ficha:
        ficha = f"https://www.inegi.org.mx/app/biblioteca/ficha.html?upc={upc}"
    ua = str(profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0")
    timeout = min(90, int(profile.get("timeout_seconds") or 60) + 30)
    try:
        req = Request(ficha, headers={"User-Agent": ua})
        with urlopen(req, timeout=timeout) as resp:
            html = (resp.read() or b"").decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return []

    found: list = []
    # href absolutos o relativos a contenidos/…caminos…gpk.zip / .gpkg / _s.zip
    for m in re.finditer(
        r"""(?:href|data-url)\s*=\s*["']([^"']+\.(?:gpkg|zip))["']""",
        html,
        re.I,
    ):
        href = (m.group(1) or "").strip()
        if not href or "inf_ruta" in href:
            continue
        if href.startswith("//"):
            href = "https:" + href
        elif href.startswith("/"):
            href = "https://www.inegi.org.mx" + href
        if "caminos" in href.lower() or upc in href or "_gpk" in href.lower():
            if href not in found:
                found.append(href)
    # Preferir _gpk.zip primero
    found.sort(key=lambda u: (0 if "_gpk" in u.lower() else 1, u))
    return found


def resolve_rnc_url_candidates(
    profile: Optional[Dict[str, Any]] = None,
    *,
    upc: Optional[str] = None,
) -> list:
    """
    Solo fuentes INEGI (ficha UPC latest).

    Orden: scrape ficha → …/caminos/{edición}/{upc}_gpk.zip → _s.zip → .gpkg.
    Nunca datos.gob.mx / ATDT / inf_ruta.
    """
    profile = profile or load_profile()
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    chosen_upc = (upc or str(latest.get("upc") or "")).strip()
    edition = str(latest.get("edition") or latest.get("corte") or "").strip()
    ed_year = ""
    m = re.search(r"(20\d{2})", edition)
    if m:
        ed_year = m.group(1)
    if not ed_year:
        ed_year = "2025"

    out: list = []

    def _add(u: str) -> None:
        u = (u or "").strip()
        if not u:
            return
        low = u.lower()
        # Bloquear fuentes no-INEGI y plantilla rota
        if any(
            bad in low
            for bad in (
                "inf_ruta",
                "repodatos.atdt",
                "datos.gob.mx",
                "atdt.gob.mx",
            )
        ):
            return
        if "inegi.org.mx" not in low and not low.startswith("/"):
            return
        if u.startswith("/"):
            u = "https://www.inegi.org.mx" + u
        if u not in out:
            out.append(u)

    # 1) Canónico INEGI 2025+: …/caminos/{edition}/{upc}_gpk.zip (ZIP con GPKG)
    if chosen_upc.isdigit():
        fmt = {"edition": ed_year, "upc": chosen_upc}
        _add(_INEGI_CAMINOS_GPK_ZIP.format(**fmt))
        _add(_INEGI_CAMINOS_S_ZIP.format(**fmt))
        _add(_INEGI_CAMINOS_GPKG.format(**fmt))

    # 2) Enlaces de la ficha (si el HTML ya trae href; a veces es AJAX)
    if chosen_upc.isdigit():
        for u in scrape_inegi_ficha_download_urls(chosen_upc, profile=profile):
            _add(u)

    # 3) URL ya resuelta en last_run (si es INEGI)
    for key in ("rnc_url", "state_zip_url"):
        _add(str(latest.get(key) or ""))

    # 4) Plantillas del perfil (solo inegi.org.mx)
    fmt_prof = {
        "upc": chosen_upc or "na",
        "edition": ed_year,
        "code": chosen_upc or "na",
        "cve_ent": "",
        "slug": "",
    }
    try:
        terr = require_territory(profile)
        fmt_prof["cve_ent"] = terr["cve_ent"]
        fmt_prof["slug"] = terr["slug"]
    except Exception:  # noqa: BLE001
        fmt_prof = {}
    for tpl in [str(profile.get("state_zip_url_template") or "")] + list(
        profile.get("state_zip_url_alternates") or []
    ):
        t = str(tpl or "").strip()
        if not t:
            continue
        try:
            _add(t.format(**fmt_prof))
        except (KeyError, ValueError):
            continue

    return out


def _probe_artifact_url(url: str, *, profile: Dict[str, Any]) -> Dict[str, Any]:
    """Range probe: acepta ZIP (PK) o GPKG (SQLite), rechaza HTML."""
    from inegi_watcher.download import format_bytes

    timeout = min(90, int(profile.get("timeout_seconds") or 60) + 30)
    ua = str(profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0")
    # Pedir unos bytes para magic (Range 0-15)
    req = Request(
        url,
        headers={"User-Agent": ua, "Range": "bytes=0-15"},
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            chunk = resp.read(16) or b""
            status = getattr(resp, "status", None) or 200
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "url": url,
            "error": "PROBE_ERROR",
            "message": str(exc)[:400],
        }

    length = None
    cr = headers.get("content-range") or ""
    if "/" in cr:
        try:
            length = int(cr.split("/")[-1])
        except ValueError:
            length = None
    if length is None and headers.get("content-length"):
        try:
            length = int(headers["content-length"])
        except ValueError:
            length = None

    ct = (headers.get("content-type") or "").lower()
    is_zip = chunk.startswith(b"PK")
    is_gpkg = chunk.startswith(b"SQLite format 3") or url.lower().endswith(".gpkg")
    looks_html = b"<html" in chunk.lower() or b"<!doctype" in chunk.lower() or "html" in ct

    if looks_html or (not is_zip and not is_gpkg and "octet-stream" not in ct and "zip" not in ct):
        # octet-stream sin magic legible: si hay tamaño grande, aceptar con cautela
        if not (length and length > 1024 * 1024 and "octet-stream" in ct):
            return {
                "ok": False,
                "url": url,
                "http_status": status,
                "content_type": ct,
                "content_length": length,
                "error": "NOT_ZIP_OR_GPKG",
                "message": (
                    f"Respuesta no es ZIP/GPKG usable (type={ct or '?'}, "
                    f"size={format_bytes(length)}, magic={chunk[:4]!r})."
                ),
            }

    kind = "gpkg" if is_gpkg and not is_zip else "zip"
    return {
        "ok": True,
        "url": url,
        "http_status": status,
        "content_type": ct,
        "content_length": length,
        "content_length_human": format_bytes(length) if length else None,
        "format": kind,
        "probed_via": "range",
        "message": f"Probe OK ({kind}) · {format_bytes(length) if length else '?'}",
    }


def download_rnc_via_generic(
    *,
    upc: Optional[str] = None,
    dry_run: bool = False,
    force: bool = False,
    background: bool = True,
) -> Dict[str, Any]:
    """
    Resuelve URL INEGI del latest (…/caminos/{ed}/{upc}_gpk.zip),
    probe y descarga a staging/rnc/ con progreso (poll GET /download).
    """
    sid = get_source_id()
    profile = load_profile()
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    chosen_upc = (upc or str(latest.get("upc") or "")).strip() or None
    candidates = resolve_rnc_url_candidates(profile, upc=chosen_upc)
    if not candidates:
        return {
            "ok": False,
            "status": "probe_failed",
            "message": (
                "Sin URL candidata RNC. Ejecute dry-run (UPC latest) o suba el *_gpk.zip de INEGI."
            ),
            "ran_at": _utc_now_iso(),
        }

    tried: list = []
    best: Optional[Dict[str, Any]] = None
    for url in candidates:
        probe = _probe_artifact_url(url, profile=profile)
        tried.append({"url": url, "ok": bool(probe.get("ok")), "message": probe.get("message")})
        if probe.get("ok"):
            best = probe
            break

    if not best:
        return {
            "ok": False,
            "status": "probe_failed",
            "message": (
                "Ninguna URL INEGI RNC respondió ZIP/GPKG. "
                "Esperado: …/caminos/{edición}/{upc}_gpk.zip (ficha biblioteca). "
                "Confirme dry-run (UPC) o suba el archivo de la ficha."
            ),
            "artifact": {
                "url": candidates[0],
                "upc": chosen_upc,
                "url_candidates_tried": tried,
            },
            "ran_at": _utc_now_iso(),
        }

    url = str(best["url"])
    total = best.get("content_length")
    if dry_run:
        return {
            "ok": True,
            "status": "probe_ok",
            "message": best.get("message") or "Probe OK",
            "artifact": {
                "url": url,
                "upc": chosen_upc,
                "bytes": total,
                "bytes_human": best.get("content_length_human"),
                "format": best.get("format"),
                "probe": best,
                "url_candidates_tried": tried,
            },
            "progress": read_progress(),
            "ran_at": _utc_now_iso(),
        }

    def _job() -> Dict[str, Any]:
        return _download_url_to_staging(
            url,
            profile=load_profile(),
            force=force,
            upc=chosen_upc,
            bytes_total=int(total) if total else None,
        )

    if not background:
        return _job()

    def _worker() -> None:
        with source_context(sid):
            try:
                _job()
            except Exception as exc:  # noqa: BLE001
                write_progress(
                    {
                        "status": "error",
                        "phase": "error",
                        "progress": 100,
                        "percent": 100,
                        "label": f"RNC download falló: {exc}"[:400],
                        "error": str(exc)[:800],
                        "message": f"Error de descarga RNC: {exc}"[:400],
                        "source_id": sid,
                        "url": url,
                        "upc": chosen_upc,
                    }
                )

    write_progress(
        {
            "status": "downloading",
            "phase": "download",
            "progress": 1,
            "percent": 0,
            "label": "Descarga RNC iniciada…",
            "message": "Descargando RNC (INEGI)…",
            "bytes_done": 0,
            "bytes_total": total,
            "bytes_done_human": format_bytes(0),
            "bytes_total_human": format_bytes(total) if total else None,
            "url": url,
            "upc": chosen_upc,
            "source_id": sid,
        }
    )
    from inegi_watcher.context import context_thread

    t = context_thread(
        _worker, name=f"inegi-watcher-rnc-{sid}", daemon=True
    )
    t.start()
    return {
        "ok": True,
        "status": "download_started",
        "message": (
            f"Descarga RNC iniciada (~{best.get('content_length_human') or '?'}). "
            "Progreso en este panel."
        ),
        "async": True,
        "source_id": sid,
        "artifact": {
            "url": url,
            "upc": chosen_upc,
            "bytes": total,
            "bytes_human": best.get("content_length_human"),
        },
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }


def _download_url_to_staging(
    url: str,
    *,
    profile: Dict[str, Any],
    force: bool = False,
    upc: Optional[str] = None,
    bytes_total: Optional[int] = None,
) -> Dict[str, Any]:
    sid = get_source_id()
    terr = require_territory(profile)
    out_dir = rnc_staging_dir(profile)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = url.rstrip("/").split("/")[-1] or "rnc_gpk.zip"
    name = re.sub(r"[^a-zA-Z0-9._-]+", "_", name)
    if not name.lower().endswith((".gpkg", ".zip")):
        name += ".zip"
    dest = out_dir / name
    if dest.is_file() and not force:
        size = dest.stat().st_size
        profile["last_download"] = {
            "status": "already_present",
            "path": str(dest),
            "upc": upc or f"rnc-{size}",
            "bytes": size,
            "url": url,
            "finished_at": _utc_now_iso(),
            "source_id": sid,
            "format": dest.suffix.lower().lstrip("."),
            "cve_ent": terr["cve_ent"],
        }
        save_profile(profile, source_id=sid)
        write_progress(
            {
                "status": "already_present",
                "upc": upc,
                "url": url,
                "path": str(dest),
                "bytes_done": size,
                "bytes_total": size,
                "bytes_done_human": format_bytes(size),
                "bytes_total_human": format_bytes(size),
                "percent": 100,
                "message": f"Ya en staging: {dest.name}",
                "source_id": sid,
            }
        )
        return {
            "ok": True,
            "status": "already_present",
            "message": f"Ya en staging: {dest.name}",
            "artifact": {
                "path": str(dest),
                "bytes": size,
                "bytes_human": format_bytes(size),
                "url": url,
                "upc": upc,
            },
            "progress": read_progress(),
            "ran_at": _utc_now_iso(),
        }

    timeout = int(profile.get("download_timeout_seconds") or 14400)
    req = Request(
        url,
        headers={"User-Agent": str(profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0")},
    )
    tmp = dest.with_suffix(dest.suffix + ".partial")
    total = bytes_total
    bytes_written = 0
    write_progress(
        {
            "status": "downloading",
            "upc": upc,
            "cve_ent": terr["cve_ent"],
            "slug": terr["slug"],
            "url": url,
            "path": str(dest),
            "bytes_done": 0,
            "bytes_total": total,
            "bytes_done_human": format_bytes(0),
            "bytes_total_human": format_bytes(total) if total else None,
            "percent": 0,
            "message": "Descargando RNC (INEGI)…",
            "source_id": sid,
        }
    )
    try:
        with urlopen(req, timeout=timeout) as resp, tmp.open("wb") as fh:
            if not total:
                try:
                    hdr_len = resp.headers.get("Content-Length")
                    if hdr_len and str(hdr_len).isdigit():
                        total = int(hdr_len)
                except Exception:  # noqa: BLE001
                    total = None
            last_write = 0
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                bytes_written += len(chunk)
                if bytes_written - last_write >= 1024 * 1024 or not total:
                    last_write = bytes_written
                    pct = (
                        int(min(99, (bytes_written * 100) / total))
                        if total
                        else None
                    )
                    write_progress(
                        {
                            "status": "downloading",
                            "upc": upc,
                            "cve_ent": terr["cve_ent"],
                            "slug": terr["slug"],
                            "url": url,
                            "path": str(dest),
                            "bytes_done": bytes_written,
                            "bytes_total": total,
                            "bytes_done_human": format_bytes(bytes_written),
                            "bytes_total_human": format_bytes(total) if total else None,
                            "percent": pct,
                            "message": "Descargando RNC (INEGI)…",
                            "source_id": sid,
                        }
                    )
        tmp.replace(dest)
    except Exception as exc:  # noqa: BLE001
        if tmp.is_file():
            try:
                tmp.unlink()
            except OSError:
                pass
        write_progress(
            {
                "status": "error",
                "upc": upc,
                "url": url,
                "bytes_done": bytes_written,
                "bytes_total": total,
                "error": str(exc)[:800],
                "message": f"Error de descarga RNC: {exc}"[:400],
                "source_id": sid,
            }
        )
        return {
            "ok": False,
            "status": "download_failed",
            "message": str(exc)[:500],
            "progress": read_progress(),
            "ran_at": _utc_now_iso(),
        }

    size = dest.stat().st_size
    profile["last_download"] = {
        "status": "downloaded",
        "path": str(dest),
        "upc": upc or f"rnc-{size}",
        "bytes": size,
        "url": url,
        "finished_at": _utc_now_iso(),
        "source_id": sid,
        "format": dest.suffix.lower().lstrip("."),
        "cve_ent": terr["cve_ent"],
    }
    save_profile(profile, source_id=sid)
    write_progress(
        {
            "status": "done",
            "upc": upc,
            "cve_ent": terr["cve_ent"],
            "slug": terr["slug"],
            "url": url,
            "path": str(dest),
            "bytes_done": size,
            "bytes_total": size if not total else total,
            "bytes_done_human": format_bytes(size),
            "bytes_total_human": format_bytes(total or size),
            "percent": 100,
            "message": f"RNC guardado ({format_bytes(size)}).",
            "source_id": sid,
        }
    )
    return {
        "ok": True,
        "status": "downloaded",
        "message": f"Descargado {dest.name} ({format_bytes(size)})",
        "artifact": {
            "path": str(dest),
            "bytes": size,
            "bytes_human": format_bytes(size),
            "url": url,
            "upc": profile["last_download"]["upc"],
        },
        "progress": read_progress(),
        "ran_at": _utc_now_iso(),
    }
