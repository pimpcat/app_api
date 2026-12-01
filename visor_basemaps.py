"""Mapas base administrables del portal (config/visor/basemaps.json).

- Cuatro mapas «de sistema» (osm, inegi, sat, local): se pueden ocultar, renombrar,
  reordenar y marcar como predeterminados, pero no borrar. Su fuente la arma el portal.
- Mapas personalizados raster: XYZ, WMTS (plantilla REST o KVP), WMS y TileJSON.
  La fuente MapLibre se construye aquí para que portal, Studio y proxy usen la misma lógica.
- Proxy opcional por mapa (fuentes sin CORS): el servidor pide la tesela a la URL guardada
  en el catálogo; el cliente nunca envía URLs.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config_io import (
    catalog_candidate_paths,
    list_stamped_backups,
    load_json,
    save_json_atomic,
)

SYSTEM_BASEMAPS: Tuple[Dict[str, Any], ...] = (
    {"id": "osm", "label": "OpenStreetMap", "short": "OSM"},
    {"id": "inegi", "label": "Topográfico gris INEGI", "short": "INEGI"},
    {"id": "sat", "label": "Imagen satelital Esri", "short": "Satélite"},
    {"id": "local", "label": "Mapa base local (MBTiles)", "short": "Local"},
)
SYSTEM_IDS = tuple(b["id"] for b in SYSTEM_BASEMAPS)
SYSTEM_ONLINE_ONLY = frozenset({"osm", "inegi", "sat"})

# Cómo están hechos los de sistema (solo lectura en el Studio; la fuente real vive en map.js).
SYSTEM_SOURCES: Dict[str, Dict[str, Any]] = {
    "osm": {
        "type": "xyz",
        "url": "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
        "subdomains": ["a", "b", "c"],
        "tileSize": 256,
        "minzoom": 0,
        "maxzoom": 19,
        "attribution": "© OpenStreetMap contributors",
        "proxy": False,
        "note": "Servidores públicos de OpenStreetMap. Requiere internet.",
    },
    "inegi": {
        "type": "wmts",
        "url": "https://gaiamapas.inegi.org.mx/mdmCache/service/wmts",
        "layer": "MapaBaseTopograficov61_sinsombreado_gris",
        "style": "default",
        "tilematrixset": "EPSG:3857",
        "tilematrix_prefix": "EPSG:900913:",
        "format": "image/jpeg",
        "tileSize": 256,
        "minzoom": 0,
        "maxzoom": 17,
        "attribution": "© INEGI",
        "proxy": True,
        "proxy_path": "/api/inegi/wmts/tile?z={z}&x={x}&y={y}&v=gris",
        "note": "Mapa Digital de México v6.1 (Topográfico gris). INEGI no permite CORS: "
        "pasa por el proxy de GroSIG (caché + tope de concurrencia). Maxzoom 17; "
        "el front limita peticiones en paralelo para no saturar /api. Requiere internet en el servidor.",
    },
    "sat": {
        "type": "xyz",
        "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        "tileSize": 256,
        "minzoom": 0,
        "maxzoom": 19,
        "attribution": "© Esri",
        "proxy": False,
        "note": "Esri World Imagery (imagen satelital). Requiere internet.",
    },
    "local": {
        "type": "mbtiles",
        "url": "/tiles/mexico",
        "format": "vectorial (pbf) con estilo OSM Bright",
        "minzoom": 0,
        "maxzoom": 14,
        "attribution": "© OpenStreetMap · MBTiles local (OSM Bright)",
        "proxy": False,
        "note": "Archivo mexico.mbtiles servido por Martin (servicio martin_basemap) con el estilo "
        "basemap/style-local.json. Funciona sin internet. Para cambiarlo, reemplace el .mbtiles "
        "con el mismo nombre y reinicie martin_basemap.",
    },
}

# «auto» sigue a la instalación (deployConfig.js); «online»/«offline» la reemplazan solo para mapas base.
INTERNET_MODES = ("auto", "online", "offline")

SOURCE_TYPES = ("xyz", "wmts", "wms", "tilejson")
MAX_BASEMAPS = 30
MAX_URL = 2000
MAX_TILE_BYTES = 8 * 1024 * 1024
MAX_CAPS_BYTES = 6 * 1024 * 1024
WEBMERCATOR_HALF = 20037508.342789244
_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_WMTS_REST_RE = re.compile(r"\{tilematrix\}|\{tilerow\}|\{tilecol\}", re.I)
_UA = "GroSIG/2.0 (basemap-proxy)"

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ archivo ---

def _candidates() -> List[Path]:
    return catalog_candidate_paths(
        "VISOR_BASEMAPS_PATH",
        "visor",
        filename="basemaps.json",
        module_file=Path(__file__),
        levels_to_repo=1,
    )


def basemaps_path() -> Path:
    cands = _candidates()
    for p in cands:
        if p.is_file():
            return p
    for p in cands:
        if p.parent.is_dir():
            return p
    return cands[0]


def default_catalog() -> Dict[str, Any]:
    return {
        "version": 1,
        "default": "osm",
        "internet": "auto",
        "basemaps": [{**b, "system": True, "enabled": True} for b in SYSTEM_BASEMAPS],
    }


def load_basemaps_raw() -> Dict[str, Any]:
    path = basemaps_path()
    if not path.is_file():
        return default_catalog()
    data = load_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("basemaps"), list):
        return default_catalog()
    return data


# ------------------------------------------------------------- plataforma ---
# Mapas base nacionales: viajan con el código (pack) y ningún endpoint los escribe.
# Cada implementación solo puede ocultarlos, renombrarlos, ordenarlos o hacerlos predeterminados.

def platform_path() -> Path:
    env = os.environ.get("VISOR_BASEMAPS_PLATFORM_PATH", "").strip()
    return Path(env) if env else Path(__file__).resolve().parent / "basemaps_platform.json"


def load_platform() -> Dict[str, Dict[str, Any]]:
    path = platform_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("basemaps_platform.json ilegible: %s", exc)
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    items = data.get("basemaps") if isinstance(data, dict) else None
    for raw in (items if isinstance(items, list) else [])[:MAX_BASEMAPS]:
        try:
            entry = normalize_custom(raw)
        except ValueError as exc:
            logger.warning("Mapa base de plataforma omitido (%s): %s", (raw or {}).get("id"), exc)
            continue
        out.setdefault(entry["id"], entry)
    return out


def resolve_entry(entry: Dict[str, Any], platform: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Fuente completa de una entrada del catálogo (las de plataforma se leen del archivo de plataforma)."""
    if not entry.get("platform"):
        return entry
    platform = load_platform() if platform is None else platform
    base = platform.get(entry["id"])
    if not base:
        return entry
    return {**base, "label": entry["label"], "short": entry["short"], "enabled": entry["enabled"], "platform": True}


# --------------------------------------------------------------- validación ---

def _text(value: Any, field: str, *, max_len: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"«{field}» debe ser texto")
    text = value.strip()
    if required and not text:
        raise ValueError(f"Falta «{field}»")
    if len(text) > max_len:
        raise ValueError(f"«{field}» es demasiado largo (máx. {max_len})")
    if "<" in text or ">" in text:
        raise ValueError(f"«{field}» no admite los caracteres < >")
    return text


def _int(value: Any, field: str, lo: int, hi: int, default: int) -> int:
    if value in (None, ""):
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"«{field}» debe ser un número entero") from None
    if n < lo or n > hi:
        raise ValueError(f"«{field}» debe estar entre {lo} y {hi}")
    return n


def _url(value: Any, field: str = "URL") -> str:
    text = _text(value, field, max_len=MAX_URL, required=True)
    if re.search(r"\s", text):
        raise ValueError(f"«{field}» no puede contener espacios")
    if not (text.startswith("https://") or text.startswith("http://") or text.startswith("/")):
        raise ValueError(f"«{field}» debe empezar con https://, http:// o /")
    return text


def _bounds(value: Any) -> Optional[List[float]]:
    if value in (None, "", []):
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError("«Límites» debe tener 4 números: oeste, sur, este, norte")
    try:
        w, s, e, n = (float(v) for v in value)
    except (TypeError, ValueError):
        raise ValueError("«Límites» debe tener solo números") from None
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError("«Límites» fuera de rango (oeste < este, sur < norte, en grados)")
    return [w, s, e, n]


def _subdomains(value: Any) -> List[str]:
    if value in (None, "", []):
        return []
    items = list(value) if isinstance(value, str) else value
    if not isinstance(items, list) or len(items) > 10:
        raise ValueError("«Subdominios» inválidos (máx. 10)")
    out = []
    for s in items:
        s = str(s).strip()
        if not re.fullmatch(r"[A-Za-z0-9-]{1,20}", s):
            raise ValueError("«Subdominios» solo admite letras, números o guiones")
        out.append(s)
    return out


def normalize_custom(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Valida y limpia un mapa base personalizado."""
    if not isinstance(entry, dict):
        raise ValueError("Mapa base inválido")
    bid = str(entry.get("id") or "").strip().lower()
    if not _ID_RE.match(bid):
        raise ValueError(
            f"Identificador inválido «{bid}»: minúsculas, números y _, empieza con letra (2–40)"
        )
    if bid in SYSTEM_IDS:
        raise ValueError(f"«{bid}» está reservado para un mapa base de sistema")
    label = _text(entry.get("label"), "Nombre", max_len=60, required=True)
    short = _text(entry.get("short"), "Nombre corto", max_len=16) or label[:12]
    stype = str(entry.get("type") or "").strip().lower()
    if stype not in SOURCE_TYPES:
        raise ValueError("Tipo de fuente inválido (XYZ, WMTS, WMS o TileJSON)")
    out: Dict[str, Any] = {
        "id": bid,
        "label": label,
        "short": short,
        "enabled": entry.get("enabled") is not False,
        "type": stype,
        "url": _url(entry.get("url")),
        "attribution": _text(entry.get("attribution"), "Atribución", max_len=500),
        "tileSize": _int(entry.get("tileSize"), "Tamaño de tesela", 128, 512, 256),
        "minzoom": _int(entry.get("minzoom"), "Zoom mínimo", 0, 24, 0),
        "maxzoom": _int(entry.get("maxzoom"), "Zoom máximo", 0, 24, 19),
        "proxy": entry.get("proxy") is True,
    }
    if out["tileSize"] not in (128, 256, 512):
        raise ValueError("«Tamaño de tesela» debe ser 128, 256 o 512")
    if out["minzoom"] > out["maxzoom"]:
        raise ValueError("El zoom mínimo no puede ser mayor que el máximo")
    bounds = _bounds(entry.get("bounds"))
    if bounds:
        out["bounds"] = bounds
    url = out["url"]

    if stype == "xyz":
        if "{-y}" not in url and not all(t in url for t in ("{z}", "{x}", "{y}")):
            raise ValueError("La URL XYZ debe incluir {z}, {x} y {y}")
        scheme = str(entry.get("scheme") or "xyz").lower()
        if scheme not in ("xyz", "tms"):
            raise ValueError("Esquema inválido (xyz o tms)")
        out["scheme"] = scheme
        subs = _subdomains(entry.get("subdomains"))
        if "{s}" in url and not subs:
            raise ValueError("La URL usa {s}: indique los subdominios (p. ej. abc)")
        if subs:
            out["subdomains"] = subs
    elif stype == "wms":
        out["layers"] = _text(entry.get("layers"), "Capas (LAYERS)", max_len=500, required=True)
        out["styles"] = _text(entry.get("styles"), "Estilos (STYLES)", max_len=500)
        version = str(entry.get("version") or "1.3.0").strip()
        if version not in ("1.1.1", "1.3.0"):
            raise ValueError("Versión WMS inválida (1.1.1 o 1.3.0)")
        out["version"] = version
        out["format"] = _format(entry.get("format"))
        out["transparent"] = entry.get("transparent") is True
    elif stype == "wmts":
        if _WMTS_REST_RE.search(url):
            out["wmts_mode"] = "rest"
            for tok in ("{tilematrix}", "{tilerow}", "{tilecol}"):
                if tok not in url.lower():
                    raise ValueError("La plantilla WMTS debe incluir {TileMatrix}, {TileRow} y {TileCol}")
        else:
            out["wmts_mode"] = "kvp"
            out["layer"] = _text(entry.get("layer"), "Capa (LAYER)", max_len=200, required=True)
            out["tilematrixset"] = _text(
                entry.get("tilematrixset"), "TileMatrixSet", max_len=200, required=True
            )
            out["format"] = _format(entry.get("format"))
        out["style"] = _text(entry.get("style"), "Estilo", max_len=200) or "default"
        out["tilematrixset"] = out.get("tilematrixset") or _text(
            entry.get("tilematrixset"), "TileMatrixSet", max_len=200
        )
        out["tilematrix_prefix"] = _text(
            entry.get("tilematrix_prefix"), "Prefijo de TileMatrix", max_len=80
        )
    elif stype == "tilejson":
        if out["proxy"]:
            raise ValueError("TileJSON no admite proxy: use la URL de teselas como XYZ")
    return out


def _format(value: Any) -> str:
    fmt = str(value or "image/png").strip().lower()
    if not re.fullmatch(r"image/[a-z0-9.+-]{2,30}", fmt):
        raise ValueError("Formato inválido (p. ej. image/png o image/jpeg)")
    return fmt


def normalize_catalog(data: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, dict) or not isinstance(data.get("basemaps"), list):
        raise ValueError("Catálogo de mapas base inválido")
    items = data["basemaps"]
    system_defaults = {b["id"]: b for b in SYSTEM_BASEMAPS}
    platform = load_platform()
    seen: set[str] = set()
    dropped: set[str] = set()
    out: List[Dict[str, Any]] = []
    for raw in items:
        if not isinstance(raw, dict):
            raise ValueError("Mapa base inválido")
        bid = str(raw.get("id") or "").strip().lower()
        if bid in seen:
            raise ValueError(f"Identificador repetido: {bid}")
        if raw.get("platform") and bid not in platform:
            dropped.add(bid)
            continue
        if bid in platform:
            base = platform[bid]
            out.append(
                {
                    "id": bid,
                    "platform": True,
                    "label": _text(raw.get("label"), "Nombre", max_len=60) or base["label"],
                    "short": _text(raw.get("short"), "Nombre corto", max_len=16) or base["short"],
                    "enabled": raw.get("enabled") is not False,
                }
            )
        elif bid in system_defaults:
            base = system_defaults[bid]
            out.append(
                {
                    "id": bid,
                    "system": True,
                    "label": _text(raw.get("label"), "Nombre", max_len=60) or base["label"],
                    "short": _text(raw.get("short"), "Nombre corto", max_len=16) or base["short"],
                    "enabled": raw.get("enabled") is not False,
                }
            )
        else:
            out.append(normalize_custom(raw))
        seen.add(out[-1]["id"])
    missing = [sid for sid in SYSTEM_IDS if sid not in seen]
    if missing:
        raise ValueError(
            "Los mapas base de sistema no se pueden borrar (puede ocultarlos): " + ", ".join(missing)
        )
    for pid, base in platform.items():
        if pid not in seen:
            out.append({"id": pid, "platform": True, "label": base["label"], "short": base["short"],
                        "enabled": base["enabled"]})
            seen.add(pid)
    if len(out) > MAX_BASEMAPS:
        raise ValueError(f"Máximo {MAX_BASEMAPS} mapas base")
    enabled = [b["id"] for b in out if b["enabled"]]
    if not enabled:
        raise ValueError("Debe quedar al menos un mapa base visible")
    default = str(data.get("default") or "").strip().lower()
    if default in dropped:
        default = enabled[0]
    if default not in enabled:
        raise ValueError("El mapa base predeterminado debe estar visible")
    internet = str(data.get("internet") or "auto").strip().lower()
    if internet not in INTERNET_MODES:
        raise ValueError("Modo de internet inválido (auto, online u offline)")
    return {"version": 1, "default": default, "internet": internet, "basemaps": out}


# --------------------------------------------------------- fuente MapLibre ---

def requires_internet(entry: Dict[str, Any]) -> bool:
    if entry.get("system"):
        return entry["id"] in SYSTEM_ONLINE_ONLY
    return not str(entry.get("url") or "").startswith("/")


def _join_query(url: str, params: List[Tuple[str, str]]) -> str:
    base = url.rstrip("?&")
    sep = "&" if "?" in base else "?"
    # Los placeholders {z}/{bbox-epsg-3857} deben llegar sin escapar a MapLibre.
    qs = "&".join(f"{k}={urllib.parse.quote(v, safe='{}:/,-')}" for k, v in params)
    return f"{base}{sep}{qs}"


def tile_templates(entry: Dict[str, Any]) -> List[str]:
    """Plantillas de tesela directas (sin proxy) para XYZ / WMTS / WMS."""
    stype = entry["type"]
    url = entry["url"]
    if stype == "xyz":
        url = url.replace("{-y}", "{y}")
        subs = entry.get("subdomains") or []
        if "{s}" in url and subs:
            return [url.replace("{s}", s) for s in subs]
        return [url]
    if stype == "wms":
        ver = entry.get("version") or "1.3.0"
        crs_key = "CRS" if ver == "1.3.0" else "SRS"
        size = str(entry.get("tileSize") or 256)
        return [
            _join_query(
                url,
                [
                    ("SERVICE", "WMS"),
                    ("REQUEST", "GetMap"),
                    ("VERSION", ver),
                    ("LAYERS", entry.get("layers") or ""),
                    ("STYLES", entry.get("styles") or ""),
                    ("FORMAT", entry.get("format") or "image/png"),
                    ("TRANSPARENT", "TRUE" if entry.get("transparent") else "FALSE"),
                    (crs_key, "EPSG:3857"),
                    ("WIDTH", size),
                    ("HEIGHT", size),
                    ("BBOX", "{bbox-epsg-3857}"),
                ],
            )
        ]
    if stype == "wmts":
        prefix = entry.get("tilematrix_prefix") or ""
        if entry.get("wmts_mode") == "rest":
            out = url
            repl = {
                "{tilematrix}": f"{prefix}{{z}}",
                "{tilerow}": "{y}",
                "{tilecol}": "{x}",
                "{style}": entry.get("style") or "default",
                "{tilematrixset}": entry.get("tilematrixset") or "",
            }
            for tok, val in repl.items():
                out = re.sub(re.escape(tok), lambda _m, v=val: v, out, flags=re.I)
            return [out]
        return [
            _join_query(
                url,
                [
                    ("SERVICE", "WMTS"),
                    ("REQUEST", "GetTile"),
                    ("VERSION", "1.0.0"),
                    ("LAYER", entry.get("layer") or ""),
                    ("STYLE", entry.get("style") or "default"),
                    ("TILEMATRIXSET", entry.get("tilematrixset") or ""),
                    ("FORMAT", entry.get("format") or "image/png"),
                    ("TILEMATRIX", f"{prefix}{{z}}"),
                    ("TILEROW", "{y}"),
                    ("TILECOL", "{x}"),
                ],
            )
        ]
    raise ValueError("Tipo sin plantilla de teselas")


def proxy_tile_path(bid: str) -> str:
    return f"/api/visor/basemaps/{bid}/tile/{{z}}/{{x}}/{{y}}"


def build_source(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Especificación de fuente raster MapLibre para un mapa personalizado."""
    src: Dict[str, Any] = {"type": "raster", "tileSize": entry.get("tileSize") or 256}
    if entry["type"] == "tilejson":
        src["url"] = entry["url"]
    elif entry.get("proxy"):
        src["tiles"] = [proxy_tile_path(entry["id"])]
    else:
        src["tiles"] = tile_templates(entry)
        if entry["type"] == "xyz" and (entry.get("scheme") == "tms" or "{-y}" in entry["url"]):
            src["scheme"] = "tms"
    if entry["type"] != "tilejson":
        src["minzoom"] = entry.get("minzoom", 0)
        src["maxzoom"] = entry.get("maxzoom", 19)
    if entry.get("bounds"):
        src["bounds"] = entry["bounds"]
    if entry.get("attribution"):
        src["attribution"] = entry["attribution"]
    return src


def public_catalog() -> Dict[str, Any]:
    raw = load_basemaps_raw()
    try:
        cat = normalize_catalog(raw)
    except ValueError:
        cat = default_catalog()
    platform = load_platform()
    items = []
    for b in cat["basemaps"]:
        if not b["enabled"]:
            continue
        b = resolve_entry(b, platform)
        item = {
            "id": b["id"],
            "label": b["label"],
            "short": b["short"],
            "system": bool(b.get("system")),
            "requires_internet": requires_internet(b),
        }
        if b.get("platform"):
            item["platform"] = True
        if not b.get("system"):
            item["type"] = b["type"]
            item["source"] = build_source(b)
        items.append(item)
    return {"ok": True, "default": cat["default"], "internet": cat["internet"], "basemaps": items}


# ------------------------------------------------------------------- proxy ---

def _tile_bbox_3857(z: int, x: int, y: int) -> str:
    span = 2 * WEBMERCATOR_HALF / (2**z)
    minx = -WEBMERCATOR_HALF + x * span
    maxy = WEBMERCATOR_HALF - y * span
    return f"{minx},{maxy - span},{minx + span},{maxy}"


def upstream_tile_url(entry: Dict[str, Any], z: int, x: int, y: int) -> str:
    templates = tile_templates(entry)
    tpl = templates[(x + y) % len(templates)]
    row = y
    if entry["type"] == "xyz" and (entry.get("scheme") == "tms" or "{-y}" in entry["url"]):
        row = (2**z) - 1 - y
    return (
        tpl.replace("{bbox-epsg-3857}", _tile_bbox_3857(z, x, y))
        .replace("{z}", str(z))
        .replace("{x}", str(x))
        .replace("{y}", str(row))
    )


def _sniff_image(data: bytes) -> Optional[str]:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def _http_get(url: str, *, limit: int, timeout: int = 20) -> Tuple[bytes, str]:
    if not (url.startswith("https://") or url.startswith("http://")):
        raise ValueError("Solo se permiten URLs http(s)")
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(limit + 1)
        ctype = resp.headers.get("Content-Type", "")
    if len(data) > limit:
        raise ValueError("Respuesta demasiado grande")
    return data, ctype


def fetch_proxy_tile(bid: str, z: int, x: int, y: int) -> Tuple[bytes, str]:
    """Descarga una tesela para un mapa con proxy activo. LookupError si no aplica."""
    cat = normalize_catalog(load_basemaps_raw())
    entry = next((b for b in cat["basemaps"] if b["id"] == bid), None)
    if entry:
        entry = resolve_entry(entry)
    if not entry or entry.get("system") or not entry.get("proxy") or not entry["enabled"]:
        raise LookupError(bid)
    if z < entry["minzoom"] or z > entry["maxzoom"] or x >= 2**z or y >= 2**z:
        raise LookupError(bid)
    url = upstream_tile_url(entry, z, x, y)
    data, _ctype = _http_get(url, limit=MAX_TILE_BYTES)
    mime = _sniff_image(data)
    if not mime:
        raise ValueError("El servidor de origen no devolvió una imagen")
    return data, mime


# ------------------------------------------------------------ capacidades ---

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el: ET.Element, name: str) -> Optional[ET.Element]:
    return next((c for c in el if _local(c.tag) == name), None)


def _children(el: ET.Element, name: str) -> List[ET.Element]:
    return [c for c in el if _local(c.tag) == name]


def _child_text(el: ET.Element, name: str) -> str:
    c = _child(el, name)
    return (c.text or "").strip() if c is not None and c.text else ""


def _caps_url(url: str, service: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    keys = {k.lower() for k, _ in urllib.parse.parse_qsl(parsed.query)}
    params = []
    if "service" not in keys:
        params.append(("SERVICE", service))
    if "request" not in keys:
        params.append(("REQUEST", "GetCapabilities"))
    return _join_query(url, params) if params else url


def _parse_wms(root: ET.Element) -> Dict[str, Any]:
    version = root.attrib.get("version", "")
    formats: List[str] = []
    cap = _child(root, "Capability")
    if cap is not None:
        req = _child(cap, "Request")
        gm = _child(req, "GetMap") if req is not None else None
        if gm is not None:
            formats = [f.text.strip() for f in _children(gm, "Format") if f.text]
    layers: List[Dict[str, Any]] = []

    def walk(el: ET.Element, inherited: set[str]) -> None:
        crs = set(inherited)
        for tag in ("CRS", "SRS"):
            for c in _children(el, tag):
                for part in (c.text or "").split():
                    crs.add(part.upper())
        name = _child_text(el, "Name")
        if name and len(layers) < 500:
            layers.append(
                {
                    "name": name,
                    "title": _child_text(el, "Title") or name,
                    "webmercator": bool(crs & {"EPSG:3857", "EPSG:900913"}),
                    "styles": [
                        _child_text(s, "Name") for s in _children(el, "Style") if _child_text(s, "Name")
                    ],
                }
            )
        for sub in _children(el, "Layer"):
            walk(sub, crs)

    if cap is not None:
        for top in _children(cap, "Layer"):
            walk(top, set())
    return {
        "service": "wms",
        "version": "1.3.0" if version.startswith("1.3") else "1.1.1",
        "formats": formats,
        "layers": layers,
    }


def _matrix_prefix(ids: List[str]) -> Tuple[str, bool]:
    """Prefijo antes del número de zoom (p. ej. «EPSG:900913:»)."""
    if not ids:
        return "", False
    m = re.match(r"^(.*?)(\d+)$", ids[0])
    if not m:
        return "", False
    prefix = m.group(1)
    ok = all(re.fullmatch(re.escape(prefix) + r"\d+", i) for i in ids)
    return prefix, ok


def _parse_wmts(root: ET.Element) -> Dict[str, Any]:
    contents = _child(root, "Contents")
    if contents is None:
        return {"service": "wmts", "layers": []}
    sets: Dict[str, Dict[str, Any]] = {}
    for tms in _children(contents, "TileMatrixSet"):
        ident = _child_text(tms, "Identifier")
        crs = _child_text(tms, "SupportedCRS").upper()
        ids = [_child_text(tm, "Identifier") for tm in _children(tms, "TileMatrix")]
        prefix, numeric = _matrix_prefix(ids)
        sets[ident] = {
            "id": ident,
            "webmercator": ("3857" in crs or "900913" in crs) and numeric,
            "prefix": prefix,
        }
    layers: List[Dict[str, Any]] = []
    for lyr in _children(contents, "Layer")[:500]:
        styles = []
        default_style = ""
        for st in _children(lyr, "Style"):
            sid = _child_text(st, "Identifier")
            if sid:
                styles.append(sid)
                if st.attrib.get("isDefault", "").lower() == "true":
                    default_style = sid
        links = []
        for link in _children(lyr, "TileMatrixSetLink"):
            sid = _child_text(link, "TileMatrixSet")
            if sid:
                links.append(sets.get(sid, {"id": sid, "webmercator": False, "prefix": ""}))
        resource = ""
        for ru in _children(lyr, "ResourceURL"):
            if ru.attrib.get("resourceType") == "tile":
                resource = ru.attrib.get("template", "")
                break
        layers.append(
            {
                "identifier": _child_text(lyr, "Identifier"),
                "title": _child_text(lyr, "Title") or _child_text(lyr, "Identifier"),
                "formats": [f.text.strip() for f in _children(lyr, "Format") if f.text],
                "styles": styles,
                "default_style": default_style or (styles[0] if styles else "default"),
                "tilematrixsets": links,
                "resource_url": resource,
            }
        )
    return {"service": "wmts", "layers": layers}


def read_capabilities(service: str, url: str) -> Dict[str, Any]:
    service = (service or "").strip().lower()
    if service not in ("wms", "wmts"):
        raise ValueError("Solo WMS o WMTS tienen capacidades")
    url = _url(url)
    if url.startswith("/"):
        raise ValueError("Use la URL completa del servicio (https://…)")
    try:
        data, _ = _http_get(_caps_url(url, service.upper()), limit=MAX_CAPS_BYTES, timeout=25)
    except urllib.error.HTTPError as exc:
        raise ValueError(f"El servicio respondió HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"No se pudo contactar el servicio: {exc.reason}") from exc
    except TimeoutError as exc:
        raise ValueError("El servicio tardó demasiado en responder") from exc
    if b"<!ENTITY" in data[:4096]:
        raise ValueError("Documento de capacidades no admitido")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError("La respuesta no es un documento de capacidades válido") from exc
    tag = _local(root.tag)
    if tag == "ServiceExceptionReport" or tag == "ExceptionReport":
        raise ValueError("El servicio devolvió un error; revise la URL")
    result = _parse_wmts(root) if service == "wmts" else _parse_wms(root)
    result["ok"] = True
    return result


# ---------------------------------------------------------- admin (guardar) ---

def admin_state() -> Dict[str, Any]:
    raw = load_basemaps_raw()
    try:
        cat = normalize_catalog(raw)
    except ValueError:
        cat = default_catalog()
    path = basemaps_path()
    return {
        "ok": True,
        "catalog": cat,
        "path": str(path),
        "has_backups": bool(list_stamped_backups(path)),
        "system_sources": SYSTEM_SOURCES,
        "platform_sources": load_platform(),
    }


def _audit(user_id: Optional[int], before: Dict[str, Any], after: Dict[str, Any], summary: str) -> None:
    if user_id is None:
        return
    from visor_catalog_admin_service import record_audit

    record_audit(int(user_id), "update_basemaps", None, before, {**after, "summary": summary})


def _change_summary(before: Dict[str, Any], after: Dict[str, Any]) -> str:
    b_ids = {b["id"]: b for b in before.get("basemaps") or []}
    a_ids = {b["id"]: b for b in after.get("basemaps") or []}
    parts = []
    added = [a_ids[i]["label"] for i in a_ids if i not in b_ids]
    removed = [b_ids[i]["label"] for i in b_ids if i not in a_ids]
    changed = [a_ids[i]["label"] for i in a_ids if i in b_ids and a_ids[i] != b_ids[i]]
    if added:
        parts.append("agregó " + ", ".join(added))
    if removed:
        parts.append("quitó " + ", ".join(removed))
    if changed:
        parts.append("editó " + ", ".join(changed))
    if before.get("default") != after.get("default"):
        parts.append(f"predeterminado: {a_ids.get(after['default'], {}).get('label', after['default'])}")
    if before.get("internet", "auto") != after.get("internet", "auto"):
        labels = {"auto": "según la instalación", "online": "con internet", "offline": "sin internet"}
        parts.append(f"mapas base {labels.get(after.get('internet'), after.get('internet'))}")
    if not parts and list(b_ids) != list(a_ids):
        parts.append("cambió el orden")
    return "; ".join(parts) or "sin cambios"


def save_catalog(data: Dict[str, Any], *, user_id: Optional[int] = None) -> Dict[str, Any]:
    cat = normalize_catalog(data)
    try:
        before = normalize_catalog(load_basemaps_raw())
    except ValueError:
        before = default_catalog()
    result = save_json_atomic(basemaps_path(), cat)
    summary = _change_summary(before, cat)
    _audit(user_id, before, cat, summary)
    return {**result, "catalog": cat, "summary": summary}


def restore_previous(*, user_id: Optional[int] = None) -> Dict[str, Any]:
    path = basemaps_path()
    stamped = list_stamped_backups(path)
    if not stamped:
        raise ValueError("No hay versiones anteriores guardadas")
    prev = stamped[-1]
    data = json.loads(prev.read_text(encoding="utf-8"))
    cat = normalize_catalog(data)
    before = normalize_catalog(load_basemaps_raw())
    save_json_atomic(path, cat)
    _audit(user_id, before, cat, "restauró la versión anterior")
    return {"ok": True, "restored_from": prev.name, "catalog": cat}


# ------------------------------------------------------------ probar fuente ---

PROBE_POINT = (-99.9, 17.4)  # Guerrero
PROBE_TIMEOUT = 10


def _lonlat_to_tile(lon: float, lat: float, z: int) -> Tuple[int, int]:
    n = 2**z
    lat = max(min(lat, 85.0511), -85.0511)
    x = int((lon + 180.0) / 360.0 * n)
    lat_r = math.radians(lat)
    y = int((1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def _probe(url: str, origin: str, *, limit: int = MAX_TILE_BYTES) -> Dict[str, Any]:
    """GET con Origin del portal; nunca lanza: devuelve estado, tipo de imagen y cabecera CORS."""
    out: Dict[str, Any] = {"url": url, "status": 0, "mime": None, "size": 0, "acao": None, "error": None}
    if not (url.startswith("https://") or url.startswith("http://")):
        out["error"] = "URL no absoluta"
        return out
    headers = {"User-Agent": _UA}
    if origin:
        headers["Origin"] = origin
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT) as resp:
            data = resp.read(limit + 1)
            out["status"] = resp.status
            out["acao"] = resp.headers.get("Access-Control-Allow-Origin")
            out["ctype"] = resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        out["status"] = exc.code
        out["error"] = f"HTTP {exc.code}"
        return out
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        out["error"] = str(getattr(exc, "reason", exc))[:160] or "sin respuesta"
        return out
    out["size"] = len(data)
    out["data"] = data
    out["mime"] = _sniff_image(data)
    if not out["mime"]:
        text = data[:300].decode("utf-8", "replace").strip()
        out["error"] = "no es una imagen" + (f": {text[:160]}" if text else "")
    return out


def _check(checks: List[Dict[str, str]], cid: str, label: str, status: str, detail: str) -> None:
    checks.append({"id": cid, "label": label, "status": status, "detail": detail})


def _probe_zooms(minz: int, maxz: int) -> List[int]:
    base = [0, 3, 6, 9, 12, 15, 17, 19, 21]
    zs = sorted({z for z in base if minz <= z <= maxz} | {minz, maxz})
    if len(zs) > 8:
        zs = zs[:4] + zs[-4:]
    return zs


def check_source(entry: Dict[str, Any], *, origin: str = "") -> Dict[str, Any]:
    """«Probar fuente»: comprueba URL, HTTPS, capacidades/TileJSON, teselas reales, formato,
    zooms, esquema XYZ/TMS, CRS y CORS. Devuelve lista de revisiones y sugerencias."""
    checks: List[Dict[str, str]] = []
    suggest: Dict[str, Any] = {}
    try:
        e = normalize_custom({**entry, "id": entry.get("id") or "prueba_fuente"})
    except ValueError as exc:
        _check(checks, "datos", "Datos del formulario", "fail", str(exc))
        return {"ok": False, "checks": checks, "suggest": suggest}
    _check(checks, "datos", "Datos del formulario", "ok", "Completos y con formato válido.")

    url = e["url"]
    if url.startswith("/"):
        _check(checks, "https", "HTTPS", "info", "URL del mismo servidor de GroSIG (no requiere internet).")
        _check(checks, "red", "Conexión", "info", "Las rutas locales se revisan en el minimapa de prueba.")
        return {"ok": True, "checks": checks, "suggest": suggest}
    if url.startswith("https://"):
        _check(checks, "https", "HTTPS", "ok", "La fuente usa HTTPS.")
    else:
        _check(
            checks, "https", "HTTPS", "warn",
            "La fuente usa http://. Si el portal está en HTTPS el navegador la bloqueará: active el proxy.",
        )

    probe_entry = dict(e)
    if e["type"] == "tilejson":
        doc = _probe(url, origin, limit=1024 * 1024)
        tj = None
        if doc["status"] == 200 and doc.get("data"):
            try:
                tj = json.loads(doc["data"].decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                tj = None
        if not isinstance(tj, dict) or not tj.get("tiles"):
            _check(checks, "tilejson", "Documento TileJSON", "fail",
                   doc["error"] if doc["status"] != 200 else "La respuesta no es un TileJSON con «tiles».")
            return {"ok": False, "checks": checks, "suggest": suggest}
        fmt = str(tj.get("format") or "").lower()
        if fmt in ("pbf", "mvt") or tj.get("vector_layers"):
            _check(checks, "tilejson", "Documento TileJSON", "fail",
                   "Es un TileJSON vectorial; por ahora solo se admiten mapas base raster.")
            return {"ok": False, "checks": checks, "suggest": suggest}
        _check(checks, "tilejson", "Documento TileJSON", "ok",
               f"Raster{f' ({fmt})' if fmt else ''}, zoom {tj.get('minzoom', 0)}–{tj.get('maxzoom', 22)}.")
        for key in ("minzoom", "maxzoom"):
            if isinstance(tj.get(key), int):
                suggest[key] = tj[key]
        if isinstance(tj.get("bounds"), list) and len(tj["bounds"]) == 4:
            suggest["bounds"] = tj["bounds"]
        if tj.get("attribution") and not e.get("attribution"):
            suggest["attribution"] = re.sub(r"<[^>]+>", "", str(tj["attribution"]))[:500]
        tile_url = str(tj["tiles"][0])
        probe_entry = {
            **e,
            "type": "xyz",
            "url": tile_url,
            "scheme": "tms" if str(tj.get("scheme") or "").lower() == "tms" else "xyz",
            "subdomains": [],
            "minzoom": suggest.get("minzoom", e["minzoom"]),
            "maxzoom": suggest.get("maxzoom", e["maxzoom"]),
        }
        if not doc.get("acao"):
            _check(checks, "cors_doc", "CORS del TileJSON", "fail",
                   "El servidor no permite que el navegador lea el TileJSON. Capture la URL de teselas como XYZ y active el proxy.")
    elif e["type"] in ("wms", "wmts") and e.get("wmts_mode") != "rest":
        try:
            caps = read_capabilities(e["type"], url)
        except ValueError as exc:
            _check(checks, "caps", "Capacidades del servicio", "warn", f"No se pudieron leer: {exc}")
            caps = None
        if caps:
            _check(checks, "caps", "Capacidades del servicio", "ok", f"{len(caps['layers'])} capa(s) publicadas.")
            if e["type"] == "wms":
                by_name = {l["name"]: l for l in caps["layers"]}
                wanted = [n.strip() for n in e["layers"].split(",") if n.strip()]
                missing = [n for n in wanted if n not in by_name]
                no3857 = [n for n in wanted if n in by_name and not by_name[n]["webmercator"]]
                if missing:
                    _check(checks, "crs", "Capas y sistema de coordenadas", "fail",
                           "No existen en el servicio: " + ", ".join(missing))
                elif no3857:
                    _check(checks, "crs", "Capas y sistema de coordenadas", "fail",
                           "No se publican en EPSG:3857 (no alinearán con el mapa): " + ", ".join(no3857))
                else:
                    _check(checks, "crs", "Capas y sistema de coordenadas", "ok", "Capas encontradas y disponibles en EPSG:3857.")
            else:
                lyr = next((l for l in caps["layers"] if l["identifier"] == e.get("layer")), None)
                tms = next((t for t in (lyr or {}).get("tilematrixsets", []) if t["id"] == e.get("tilematrixset")), None)
                if not lyr:
                    _check(checks, "crs", "Capa y matriz de teselas", "fail", f"La capa «{e.get('layer')}» no existe en el servicio.")
                elif not tms:
                    _check(checks, "crs", "Capa y matriz de teselas", "fail",
                           f"La capa no usa la matriz «{e.get('tilematrixset')}».")
                elif not tms["webmercator"]:
                    _check(checks, "crs", "Capa y matriz de teselas", "fail",
                           "La matriz no es Web Mercator (EPSG:3857); no alineará con el mapa.")
                else:
                    _check(checks, "crs", "Capa y matriz de teselas", "ok", "Matriz Web Mercator compatible.")
                    if tms["prefix"] != (e.get("tilematrix_prefix") or ""):
                        suggest["tilematrix_prefix"] = tms["prefix"]
    else:
        _check(checks, "crs", "Sistema de coordenadas", "info",
               "Las teselas XYZ/REST se asumen en Web Mercator (EPSG:3857), el estándar de los mapas web.")

    lon, lat = PROBE_POINT
    if e.get("bounds"):
        w, s, ea, n = e["bounds"]
        lon, lat = (w + ea) / 2, (s + n) / 2
    zooms = _probe_zooms(probe_entry["minzoom"], probe_entry["maxzoom"])
    targets = []
    for z in zooms:
        x, y = _lonlat_to_tile(lon, lat, z)
        targets.append((z, x, y, upstream_tile_url(probe_entry, z, x, y)))
    from concurrent.futures import ThreadPoolExecutor

    # Con proxy las teselas las pide el servidor (sin Origin); directo, las pide el navegador del portal.
    tile_origin = "" if e.get("proxy") else origin
    origin_blocked = False

    def probe_all(tgts: List[Tuple[int, int, int, str]], org: str) -> List[Dict[str, Any]]:
        with ThreadPoolExecutor(max_workers=6) as pool:
            return list(pool.map(lambda t: _probe(t[3], org), tgts))

    results = probe_all(targets, tile_origin)
    ok_z = [t[0] for t, r in zip(targets, results) if r["mime"]]
    configured_scheme = "tms" if probe_entry.get("scheme") == "tms" else "xyz"
    if not ok_z and probe_entry["type"] == "xyz" and "{-y}" not in probe_entry["url"]:
        flipped = {**probe_entry, "scheme": "xyz" if configured_scheme == "tms" else "tms"}
        alt_targets = [(z, x, y, upstream_tile_url(flipped, z, x, y)) for z, x, y, _ in targets]
        alt = probe_all(alt_targets, tile_origin)
        if any(r["mime"] for r in alt):
            probe_entry, targets, results = flipped, alt_targets, alt
            ok_z = [t[0] for t, r in zip(targets, results) if r["mime"]]
    if not ok_z and tile_origin:
        alt = probe_all(targets, "")
        if any(r["mime"] for r in alt):
            origin_blocked, tile_origin, results = True, "", alt
            ok_z = [t[0] for t, r in zip(targets, results) if r["mime"]]
    first_err = next((r for r in results if not r["mime"]), None)
    if not ok_z:
        detail = first_err["error"] if first_err else "sin respuesta"
        _check(checks, "tiles", "Teselas", "fail",
               f"Ninguna tesela respondió con imagen ({detail}). Revise URL, capas y formato.")
        return {"ok": False, "checks": checks, "suggest": suggest, "sample_url": targets[0][3] if targets else ""}
    _check(checks, "tiles", "Teselas", "ok", f"Respondieron {len(ok_z)} de {len(targets)} teselas de prueba sobre la zona.")

    mimes = sorted({r["mime"] for r in results if r["mime"]})
    _check(checks, "formato", "Formato de imagen", "ok", ", ".join(mimes) + " (compatible con el mapa).")

    lo, hi = min(ok_z), max(ok_z)
    missing_hi = [z for z in zooms if z > hi]
    if missing_hi:
        _check(checks, "zoom", "Rango de zoom", "warn",
               f"Hay teselas de z{lo} a z{hi}; arriba de z{hi} no respondió. Se sugiere zoom máximo {hi}.")
        suggest["maxzoom"] = hi
    else:
        _check(checks, "zoom", "Rango de zoom", "ok", f"Hay teselas en todo el rango probado (z{lo}–z{hi}).")
    if lo > probe_entry["minzoom"]:
        suggest["minzoom"] = lo

    if probe_entry["type"] == "xyz":
        z = next((zz for zz in (8, 6, 9, 12) if probe_entry["minzoom"] <= zz <= probe_entry["maxzoom"]), None)
        if z is not None:
            x, y = _lonlat_to_tile(lon, lat, z)
            as_xyz = _probe(upstream_tile_url({**probe_entry, "scheme": "xyz"}, z, x, y), tile_origin)
            as_tms = _probe(upstream_tile_url({**probe_entry, "scheme": "tms"}, z, x, y), tile_origin)
            current = configured_scheme
            if as_xyz["mime"] and not as_tms["mime"]:
                detected = "xyz"
            elif as_tms["mime"] and not as_xyz["mime"]:
                detected = "tms"
            else:
                detected = None
            if detected and detected != current:
                _check(checks, "esquema", "Esquema de filas", "warn",
                       f"Las teselas parecen {detected.upper()}, pero está configurado {current.upper()}.")
                suggest["scheme"] = detected
            elif detected:
                _check(checks, "esquema", "Esquema de filas", "ok", f"{detected.upper()}, coincide con la configuración.")
            else:
                _check(checks, "esquema", "Esquema de filas", "info",
                       "No se pudo distinguir XYZ de TMS automáticamente; confírmelo en el minimapa.")

    if e.get("proxy"):
        _check(checks, "cors", "CORS (navegador)", "info", "No aplica: las teselas pasan por el servidor de GroSIG.")
    elif origin_blocked:
        _check(checks, "cors", "CORS (navegador)", "fail",
               "El origen rechaza las teselas pedidas desde el portal (solo responde al servidor). Active «Pasar por el servidor».")
        suggest["proxy"] = True
    else:
        acao = next((r["acao"] for r in results if r["mime"]), None)
        if acao and (acao == "*" or (origin and acao.rstrip("/") == origin.rstrip("/"))):
            _check(checks, "cors", "CORS (navegador)", "ok", f"El origen permite el uso directo (Access-Control-Allow-Origin: {acao}).")
        else:
            _check(checks, "cors", "CORS (navegador)", "fail",
                   "El origen no envía permiso CORS: el mapa saldría gris en el navegador. Active «Pasar por el servidor».")
            suggest["proxy"] = True

    ok = not any(c["status"] == "fail" for c in checks)
    return {"ok": ok, "checks": checks, "suggest": suggest}


def preview_source(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Fuente para probar un mapa aún no guardado (sin proxy: el proxy lee el catálogo)."""
    clean = normalize_custom({**entry, "proxy": False})
    return {
        "ok": True,
        "source": build_source(clean),
        "requires_internet": requires_internet(clean),
        "proxy_note": bool(entry.get("proxy")),
    }
