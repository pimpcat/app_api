"""Fetch + parse del catálogo MG de INEGI (API interna + fallback HTML)."""

from __future__ import annotations

import html as html_lib
import json
import re
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse, urlunparse

DEFAULT_API_RESULTADOS = (
    "https://www.inegi.org.mx/app/api/productos/interna_v2/componente/mapas/lista/resultados/"
)


def _strip_fragment(url: str) -> str:
    parts = urlparse(url)
    return urlunparse((parts.scheme, parts.netloc, parts.path, parts.params, parts.query, ""))


def http_get_text(url: str, *, user_agent: str, timeout: int) -> Tuple[str, int]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent or "GroSIG-INEGI-Watcher/1.0",
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "es-MX,es;q=0.9,en;q=0.5",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        raw = resp.read()
        try:
            text = raw.decode(charset, errors="replace")
        except LookupError:
            text = raw.decode("utf-8", errors="replace")
        return text, int(resp.status)


def http_post_json(
    url: str,
    payload: Dict[str, Any],
    *,
    user_agent: str,
    timeout: int,
    referer: Optional[str] = None,
) -> Tuple[Any, int]:
    body = json.dumps(payload).encode("utf-8")
    ref = (referer or "https://www.inegi.org.mx/temas/mg/").strip() or (
        "https://www.inegi.org.mx/temas/mg/"
    )
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "User-Agent": user_agent or "GroSIG-INEGI-Watcher/1.0",
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Accept-Language": "es-MX,es;q=0.9,en;q=0.5",
            "Origin": "https://www.inegi.org.mx",
            "Referer": _strip_fragment(ref),
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        text = raw.decode("utf-8", errors="replace")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = {"_raw": text[:2000]}
        return data, int(resp.status)


def _edition_from_text(text: str) -> Optional[str]:
    if not text:
        return None
    m = re.search(r"Edici[oó]n\s*:?\s*(20\d{2})", text, re.I)
    if m:
        return m.group(1)
    return None


def _year_from_title(title: str) -> Optional[str]:
    years = re.findall(r"\b(20\d{2})\b", title or "")
    return max(years) if years else None


def _years_in_title(title: str) -> List[str]:
    return re.findall(r"\b(20\d{2})\b", title or "")


def is_operativo_title(title: str, exclude_regex: Optional[str] = None) -> bool:
    """Marcos de censo/encuesta (operativos INEGI), no canónicos del Atlas."""
    pat = exclude_regex if exclude_regex is not None else r"(?i)\b(censo|encuesta)\b"
    if not pat.strip():
        return False
    try:
        return bool(re.search(pat, title or ""))
    except re.error:
        return bool(re.search(r"(?i)\b(censo|encuesta)\b", title or ""))


def title_edition_years_match(title: str, edition: Optional[str]) -> bool:
    """El año de edición debe aparecer en el título (misma cifra)."""
    if not edition:
        return False
    years = _years_in_title(title or "")
    if not years:
        return False
    return str(edition) in years


def annotate_latest_eligibility(
    items: List[Dict[str, Any]], profile: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    """Marca cada ítem con latest_eligible / latest_skip_reason (no filtra la lista)."""
    profile = profile or {}
    exclude_re = str(profile.get("latest_exclude_regex") or r"(?i)\b(censo|encuesta)\b")
    require_year = profile.get("latest_require_title_year_match")
    if require_year is None:
        require_year = True
    out: List[Dict[str, Any]] = []
    for raw in items:
        it = dict(raw)
        title = str(it.get("title") or "")
        edition = str(it.get("edition") or "").strip() or None
        reason = None
        if is_operativo_title(title, exclude_re):
            reason = "operativo_censo_o_encuesta"
        elif require_year and not title_edition_years_match(title, edition):
            reason = "anio_titulo_distinto_de_edicion"
        it["latest_eligible"] = reason is None
        it["latest_skip_reason"] = reason
        out.append(it)
    return out


def select_canonical_latest(
    items: List[Dict[str, Any]], profile: Optional[Dict[str, Any]] = None
) -> Optional[Dict[str, Any]]:
    """
    Latest canónico del Atlas:
    1) año en el título == edición (si latest_require_title_year_match)
    2) sin «censo» / «encuesta» en el título
    Entre elegibles, el primero según orden ya aplicado (edición desc).
    """
    annotated = annotate_latest_eligibility(items, profile)
    for it in annotated:
        if it.get("latest_eligible"):
            return it
    return None


def mark_sole_canonical_latest(
    items: List[Dict[str, Any]], latest: Optional[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """
    Tras choose latest: solo el UPC canónico queda latest_eligible=True.
    El resto de elegibles pasan a «edición anterior» (la UI no muestra 2× «sí»).
    """
    latest_upc = str((latest or {}).get("upc") or "").strip()
    out: List[Dict[str, Any]] = []
    for raw in items:
        it = dict(raw)
        upc = str(it.get("upc") or "").strip()
        if not it.get("latest_eligible"):
            out.append(it)
            continue
        if latest_upc and upc == latest_upc:
            it["latest_eligible"] = True
            it["latest_skip_reason"] = None
        else:
            it["latest_eligible"] = False
            it["latest_skip_reason"] = it.get("latest_skip_reason") or "edición anterior"
        out.append(it)
    return out


def _edition_near(text: str, pos: int, window: int = 400) -> Optional[str]:
    """Prefiere etiqueta Edición en la misma fila <tr>; si no, no inventa con años del título."""
    # Misma fila de tabla si existe
    row_start = text.rfind("<tr", 0, pos)
    row_end = text.find("</tr>", pos)
    if row_start >= 0 and row_end > row_start:
        row = text[row_start : row_end + 5]
        ed = _edition_from_text(row)
        if ed:
            return ed
    start = max(0, pos - window)
    end = min(len(text), pos + window)
    return _edition_from_text(text[start:end])


def _title_near(text: str, pos: int, title_re: re.Pattern[str], window: int = 500) -> Optional[str]:
    start = max(0, pos - window)
    end = min(len(text), pos + window)
    chunk = text[start:end]
    m = title_re.search(chunk)
    if not m:
        am = re.search(
            r">([^<>]{10,180}Marco[^<>]{0,80}Geoestad[^<>]{0,40})<",
            chunk,
            re.I,
        )
        if not am:
            return None
        return html_lib.unescape(re.sub(r"\s+", " ", am.group(1)).strip())
    a = max(0, m.start() - 20)
    b = min(len(chunk), m.end() + 80)
    frag = chunk[a:b]
    frag = re.sub(r"<[^>]+>", " ", frag)
    frag = html_lib.unescape(re.sub(r"\s+", " ", frag).strip())
    if len(frag) > 160:
        frag = frag[:157] + "…"
    return frag or m.group(0)


def _sort_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def sort_key(it: Dict[str, Any]):
        ed = it.get("edition")
        try:
            ed_n = int(ed) if ed else 0
        except (TypeError, ValueError):
            ed_n = 0
        try:
            upc_n = int(str(it.get("upc") or "0"))
        except ValueError:
            upc_n = 0
        return (-ed_n, -upc_n)

    items.sort(key=sort_key)
    return items


def parse_catalog_html(html: str, profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    upc_pat = str(profile.get("upc_regex") or r"upc=(\d{10,})")
    title_pat = str(profile.get("title_include_regex") or r"Marco\s+Geoestad[ií]stico")
    try:
        upc_re = re.compile(upc_pat, re.I)
    except re.error:
        upc_re = re.compile(r"upc=(\d{10,})", re.I)
    try:
        title_re = re.compile(title_pat, re.I)
    except re.error:
        title_re = re.compile(r"Marco\s+Geoestad[ií]stico", re.I)

    items_by_upc: Dict[str, Dict[str, Any]] = {}
    for m in upc_re.finditer(html):
        upc = m.group(1) if m.lastindex else m.group(0)
        upc = str(upc).strip()
        if not upc.isdigit():
            continue
        title = _title_near(html, m.start(), title_re)
        near = html[max(0, m.start() - 350) : m.start() + 350]
        if title_re.search(near) is None and "marcogeo" not in near.lower():
            if f"marcogeo/{upc}" not in html and f"marcogeo\\/{upc}" not in html:
                continue
        edition = _edition_near(html, m.start()) or _year_from_title(title or "")
        prev = items_by_upc.get(upc)
        if prev and prev.get("edition") and not edition:
            continue
        items_by_upc[upc] = {
            "upc": upc,
            "title": title or (prev.get("title") if prev else None),
            "edition": edition or (prev.get("edition") if prev else None),
        }

    for m in re.finditer(r"marcogeo/(\d{10,})/", html, re.I):
        upc = m.group(1)
        if upc not in items_by_upc:
            title = _title_near(html, m.start(), title_re)
            items_by_upc[upc] = {
                "upc": upc,
                "title": title,
                "edition": _edition_near(html, m.start()) or _year_from_title(title or ""),
            }

    return _sort_items(list(items_by_upc.values()))


def default_api_body(profile: Dict[str, Any]) -> Dict[str, Any]:
    """Payload capturado del tab Descargas (colección Marco geoestadístico = titg 4328, tema 213)."""
    custom = profile.get("api_body")
    if isinstance(custom, dict) and custom:
        body = dict(custom)
    else:
        body = {
            "enti": str(profile.get("api_enti") or "00"),
            "muni": "",
            "loca": "",
            "tema": str(profile.get("api_tema") or "213"),
            "titg": str(profile.get("api_titg") or "4328"),
            "esca": "",
            "form": "",
            "edic": "",
            "seri": "",
            "prog": None,
            "clave": "",
            "rango": "",
            "busc": "",
            "tipoB": 2,
            "adv": False,
            "wordag": "",
            "mkeys": "",
            "mageo": "",
            "formIncl": "",
            "formExcl": "",
            "orden": 4,
            "desc": True,
            "pag": 0,
            "tam": 50,
        }
    try:
        body["tam"] = max(10, min(100, int(body.get("tam") or profile.get("api_page_size") or 50)))
    except (TypeError, ValueError):
        body["tam"] = 50
    body["pag"] = int(body.get("pag") or 0)
    return body


def parse_api_mapas(data: Any, profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    title_pat = str(profile.get("title_include_regex") or r"Marco\s+Geoestad[ií]stico")
    try:
        title_re = re.compile(title_pat, re.I)
    except re.error:
        title_re = re.compile(r"Marco\s+Geoestad[ií]stico", re.I)

    mapas = []
    if isinstance(data, dict):
        lista = data.get("list") if isinstance(data.get("list"), dict) else {}
        mapas = lista.get("mapas") if isinstance(lista, dict) else data.get("mapas")
    if not isinstance(mapas, list):
        return []

    items: List[Dict[str, Any]] = []
    for row in mapas:
        if not isinstance(row, dict):
            continue
        upc = str(row.get("key") or "").strip()
        title = str(row.get("titulo") or "").strip() or None
        if not upc.isdigit():
            continue
        if title and not title_re.search(title):
            # Permitir filas sin "Marco…" solo si el perfil no filtra (regex vacío)
            if title_pat.strip():
                continue
        ed_raw = row.get("edicion")
        edition = None
        try:
            ed_n = int(ed_raw)
            if ed_n >= 1990:
                edition = str(ed_n)
        except (TypeError, ValueError):
            edition = _edition_from_text(str(ed_raw or ""))
        if not edition:
            edition = _year_from_title(title or "")
        items.append(
            {
                "upc": upc,
                "title": title,
                "edition": edition,
                "ficha_path": row.get("url"),
            }
        )
    return _sort_items(items)


def scrape_via_api(profile: Dict[str, Any]) -> Dict[str, Any]:
    api_url = str(profile.get("api_resultados_url") or DEFAULT_API_RESULTADOS).strip()
    if not api_url:
        return {"ok": False, "error": "NO_API_URL", "items": [], "message": "api_resultados_url vacío"}

    ua = str(profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0")
    try:
        timeout = max(5, min(120, int(profile.get("timeout_seconds") or 25)))
    except (TypeError, ValueError):
        timeout = 25

    max_pages = 5
    try:
        max_pages = max(1, min(10, int(profile.get("api_max_pages") or 5)))
    except (TypeError, ValueError):
        pass

    all_items: List[Dict[str, Any]] = []
    seen: set[str] = set()
    last_status = None
    body = default_api_body(profile)

    try:
        for page in range(max_pages):
            body["pag"] = page
            referer = str(
                profile.get("catalog_fetch_url")
                or profile.get("catalog_url")
                or "https://www.inegi.org.mx/temas/mg/"
            )
            data, status = http_post_json(
                api_url,
                body,
                user_agent=ua,
                timeout=timeout,
                referer=referer,
            )
            last_status = status
            page_items = parse_api_mapas(data, profile)
            if not page_items:
                break
            for it in page_items:
                if it["upc"] in seen:
                    continue
                seen.add(it["upc"])
                all_items.append(it)
            if len(page_items) < int(body.get("tam") or 50):
                break
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "fetch_url": api_url,
            "http_status": int(exc.code),
            "items": [],
            "error": f"HTTP_{exc.code}",
            "message": str(exc.reason or exc),
            "hint": "El API de productos INEGI rechazó la petición; revise api_body / tema / titg.",
            "mode": "api",
        }
    except urllib.error.URLError as exc:
        return {
            "ok": False,
            "fetch_url": api_url,
            "http_status": None,
            "items": [],
            "error": "URL_ERROR",
            "message": str(exc.reason or exc),
            "hint": "Sin salida a internet hacia inegi.org.mx.",
            "mode": "api",
        }
    except Exception as exc:
        return {
            "ok": False,
            "fetch_url": api_url,
            "http_status": last_status,
            "items": [],
            "error": "API_FAILED",
            "message": str(exc),
            "mode": "api",
        }

    all_items = _sort_items(all_items)
    if not all_items:
        return {
            "ok": True,
            "fetch_url": api_url,
            "http_status": last_status,
            "items": [],
            "error": "NO_ITEMS",
            "message": "API respondió sin mapas que pasen el filtro de título.",
            "hint": "Revise api_tema/api_titg/title_include_regex o api_body en el perfil.",
            "mode": "api",
        }

    return {
        "ok": True,
        "fetch_url": api_url,
        "http_status": last_status,
        "items": all_items,
        "error": None,
        "message": f"{len(all_items)} producto(s) vía API INEGI.",
        "mode": "api",
    }


def scrape_via_html(profile: Dict[str, Any]) -> Dict[str, Any]:
    fetch_url = str(profile.get("catalog_fetch_url") or "").strip()
    if not fetch_url:
        fetch_url = _strip_fragment(str(profile.get("catalog_url") or ""))
    fetch_url = _strip_fragment(fetch_url)
    ua = str(profile.get("user_agent") or "GroSIG-INEGI-Watcher/1.0")
    try:
        timeout = max(5, min(120, int(profile.get("timeout_seconds") or 25)))
    except (TypeError, ValueError):
        timeout = 25

    try:
        html, status = http_get_text(fetch_url, user_agent=ua, timeout=timeout)
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "fetch_url": fetch_url,
            "http_status": int(exc.code),
            "items": [],
            "error": f"HTTP_{exc.code}",
            "message": str(exc.reason or exc),
            "mode": "html",
        }
    except urllib.error.URLError as exc:
        return {
            "ok": False,
            "fetch_url": fetch_url,
            "http_status": None,
            "items": [],
            "error": "URL_ERROR",
            "message": str(exc.reason or exc),
            "mode": "html",
        }
    except Exception as exc:
        return {
            "ok": False,
            "fetch_url": fetch_url,
            "http_status": None,
            "items": [],
            "error": "FETCH_FAILED",
            "message": str(exc),
            "mode": "html",
        }

    items = parse_catalog_html(html, profile)
    if not items:
        return {
            "ok": True,
            "fetch_url": fetch_url,
            "http_status": status,
            "items": [],
            "error": "NO_ITEMS",
            "message": "HTML sin UPC (página dinámica).",
            "hint": "Use el modo API (api_resultados_url); el HTML de /temas/mg/ no trae el listado.",
            "mode": "html",
            "html_bytes": len(html.encode("utf-8", errors="replace")),
        }
    return {
        "ok": True,
        "fetch_url": fetch_url,
        "http_status": status,
        "items": items,
        "error": None,
        "message": f"{len(items)} producto(s) vía HTML.",
        "mode": "html",
        "html_bytes": len(html.encode("utf-8", errors="replace")),
    }


def scrape_catalog(profile: Dict[str, Any]) -> Dict[str, Any]:
    """
    Preferencia: API JSON de productos (como el tab Descargas del sitio).
    Fallback: parse HTML (casi siempre vacío en /temas/mg/).
    """
    mode = str(profile.get("scrape_mode") or "api").strip().lower()
    if mode in ("api", "auto", ""):
        api_result = scrape_via_api(profile)
        if api_result.get("items") or mode == "api":
            return api_result
        html_result = scrape_via_html(profile)
        if html_result.get("items"):
            html_result["fallback_from"] = "api"
            return html_result
        # Devolver el de API (con hint) si ambos vacíos
        api_result["html_fallback"] = {
            "error": html_result.get("error"),
            "message": html_result.get("message"),
        }
        return api_result
    return scrape_via_html(profile)


def _url_format_ctx(profile: Dict[str, Any], upc: str) -> Dict[str, str]:
    """Contexto para plantillas URL (incluye edition para RNC caminos/{edition}/…)."""
    from inegi_watcher.territory import require_territory

    terr = require_territory(profile)
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    edition = str(latest.get("edition") or latest.get("corte") or "").strip()
    m = re.search(r"(20\d{2})", edition)
    ed_year = m.group(1) if m else (edition if edition.isdigit() and len(edition) == 4 else "")
    return {
        "upc": str(upc or ""),
        "cve_ent": terr["cve_ent"],
        "slug": terr["slug"],
        "edition": ed_year or edition or "2025",
        "code": str(upc or ""),
    }


def build_state_zip_url(profile: Dict[str, Any], upc: str) -> str:
    tpl = str(profile.get("state_zip_url_template") or "")
    return tpl.format(**_url_format_ctx(profile, upc))


def state_zip_url_candidates(profile: Dict[str, Any], upc: str) -> List[str]:
    """Plantilla principal + alternates del perfil (p. ej. DCAH / RNC)."""
    fmt = _url_format_ctx(profile, upc)
    out: List[str] = []
    primary = str(profile.get("state_zip_url_template") or "").strip()
    if primary:
        try:
            out.append(primary.format(**fmt))
        except (KeyError, ValueError):
            pass
    alts = profile.get("state_zip_url_alternates") or []
    if isinstance(alts, list):
        for tpl in alts:
            t = str(tpl or "").strip()
            if not t:
                continue
            try:
                u = t.format(**fmt)
            except (KeyError, ValueError):
                continue
            if u not in out:
                out.append(u)
    # RNC: nunca devolver plantillas rotas inf_ruta / ATDT
    out = [
        u
        for u in out
        if u
        and "inf_ruta" not in u.lower()
        and "repodatos.atdt" not in u.lower()
        and "datos.gob.mx" not in u.lower()
    ]
    return out


def build_ficha_url(profile: Dict[str, Any], upc: str) -> str:
    tpl = str(profile.get("ficha_url_template") or "")
    return tpl.format(upc=upc)
