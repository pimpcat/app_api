"""DENUE: detectar edición latest (boletín/calendario) + descarga SHP estatal."""

from __future__ import annotations

import hashlib
import logging
import re
import zipfile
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


def _zip_magic_ok(url: str, *, profile: Dict[str, Any], timeout: int = 20) -> bool:
    """La URL entrega un ZIP de verdad (algunos enlaces rotos responden HTML con 200)."""
    headers = {
        "User-Agent": _ua(profile),
        "Accept": "*/*",
        "Referer": str(profile.get("catalog_url") or "https://www.inegi.org.mx/"),
        "Range": "bytes=0-3",
    }
    try:
        req = Request(url, headers=headers)
        with urlopen(req, timeout=timeout) as resp:
            return resp.read(4) == b"PK\x03\x04"
    except Exception:  # noqa: BLE001
        return False


def denue_part_url_families(profile: Dict[str, Any]) -> List[List[str]]:
    """
    Familias de URLs de partes, en orden de preferencia.

    - ``state_zip_url_part_templates`` del perfil → una sola familia exacta.
    - Derivadas de la URL base (sin entidad fija):
      ``denue_15_shp.zip`` → ``denue_15_<n>_shp.zip`` y luego ``denue_15_shp_<n>.zip``.
    """
    tpls = profile.get("state_zip_url_part_templates") or []
    if tpls:
        terr = require_territory(profile)
        fam: List[str] = []
        for tpl in tpls:
            u = str(tpl).format(cve_ent=terr["cve_ent"], slug=terr["slug"], upc="")
            if u and u not in fam:
                fam.append(u)
        return [fam] if fam else []
    base = build_denue_state_zip_url(profile)
    try:
        max_parts = max(1, min(int(profile.get("state_zip_parts_max") or 4), 12))
    except (TypeError, ValueError):
        max_parts = 4
    families: List[List[str]] = []
    if base.lower().endswith(".zip"):
        stem = base[:-4]
        # Nombres vistos en INEGI: denue_15_1_shp.zip / denue_15_2_shp.zip
        if stem.lower().endswith("_shp"):
            prefix = stem[:-4]
            families.append([f"{prefix}_{n}_shp.zip" for n in range(1, max_parts + 1)])
        # Variante genérica: denue_15_shp_1.zip
        families.append([f"{stem}_{n}.zip" for n in range(1, max_parts + 1)])
    return families


def denue_part_url_candidates(profile: Dict[str, Any]) -> List[str]:
    """Todas las URLs candidatas de partes (aplanado de ``denue_part_url_families``)."""
    return [u for fam in denue_part_url_families(profile) for u in fam]


def resolve_denue_zip_urls(profile: Dict[str, Any]) -> List[str]:
    """
    Partes reales del ZIP estatal; si no hay, el archivo único.

    En cada familia se corta en la primera parte que falte (o que no sea un ZIP):
    las partes son consecutivas y un enlace roto con 200 no debe entrar.
    """
    base = build_denue_state_zip_url(profile)
    for family in denue_part_url_families(profile):
        found: List[str] = []
        for u in family:
            if not _http_exists(u, profile=profile):
                break
            if not _zip_magic_ok(u, profile=profile):
                break
            found.append(u)
        if found:
            return found
    return [base]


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


def _probe_one(url: str, *, headers: Dict[str, str], timeout: int) -> Dict[str, Any]:
    """HEAD (o GET Range) de una URL; devuelve metadatos o el error, sin lanzar."""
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
                "url": url,
                "ok": False,
                "error": f"PROBE_FAILED:{head_exc} / {get_exc}"[:400],
            }
    if int(status or 0) not in (200, 206):
        return {"url": url, "ok": False, "http_status": status}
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
    return {
        "url": url,
        "ok": True,
        "http_status": status,
        "content_length": content_length,
        "last_modified": hdrs.get("last-modified"),
        "etag": (hdrs.get("etag") or "").strip() or None,
    }


def probe_denue_zip(profile: Dict[str, Any]) -> Dict[str, Any]:
    """HEAD (o GET Range) del ZIP estatal (1 archivo o N partes) + edición DENUE real."""
    urls = resolve_denue_zip_urls(profile)
    timeout = int(profile.get("timeout_seconds") or 60)
    headers = {
        "User-Agent": _ua(profile),
        "Accept": "*/*",
        "Referer": str(
            profile.get("catalog_url")
            or "https://www.inegi.org.mx/app/descarga/?ti=6"
        ),
    }
    parts = [_probe_one(u, headers=headers, timeout=timeout) for u in urls]
    ok_parts = [p for p in parts if p.get("ok")]
    if not ok_parts:
        first = parts[0] if parts else {}
        return {
            "ok": False,
            "url": urls[0] if urls else "",
            "urls": urls,
            "parts": parts,
            "http_status": first.get("http_status"),
            "error": first.get("error"),
            "message": "No se pudo sondear el ZIP DENUE estatal.",
            "hint": (
                "Verifique red/INEGI o suba el ZIP manualmente "
                "(Descarga masiva → última edición SHP)."
            ),
        }

    lengths = [p.get("content_length") for p in ok_parts]
    content_length = sum(lengths) if all(x is not None for x in lengths) else None
    last_modified = next(
        (p.get("last_modified") for p in ok_parts if p.get("last_modified")), None
    )
    etag = "|".join(str(p.get("etag")) for p in ok_parts if p.get("etag")) or None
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
    n_parts = len(ok_parts)
    return {
        "ok": True,
        "url": ok_parts[0]["url"],
        "urls": [p["url"] for p in ok_parts],
        "parts": ok_parts,
        "parts_count": n_parts,
        "http_status": ok_parts[0].get("http_status"),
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
            + (f" · {n_parts} parte(s)" if n_parts > 1 else "")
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
            "state_zip_urls": probe.get("urls"),
            "parts_count": probe.get("parts_count"),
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


def latest_denue_zip_paths(profile: Optional[Dict[str, Any]] = None) -> List[Path]:
    """Todas las partes descargadas de la edición actual (1 archivo o N partes)."""
    profile = profile or load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    out = [Path(str(p)) for p in (ld.get("paths") or [])]
    if not out and ld.get("path"):
        out = [Path(str(ld["path"]))]
    out = [p for p in out if p.is_file()]
    if out:
        return out
    d = denue_staging_dir(profile)
    if not d.is_dir():
        return []
    zips = sorted(d.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    return zips[:1]


def latest_denue_zip_path(profile: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    paths = latest_denue_zip_paths(profile)
    return paths[0] if paths else None


def _denue_part_path(out_dir: Path, cve_ent: str, slug: str, n: int) -> Path:
    """La parte 1 conserva el nombre histórico (compat); las demás llevan _partN."""
    if n == 1:
        return out_dir / f"{cve_ent}_{slug}_denue_shp.zip"
    return out_dir / f"{cve_ent}_{slug}_denue_shp_part{n}.zip"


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
    urls = list(probe.get("urls") or [probe.get("url")])
    parts_meta = probe.get("parts") or [
        {"url": urls[0], "content_length": probe.get("content_length")}
    ]
    out_dir = denue_staging_dir(profile)
    out_dir.mkdir(parents=True, exist_ok=True)
    dests = [
        _denue_part_path(out_dir, terr["cve_ent"], terr["slug"], n)
        for n in range(1, len(urls) + 1)
    ]
    # Partes viejas de la misma capa (p. ej. una parte 3 que INEGI ya no publica).
    for old in out_dir.glob(f"{terr['cve_ent']}_{terr['slug']}_denue_shp_part*.zip"):
        m = re.search(r"_part(\d+)\.zip$", old.name)
        if m and int(m.group(1)) > len(dests):
            try:
                old.unlink()
            except OSError:
                pass

    def _already_present() -> bool:
        for dest, meta in zip(dests, parts_meta):
            if not (dest.is_file() and dest.stat().st_size > 0):
                return False
            expected = meta.get("content_length")
            if expected and int(dest.stat().st_size) != int(expected):
                return False
        return True

    if not force and _already_present():
        bytes_total = sum(d.stat().st_size for d in dests)
        artifact = {
            "path": str(dests[0]),
            "paths": [str(d) for d in dests],
            "parts_count": len(dests),
            "bytes": bytes_total,
            "upc": upc,
            "url": urls[0],
            "urls": urls,
            "edition": probe.get("edition"),
        }
        profile["last_download"] = {
            "status": "already_present",
            "path": str(dests[0]),
            "paths": [str(d) for d in dests],
            "parts_count": len(dests),
            "upc": upc,
            "edition": probe.get("edition"),
            "bytes": bytes_total,
            "url": urls[0],
            "urls": urls,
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

    timeout = int(profile.get("download_timeout_seconds") or 7200)
    total_expected = sum(int(p.get("content_length") or 0) for p in parts_meta) or probe.get(
        "content_length"
    )
    write_progress(
        {
            "status": "downloading",
            "phase": "download",
            "label": f"Descargando DENUE {terr['cve_ent']}…",
            "progress": 5,
            "bytes_done": 0,
            "bytes_total": total_expected,
            "url": urls[0],
            "parts_count": len(urls),
            "source_id": sid,
        }
    )
    done = 0
    try:
        for n, (url, dest, meta) in enumerate(zip(urls, dests, parts_meta), 1):
            req = Request(
                url,
                headers={
                    "User-Agent": _ua(profile),
                    "Accept": "*/*",
                    "Referer": str(profile.get("catalog_url") or ""),
                },
            )
            with urlopen(req, timeout=timeout) as resp:
                total = meta.get("content_length") or total_expected
                cl = resp.headers.get("Content-Length")
                if cl:
                    try:
                        total = int(cl)
                    except ValueError:
                        pass
                tmp = dest.with_suffix(".part")
                with tmp.open("wb") as fh:
                    while True:
                        chunk = resp.read(1024 * 256)
                        if not chunk:
                            break
                        fh.write(chunk)
                        done += len(chunk)
                        pct = int(5 + (90 * done / total_expected)) if total_expected else 50
                        write_progress(
                            {
                                "status": "downloading",
                                "phase": "download",
                                "label": (
                                    f"Descargando DENUE… parte {n}/{len(urls)} ({done} bytes)"
                                    if len(urls) > 1
                                    else f"Descargando DENUE… {done}"
                                ),
                                "progress": min(95, pct),
                                "bytes_done": done,
                                "bytes_total": total_expected,
                                "url": url,
                                "parts_count": len(urls),
                                "source_id": sid,
                            }
                        )
                tmp.replace(dest)
                if not zipfile.is_zipfile(dest):
                    dest.unlink(missing_ok=True)
                    raise ValueError(f"la parte {n} no es un ZIP: {url}")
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

    bytes_total = sum(d.stat().st_size for d in dests)
    artifact = {
        "path": str(dests[0]),
        "paths": [str(d) for d in dests],
        "parts_count": len(dests),
        "bytes": bytes_total,
        "upc": upc,
        "url": urls[0],
        "urls": urls,
        "edition": probe.get("edition"),
    }
    profile["last_download"] = {
        "status": "downloaded",
        "path": str(dests[0]),
        "paths": [str(d) for d in dests],
        "parts_count": len(dests),
        "upc": upc,
        "edition": probe.get("edition"),
        "bytes": bytes_total,
        "url": urls[0],
        "urls": urls,
        "finished_at": _utc_now_iso(),
        "source_id": sid,
    }
    save_profile(profile, source_id=sid)
    write_progress(
        {
            "status": "done",
            "phase": "done",
            "progress": 100,
            "label": (
                f"DENUE descargado ({len(dests)} partes)"
                if len(dests) > 1
                else "DENUE descargado"
            ),
            "bytes_done": bytes_total,
            "bytes_total": bytes_total,
            "path": str(dests[0]),
            "paths": [str(d) for d in dests],
            "source_id": sid,
        }
    )
    return {
        "ok": True,
        "status": "downloaded",
        "message": (
            f"DENUE guardado en {len(dests)} partes"
            if len(dests) > 1
            else f"DENUE guardado en {dests[0].name}"
        ),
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
