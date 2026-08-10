"""Registro de iconos SVG/PNG/JPG custom en icons.json + assets/icons/map."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ICONS_JSON_PATHS = (
    Path("/config/visor/icons.json"),
    Path(__file__).resolve().parent.parent / "config" / "visor" / "icons.json",
)

_MAX_BYTES = 2_000_000


def _icons_json_path() -> Path:
    for candidate in ICONS_JSON_PATHS:
        if candidate.is_file():
            return candidate
    return ICONS_JSON_PATHS[0]


def _icons_map_dir() -> Path:
    env = os.getenv("VISOR_ICONS_MAP_DIR", "").strip()
    if env:
        return Path(env)
    here = Path(__file__).resolve().parent.parent
    return here / "htdocs" / "atlas_gro" / "assets" / "icons" / "map"


def _validate_icon_key(key: str) -> str:
    k = (key or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,48}", k):
        raise ValueError("INVALID_ICON_KEY")
    return k


def _detect_image_kind(content: bytes, filename: str = "") -> str:
    """Devuelve 'svg' | 'png' | 'jpg'."""
    name = (filename or "").lower()
    if content[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if content[:3] == b"\xff\xd8\xff":
        return "jpg"
    head = content[:4096].lstrip().decode("utf-8", errors="ignore")
    if "<svg" in head.lower() or name.endswith(".svg"):
        return "svg"
    if name.endswith(".png"):
        return "png"
    if name.endswith(".jpg") or name.endswith(".jpeg"):
        return "jpg"
    raise ValueError("UNSUPPORTED_ICON_FORMAT")


def _validate_image(content: bytes, kind: str) -> None:
    if not content or len(content) > _MAX_BYTES:
        raise ValueError("INVALID_ICON_SIZE")
    if kind == "svg":
        head = content[:4096].lstrip().decode("utf-8", errors="ignore")
        if "<svg" not in head:
            raise ValueError("INVALID_SVG")
    elif kind == "png" and content[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("INVALID_PNG")
    elif kind == "jpg" and content[:3] != b"\xff\xd8\xff":
        raise ValueError("INVALID_JPG")


_DANGEROUS_SVG_TAGS = (
    "script",
    "foreignobject",
    "iframe",
    "embed",
    "object",
    "use",
    "audio",
    "video",
)
_EVENT_HANDLER_RE = re.compile(
    r"\s+on[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.IGNORECASE
)
_JS_URL_RE = re.compile(
    r"(href|xlink:href)\s*=\s*(\"|\')\s*javascript:[^\"\']*(\"|\')",
    re.IGNORECASE,
)


def _sanitize_svg(content: bytes) -> bytes:
    """Elimina scripts, handlers y referencias javascript: antes de publicar el SVG."""
    text = content.decode("utf-8", errors="replace")
    for tag in _DANGEROUS_SVG_TAGS:
        text = re.sub(
            rf"<{tag}\b[^>]*>.*?</{tag}>",
            "",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        text = re.sub(rf"<{tag}\b[^>]*/>", "", text, flags=re.IGNORECASE)
    text = _EVENT_HANDLER_RE.sub("", text)
    text = _JS_URL_RE.sub(r'\1=""', text)
    return text.encode("utf-8")


def _normalize_svg_for_map(content: bytes) -> bytes:
    """Quita metadatos potrace y deja que viewBox defina la proporción."""
    text = content.decode("utf-8", errors="replace")
    text = re.sub(r"<!DOCTYPE[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<\?xml[^?]*\?>", "", text, flags=re.IGNORECASE)
    text = re.sub(r'\s+width="[^"]*"', "", text, count=1)
    text = re.sub(r'\s+height="[^"]*"', "", text, count=1)
    if "preserveAspectRatio" not in text:
        text = re.sub(
            r"<svg\b", '<svg preserveAspectRatio="xMidYMid meet"', text, count=1
        )
    return text.strip().encode("utf-8")


def _svg_viewbox_aspect(text: str) -> Optional[float]:
    m = re.search(
        r'viewBox\s*=\s*["\']?\s*[\d.]+\s+[\d.]+\s+([\d.]+)\s+([\d.]+)',
        text,
        flags=re.IGNORECASE,
    )
    if not m:
        return None
    w, h = float(m.group(1)), float(m.group(2))
    if w <= 0 or h <= 0:
        return None
    return w / h


def _png_aspect(content: bytes) -> Optional[float]:
    if len(content) < 24 or content[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    w = int.from_bytes(content[16:20], "big")
    h = int.from_bytes(content[20:24], "big")
    if w <= 0 or h <= 0:
        return None
    return w / h


def _prepare_file_bytes(content: bytes, kind: str) -> Tuple[bytes, Optional[float]]:
    if kind == "svg":
        sanitized = _sanitize_svg(content)
        normalized = _normalize_svg_for_map(sanitized)
        text_norm = normalized.decode("utf-8", errors="replace")
        return normalized, _svg_viewbox_aspect(text_norm)
    if kind == "png":
        return content, _png_aspect(content)
    return content, None


def register_custom_icon(
    icon_key: str,
    label: str,
    svg_content: bytes,
    overwrite: bool = False,
    *,
    filename: str = "",
) -> Dict[str, Any]:
    """Registra icono SVG, PNG o JPG. `svg_content` mantiene el nombre histórico (bytes del archivo)."""
    key = _validate_icon_key(icon_key)
    kind = _detect_image_kind(svg_content, filename)
    _validate_image(svg_content, kind)
    label_s = (label or key).strip()[:120] or key

    json_path = _icons_json_path()
    if not json_path.is_file():
        raise RuntimeError("ICONS_JSON_NOT_FOUND")

    data = json.loads(json_path.read_text(encoding="utf-8"))
    icons = data.setdefault("icons", {})
    if key in icons and not overwrite:
        raise ValueError(f"ICON_EXISTS:{key}")

    ext = {"svg": ".svg", "png": ".png", "jpg": ".jpg"}[kind]
    file_name = key.replace("_", "-") + ext
    map_id = f"atlas-{key.replace('_', '-')}"
    file_bytes, aspect = _prepare_file_bytes(svg_content, kind)
    is_tall_pin = aspect is not None and aspect < 0.92
    prev = icons.get(key) or {}
    next_version = int(prev.get("version") or 0) + 1 if key in icons else 1
    icons[key] = {
        "id": map_id,
        "file": file_name,
        "label": label_s,
        "format": kind,
        "size_profile": "pin_zoom" if is_tall_pin else "standard_zoom",
        "logical_px": 32,
        "max_scale": 2.63,
        "supersample": 4,
        "texture_anchor": "bottom" if is_tall_pin else "center",
        "version": next_version,
    }

    map_dir = _icons_map_dir()
    map_dir.mkdir(parents=True, exist_ok=True)
    # Evitar dejar .svg huérfano si se reemplaza por raster (o viceversa)
    for old_ext in (".svg", ".png", ".jpg", ".jpeg", ".webp"):
        old = map_dir / (key.replace("_", "-") + old_ext)
        if old.is_file() and old.name != file_name:
            try:
                old.unlink()
            except OSError:
                pass
    (map_dir / file_name).write_bytes(file_bytes)
    json_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    return {
        "icon_key": key,
        "label": label_s,
        "file": file_name,
        "id": map_id,
        "format": kind,
        "version": next_version,
        "texture_anchor": icons[key]["texture_anchor"],
    }
