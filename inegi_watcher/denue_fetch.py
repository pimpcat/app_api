"""DENUE: detectar edición latest (boletín/calendario) + descarga SHP estatal."""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from inegi_watcher.context import get_source_id
from inegi_watcher.download import staging_root, write_progress
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

# Publicaciones típicas DENUE (mayo / noviembre)
_DENUE_RELEASE_MONTHS = (5, 11)
_BOLETIN_TPL = (
    "https://www.inegi.org.mx/contenidos/saladeprensa/boletines/"
    "{year}/denue/DENUE{year}_{mm:02d}.pdf"
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent")
        or "GroSIG-INEGI-Watcher/1.0 (+admin; denue)"
    )


def build_denue_state_zip_url(profile: Dict[str, Any]) -> str:
    terr = require_territory(profile)
    tpl = str(
        profile.get("state_zip_url_template")
        or "https://www.inegi.org.mx/contenidos/masiva/denue/denue_{cve_ent}_shp.zip"
    )
    return tpl.format(
        cve_ent=terr["cve_ent"],
        slug=terr["slug"],
        upc="",
    )


def denue_staging_dir(profile: Optional[Dict[str, Any]] = None) -> Path:
    profile = profile or load_profile()
    terr = require_territory(profile)
    return staging_root() / "denue" / f"{terr['cve_ent']}_{terr['slug']}"


def fingerprint_upc(
    *,
    content_length: Optional[int],
    etag: Optional[str],
    last_modified: Optional[str],
    edition: Optional[str] = None,
) -> str:
    """Identificador estable del artefacto; NO es la edición DENUE (YYYY/MM)."""
    raw = (
        f"{edition or ''}|"
        f"{content_length or ''}|"
        f"{(etag or '').strip()}|"
        f"{(last_modified or '').strip()}"
    )
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
    return f"denue@{digest}"


def parse_edition_label(raw: Optional[str]) -> Optional[str]:
    s = str(raw or "").strip()
    if not s:
        return None
    m = re.search(r"(20\d{2})\s*[/.-]\s*(1[0-2]|0?[1-9])(?!\d)", s)
    if m:
        return f"{m.group(1)}/{int(m.group(2)):02d}"
    m2 = re.search(r"(?<!\d)(1[0-2]|0?[1-9])\s*[/.-]\s*(20\d{2})", s)
    if m2:
        return f"{m2.group(2)}/{int(m2.group(1)):02d}"
    return None


def is_denue_release_edition(edition: Optional[str]) -> bool:
    """DENUE solo publica en mayo (05) y noviembre (11)."""
    ed = parse_edition_label(edition)
    if not ed:
        return False
    try:
        return int(ed.split("/")[1]) in _DENUE_RELEASE_MONTHS
    except (ValueError, IndexError):
        return False


def edition_from_hint(profile: Dict[str, Any]) -> Optional[str]:
    """
    Hint de operador. Ignora meses que no son 05/11 (p. ej. 2026/01 del CDN
    Last-Modified), que contaminaban la latest y dejaban el listado sin marca.
    """
    ed = parse_edition_label(profile.get("denue_edition_hint"))
    if not ed:
        return None
    if not is_denue_release_edition(ed):
        logger.warning(
            "denue_edition_hint=%s ignorado (DENUE solo mayo/noviembre)",
            ed,
        )
        return None
    return ed


def edition_sort_key(edition: str) -> Tuple[int, int]:
    parts = str(edition).split("/")
    try:
        return int(parts[0]), int(parts[1])
    except (ValueError, IndexError):
        return (0, 0)


def calendar_edition_candidates(
    *,
    now: Optional[datetime] = None,
    years_back: int = 4,
) -> List[str]:
    """Ediciones mayo/noviembre desde years_back hasta el mes actual (incl.)."""
    dt = now or datetime.now(timezone.utc)
    out: List[str] = []
    y0 = dt.year - max(1, int(years_back))
    for y in range(y0, dt.year + 1):
        for m in _DENUE_RELEASE_MONTHS:
            if y == dt.year and m > dt.month:
                continue
            out.append(f"{y:04d}/{m:02d}")
    return out


def _http_exists(url: str, *, profile: Dict[str, Any], timeout: int = 20) -> bool:
    headers = {
        "User-Agent": _ua(profile),
        "Accept": "*/*",
        "Referer": "https://www.inegi.org.mx/",
    }
    try:
        req = Request(url, method="HEAD", headers=headers)
        with urlopen(req, timeout=timeout) as resp:
            code = int(getattr(resp, "status", None) or resp.getcode() or 0)
            return code in (200, 206, 302, 301)
    except HTTPError as exc:
        if int(getattr(exc, "code", 0) or 0) in (301, 404):
            return False
        # Algunos hosts rechazan HEAD
        try:
            req = Request(url, method="GET", headers={**headers, "Range": "bytes=0-0"})
            with urlopen(req, timeout=timeout) as resp:
                resp.read(8)
                return True
        except Exception:
            return False
    except (URLError, TimeoutError, OSError):
        try:
            req = Request(url, method="GET", headers={**headers, "Range": "bytes=0-0"})
            with urlopen(req, timeout=timeout) as resp:
                resp.read(8)
                return True
        except Exception:
            return False


def boletin_url_for_edition(edition: str) -> str:
    y, m = edition_sort_key(edition)
    return _BOLETIN_TPL.format(year=y, mm=m)


def detect_latest_edition_via_boletin(
    profile: Dict[str, Any],
    *,
    candidates: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Sondea comunicados DENUEyyyy_mm.pdf de más reciente a más antiguo.
    La edición DENUE NO se toma del Last-Modified del ZIP (CDN engaña).
    """
    cands = list(candidates or calendar_edition_candidates())
    cands.sort(key=edition_sort_key, reverse=True)
    probed: List[Dict[str, Any]] = []
    for ed in cands[:12]:
        url = boletin_url_for_edition(ed)
        ok = _http_exists(url, profile=profile)
        probed.append({"edition": ed, "boletin_url": url, "exists": ok})
        if ok:
            return {
                "ok": True,
                "edition": ed,
                "boletin_url": url,
                "source": "boletin",
                "probed": probed,
            }
    return {
        "ok": False,
        "edition": None,
        "source": "boletin",
        "probed": probed,
        "message": "No se encontró boletín DENUE reciente",
    }


def resolve_denue_edition(profile: Dict[str, Any]) -> Dict[str, Any]:
    """
    Orden de confianza:
    1) boletín de prensa DENUEyyyy_mm.pdf (fuente real INEGI)
    2) denue_edition_hint válido (solo 05/11); puede adelantar si el PDF aún no está
    3) calendario mayo/nov (<= mes actual)
    Un hint viejo/contaminado (p. ej. 2026/01 del CDN) NUNCA gana sobre el boletín.
    """
    hint = edition_from_hint(profile)
    bol = detect_latest_edition_via_boletin(profile)

    if bol.get("ok") and bol.get("edition"):
        bol_ed = str(bol["edition"])
        # Hint solo puede adelantar (operador sabe de una edición antes del PDF)
        if hint and edition_sort_key(hint) > edition_sort_key(bol_ed):
            return {
                "ok": True,
                "edition": hint,
                "source": "hint",
                "boletin_url": boletin_url_for_edition(hint),
                "probed": bol.get("probed"),
                "message": (
                    f"Edición desde perfil (denue_edition_hint): {hint} "
                    f"(más reciente que boletín {bol_ed})"
                ),
            }
        return {
            "ok": True,
            "edition": bol_ed,
            "source": "boletin",
            "boletin_url": bol.get("boletin_url"),
            "probed": bol.get("probed"),
            "message": f"Edición desde boletín INEGI: {bol_ed}",
        }

    if hint:
        return {
            "ok": True,
            "edition": hint,
            "source": "hint",
            "boletin_url": boletin_url_for_edition(hint),
            "message": f"Edición desde perfil (denue_edition_hint): {hint}",
        }

    # Fallback calendario: última mayo/nov <= hoy
    cands = calendar_edition_candidates()
    ed = cands[-1] if cands else None
    return {
        "ok": bool(ed),
        "edition": ed,
        "source": "calendar",
        "boletin_url": boletin_url_for_edition(ed) if ed else None,
        "message": (
            f"Edición estimada por calendario DENUE (mayo/nov): {ed}"
            if ed
            else "Sin edición DENUE resoluble"
        ),
    }


def list_denue_edition_items(
    *,
    latest_edition: str,
    zip_url: str,
    fingerprint: str,
    content_length: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Lista ediciones del calendario (como en Descarga masiva) marcando la latest."""
    cands = list(reversed(calendar_edition_candidates()))
    canon = parse_edition_label(latest_edition) or str(latest_edition or "")
    # Si la "latest" no es mayo/nov (hint CDN), promover la más reciente del calendario
    if canon not in cands:
        if cands and (
            not is_denue_release_edition(canon)
            or edition_sort_key(canon) < edition_sort_key(cands[0])
        ):
            canon = cands[0]
        elif canon and is_denue_release_edition(canon):
            cands = [canon] + [c for c in cands if c != canon]

    items: List[Dict[str, Any]] = []
    for ed in cands:
        is_latest = ed == canon
        items.append(
            {
                "upc": fingerprint if is_latest else f"denue-hist-{ed.replace('/', '')}",
                "edition": ed,
                "corte": ed,
                "title": f"DENUE {ed}"
                + (" (latest / ZIP estatal actual)" if is_latest else ""),
                "ficha_url": "https://www.inegi.org.mx/app/descarga/?ti=6",
                "state_zip_url": zip_url if is_latest else None,
                "boletin_url": boletin_url_for_edition(ed),
                "content_length": content_length if is_latest else None,
                "latest_eligible": is_latest,
                "latest_skip_reason": None if is_latest else "edición anterior",
            }
        )
    return items


def probe_denue_zip(profile: Dict[str, Any]) -> Dict[str, Any]:
    """HEAD (o GET Range) del ZIP estatal + resolución de edición DENUE real."""
    url = build_denue_state_zip_url(profile)
    timeout = int(profile.get("timeout_seconds") or 60)
    headers = {
        "User-Agent": _ua(profile),
        "Accept": "*/*",
        "Referer": str(
            profile.get("catalog_url")
            or "https://www.inegi.org.mx/app/descarga/?ti=6"
        ),
    }
    try:
        req = Request(url, method="HEAD", headers=headers)
        with urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
    except Exception as head_exc:  # noqa: BLE001
        try:
            h2 = dict(headers)
            h2["Range"] = "bytes=0-0"
            req = Request(url, method="GET", headers=h2)
            with urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", None) or resp.getcode()
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                resp.read(64)
        except Exception as get_exc:  # noqa: BLE001
            return {
                "ok": False,
                "url": url,
                "error": f"PROBE_FAILED:{head_exc} / {get_exc}"[:400],
                "message": "No se pudo sondear el ZIP DENUE estatal.",
                "hint": (
                    "Verifique red/INEGI o suba el ZIP manualmente "
                    "(Guerrero → última edición SHP en Descarga masiva)."
                ),
            }

    if int(status or 0) not in (200, 206):
        return {
            "ok": False,
            "url": url,
            "http_status": status,
            "message": f"HTTP {status} al sondear DENUE.",
            "hint": "La URL puede haber cambiado; revise Descarga masiva ti=6.",
        }

    cl_raw = hdrs.get("content-length") or hdrs.get("content-range")
    content_length = None
    if cl_raw and "/" in str(cl_raw):
        try:
            content_length = int(str(cl_raw).split("/")[-1])
        except ValueError:
            content_length = None
    elif cl_raw:
        try:
            content_length = int(cl_raw)
        except ValueError:
            content_length = None

    last_modified = hdrs.get("last-modified")
    etag = (hdrs.get("etag") or "").strip() or None
    # Last-Modified del CDN NO es la edición DENUE (p.ej. puede decir 2026/01
    # cuando la edición publicada es 2026/11).
    ed_meta = resolve_denue_edition(profile)
    edition = ed_meta.get("edition")
    cdn_month = None
    if last_modified:
        try:
            dt = parsedate_to_datetime(last_modified)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            cdn_month = f"{dt.year:04d}/{dt.month:02d}"
        except Exception:
            cdn_month = None

    upc = fingerprint_upc(
        content_length=content_length,
        etag=etag,
        last_modified=last_modified,
        edition=edition,
    )
    title = f"DENUE {edition}" if edition else "DENUE (ZIP estatal)"
    return {
        "ok": True,
        "url": url,
        "http_status": status,
        "content_length": content_length,
        "last_modified": last_modified,
        "cdn_last_modified_month": cdn_month,
        "etag": etag,
        "edition": edition,
        "edition_source": ed_meta.get("source"),
        "boletin_url": ed_meta.get("boletin_url"),
        "upc": upc,
        "title": title,
        "message": (
            f"DENUE estatal · edición {edition or '—'}"
            f" (vía {ed_meta.get('source')})"
            + (f" · {content_length} bytes" if content_length else "")
            + (
                f" · CDN Last-Modified≈{cdn_month} (no usar como edición)"
                if cdn_month and cdn_month != edition
                else ""
            )
        ),
    }


def run_denue_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    """Dry-run: edición DENUE (boletín/hint) + fingerprint del ZIP estatal."""
    sid = get_source_id()
    profile = load_profile(sid)
    if not profile.get("enabled") and not force:
        ran_at = _utc_now_iso()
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

    # Limpiar hint contaminado (p. ej. 2026/01 del Last-Modified CDN)
    raw_hint = parse_edition_label(profile.get("denue_edition_hint"))
    if raw_hint and not is_denue_release_edition(raw_hint):
        profile["denue_edition_hint"] = None

    probe = probe_denue_zip(profile)
    ran_at = _utc_now_iso()
    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    known_upc = str(known.get("upc") or "").strip()
    known_ed = parse_edition_label(
        known.get("edition") or known.get("corte")
    ) or ""

    latest = None
    items: List[Dict[str, Any]] = []
    if probe.get("ok") and probe.get("edition"):
        edition = str(probe.get("edition"))
        # Alinear fingerprint/title con la edición canónica del listado
        items = list_denue_edition_items(
            latest_edition=edition,
            zip_url=str(probe.get("url") or ""),
            fingerprint=str(probe.get("upc") or ""),
            content_length=probe.get("content_length"),
        )
        canon_item = next((it for it in items if it.get("latest_eligible")), None)
        if canon_item and canon_item.get("edition") and canon_item["edition"] != edition:
            edition = str(canon_item["edition"])
            probe = dict(probe)
            probe["edition"] = edition
            probe["title"] = f"DENUE {edition}"
            probe["boletin_url"] = boletin_url_for_edition(edition)
            # Recalcular upc con edición canónica
            probe["upc"] = fingerprint_upc(
                content_length=probe.get("content_length"),
                etag=probe.get("etag"),
                last_modified=probe.get("last_modified"),
                edition=edition,
            )
            items = list_denue_edition_items(
                latest_edition=edition,
                zip_url=str(probe.get("url") or ""),
                fingerprint=str(probe.get("upc") or ""),
                content_length=probe.get("content_length"),
            )
        latest = {
            "upc": probe.get("upc"),
            "edition": edition,
            "corte": edition,
            "title": probe.get("title") or f"DENUE {edition}",
            "ficha_url": profile.get("catalog_url"),
            "state_zip_url": probe.get("url"),
            "boletin_url": probe.get("boletin_url"),
            "content_length": probe.get("content_length"),
            "last_modified": probe.get("last_modified"),
            "cdn_last_modified_month": probe.get("cdn_last_modified_month"),
            "edition_source": probe.get("edition_source"),
            "etag": probe.get("etag"),
            "latest_eligible": True,
        }

    # Novedad: primero por edición DENUE; el fingerprint detecta reemisión del ZIP
    is_new = False
    if latest and latest.get("edition"):
        if known_ed:
            is_new = str(latest["edition"]) != known_ed
            if not is_new and known_upc and latest.get("upc"):
                is_new = str(latest["upc"]) != known_upc
        else:
            is_new = True

    status = "ok"
    if not probe.get("ok"):
        status = "error"
    elif is_new:
        status = "new_edition"

    if accept_latest and latest and latest.get("edition"):
        profile["last_known"] = {
            "title": latest.get("title"),
            "edition": latest.get("edition"),
            "corte": latest.get("edition"),
            "upc": latest.get("upc"),
            "content_length": latest.get("content_length"),
            "last_modified": latest.get("last_modified"),
            "edition_source": latest.get("edition_source"),
        }
        # Persistir hint para no volver a confundir con CDN
        profile["denue_edition_hint"] = latest.get("edition")
        is_new = False
        status = "ok" if probe.get("ok") else status

    last_run = {
        "ran_at": ran_at,
        "ok": bool(probe.get("ok")),
        "status": status,
        "message": probe.get("message"),
        "error": probe.get("error"),
        "hint": probe.get("hint"),
        "fetch_url": probe.get("url"),
        "http_status": probe.get("http_status"),
        "items_count": len(items),
        "items_preview": items[:12],
        "latest": latest,
        "is_new": is_new,
        "accepted_latest": bool(accept_latest and latest),
        "pipeline_kind": "denue",
        "edition_source": probe.get("edition_source"),
    }
    profile["last_run"] = last_run
    save_profile(profile, source_id=sid)

    return {
        "ok": bool(probe.get("ok")),
        "source_id": sid,
        "skipped": False,
        "status": status,
        "message": last_run.get("message"),
        "error": last_run.get("error"),
        "hint": last_run.get("hint"),
        "ran_at": ran_at,
        "fetch_url": probe.get("url"),
        "items": items,
        "items_count": len(items),
        "comparison": {
            "latest": latest,
            "last_known": profile.get("last_known"),
            "is_new": is_new,
            "new_upc": latest.get("edition") if is_new else None,
            "latest_rules": {
                "mode": "denue_edition_boletin",
                "edition_source": probe.get("edition_source"),
                "note": (
                    "La edición DENUE viene del boletín/hint; "
                    "Last-Modified del ZIP es solo metadata CDN."
                ),
            },
        },
    }


def latest_denue_zip_path(profile: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    profile = profile or load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    path_hint = ld.get("path")
    if path_hint and Path(str(path_hint)).is_file():
        return Path(str(path_hint))
    d = denue_staging_dir(profile)
    if not d.is_dir():
        return None
    zips = sorted(d.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    return zips[0] if zips else None


def download_denue_zip(
    *,
    profile: Optional[Dict[str, Any]] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Descarga denue_{cve_ent}_shp.zip a staging."""
    profile = profile or load_profile()
    sid = get_source_id()
    terr = require_territory(profile)
    probe = probe_denue_zip(profile)
    if not probe.get("ok"):
        return {
            "ok": False,
            "status": "probe_failed",
            "message": probe.get("message") or "Probe DENUE falló",
            "error": probe.get("error"),
            "hint": probe.get("hint"),
            "ran_at": _utc_now_iso(),
        }

    upc = str(probe.get("upc") or "denue")
    out_dir = denue_staging_dir(profile)
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{terr['cve_ent']}_{terr['slug']}_denue_shp.zip"

    if dest.is_file() and dest.stat().st_size > 0 and not force:
        expected = probe.get("content_length")
        if expected and int(dest.stat().st_size) == int(expected):
            artifact = {
                "path": str(dest),
                "bytes": dest.stat().st_size,
                "upc": upc,
                "url": probe.get("url"),
                "edition": probe.get("edition"),
            }
            profile["last_download"] = {
                "status": "already_present",
                "path": str(dest),
                "upc": upc,
                "edition": probe.get("edition"),
                "bytes": dest.stat().st_size,
                "url": probe.get("url"),
                "finished_at": _utc_now_iso(),
                "source_id": sid,
            }
            save_profile(profile, source_id=sid)
            return {
                "ok": True,
                "status": "already_present",
                "message": "ZIP DENUE ya en staging (mismo tamaño).",
                "artifact": artifact,
                "ran_at": _utc_now_iso(),
            }

    url = str(probe.get("url"))
    timeout = int(profile.get("download_timeout_seconds") or 7200)
    write_progress(
        {
            "status": "downloading",
            "phase": "download",
            "label": f"Descargando DENUE {terr['cve_ent']}…",
            "progress": 5,
            "bytes_done": 0,
            "bytes_total": probe.get("content_length"),
            "url": url,
            "source_id": sid,
        }
    )
    try:
        req = Request(
            url,
            headers={
                "User-Agent": _ua(profile),
                "Accept": "*/*",
                "Referer": str(profile.get("catalog_url") or ""),
            },
        )
        with urlopen(req, timeout=timeout) as resp:
            total = probe.get("content_length")
            cl = resp.headers.get("Content-Length")
            if cl:
                try:
                    total = int(cl)
                except ValueError:
                    pass
            done = 0
            tmp = dest.with_suffix(".part")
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
                            "label": f"Descargando DENUE… {done}",
                            "progress": min(95, pct),
                            "bytes_done": done,
                            "bytes_total": total,
                            "url": url,
                            "source_id": sid,
                        }
                    )
            tmp.replace(dest)
    except Exception as exc:  # noqa: BLE001
        logger.warning("download_denue_zip: %s", exc)
        write_progress(
            {
                "status": "error",
                "phase": "error",
                "progress": 100,
                "label": f"Error descarga DENUE: {exc}"[:300],
                "error": str(exc)[:500],
                "source_id": sid,
            }
        )
        return {
            "ok": False,
            "status": "download_failed",
            "message": f"Error de descarga DENUE: {exc}",
            "ran_at": _utc_now_iso(),
        }

    artifact = {
        "path": str(dest),
        "bytes": dest.stat().st_size,
        "upc": upc,
        "url": url,
        "edition": probe.get("edition"),
    }
    profile["last_download"] = {
        "status": "downloaded",
        "path": str(dest),
        "upc": upc,
        "edition": probe.get("edition"),
        "bytes": dest.stat().st_size,
        "url": url,
        "finished_at": _utc_now_iso(),
        "source_id": sid,
    }
    save_profile(profile, source_id=sid)
    write_progress(
        {
            "status": "done",
            "phase": "done",
            "progress": 100,
            "label": "DENUE descargado",
            "bytes_done": dest.stat().st_size,
            "bytes_total": dest.stat().st_size,
            "path": str(dest),
            "source_id": sid,
        }
    )
    return {
        "ok": True,
        "status": "downloaded",
        "message": f"DENUE guardado en {dest.name}",
        "artifact": artifact,
        "ran_at": _utc_now_iso(),
    }


def save_uploaded_denue_zip(
    *,
    filename: str,
    data: bytes,
    profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fallback: operador sube el ZIP SHP de Descarga masiva."""
    profile = profile or load_profile()
    sid = get_source_id()
    terr = require_territory(profile)
    if not data:
        return {"ok": False, "status": "empty", "message": "Archivo vacío"}
    out_dir = denue_staging_dir(profile)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", filename or "denue_upload.zip")
    if not safe.lower().endswith(".zip"):
        safe += ".zip"
    dest = out_dir / safe
    dest.write_bytes(data)
    upc = fingerprint_upc(
        content_length=len(data),
        etag=None,
        last_modified=_utc_now_iso(),
    )
    edition = edition_from_hint(profile)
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
    # Dejar latest usable para package/deliver
    profile.setdefault("last_run", {})
    if isinstance(profile.get("last_run"), dict):
        profile["last_run"]["latest"] = {
            "upc": upc,
            "edition": edition,
            "title": f"DENUE upload {filename}",
            "state_zip_url": None,
        }
    save_profile(profile, source_id=sid)
    return {
        "ok": True,
        "status": "uploaded",
        "message": f"ZIP DENUE subido ({len(data)} bytes)",
        "artifact": {"path": str(dest), "bytes": len(data), "upc": upc},
        "ran_at": _utc_now_iso(),
    }
