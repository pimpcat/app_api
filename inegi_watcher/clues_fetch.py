"""CLUES (DGIS): scrape del XLSX único + dry-run + descarga/upload."""

from __future__ import annotations

import hashlib
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.context import get_source_id
from inegi_watcher.download import staging_root
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.territory import require_territory

_XLSX_HREF_RE = re.compile(
    r"""href\s*=\s*["']([^"']*ESTABLECIMIENTO_SALUD[^"']*\.xlsx[^"']*)["']""",
    re.I,
)
_YYYYMM_RE = re.compile(r"ESTABLECIMIENTO_SALUD_(\d{6})", re.I)
_V_PARAM_RE = re.compile(r"[?&]V=([^&#]+)", re.I)
_ACTUALIZACION_RE = re.compile(
    r"Ultima\s+Actualizaci[oó]n\s*</[^>]+>\s*([^<]+)",
    re.I | re.S,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent")
        or "GroSIG-INEGI-Watcher/1.0 (+admin; clues)"
    )


def _timeout(profile: Dict[str, Any]) -> int:
    try:
        return max(10, min(300, int(profile.get("timeout_seconds") or 90)))
    except (TypeError, ValueError):
        return 90


def clues_staging_dir(profile: Optional[Dict[str, Any]] = None) -> Path:
    profile = profile or load_profile()
    terr = require_territory(profile)
    root = staging_root() / "clues" / f"{terr['cve_ent']}_{terr['slug']}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def latest_clues_xlsx_path(profile: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    profile = profile or load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    hint = ld.get("path")
    if hint:
        p = Path(str(hint))
        if p.is_file():
            return p
    d = clues_staging_dir(profile)
    cands = sorted(
        list(d.glob("*.xlsx")) + list(d.glob("*.XLSX")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return cands[0] if cands else None


def _abs_url(href: str, base: str) -> str:
    return urllib.parse.urljoin(base, href.strip())


def parse_clues_url_meta(url: str) -> Dict[str, Optional[str]]:
    """Extrae yyyymm / V= del URL del catálogo."""
    path = urllib.parse.urlparse(url).path
    m = _YYYYMM_RE.search(path or url)
    yyyymm = m.group(1) if m else None
    vm = _V_PARAM_RE.search(url or "")
    version = urllib.parse.unquote(vm.group(1)).strip() if vm else None
    edition = yyyymm or (version.replace(".", "") if version else None)
    return {
        "yyyymm": yyyymm,
        "version_param": version,
        "edition": edition,
        "corte": yyyymm or edition,
    }


def fingerprint_upc(
    *,
    url: str,
    content_length: Optional[int],
    etag: Optional[str],
    last_modified: Optional[str],
    edition: Optional[str],
) -> str:
    raw = "|".join(
        [
            str(edition or ""),
            str(content_length or ""),
            (etag or "").strip(),
            (last_modified or "").strip(),
            urllib.parse.urlparse(url).path,
            urllib.parse.urlparse(url).query,
        ]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def scrape_clues_catalog_page(profile: Dict[str, Any]) -> Dict[str, Any]:
    """Lee la ficha DGIS y localiza el href del XLSX vigente."""
    url = str(
        profile.get("catalog_fetch_url") or profile.get("catalog_url") or ""
    ).strip()
    if not url:
        return {"ok": False, "error": "NO_CATALOG_URL", "url": None, "html_bytes": 0}

    ua = _ua(profile)
    timeout = _timeout(profile)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "es-MX,es;q=0.9",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            final = str(resp.geturl() or url)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"FETCH_FAILED:{exc}"[:400],
            "url": None,
            "html_bytes": 0,
        }

    html = raw.decode("utf-8", errors="replace")
    m = _XLSX_HREF_RE.search(html)
    href = m.group(1) if m else None
    if not href:
        # fallback: cualquier URL gobi …xlsx en el HTML
        m2 = re.search(
            r"""(https?://[^"'>\s]*ESTABLECIMIENTO_SALUD[^"'>\s]*\.xlsx[^"'>\s]*)""",
            html,
            re.I,
        )
        href = m2.group(1) if m2 else None

    xlsx_url = _abs_url(href, final) if href else None
    if not xlsx_url:
        fb = str(profile.get("xlsx_url_fallback") or "").strip()
        if fb:
            xlsx_url = fb

    act = None
    am = _ACTUALIZACION_RE.search(html)
    if am:
        act = re.sub(r"\s+", " ", am.group(1)).strip()

    meta = parse_clues_url_meta(xlsx_url or "")
    return {
        "ok": bool(xlsx_url),
        "url": xlsx_url,
        "page_url": final,
        "html_bytes": len(raw),
        "ultima_actualizacion_text": act,
        **meta,
        "error": None if xlsx_url else "NO_XLSX_LINK",
    }


def probe_clues_xlsx(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Scrape página + HEAD/Range del XLSX → edition / fingerprint."""
    profile = profile or load_profile()
    scraped = scrape_clues_catalog_page(profile)
    url = scraped.get("url")
    if not url:
        return {
            "ok": False,
            "error": scraped.get("error") or "NO_URL",
            "message": "No se encontró el XLSX CLUES en la ficha DGIS.",
            "scraped": scraped,
        }

    ua = _ua(profile)
    timeout = _timeout(profile)
    hdrs: Dict[str, str] = {}
    status = 0
    try:
        req = urllib.request.Request(
            str(url),
            headers={"User-Agent": ua, "Accept": "*/*"},
            method="HEAD",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(resp.status)
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
    except Exception:
        try:
            req = urllib.request.Request(
                str(url),
                headers={
                    "User-Agent": ua,
                    "Accept": "*/*",
                    "Range": "bytes=0-0",
                },
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = int(resp.status)
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error": f"PROBE_FAILED:{exc}"[:400],
                "url": url,
                "scraped": scraped,
            }

    content_length = None
    cl_raw = hdrs.get("content-range") or hdrs.get("content-length")
    if cl_raw:
        try:
            content_length = int(str(cl_raw).split("/")[-1])
        except (TypeError, ValueError):
            content_length = None

    last_modified = hdrs.get("last-modified")
    etag = (hdrs.get("etag") or "").strip() or None
    meta = parse_clues_url_meta(str(url))
    edition = meta.get("edition") or scraped.get("edition")
    if not edition and scraped.get("ultima_actualizacion_text"):
        # p. ej. "Octubre 2026" → no YYYYMM fiable; usar texto normalizado
        edition = re.sub(
            r"\s+", "_", str(scraped["ultima_actualizacion_text"]).strip().lower()
        )[:32]

    upc = fingerprint_upc(
        url=str(url),
        content_length=content_length,
        etag=etag,
        last_modified=last_modified,
        edition=str(edition or ""),
    )
    title_bits = ["CLUES"]
    if edition:
        title_bits.append(str(edition))
    if scraped.get("ultima_actualizacion_text"):
        title_bits.append(f"({scraped['ultima_actualizacion_text']})")

    return {
        "ok": True,
        "http_status": status,
        "url": url,
        "edition": edition,
        "corte": meta.get("corte") or edition,
        "yyyymm": meta.get("yyyymm") or scraped.get("yyyymm"),
        "version_param": meta.get("version_param") or scraped.get("version_param"),
        "upc": upc,
        "title": " ".join(title_bits),
        "content_length": content_length,
        "last_modified": last_modified,
        "etag": etag,
        "ultima_actualizacion_text": scraped.get("ultima_actualizacion_text"),
        "scraped": scraped,
        "message": (
            f"CLUES {edition or '?'} · V={meta.get('version_param') or '—'}"
            + (f" · {content_length} bytes" if content_length else "")
        ),
    }


def run_clues_dry_run(
    *,
    force: bool = False,
    accept_latest: bool = False,
) -> Dict[str, Any]:
    sid = get_source_id()
    profile = load_profile(sid)
    ran_at = _utc_now_iso()

    if not profile.get("enabled") and not force:
        result = {
            "ok": True,
            "source_id": sid,
            "skipped": True,
            "status": "disabled",
            "message": "Watcher deshabilitado (enabled=false).",
            "ran_at": ran_at,
            "items": [],
            "comparison": {
                "latest": None,
                "last_known": profile.get("last_known"),
                "is_new": False,
            },
        }
        profile["last_run"] = {
            "ran_at": ran_at,
            "ok": True,
            "status": "disabled",
            "message": result["message"],
            "items_count": 0,
            "latest": None,
            "is_new": False,
        }
        save_profile(profile, source_id=sid)
        return result

    probe = probe_clues_xlsx(profile)
    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    known_ed = str(known.get("edition") or known.get("corte") or "").strip()
    known_upc = str(known.get("upc") or "").strip()
    known_v = str(known.get("version_param") or "").strip()

    latest = None
    items: List[Dict[str, Any]] = []
    if probe.get("ok"):
        latest = {
            "upc": probe.get("upc"),
            "edition": probe.get("edition"),
            "corte": probe.get("corte") or probe.get("edition"),
            "title": probe.get("title"),
            "ficha_url": profile.get("catalog_url"),
            "state_zip_url": probe.get("url"),  # reuse campo genérico = URL artifact
            "xlsx_url": probe.get("url"),
            "content_length": probe.get("content_length"),
            "last_modified": probe.get("last_modified"),
            "version_param": probe.get("version_param"),
            "yyyymm": probe.get("yyyymm"),
            "etag": probe.get("etag"),
            "latest_eligible": True,
        }
        items = [dict(latest)]

    is_new = False
    if latest and (latest.get("edition") or latest.get("upc")):
        if known_ed or known_upc or known_v:
            ed_changed = bool(latest.get("edition")) and str(latest["edition"]) != known_ed
            v_changed = bool(latest.get("version_param")) and str(
                latest["version_param"]
            ) != known_v
            upc_changed = bool(latest.get("upc")) and str(latest["upc"]) != known_upc
            is_new = ed_changed or v_changed or (not ed_changed and not v_changed and upc_changed)
        else:
            is_new = True

    status = "ok"
    if not probe.get("ok"):
        status = "error"
    elif is_new:
        status = "new_edition"

    if accept_latest and latest:
        profile["last_known"] = {
            "title": latest.get("title"),
            "edition": latest.get("edition"),
            "corte": latest.get("corte"),
            "upc": latest.get("upc"),
            "content_length": latest.get("content_length"),
            "last_modified": latest.get("last_modified"),
            "version_param": latest.get("version_param"),
        }
        is_new = False
        status = "ok" if probe.get("ok") else status

    last_run = {
        "ran_at": ran_at,
        "ok": bool(probe.get("ok")),
        "status": status,
        "message": probe.get("message") or probe.get("error"),
        "items_count": len(items),
        "latest": latest,
        "is_new": is_new,
    }
    profile["last_run"] = last_run
    save_profile(profile, source_id=sid)

    return {
        "ok": bool(probe.get("ok")),
        "source_id": sid,
        "status": status,
        "message": last_run["message"],
        "ran_at": ran_at,
        "items": items,
        "comparison": {
            "latest": latest,
            "last_known": profile.get("last_known"),
            "is_new": is_new,
        },
        "probe": probe,
    }


def download_clues_xlsx(
    *,
    force: bool = False,
    url: Optional[str] = None,
    profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Descarga el XLSX nacional a staging clues/{cve}_{slug}/."""
    profile = profile or load_profile()
    sid = get_source_id()
    terr = require_territory(profile)

    target_url = (url or "").strip()
    edition = None
    version_param = None
    upc = None
    if not target_url:
        lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
        latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
        target_url = str(
            latest.get("xlsx_url") or latest.get("state_zip_url") or ""
        ).strip()
        edition = latest.get("edition")
        version_param = latest.get("version_param")
        upc = latest.get("upc")
    if not target_url:
        probe = probe_clues_xlsx(profile)
        if not probe.get("ok"):
            return {
                "ok": False,
                "status": "no_url",
                "message": probe.get("message") or probe.get("error"),
            }
        target_url = str(probe["url"])
        edition = probe.get("edition")
        version_param = probe.get("version_param")
        upc = probe.get("upc")

    meta = parse_clues_url_meta(target_url)
    edition = edition or meta.get("edition")
    version_param = version_param or meta.get("version_param")

    out_dir = clues_staging_dir(profile)
    yyyymm = meta.get("yyyymm") or "latest"
    dest = out_dir / f"ESTABLECIMIENTO_SALUD_{yyyymm}.xlsx"

    if dest.is_file() and not force:
        return {
            "ok": True,
            "status": "already_present",
            "message": f"XLSX ya en staging: {dest.name}",
            "artifact": {
                "path": str(dest),
                "bytes": dest.stat().st_size,
                "upc": upc,
                "edition": edition,
            },
        }

    ua = _ua(profile)
    try:
        dl_timeout = max(
            60, min(7200, int(profile.get("download_timeout_seconds") or 7200))
        )
    except (TypeError, ValueError):
        dl_timeout = 7200

    req = urllib.request.Request(
        target_url,
        headers={"User-Agent": ua, "Accept": "*/*"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=dl_timeout) as resp:
            data = resp.read()
            final_url = str(resp.geturl() or target_url)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "download_failed",
            "message": f"DOWNLOAD_FAILED:{exc}"[:400],
            "url": target_url,
        }

    if len(data) < 1000:
        return {
            "ok": False,
            "status": "too_small",
            "message": f"Descarga sospechosamente pequeña ({len(data)} bytes)",
        }

    dest.write_bytes(data)
    if not upc:
        upc = fingerprint_upc(
            url=final_url,
            content_length=len(data),
            etag=None,
            last_modified=None,
            edition=str(edition or ""),
        )

    profile["last_download"] = {
        "status": "downloaded",
        "path": str(dest),
        "upc": upc,
        "edition": edition,
        "version_param": version_param,
        "bytes": len(data),
        "url": final_url,
        "finished_at": _utc_now_iso(),
        "source_id": sid,
        "cve_ent": terr["cve_ent"],
    }
    save_profile(profile, source_id=sid)
    return {
        "ok": True,
        "status": "downloaded",
        "message": f"XLSX CLUES descargado ({len(data)} bytes)",
        "artifact": {
            "path": str(dest),
            "bytes": len(data),
            "upc": upc,
            "edition": edition,
        },
        "ran_at": _utc_now_iso(),
    }


def save_uploaded_clues_xlsx(
    *,
    filename: str,
    data: bytes,
    profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    profile = profile or load_profile()
    sid = get_source_id()
    terr = require_territory(profile)
    if not data:
        return {"ok": False, "status": "empty", "message": "Archivo vacío"}
    out_dir = clues_staging_dir(profile)
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", filename or "clues_upload.xlsx")
    if not safe.lower().endswith((".xlsx", ".xls")):
        safe += ".xlsx"
    dest = out_dir / safe
    dest.write_bytes(data)
    upc = f"clues-upload-{len(data)}"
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
        "cve_ent": terr["cve_ent"],
    }
    save_profile(profile, source_id=sid)
    return {
        "ok": True,
        "status": "uploaded",
        "message": f"XLSX CLUES subido ({len(data)} bytes)",
        "artifact": {"path": str(dest), "bytes": len(data), "upc": upc},
        "ran_at": _utc_now_iso(),
    }
