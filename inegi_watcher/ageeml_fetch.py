"""Fetch AGEEML: cortes de novedad + localidades (GAIA / export / staging manual)."""

from __future__ import annotations

import csv
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.context import get_source_id
from inegi_watcher.download import staging_root
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.territory import require_territory


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ua(profile: Dict[str, Any]) -> str:
    return str(
        profile.get("user_agent")
        or "GroSIG-INEGI-Watcher/1.0 (+admin; ageeml)"
    )


def _timeout(profile: Dict[str, Any]) -> int:
    try:
        return max(10, min(300, int(profile.get("timeout_seconds") or 60)))
    except (TypeError, ValueError):
        return 60


def _http_get_json(url: str, *, ua: str, timeout: int) -> Tuple[Any, int]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": ua,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "es-MX,es;q=0.9",
            "Referer": "https://www.inegi.org.mx/app/ageeml/",
            "Origin": "https://www.inegi.org.mx",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = {"_raw": raw[:4000]}
        return data, int(resp.status)


def _pad(val: Any, width: int) -> str:
    s = re.sub(r"\D", "", str(val or ""))
    if not s:
        return ""
    return s.zfill(width)[-width:]


def normalize_ambito(raw: Any) -> str:
    t = str(raw or "").strip().upper()
    if t in ("U", "URBANO", "URBANA"):
        return "U"
    if t in ("R", "RURAL"):
        return "R"
    if t.startswith("U"):
        return "U"
    if t.startswith("R"):
        return "R"
    return t[:1] if t else ""


def tabular_staging_dir(profile: Optional[Dict[str, Any]] = None) -> Path:
    profile = profile or load_profile()
    terr = require_territory(profile)
    root = staging_root() / "ageeml" / f"{terr['cve_ent']}_{terr['slug']}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def latest_tabular_path(profile: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    """Último CSV/DBF en staging AGEEML o last_download.path."""
    profile = profile or load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    hint = ld.get("path")
    if hint:
        p = Path(str(hint))
        if p.is_file():
            return p
    d = tabular_staging_dir(profile)
    cands = sorted(
        list(d.glob("*.csv")) + list(d.glob("*.dbf")) + list(d.glob("*.CSV")) + list(d.glob("*.DBF")),
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    )
    return cands[0] if cands else None


def fetch_corte_meta(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Obtiene el corte más reciente de ObtenerFecCorLoc.
    Respuesta típica: lista de {nombre: '01/07/2025', valor: conteo} ordenada.
    """
    profile = profile or load_profile()
    url = str(profile.get("ageeml_fec_cor_url") or "").strip()
    ua = _ua(profile)
    timeout = _timeout(profile)
    if not url:
        return {
            "ok": False,
            "error": "NO_CORTE_URL",
            "message": "ageeml_fec_cor_url vacío",
        }
    try:
        data, status = _http_get_json(url, ua=ua, timeout=timeout)
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "error": f"HTTP_{exc.code}",
            "message": str(exc.reason or exc),
            "http_status": int(exc.code),
            "fetch_url": url,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": "FETCH_FAILED",
            "message": str(exc),
            "fetch_url": url,
        }

    rows: List[Dict[str, Any]] = []
    if isinstance(data, list):
        rows = [r for r in data if isinstance(r, dict)]
    elif isinstance(data, dict):
        for key in ("datos", "data", "result", "items"):
            if isinstance(data.get(key), list):
                rows = [r for r in data[key] if isinstance(r, dict)]
                break

    if not rows:
        return {
            "ok": False,
            "error": "NO_ITEMS",
            "message": "ObtenerFecCorLoc sin filas de corte",
            "fetch_url": url,
            "http_status": status,
            "raw_preview": str(data)[:500],
        }

    # Preferir el primero (API suele devolver más reciente primero); si no, max por fecha
    def _parse_ddmmyyyy(name: str) -> Tuple[int, int, int]:
        m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", str(name or "").strip())
        if not m:
            return (0, 0, 0)
        return (int(m.group(3)), int(m.group(2)), int(m.group(1)))

    rows_sorted = sorted(
        rows,
        key=lambda r: _parse_ddmmyyyy(str(r.get("nombre") or r.get("fecha") or "")),
        reverse=True,
    )
    top = rows_sorted[0]
    corte = str(top.get("nombre") or top.get("fecha") or "").strip()
    published = None
    pub_url = str(profile.get("ageeml_fec_pub_url") or "").strip()
    if pub_url and corte:
        try:
            q = urllib.parse.urlencode({"fechcorinf": corte})
            pdata, _ = _http_get_json(f"{pub_url}?{q}", ua=ua, timeout=timeout)
            if isinstance(pdata, list) and pdata:
                published = str(
                    (pdata[0] or {}).get("nombre")
                    or (pdata[0] or {}).get("fecha")
                    or ""
                ).strip() or None
            elif isinstance(pdata, dict):
                published = str(
                    pdata.get("nombre") or pdata.get("fecha") or ""
                ).strip() or None
        except Exception:  # noqa: BLE001
            published = None

    title = f"Catálogo AGEEML localidades (corte {corte})"
    return {
        "ok": True,
        "fetch_url": url,
        "http_status": status,
        "corte": corte,
        "published": published,
        "edition": corte,
        "title": title,
        "upc": None,
        "national_count": top.get("valor"),
        "cuts_count": len(rows),
        "message": f"Corte AGEEML más reciente: {corte}"
        + (f" · publicación {published}" if published else ""),
    }


def run_ageeml_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    """Dry-run de novedad por fecha de corte (no UPC)."""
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

    meta = fetch_corte_meta(profile)
    ran_at = _utc_now_iso()
    known = profile.get("last_known") if isinstance(profile.get("last_known"), dict) else {}
    known_corte = str(
        known.get("corte") or known.get("edition") or known.get("upc") or ""
    ).strip()
    latest = None
    if meta.get("ok"):
        latest = {
            "upc": None,
            "edition": meta.get("corte"),
            "title": meta.get("title"),
            "corte": meta.get("corte"),
            "published": meta.get("published"),
            "ficha_url": profile.get("catalog_url"),
        }
    is_new = bool(
        latest
        and latest.get("corte")
        and str(latest.get("corte")) != known_corte
    )
    if not known_corte and latest and latest.get("corte"):
        is_new = True

    status = "ok"
    if not meta.get("ok"):
        status = "error"
    elif is_new:
        status = "new_edition"

    if accept_latest and latest and latest.get("corte"):
        profile["last_known"] = {
            "title": latest.get("title"),
            "edition": latest.get("corte"),
            "upc": None,
            "corte": latest.get("corte"),
            "published": latest.get("published"),
        }
        is_new = False
        status = "ok" if meta.get("ok") else status

    last_run = {
        "ran_at": ran_at,
        "ok": bool(meta.get("ok")),
        "status": status,
        "message": meta.get("message"),
        "error": meta.get("error"),
        "hint": meta.get("hint"),
        "fetch_url": meta.get("fetch_url"),
        "http_status": meta.get("http_status"),
        "items_count": 1 if latest else 0,
        "items_preview": [latest] if latest else [],
        "latest": latest,
        "is_new": is_new,
        "accepted_latest": bool(accept_latest and latest),
        "pipeline_kind": "ageeml",
    }
    profile["last_run"] = last_run
    save_profile(profile, source_id=sid)

    return {
        "ok": bool(meta.get("ok")),
        "source_id": sid,
        "skipped": False,
        "status": status,
        "message": last_run.get("message"),
        "error": last_run.get("error"),
        "ran_at": ran_at,
        "fetch_url": meta.get("fetch_url"),
        "items": [latest] if latest else [],
        "items_count": 1 if latest else 0,
        "comparison": {
            "latest": latest,
            "last_known": profile.get("last_known"),
            "is_new": is_new,
            "new_upc": latest.get("corte") if is_new else None,
            "latest_rules": {"mode": "ageeml_corte"},
        },
        "last_known": profile.get("last_known"),
    }


def _gaia_municipios(cve_ent: str, *, base: str, ua: str, timeout: int) -> List[str]:
    url = f"{base.rstrip('/')}/mgem/{cve_ent}"
    data, _ = _http_get_json(url, ua=ua, timeout=timeout)
    rows = []
    if isinstance(data, dict) and isinstance(data.get("datos"), list):
        rows = data["datos"]
    elif isinstance(data, list):
        rows = data
    muns: List[str] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        mun = _pad(r.get("cve_mun") or r.get("cvegeo") or "", 3)
        if len(str(r.get("cvegeo") or "")) >= 5:
            mun = _pad(str(r.get("cvegeo"))[-3:], 3)
        if mun:
            muns.append(mun)
    return sorted(set(muns))


def _gaia_localidades_mun(
    cve_ent: str, cve_mun: str, *, base: str, ua: str, timeout: int
) -> List[Dict[str, Any]]:
    url = f"{base.rstrip('/')}/localidades/{cve_ent}/{cve_mun}"
    data, _ = _http_get_json(url, ua=ua, timeout=timeout)
    if isinstance(data, dict) and isinstance(data.get("datos"), list):
        return [r for r in data["datos"] if isinstance(r, dict)]
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    return []


def fetch_localidades_gaia(profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Descarga localidades del estado vía GAIA wscatgeo y escribe CSV UTF-8."""
    profile = profile or load_profile()
    terr = require_territory(profile)
    cve_ent = terr["cve_ent"]
    base = str(profile.get("gaia_base_url") or "https://gaia.inegi.org.mx/wscatgeo/v2")
    ua = _ua(profile)
    timeout = _timeout(profile)

    try:
        muns = _gaia_municipios(cve_ent, base=base, ua=ua, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "gaia_mun_failed",
            "message": f"No se pudieron listar municipios GAIA: {exc}",
        }
    if not muns:
        return {
            "ok": False,
            "status": "gaia_mun_empty",
            "message": f"GAIA no devolvió municipios para cve_ent={cve_ent}",
        }

    rows: List[Dict[str, Any]] = []
    errors: List[str] = []
    for mun in muns:
        try:
            chunk = _gaia_localidades_mun(
                cve_ent, mun, base=base, ua=ua, timeout=timeout
            )
            rows.extend(chunk)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{mun}:{exc}")

    if not rows:
        return {
            "ok": False,
            "status": "gaia_empty",
            "message": "GAIA no devolvió localidades",
            "errors": errors[:20],
            "municipios": len(muns),
        }

    out_dir = tabular_staging_dir(profile)
    corte = None
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    corte = (latest or {}).get("corte") or (profile.get("last_known") or {}).get("corte")
    safe_corte = re.sub(r"[^0-9A-Za-z]+", "-", str(corte or "latest"))[:32]
    out_path = out_dir / f"localidades_{cve_ent}_{safe_corte}.csv"

    fieldnames = [
        "cvegeo",
        "cve_ent",
        "cve_mun",
        "cve_loc",
        "nomgeo",
        "ambito",
        "latitud",
        "longitud",
        "altitud",
    ]
    with out_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            ent = _pad(r.get("cve_ent") or cve_ent, 2)
            mun = _pad(r.get("cve_mun"), 3)
            loc = _pad(r.get("cve_loc"), 4)
            cvegeo = str(r.get("cvegeo") or f"{ent}{mun}{loc}").strip()
            w.writerow(
                {
                    "cvegeo": cvegeo,
                    "cve_ent": ent,
                    "cve_mun": mun,
                    "cve_loc": loc,
                    "nomgeo": r.get("nomgeo") or r.get("nom_loc") or "",
                    "ambito": normalize_ambito(r.get("ambito")),
                    "latitud": r.get("latitud"),
                    "longitud": r.get("longitud"),
                    "altitud": r.get("altitud"),
                }
            )

    artifact = {
        "path": str(out_path),
        "bytes": out_path.stat().st_size,
        "format": "csv",
        "rows": len(rows),
        "cve_ent": cve_ent,
        "slug": terr["slug"],
        "corte": corte,
        "source": "gaia",
        "municipios": len(muns),
        "errors": errors[:20],
        "downloaded_at": _utc_now_iso(),
        "upc": None,
        "edition": corte,
        "title": f"AGEEML/GAIA localidades {cve_ent}",
    }
    profile["last_download"] = {**artifact, "status": "downloaded"}
    save_profile(profile)
    return {
        "ok": True,
        "status": "downloaded",
        "message": (
            f"GAIA: {len(rows)} localidades · {len(muns)} municipios → {out_path.name}"
            + (f" ({len(errors)} mun con error)" if errors else "")
        ),
        "artifact": artifact,
        "ran_at": _utc_now_iso(),
        "source_id": get_source_id(),
    }


def save_uploaded_tabular(
    *,
    filename: str,
    content: bytes,
    profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Guarda CSV/DBF subido manualmente en staging AGEEML."""
    profile = profile or load_profile()
    terr = require_territory(profile)
    name = Path(filename or "upload.csv").name
    low = name.lower()
    if not (low.endswith(".csv") or low.endswith(".dbf")):
        return {
            "ok": False,
            "status": "bad_extension",
            "message": "Solo se aceptan .csv o .dbf",
        }
    out_dir = tabular_staging_dir(profile)
    dest = out_dir / name
    dest.write_bytes(content)
    artifact = {
        "path": str(dest),
        "bytes": dest.stat().st_size,
        "format": "csv" if low.endswith(".csv") else "dbf",
        "cve_ent": terr["cve_ent"],
        "slug": terr["slug"],
        "source": "upload",
        "downloaded_at": _utc_now_iso(),
        "upc": None,
        "edition": (profile.get("last_known") or {}).get("corte"),
        "title": f"Upload AGEEML {name}",
        "status": "uploaded",
    }
    profile["last_download"] = artifact
    save_profile(profile)
    return {
        "ok": True,
        "status": "uploaded",
        "message": f"Archivo guardado: {dest.name} ({artifact['bytes']} bytes)",
        "artifact": artifact,
        "ran_at": _utc_now_iso(),
        "source_id": get_source_id(),
    }


def download_ageeml_tabular(
    *, mode: Optional[str] = None, profile: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Descarga tabular según ageeml_fetch_mode (default gaia)."""
    profile = profile or load_profile()
    mode = (mode or profile.get("ageeml_fetch_mode") or "gaia").strip().lower()
    if mode == "manual":
        existing = latest_tabular_path(profile)
        if existing:
            return {
                "ok": True,
                "status": "already_present",
                "message": f"Usando archivo en staging: {existing.name}",
                "artifact": {"path": str(existing), "source": "manual"},
                "ran_at": _utc_now_iso(),
            }
        return {
            "ok": False,
            "status": "manual_required",
            "message": (
                "Modo manual: suba un CSV UTF-8 o DBF (con lat/lon decimal) "
                "vía POST /api/admin/inegi-watcher/ageeml/upload"
            ),
        }
    # gaia (default) y cualquier otro modo no implementado caen a GAIA
    return fetch_localidades_gaia(profile)
