"""Temas guardados con nombre (colores + imágenes del portal) en ``config/theme/profiles/``."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from config_io import save_json_atomic
from theme_catalog_loader import load_theme_catalog_raw, theme_catalog_path
from theme_catalog_writer import save_theme_catalog
from theme_portal_assets import SLOTS, assets_dir, load_portal_branding, save_portal_branding

AUTO_BACKUP = "respaldo-automatico"
_MAX_PROFILES = 50
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")


def _profiles_dir() -> Path:
    d = theme_catalog_path().parent / "profiles"
    d.mkdir(parents=True, exist_ok=True)
    return d


def profile_slug(name: str) -> str:
    base = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")[:60]
    if not slug:
        raise ValueError("Nombre de tema inválido")
    return slug


def _profile_path(slug: str) -> Path:
    if not _SLUG_RE.match(str(slug or "")):
        raise ValueError("Tema guardado inválido")
    return _profiles_dir() / f"{slug}.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _swatch(catalog: Dict[str, Any], theme: str) -> Dict[str, str]:
    tok = ((catalog.get("themes") or {}).get(theme) or {}).get("tokens") or {}
    return {
        "shell": str(tok.get("--shell-bg") or ""),
        "card": str(tok.get("--card-background") or ""),
        "text": str(tok.get("--text") or ""),
        "accent": f"rgb({tok['--accent-rgb']})" if tok.get("--accent-rgb") else "",
    }


def list_theme_profiles() -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    for path in sorted(_profiles_dir().glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict) or not isinstance(raw.get("catalog"), dict):
            continue
        cat = raw["catalog"]
        items.append(
            {
                "slug": path.stem,
                "name": raw.get("name") or path.stem,
                "saved_at": raw.get("saved_at"),
                "saved_by": raw.get("saved_by"),
                "auto": path.stem == AUTO_BACKUP,
                "default_theme": cat.get("default_theme") or "claro",
                "swatches": {"claro": _swatch(cat, "claro"), "oscuro": _swatch(cat, "oscuro")},
                "images": sorted(((raw.get("branding") or {}).get("slots") or {}).keys()),
            }
        )
    items.sort(key=lambda x: (x["auto"], str(x["name"]).lower()))
    return {"ok": True, "profiles": items}


def _write_profile(slug: str, name: str, user: Optional[str]) -> None:
    data = {
        "name": name,
        "saved_at": _now_iso(),
        "saved_by": user,
        "catalog": load_theme_catalog_raw(),
        "branding": load_portal_branding(),
    }
    save_json_atomic(_profile_path(slug), data)


def save_theme_profile(name: str, *, user: Optional[str] = None, overwrite: bool = False) -> Dict[str, Any]:
    """Guarda el tema publicado (colores + imágenes) con un nombre."""
    label = str(name or "").strip()[:80]
    slug = profile_slug(label)
    if slug == AUTO_BACKUP:
        raise ValueError("Ese nombre está reservado para el respaldo automático")
    path = _profile_path(slug)
    if path.is_file() and not overwrite:
        raise ValueError(f"Ya existe un tema guardado «{label}»; confirme para sobrescribir")
    if not path.is_file() and len(list(_profiles_dir().glob("*.json"))) >= _MAX_PROFILES:
        raise ValueError(f"Máximo {_MAX_PROFILES} temas guardados")
    _write_profile(slug, label, user)
    return {"ok": True, "slug": slug, "name": label, **list_theme_profiles()}


def apply_theme_profile(slug: str, *, user: Optional[str] = None) -> Dict[str, Any]:
    """Aplica un tema guardado; antes respalda el vigente como «respaldo automático»."""
    path = _profile_path(slug)
    if not path.is_file():
        raise ValueError("Tema guardado no encontrado")
    raw = json.loads(path.read_text(encoding="utf-8"))
    catalog = raw.get("catalog") if isinstance(raw, dict) else None
    if not isinstance(catalog, dict):
        raise ValueError("Tema guardado dañado")
    if slug != AUTO_BACKUP:
        _write_profile(AUTO_BACKUP, "Respaldo automático (antes de aplicar un tema)", user)
    save_theme_catalog(catalog)

    slots = ((raw.get("branding") or {}).get("slots") or {}) if isinstance(raw.get("branding"), dict) else {}
    kept: Dict[str, Any] = {}
    missing: List[str] = []
    adir = assets_dir()
    for slot, cfg in slots.items():
        f = str((cfg or {}).get("file") or "")
        if slot in SLOTS and f and (adir / Path(f).name).is_file():
            kept[slot] = cfg
        elif f:
            missing.append(f)
    save_portal_branding({"slots": kept})
    return {"ok": True, "applied": slug, "missing_images": sorted(set(missing)), **list_theme_profiles()}


def delete_theme_profile(slug: str) -> Dict[str, Any]:
    path = _profile_path(slug)
    if not path.is_file():
        raise ValueError("Tema guardado no encontrado")
    path.unlink()
    return {"ok": True, "deleted": slug, **list_theme_profiles()}
