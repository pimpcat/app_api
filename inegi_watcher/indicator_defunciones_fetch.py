"""Dry-run + descarga microdatos EDR (ZIP DBF nacional) para indicador Defunciones."""

from __future__ import annotations

import base64
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.download import staging_root
from inegi_watcher.profile import load_profile, save_profile

logger = logging.getLogger(__name__)

_MESES_ES = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0 (+indicadores_defunciones)"
    )


def staging_edr_dir() -> Path:
    root = staging_root() / "edr_defunciones"
    root.mkdir(parents=True, exist_ok=True)
    return root


def edition_fingerprint(data_year: int) -> str:
    return str(int(data_year))


def parse_spanish_pub_date(text: str) -> Optional[str]:
    """'25 de septiembre de 2026' → '25/09/2026'."""
    raw = (text or "").strip()
    if not raw:
        return None
    # Ya dd/mm/yyyy
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", raw)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f"{d:02d}/{mo:02d}/{y}"
    m = re.search(
        r"(\d{1,2})\s+de\s+([A-Za-zÁÉÍÓÚáéíóúñÑ]+)\s+de\s+(\d{4})",
        raw,
        re.I,
    )
    if not m:
        return None
    day = int(m.group(1))
    mes_name = (
        m.group(2)
        .lower()
        .replace("á", "a")
        .replace("é", "e")
        .replace("í", "i")
        .replace("ó", "o")
        .replace("ú", "u")
    )
    month = _MESES_ES.get(mes_name)
    year = int(m.group(3))
    if not month or day < 1 or day > 31:
        return None
    return f"{day:02d}/{month:02d}/{year}"


def _http_get(
    url: str, *, profile: Dict[str, Any], timeout: int
) -> Tuple[bytes, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _ua(profile),
            "Accept": "application/json,text/plain,*/*",
            "Accept-Language": "es-MX,es;q=0.9",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        return data, ctype


def fetch_published_at(profile: Dict[str, Any]) -> Dict[str, Any]:
    """Banner Publicación reciente vía API calendario del programa EDR."""
    program_id = str(profile.get("edr_program_id") or profile.get("enr_program_id") or "3358").strip() or "3358"
    tpl = str(
        profile.get("edr_banner_api_url") or profile.get("enr_banner_api_url")
        or (
            "https://www.inegi.org.mx/app/api/saladeprensa/api/saladeprensa/"
            "ComObtenerCalendarioPubPorProyecto/{program_id}/0/0"
        )
    )
    url = tpl.format(program_id=program_id)
    timeout = int(profile.get("timeout_seconds") or 60)
    data, ctype = _http_get(url, profile=profile, timeout=timeout)
    text = data.decode("utf-8", "replace")
    raw_label = ""
    try:
        obj = json.loads(text)
        if isinstance(obj, list) and obj:
            raw_label = str(obj[0].get("ultimaPublicacion") or "").strip()
        elif isinstance(obj, dict):
            raw_label = str(obj.get("ultimaPublicacion") or "").strip()
    except json.JSONDecodeError:
        m = re.search(
            r"Publicaci[oó]n reciente[:\s]*([^<\n]{5,80})",
            text,
            re.I,
        )
        if m:
            raw_label = m.group(1).strip()
    published_at = parse_spanish_pub_date(raw_label) if raw_label else None
    return {
        "ok": bool(published_at or raw_label),
        "raw": raw_label or None,
        "published_at": published_at,
        "url": url,
        "content_type": ctype,
    }


def _zip_suffix_from_formato(formato: str) -> Optional[str]:
    """'_dbf.zip&33.7 MB&SIN_ESTANDAR|' → '_dbf.zip' (prefiere dbf)."""
    parts = [p for p in str(formato or "").split("|") if p.strip()]
    preferred: List[str] = []
    others: List[str] = []
    for part in parts:
        suffix = part.split("&", 1)[0].strip()
        if not suffix.lower().endswith(".zip"):
            continue
        low = suffix.lower()
        if "dbf" in low:
            preferred.append(suffix)
        else:
            others.append(suffix)
    return (preferred or others or [None])[0]


def _build_zip_url(profile: Dict[str, Any], item: Dict[str, Any]) -> Optional[str]:
    path_logico = str(item.get("pathLogico") or "").strip()
    if not path_logico:
        return None
    suffix = _zip_suffix_from_formato(str(item.get("formato") or ""))
    if not suffix:
        # fallback DBF nacional
        suffix = "_dbf.zip"
    base = str(
        profile.get("edr_contenidos_base") or profile.get("enr_contenidos_base") or "https://www.inegi.org.mx/contenidos"
    ).rstrip("/")
    if not path_logico.startswith("/"):
        path_logico = "/" + path_logico
    return f"{base}{path_logico}{suffix}"


def _year_from_item(item: Dict[str, Any]) -> Optional[int]:
    """EDR: 2025 viene sin carpeta año; rangos /datos/…_2015_2019 se omiten."""
    path = str(item.get("pathLogico") or "")
    low = path.lower()
    if "/datos/" in low or "generales_base_datos_" in low:
        return None
    years = [int(y) for y in re.findall(r"(20\d{2})", path)]
    # Un solo año de datos (no rangos 2015_2019)
    uniq = sorted(set(years))
    if len(uniq) == 1:
        return uniq[0]
    if len(uniq) > 1:
        return None
    for key in ("titulo", "anioInformacion"):
        raw = str(item.get(key) or "")
        ys = [int(y) for y in re.findall(r"(20\d{2})", raw)]
        if len(set(ys)) == 1:
            return ys[0]
    return None


def list_microdatos_editions(profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Lista años publicados (tipodocto=4 microdatos) vía descargaMasiva."""
    list_url = str(
        profile.get("edr_microdatos_list_url") or profile.get("enr_microdatos_list_url")
        or (
            "https://www.inegi.org.mx/app/api/descarga/componente/descargamasiva/lista/"
            "archivoscompaginacion"
        )
    ).strip()
    program_id = str(profile.get("edr_program_id") or profile.get("enr_program_id") or "3358").strip() or "3358"
    tipodocto = str(profile.get("edr_tipodocto_microdatos") or profile.get("enr_tipodocto_microdatos") or "4").strip() or "4"
    page_size = int(profile.get("edr_list_page_size") or profile.get("enr_list_page_size") or 80)
    timeout = int(profile.get("timeout_seconds") or 60)
    params = {
        "tema": "0",
        "subtema": "0",
        "areaGeografica": "0",
        "proyecto": "0",
        "anio": "0",
        "tipodocto": tipodocto,
        "agrupacion": base64.b64encode(b"Todas").decode("ascii"),
        "idBiinegi": program_id,
        "desde": "1",
        "hasta": str(max(10, page_size)),
        "textoBuscar": "",
        "ordenar": "orden",
        "ingles": "0",
        "datosAbiertos": "0",
        "orden": "",
    }
    url = list_url + "?" + urllib.parse.urlencode(params)
    data, _ctype = _http_get(url, profile=profile, timeout=timeout)
    text = data.decode("utf-8", "replace")
    try:
        rows = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"EDR_LIST_NOT_JSON:{exc}") from exc
    if not isinstance(rows, list):
        raise RuntimeError(f"EDR_LIST_UNEXPECTED:{type(rows).__name__}")

    out: List[Dict[str, Any]] = []
    seen: set[int] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        year = _year_from_item(row)
        if year is None or year in seen:
            continue
        zip_url = _build_zip_url(profile, row)
        if not zip_url:
            continue
        # Solo nacionales (area 0) con path microdatos
        path = str(row.get("pathLogico") or "")
        if "/microdatos/" not in path.lower():
            continue
        if "/datos/" in path.lower() or "generales_base_datos_" in path.lower():
            continue
        seen.add(year)
        out.append(
            {
                "year": year,
                "upc": str(year),
                "edition": str(year),
                "title": f"EDR {year}",
                "zip_url": zip_url,
                "path_logico": path,
                "id_archivo": row.get("idArchivo"),
                "formato": row.get("formato"),
                "ficha_url": str(
                    profile.get("edr_home_url")
                    or profile.get("enr_home_url")
                    or profile.get("catalog_url")
                    or "https://www.inegi.org.mx/programas/edr/"
                ),
                # Se ajusta abajo: solo el año máximo es latest.
                "latest_eligible": False,
                "latest_skip_reason": "no es latest",
            }
        )
    out.sort(key=lambda x: int(x["year"]), reverse=True)
    if out:
        out[0]["latest_eligible"] = True
        out[0]["latest_skip_reason"] = None
        for older in out[1:]:
            older["latest_eligible"] = False
            older["latest_skip_reason"] = "no es latest"
    return out


def select_latest_edition(items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    return items[0] if items else None


def discover_edr_state(profile: Dict[str, Any]) -> Dict[str, Any]:
    banner = fetch_published_at(profile)
    items = list_microdatos_editions(profile)
    latest = select_latest_edition(items)
    return {
        "ok": bool(latest),
        "items": items,
        "latest": latest,
        "data_year": int(latest["year"]) if latest else None,
        "published_at": banner.get("published_at"),
        "published_raw": banner.get("raw"),
        "banner": banner,
    }


def _http_get_zip(
    url: str, *, profile: Dict[str, Any], timeout: int
) -> Tuple[bytes, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _ua(profile),
            "Accept": "*/*",
            "Accept-Language": "es-MX,es;q=0.9",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if data[:2] != b"PK":
            if data[:50].lstrip().lower().startswith((b"<!doctype", b"<html")):
                raise ValueError(f"SOFT_404_HTML:{url}")
            raise ValueError(f"NOT_ZIP:{url}:ctype={ctype}")
        return data, ctype


def download_edr_latest(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    timeout = int(profile.get("download_timeout_seconds") or 1200)
    state = discover_edr_state(profile)
    latest = state.get("latest")
    if not latest:
        raise RuntimeError("EDR_NO_MICRODATOS: no hay años en listado tipodocto=4")
    year = int(latest["year"])
    url = str(latest["zip_url"])
    dest = staging_edr_dir() / f"defunciones_base_datos_{year}_dbf.zip"
    meta_path = dest.with_suffix(dest.suffix + ".meta.json")

    if dest.is_file() and not force and dest.stat().st_size > 10_000:
        meta = {
            "year": year,
            "url": url,
            "bytes": dest.stat().st_size,
            "downloaded_at": _utc_now_iso(),
            "path": str(dest),
            "published_at": state.get("published_at"),
            "status": "already_present",
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        result = {
            "ok": True,
            "status": "already_present",
            "edition": str(year),
            "data_year": year,
            "published_at": state.get("published_at"),
            "published_raw": state.get("published_raw"),
            "files": [{"year": year, "path": str(dest), "bytes": dest.stat().st_size, "url": url}],
            "ran_at": _utc_now_iso(),
        }
    else:
        data, ctype = _http_get_zip(url, profile=profile, timeout=timeout)
        dest.write_bytes(data)
        meta = {
            "year": year,
            "url": url,
            "bytes": len(data),
            "content_type": ctype,
            "downloaded_at": _utc_now_iso(),
            "path": str(dest),
            "published_at": state.get("published_at"),
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        result = {
            "ok": True,
            "status": "downloaded",
            "edition": str(year),
            "data_year": year,
            "published_at": state.get("published_at"),
            "published_raw": state.get("published_raw"),
            "files": [{"year": year, "path": str(dest), "bytes": len(data), "url": url}],
            "ran_at": _utc_now_iso(),
        }

    profile = load_profile()
    profile["last_download"] = {
        "ran_at": result["ran_at"],
        "ok": True,
        "status": result["status"],
        "edition": result["edition"],
        "data_year": year,
        "published_at": state.get("published_at"),
        "published_raw": state.get("published_raw"),
        "files": result["files"],
    }
    save_profile(profile)
    return result


def run_edr_defunciones_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    profile = load_profile()
    if not profile.get("enabled") and not force:
        return {
            "ok": True,
            "skipped": True,
            "status": "disabled",
            "message": "Watcher deshabilitado (enabled=false).",
            "ran_at": _utc_now_iso(),
            "items": [],
            "comparison": {
                "latest": None,
                "last_known": profile.get("last_known") or {},
                "is_new": False,
            },
        }

    try:
        state = discover_edr_state(profile)
    except Exception as exc:  # noqa: BLE001
        ran_at = _utc_now_iso()
        err = {
            "ran_at": ran_at,
            "ok": False,
            "status": "error",
            "message": f"EDR dry-run falló: {exc}",
            "error": str(exc),
            "items_count": 0,
            "items_preview": [],
            "latest": None,
            "is_new": False,
            "published_at": None,
        }
        profile["last_run"] = err
        save_profile(profile)
        return {
            "ok": False,
            "status": "error",
            "message": err["message"],
            "ran_at": ran_at,
            "items": [],
            "comparison": {
                "latest": None,
                "last_known": profile.get("last_known") or {},
                "is_new": False,
            },
            "published_at": None,
            "data_year": None,
        }

    items = list(state.get("items") or [])
    latest = state.get("latest")
    last_known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    known_upc = str(last_known.get("upc") or last_known.get("edition") or "").strip()
    latest_upc = str((latest or {}).get("upc") or "").strip()
    is_new = bool(latest_upc) and latest_upc != known_upc
    status = "new_edition" if is_new else ("ok" if latest else "empty")
    ran_at = _utc_now_iso()
    message = (
        f"EDR: latest={latest_upc or 'n/d'}, "
        f"pub={state.get('published_at') or state.get('published_raw') or 'n/d'}"
        + (" (nuevo vs last_known)." if is_new else " (sin cambio vs last_known).")
    )

    if accept_latest and latest:
        profile["last_known"] = {
            "title": latest.get("title"),
            "edition": latest_upc,
            "upc": latest_upc,
            "corte": latest_upc,
            "content_length": None,
            "last_modified": None,
            "published_at": state.get("published_at"),
        }
        is_new = False
        status = "ok"
        message = f"EDR accept_latest → last_known={latest_upc}."

    last_run = {
        "ran_at": ran_at,
        "ok": True,
        "status": status,
        "message": message,
        "items_count": len(items),
        "items_preview": items[:20],
        "latest": latest,
        "is_new": is_new,
        "accepted_latest": bool(accept_latest and latest),
        "published_at": state.get("published_at"),
        "published_raw": state.get("published_raw"),
        "data_year": state.get("data_year"),
    }
    profile["last_run"] = last_run
    save_profile(profile)
    return {
        "ok": True,
        "status": status,
        "message": message,
        "ran_at": ran_at,
        "items": items,
        "comparison": {
            "latest": latest,
            "last_known": profile.get("last_known") or {},
            "is_new": is_new,
        },
        "published_at": state.get("published_at"),
        "published_raw": state.get("published_raw"),
        "data_year": state.get("data_year"),
        "banner": state.get("banner"),
    }
