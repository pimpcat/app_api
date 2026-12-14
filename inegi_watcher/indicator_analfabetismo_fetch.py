"""Dry-run + descarga CPV latest/prev: Educación entidad+EUM + alfabetismo prev."""

from __future__ import annotations

import json
import logging
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.cpv_abbr import (
    abbr_url_variants,
    cpv_url_variants,
    cve_ent_from_profile,
)
from inegi_watcher.download import staging_root
from inegi_watcher.indicator_poblacion_fetch import (
    _http_get_bytes,
    discover_cpv_years,
    select_latest_prev_census,
)
from inegi_watcher.profile import load_profile, save_profile

logger = logging.getLogger(__name__)

_XLS_HREF_RE = re.compile(
    r"""(?:href|data-url|data-href)=["']([^"']+\.xls[x]?)["']""",
    re.I,
)
_XLS_ABS_RE = re.compile(r"(https?://[^\s\"']+\.xls[x]?)", re.I)
_XLS_REL_RE = re.compile(r"(/contenidos/[^\s\"']+\.xls[x]?)", re.I)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0 (+indicadores_analfabetismo)"
    )


def staging_cpv_dir() -> Path:
    root = staging_root() / "cpv_analfabetismo"
    root.mkdir(parents=True, exist_ok=True)
    return root


def edition_fingerprint(latest_year: int, prev_year: Optional[int]) -> str:
    if prev_year:
        return f"{int(latest_year)}|{int(prev_year)}"
    return str(int(latest_year))


def educacion_eum_url(profile: Dict[str, Any], year: int) -> str:
    y = int(year)
    tpl = str(
        profile.get("cpv_educacion_xlsx_url_template")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_eum_07_educacion.xlsx"
        )
    )
    return tpl.format(year=y)


def educacion_entidad_urls(profile: Dict[str, Any], year: int) -> List[str]:
    y = int(year)
    tpl = str(
        profile.get("cpv_educacion_entidad_xlsx_url_template")
        or (
            "https://www.inegi.org.mx/contenidos/programas/ccpv/{year}/tabulados/"
            "cpv{year}_b_{abbr}_07_educacion.xlsx"
        )
    )
    out: List[str] = []
    for abbr in abbr_url_variants(profile):
        u = tpl.format(year=y, abbr=abbr, Abbr=abbr[:1].upper() + abbr[1:])
        if u not in out:
            out.append(u)
    return cpv_url_variants(out)


def _write_bytes(path: Path, data: bytes, *, meta: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.with_suffix(path.suffix + ".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _is_ole_or_xlsx(data: bytes) -> bool:
    return bool(
        data
        and (
            data[:2] == b"PK"
            or data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
            or data[:4] == b"\xd0\xcf\x11\xe0"
        )
    )


def download_educacion_eum(
    profile: Dict[str, Any], year: int, *, force: bool = False
) -> Dict[str, Any]:
    timeout = int(profile.get("download_timeout_seconds") or 1200)
    y = int(year)
    url = educacion_eum_url(profile, y)
    dest = staging_cpv_dir() / f"cpv{y}_eum_07_educacion.xlsx"
    if dest.is_file() and not force and dest.stat().st_size > 50_000:
        return {
            "ok": True,
            "status": "already_present",
            "year": y,
            "url": url,
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "kind": "educacion_eum",
        }
    data, ctype = _http_get_bytes(url, profile=profile, timeout=timeout)
    if not _is_ole_or_xlsx(data) or data[:2] != b"PK":
        return {
            "ok": False,
            "status": "bad_payload",
            "year": y,
            "url": url,
            "message": f"Respuesta no es XLSX (ctype={ctype}, bytes={len(data or b'')})",
        }
    meta = {
        "year": y,
        "url": url,
        "bytes": len(data),
        "downloaded_at": _utc_now_iso(),
        "path": str(dest),
        "kind": "educacion_eum",
    }
    _write_bytes(dest, data, meta=meta)
    return {
        "ok": True,
        "status": "downloaded",
        "year": y,
        "url": url,
        "path": str(dest),
        "bytes": len(data),
        "kind": "educacion_eum",
    }


def download_educacion_entidad(
    profile: Dict[str, Any], year: int, *, force: bool = False
) -> Dict[str, Any]:
    timeout = int(profile.get("download_timeout_seconds") or 1200)
    y = int(year)
    cve = cve_ent_from_profile(profile)
    dest = staging_cpv_dir() / f"cpv{y}_{cve}_07_educacion.xlsx"
    urls = educacion_entidad_urls(profile, y)
    if dest.is_file() and not force and dest.stat().st_size > 50_000:
        return {
            "ok": True,
            "status": "already_present",
            "year": y,
            "cve_ent": cve,
            "url": urls[0] if urls else None,
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "kind": "educacion_entidad",
        }
    last_err: Optional[str] = None
    for url in urls:
        try:
            data, ctype = _http_get_bytes(url, profile=profile, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)[:300]
            continue
        if not data or data[:2] != b"PK":
            last_err = f"bad_payload ctype={ctype} bytes={len(data or b'')}"
            continue
        meta = {
            "year": y,
            "cve_ent": cve,
            "url": url,
            "bytes": len(data),
            "downloaded_at": _utc_now_iso(),
            "path": str(dest),
            "kind": "educacion_entidad",
        }
        _write_bytes(dest, data, meta=meta)
        return {
            "ok": True,
            "status": "downloaded",
            "year": y,
            "cve_ent": cve,
            "url": url,
            "path": str(dest),
            "bytes": len(data),
            "kind": "educacion_entidad",
        }
    return {
        "ok": False,
        "status": "educacion_entidad_failed",
        "year": y,
        "cve_ent": cve,
        "urls": urls,
        "message": last_err or "No se pudo descargar Educación entidad",
    }


def _fetch_html(url: str, *, profile: Dict[str, Any], timeout: int) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _ua(profile),
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "es-MX,es;q=0.9",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
        try:
            return raw.decode(charset, errors="replace")
        except LookupError:
            return raw.decode("utf-8", errors="replace")


def _workbook_title_blob(data: bytes) -> str:
    """Texto de cabecera para validar que el libro es alfabetismo / 15+."""
    parts: List[str] = []
    try:
        if data[:2] == b"PK":
            from openpyxl import load_workbook
            from io import BytesIO

            wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
            sh = wb[wb.sheetnames[0]]
            for row in sh.iter_rows(min_row=1, max_row=10, max_col=6, values_only=True):
                for cell in row:
                    if cell:
                        parts.append(str(cell))
            wb.close()
        else:
            import xlrd

            book = xlrd.open_workbook(file_contents=data)
            sh = book.sheet_by_index(0)
            for r in range(min(10, sh.nrows)):
                for c in range(min(6, sh.ncols)):
                    v = sh.cell_value(r, c)
                    if v not in ("", None):
                        parts.append(str(v))
    except Exception as exc:  # noqa: BLE001
        logger.warning("title blob workbook: %s", exc)
    return " ".join(parts).casefold()


def _title_matches(blob: str, needles: List[str]) -> bool:
    if not blob:
        return False
    return all(n.casefold() in blob for n in needles if n)


def _prev_title_needles(profile: Dict[str, Any]) -> List[str]:
    raw = profile.get("cpv_prev_title_include") or [
        "alfabetismo",
        "entidad federativa",
        "15 años y más",
    ]
    out: List[str] = []
    for item in raw:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def discover_prev_alfabetismo_urls(
    profile: Dict[str, Any], year: int
) -> List[Dict[str, Any]]:
    """
    Busca en lo publicado (HTML CPV del año) enlaces XLS/XLSX de alfabetismo;
    añade plantillas Basico 07_04B como candidatos de respaldo.
    """
    y = int(year)
    timeout = int(profile.get("timeout_seconds") or 60)
    page = f"https://www.inegi.org.mx/programas/ccpv/{y}/"
    found: List[Dict[str, Any]] = []
    seen: set[str] = set()

    def _add(url: str, *, source: str, score: int) -> None:
        u = url.strip()
        if not u:
            return
        if u.startswith("/"):
            u = f"https://www.inegi.org.mx{u}"
        key = u.casefold()
        if key in seen:
            return
        seen.add(key)
        low = u.casefold()
        bonus = 0
        if "alfabet" in low:
            bonus += 40
        if "07_04" in low or "07-04" in low:
            bonus += 30
        if "estatal" in low:
            bonus += 20
        if "educacion" in low or "educación" in low:
            bonus += 10
        found.append({"url": u, "source": source, "score": score + bonus})

    try:
        html = _fetch_html(page, profile=profile, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        logger.warning("discover prev alfabetismo HTML %s: %s", page, exc)
        html = ""

    if html:
        links = _XLS_HREF_RE.findall(html)
        links += _XLS_ABS_RE.findall(html)
        links += _XLS_REL_RE.findall(html)
        for link in links:
            # Score por texto cercano al href
            idx = html.casefold().find(link.casefold()[:40]) if link else -1
            snippet = ""
            if idx >= 0:
                snippet = html[max(0, idx - 180) : idx + 220].casefold()
            score = 0
            if "alfabet" in snippet:
                score += 50
            if "15 año" in snippet or "15 anos" in snippet:
                score += 20
            if "entidad" in snippet:
                score += 15
            _add(link, source="html_cpv", score=score)

    templates = profile.get("cpv_prev_alfabetismo_url_templates") or []
    for tpl in templates:
        try:
            u = str(tpl).format(year=y)
        except Exception:  # noqa: BLE001
            continue
        _add(u, source="template", score=25)

    found.sort(key=lambda it: int(it.get("score") or 0), reverse=True)
    return found


def download_prev_alfabetismo(
    profile: Dict[str, Any], year: int, *, force: bool = False
) -> Dict[str, Any]:
    """Descarga prev_latest alfabetismo; valida título del libro (agnóstico)."""
    timeout = int(profile.get("download_timeout_seconds") or 1200)
    y = int(year)
    needles = _prev_title_needles(profile)
    dest_base = staging_cpv_dir() / f"cpv{y}_alfabetismo_estatal"
    # Reusar si ya hay xls/xlsx válido
    for ext in (".xls", ".xlsx"):
        cand = Path(str(dest_base) + ext)
        if cand.is_file() and not force and cand.stat().st_size > 10_000:
            blob = _workbook_title_blob(cand.read_bytes())
            if _title_matches(blob, needles):
                return {
                    "ok": True,
                    "status": "already_present",
                    "year": y,
                    "url": None,
                    "path": str(cand),
                    "bytes": cand.stat().st_size,
                    "kind": "prev_alfabetismo",
                    "title_ok": True,
                }

    candidates = discover_prev_alfabetismo_urls(profile, y)
    last_err: Optional[str] = None
    tried: List[str] = []
    for item in candidates:
        url = str(item.get("url") or "")
        if not url:
            continue
        tried.append(url)
        try:
            data, ctype = _http_get_bytes(url, profile=profile, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)[:300]
            continue
        if not _is_ole_or_xlsx(data):
            last_err = f"bad_payload ctype={ctype}"
            continue
        blob = _workbook_title_blob(data)
        if not _title_matches(blob, needles):
            last_err = f"title_mismatch:{url}"
            logger.info(
                "candidato prev alfabetismo descartado (título): %s blob=%.120s",
                url,
                blob,
            )
            continue
        ext = ".xlsx" if data[:2] == b"PK" else ".xls"
        dest = Path(str(dest_base) + ext)
        meta = {
            "year": y,
            "url": url,
            "bytes": len(data),
            "downloaded_at": _utc_now_iso(),
            "path": str(dest),
            "kind": "prev_alfabetismo",
            "discover_source": item.get("source"),
            "discover_score": item.get("score"),
            "title_needles": needles,
        }
        _write_bytes(dest, data, meta=meta)
        return {
            "ok": True,
            "status": "downloaded",
            "year": y,
            "url": url,
            "path": str(dest),
            "bytes": len(data),
            "kind": "prev_alfabetismo",
            "title_ok": True,
            "discover_source": item.get("source"),
        }

    return {
        "ok": False,
        "status": "prev_alfabetismo_failed",
        "year": y,
        "tried": tried[:12],
        "message": last_err
        or "No se halló tabulado prev con título de alfabetismo / entidad federativa",
    }


def download_cpv_analfabetismo_bundle(*, force: bool = False) -> Dict[str, Any]:
    """Descarga latest Educación (entidad+EUM) + prev alfabetismo estatal."""
    profile = load_profile()
    years = discover_cpv_years(profile)
    latest, prev = select_latest_prev_census(years)
    if not latest:
        return {"ok": False, "status": "no_years", "message": "No se descubrió año CPV."}
    y_latest = int(latest.get("year") or 0)
    if y_latest < 1990:
        return {"ok": False, "status": "bad_year", "message": f"Año CPV inválido: {y_latest}"}
    y_prev = int(prev.get("year") or 0) if prev else 0
    if y_prev < 1990:
        return {
            "ok": False,
            "status": "prev_missing",
            "message": "No hay prev_latest censal para tasa 2010 (u homólogo).",
            "latest_year": y_latest,
        }

    ent = download_educacion_entidad(profile, y_latest, force=force)
    if not ent.get("ok"):
        return {
            "ok": False,
            "status": "educacion_entidad_failed",
            "educacion_entidad": ent,
            "latest_year": y_latest,
            "prev_year": y_prev,
        }

    eum = download_educacion_eum(profile, y_latest, force=force)
    if not eum.get("ok"):
        return {
            "ok": False,
            "status": "educacion_eum_failed",
            "educacion_entidad": ent,
            "educacion_eum": eum,
            "latest_year": y_latest,
            "prev_year": y_prev,
        }

    prev_dl = download_prev_alfabetismo(profile, y_prev, force=force)
    if not prev_dl.get("ok"):
        return {
            "ok": False,
            "status": "prev_alfabetismo_failed",
            "educacion_entidad": ent,
            "educacion_eum": eum,
            "prev_alfabetismo": prev_dl,
            "latest_year": y_latest,
            "prev_year": y_prev,
        }

    fp = edition_fingerprint(y_latest, y_prev)
    result = {
        "ok": True,
        "status": "downloaded",
        "year": y_latest,
        "latest_year": y_latest,
        "prev_year": y_prev,
        "edition": fp,
        "upc": fp,
        "corte": fp,
        "cve_ent": cve_ent_from_profile(profile),
        "educacion_entidad": ent,
        "educacion_eum": eum,
        "prev_alfabetismo": prev_dl,
        "message": (
            f"CPV latest={y_latest} Educación entidad+EUM; "
            f"prev_latest={y_prev} alfabetismo estatal."
        ),
        "finished_at": _utc_now_iso(),
    }
    profile = load_profile()
    profile["last_download"] = {
        "ran_at": result["finished_at"],
        "ok": True,
        "status": result["status"],
        "edition": fp,
        "data_year": y_latest,
        "latest_year": y_latest,
        "prev_year": y_prev,
        "upc": fp,
        "cve_ent": result["cve_ent"],
        "educacion_entidad_path": ent.get("path"),
        "educacion_eum_path": eum.get("path"),
        "prev_alfabetismo_path": prev_dl.get("path"),
        "educacion_entidad_url": ent.get("url"),
        "educacion_eum_url": eum.get("url"),
        "prev_alfabetismo_url": prev_dl.get("url"),
    }
    save_profile(profile)
    return result


def run_cpv_analfabetismo_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    profile = load_profile()
    years = discover_cpv_years(profile)
    latest, prev = select_latest_prev_census(years)
    items_preview = []
    for y in years[:8]:
        items_preview.append(
            {
                "upc": str(y.get("year") or y.get("edition") or ""),
                "title": y.get("title") or f"CPV {y.get('year')}",
                "edition": str(y.get("year") or ""),
                "ficha_url": y.get("href")
                or f"https://www.inegi.org.mx/programas/ccpv/{y.get('year')}/",
                "latest_eligible": not bool(y.get("is_conteo")),
                "is_conteo": bool(y.get("is_conteo")),
            }
        )

    if not latest:
        result = {
            "ok": False,
            "status": "no_years",
            "message": "Sin años CPV descubiertos.",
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

    y_latest = int(latest.get("year") or 0)
    y_prev = int(prev.get("year") or 0) if prev else 0
    fp = edition_fingerprint(y_latest, y_prev if y_prev >= 1990 else None)
    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    known_ed = str(known.get("edition") or known.get("upc") or "").strip()
    is_new = force or (fp != known_ed)
    status = "new_edition" if is_new else "ok"
    ent_urls = educacion_entidad_urls(profile, y_latest)
    eum_url = educacion_eum_url(profile, y_latest)
    prev_cands = discover_prev_alfabetismo_urls(profile, y_prev) if y_prev >= 1990 else []

    if accept_latest and is_new:
        profile["last_known"] = {
            "title": f"CPV Analfabetismo {y_latest}|{y_prev}",
            "edition": fp,
            "upc": fp,
            "corte": fp,
            "content_length": None,
            "last_modified": None,
            "published_at": None,
        }

    result = {
        "ok": True,
        "status": status,
        "message": (
            f"Latest CPV={y_latest}; prev_latest={y_prev or 'n/d'}. "
            f"Educación entidad+EUM hoja 04; prev alfabetismo estatal."
            + (" NUEVO vs last_known." if is_new else " Ya conocido.")
        ),
        "ran_at": _utc_now_iso(),
        "items": items_preview,
        "items_count": len(years),
        "latest": {
            "upc": fp,
            "edition": fp,
            "corte": fp,
            "title": f"CPV Analfabetismo {y_latest}|{y_prev}",
            "year": y_latest,
            "latest_year": y_latest,
            "prev_year": y_prev or None,
            "educacion_entidad_url": ent_urls[0] if ent_urls else None,
            "educacion_eum_url": eum_url,
            "prev_alfabetismo_candidates": [c.get("url") for c in prev_cands[:5]],
        },
        "is_new": is_new,
        "accepted_latest": bool(accept_latest and is_new),
        "edition": fp,
        "periodo": str(y_latest),
    }
    profile["last_run"] = {
        "ran_at": result["ran_at"],
        "ok": True,
        "status": status,
        "message": result["message"],
        "items_count": len(years),
        "items_preview": items_preview,
        "latest": result["latest"],
        "is_new": is_new,
        "accepted_latest": result["accepted_latest"],
        "edition": fp,
        "periodo": str(y_latest),
    }
    save_profile(profile)
    return result


def latest_analfabetismo_paths() -> Dict[str, Optional[Path]]:
    """Rutas locales Educación entidad/EUM + prev alfabetismo."""
    profile = load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    ent = Path(str(ld.get("educacion_entidad_path") or "")) if ld.get("educacion_entidad_path") else None
    eum = Path(str(ld.get("educacion_eum_path") or "")) if ld.get("educacion_eum_path") else None
    prev = (
        Path(str(ld.get("prev_alfabetismo_path") or ""))
        if ld.get("prev_alfabetismo_path")
        else None
    )
    y = int(ld.get("latest_year") or ld.get("data_year") or 0)
    y_prev = int(ld.get("prev_year") or 0)
    cve = cve_ent_from_profile(profile)
    if (not ent or not ent.is_file()) and y >= 1990:
        cand = staging_cpv_dir() / f"cpv{y}_{cve}_07_educacion.xlsx"
        if cand.is_file():
            ent = cand
    if (not eum or not eum.is_file()) and y >= 1990:
        cand = staging_cpv_dir() / f"cpv{y}_eum_07_educacion.xlsx"
        if cand.is_file():
            eum = cand
    if (not prev or not prev.is_file()) and y_prev >= 1990:
        for ext in (".xls", ".xlsx"):
            cand = staging_cpv_dir() / f"cpv{y_prev}_alfabetismo_estatal{ext}"
            if cand.is_file():
                prev = cand
                break
    return {
        "educacion_entidad": ent if ent and ent.is_file() else None,
        "educacion_eum": eum if eum and eum.is_file() else None,
        "prev_alfabetismo": prev if prev and prev.is_file() else None,
    }
