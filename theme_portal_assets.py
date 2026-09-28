"""Imágenes del portal (logos de cabecera, ícono de pestaña, banner de inicio).

Archivos en ``config/theme/assets/``; asignación a lugares en ``config/theme/branding.json``.
Lugar sin archivo = el portal conserva la imagen original de htdocs.
"""

from __future__ import annotations

import hashlib
import io
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config_io import load_json, save_json_atomic
from theme_catalog_loader import theme_catalog_path

MAX_BYTES = 5 * 1024 * 1024
_SAFE_NAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,120}$")
_MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
_PIL_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}

SLOTS: Dict[str, Dict[str, str]] = {
    "logo_left_claro": {
        "label": "Logo izquierdo (tema claro)",
        "help": "Cabecera, a la izquierda. Se ve con el tema claro.",
        "original": "assets/logos/INEGI%20Logotipo_5.png",
    },
    "logo_left_oscuro": {
        "label": "Logo izquierdo (tema oscuro)",
        "help": "Cabecera, a la izquierda. Se ve con el tema oscuro (use una versión clara del logo).",
        "original": "assets/logos/INEGI%20Logotipo_8.png",
    },
    "logo_right_claro": {
        "label": "Logo derecho (tema claro)",
        "help": "Cabecera, a la derecha.",
        "original": "assets/logos/snieg_b.png",
    },
    "logo_right_oscuro": {
        "label": "Logo derecho (tema oscuro)",
        "help": "Opcional. Si no se elige, se usa el del tema claro.",
        "original": "assets/logos/snieg_b.png",
    },
    "favicon": {
        "label": "Ícono de la pestaña del navegador",
        "help": "Imagen cuadrada (ideal 64×64 o 128×128 px).",
        "original": "icon.png",
    },
    "home_banner": {
        "label": "Banner de inicio",
        "help": "Opcional. Aparece arriba del panel derecho de la página principal.",
        "original": "",
    },
}


def assets_dir() -> Path:
    d = theme_catalog_path().parent / "assets"
    d.mkdir(parents=True, exist_ok=True)
    return d


def branding_path() -> Path:
    return theme_catalog_path().parent / "branding.json"


def _empty_branding() -> Dict[str, Any]:
    return {"version": 1, "slots": {}}


def load_portal_branding() -> Dict[str, Any]:
    path = branding_path()
    if not path.is_file():
        return _empty_branding()
    data = load_json(path)
    if not isinstance(data, dict):
        return _empty_branding()
    data.setdefault("version", 1)
    if not isinstance(data.get("slots"), dict):
        data["slots"] = {}
    return data


def safe_asset_name(name: str) -> str:
    safe = Path(str(name or "")).name.strip()
    if not safe or not _SAFE_NAME.match(safe) or Path(safe).suffix.lower() not in _MEDIA:
        raise ValueError("Nombre de imagen inválido (use letras, números, punto, guion; PNG/JPG/WEBP)")
    return safe


def asset_file(name: str) -> Tuple[Path, str]:
    safe = safe_asset_name(name)
    path = assets_dir() / safe
    if not path.is_file():
        raise FileNotFoundError(safe)
    return path, _MEDIA[path.suffix.lower()]


def _validate_link(link: str) -> str:
    v = str(link or "").strip()
    if not v:
        return ""
    if len(v) > 500 or not (v.startswith("https://") or v.startswith("/")) or v.startswith("//"):
        raise ValueError("El enlace del banner debe empezar con https:// o / (máx. 500 caracteres)")
    return v


def validate_portal_branding(data: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("BRANDING_INVALID: raíz debe ser objeto")
    slots_in = data.get("slots") or {}
    if not isinstance(slots_in, dict):
        raise ValueError("BRANDING_INVALID: slots debe ser objeto")
    out_slots: Dict[str, Dict[str, str]] = {}
    for slot, cfg in slots_in.items():
        if slot not in SLOTS:
            raise ValueError(f"BRANDING_SLOT_UNKNOWN:{slot}")
        if not isinstance(cfg, dict):
            raise ValueError(f"BRANDING_SLOT_INVALID:{slot}")
        file = str(cfg.get("file") or "").strip()
        if not file:
            continue
        asset_file(file)
        entry = {"file": safe_asset_name(file), "alt": str(cfg.get("alt") or "").strip()[:200]}
        if slot == "home_banner":
            entry["link"] = _validate_link(cfg.get("link") or "")
        out_slots[slot] = entry
    return {"version": 1, "slots": out_slots}


def save_portal_branding(data: Dict[str, Any]) -> Dict[str, Any]:
    validated = validate_portal_branding(data)
    save_json_atomic(branding_path(), validated)
    return validated


def _image_info(content: bytes) -> Tuple[Optional[str], Optional[int], Optional[int]]:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(content)) as im:
            fmt, w, h = im.format, int(im.width), int(im.height)
        with Image.open(io.BytesIO(content)) as im:
            im.verify()
        return fmt, w, h
    except Exception:
        return None, None, None


def list_assets() -> Dict[str, Any]:
    """Galería: huella, dimensiones, en qué lugares se usa y duplicados."""
    slots = load_portal_branding().get("slots") or {}
    usage: Dict[str, List[str]] = {}
    for slot, cfg in slots.items():
        f = (cfg or {}).get("file")
        if f:
            usage.setdefault(f, []).append(slot)
    items: List[Dict[str, Any]] = []
    for path in sorted(assets_dir().iterdir(), key=lambda p: p.name.lower()):
        if not path.is_file() or path.suffix.lower() not in _MEDIA:
            continue
        try:
            content = path.read_bytes()
            stat = path.stat()
        except OSError:
            continue
        _fmt, w, h = _image_info(content)
        items.append(
            {
                "name": path.name,
                "bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
                "width": w,
                "height": h,
                "mtime": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
                .replace(microsecond=0)
                .isoformat(),
                "used_in": usage.get(path.name, []),
            }
        )
    by_hash: Dict[str, List[str]] = {}
    for it in items:
        by_hash.setdefault(it["sha256"], []).append(it["name"])
    for it in items:
        it["duplicates"] = [n for n in by_hash[it["sha256"]] if n != it["name"]]
    on_disk = {it["name"] for it in items}
    missing = sorted({f for f in usage if f not in on_disk})
    return {"ok": True, "assets": items, "missing": missing}


def save_asset_upload(filename: str, content: bytes, *, overwrite: bool = False) -> Dict[str, Any]:
    name = safe_asset_name(filename)
    if not content or len(content) > MAX_BYTES:
        raise ValueError("Archivo vacío o demasiado grande (máx. 5 MB)")
    fmt, w, h = _image_info(content)
    expected = _PIL_FORMATS[Path(name).suffix.lower()]
    if fmt != expected:
        raise ValueError(f"El archivo no es una imagen {expected} válida")
    digest = hashlib.sha256(content).hexdigest()
    for existing in list_assets()["assets"]:
        if existing["sha256"] == digest:
            raise ValueError(f"Esa imagen ya existe como «{existing['name']}»; no se subió de nuevo")
    dest = assets_dir() / name
    if dest.is_file() and not overwrite:
        raise ValueError(f"Ya existe una imagen llamada «{name}»; confirme para reemplazarla")
    dest.write_bytes(content)
    return {"ok": True, "file": name, "width": w, "height": h, **list_assets()}


def delete_asset(name: str) -> Dict[str, Any]:
    path, _media = asset_file(name)
    slots = load_portal_branding().get("slots") or {}
    used = [s for s, cfg in slots.items() if (cfg or {}).get("file") == path.name]
    if used:
        labels = ", ".join(SLOTS[s]["label"] for s in used if s in SLOTS)
        raise ValueError(f"La imagen está en uso ({labels}); quítela de esos lugares antes de borrarla")
    path.unlink()
    return list_assets()


def public_branding_payload() -> Dict[str, Any]:
    """Para el portal: solo lugares con archivo existente, con URL pública."""
    slots = load_portal_branding().get("slots") or {}
    out: Dict[str, Dict[str, str]] = {}
    for slot, cfg in slots.items():
        f = (cfg or {}).get("file")
        if slot not in SLOTS or not f:
            continue
        try:
            path, _media = asset_file(f)
        except (ValueError, FileNotFoundError):
            continue
        v = int(path.stat().st_mtime)
        entry = {"url": f"/api/theme/assets/{path.name}?v={v}", "alt": cfg.get("alt") or ""}
        if slot == "home_banner":
            entry["link"] = cfg.get("link") or ""
        out[slot] = entry
    return {"ok": True, "slots": out}


def slots_meta() -> List[Dict[str, str]]:
    return [{"id": k, **v} for k, v in SLOTS.items()]
