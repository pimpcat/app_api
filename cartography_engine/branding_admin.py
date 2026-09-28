"""Admin branding Cartography Studio (tiras / logo / institución / advertencias / fechas)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from cartography_engine.branding import (
    branding_file_path,
    branding_updated_at_iso,
    clear_branding_cache,
    get_branding,
    resolve_logo_paths,
)
from cartography_engine.symbols.legal_texts import (
    ADVERTENCIA_TEXT,
    FECHA_ACTUALIZACION_DEFAULT,
    resolve_advertencia,
    resolve_fecha_actualizacion,
)
from cartography_engine.templates_loader import list_template_ids

_SAFE_LOGO = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,120}$")


def _logos_dir() -> Path:
    branding = get_branding()
    d = Path(branding["logos_dir"])
    d.mkdir(parents=True, exist_ok=True)
    return d


def branding_admin_snapshot() -> Dict[str, Any]:
    clear_branding_cache()
    b = get_branding()
    logos_found = [p.name for p in resolve_logo_paths()]
    return {
        "ok": True,
        "branding": {
            "brand_line": b.get("brand_line") or "",
            "engine_line": b.get("engine_line") or "",
            "logos": list(b.get("logos") or []),
            "fallback_labels": list(b.get("fallback_labels") or []),
            "advertencia": resolve_advertencia(),
            "fecha_actualizacion": resolve_fecha_actualizacion(),
            "primary_logo": b.get("primary_logo") or "",
            "logo_bg_mode": b.get("logo_bg_mode") or "umbral",
        },
        "logos_on_disk": logos_found,
        "branding_path": str(branding_file_path()),
        "branding_updated_at": branding_updated_at_iso(),
        "templates_count": len(list_template_ids()),
        "defaults": {
            "advertencia": ADVERTENCIA_TEXT,
            "fecha_actualizacion": FECHA_ACTUALIZACION_DEFAULT,
        },
    }


def save_branding_admin(payload: Dict[str, Any]) -> Dict[str, Any]:
    path = branding_file_path()
    current: Dict[str, Any] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                current = raw
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            current = {}

    brand_line = str(payload.get("brand_line") or current.get("brand_line") or "").strip()
    engine_line = str(payload.get("engine_line") or current.get("engine_line") or "").strip()
    advertencia = str(payload.get("advertencia") or "").strip()
    fecha = str(payload.get("fecha_actualizacion") or "").strip()

    logos_in = payload.get("logos")
    if isinstance(logos_in, list) and logos_in:
        logos = [str(x).strip() for x in logos_in if str(x).strip()]
    else:
        logos = list(current.get("logos") or ["cesieg.png"])

    labels_in = payload.get("fallback_labels")
    if isinstance(labels_in, list) and labels_in:
        labels = [str(x).strip() for x in labels_in if str(x).strip()]
    else:
        labels = list(current.get("fallback_labels") or ["CESIEG"])

    if not brand_line:
        raise ValueError("brand_line requerido")
    if not advertencia:
        advertencia = ADVERTENCIA_TEXT
    if not fecha:
        fecha = FECHA_ACTUALIZACION_DEFAULT

    out = {
        "brand_line": brand_line,
        "engine_line": engine_line or "GroSIG Cartography Engine",
        "logos": logos,
        "fallback_labels": labels,
        "advertencia": advertencia,
        "fecha_actualizacion": fecha,
    }
    primary = str(payload.get("primary_logo", current.get("primary_logo")) or "").strip()
    if primary:
        out["primary_logo"] = primary
    bg_mode = payload.get("logo_bg_mode", current.get("logo_bg_mode"))
    if bg_mode == "bordes":
        out["logo_bg_mode"] = bg_mode

    path.parent.mkdir(parents=True, exist_ok=True)
    from config_io import save_json_atomic

    io_result = save_json_atomic(path, out)
    clear_branding_cache()
    return {
        "ok": True,
        "branding": out,
        "branding_path": io_result["path"],
        "backup": io_result.get("backup") or io_result.get("rolling_backup"),
        "branding_updated_at": branding_updated_at_iso(),
    }


AUTO_BACKUP_PROFILE = "respaldo-automatico"
_MAX_PROFILES = 50


def _profiles_dir() -> Path:
    d = branding_file_path().parent / "branding_profiles"
    d.mkdir(parents=True, exist_ok=True)
    return d


def profile_slug(name: str) -> str:
    import unicodedata

    base = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")[:60]
    if not slug:
        raise ValueError("Nombre de perfil inválido")
    return slug


def _profile_path(slug: str) -> Path:
    if not re.match(r"^[a-z0-9][a-z0-9-]{0,59}$", str(slug or "")):
        raise ValueError("Perfil inválido")
    return _profiles_dir() / f"{slug}.json"


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def list_branding_profiles() -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    for path in sorted(_profiles_dir().glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict):
            continue
        b = raw.get("branding") if isinstance(raw.get("branding"), dict) else {}
        items.append(
            {
                "slug": path.stem,
                "name": raw.get("name") or path.stem,
                "saved_at": raw.get("saved_at"),
                "saved_by": raw.get("saved_by"),
                "auto": path.stem == AUTO_BACKUP_PROFILE,
                "brand_line": b.get("brand_line") or "",
                "logos": list(b.get("logos") or []),
                "fecha_actualizacion": b.get("fecha_actualizacion") or "",
            }
        )
    items.sort(key=lambda x: (x["auto"], str(x["name"]).lower()))
    return {"ok": True, "profiles": items}


def _write_profile(slug: str, name: str, branding: Dict[str, Any], user: Optional[str]) -> Dict[str, Any]:
    from config_io import save_json_atomic

    data = {
        "name": name,
        "saved_at": _now_iso(),
        "saved_by": user,
        "branding": branding,
    }
    save_json_atomic(_profile_path(slug), data)
    return data


def save_branding_profile(
    name: str, *, user: Optional[str] = None, overwrite: bool = False
) -> Dict[str, Any]:
    """Guarda el branding vigente como perfil con nombre."""
    label = str(name or "").strip()[:80]
    slug = profile_slug(label)
    if slug == AUTO_BACKUP_PROFILE:
        raise ValueError("Ese nombre está reservado para el respaldo automático")
    path = _profile_path(slug)
    if path.is_file() and not overwrite:
        raise ValueError(f"Ya existe un perfil «{label}»; confirme para sobrescribir")
    if not path.is_file() and len(list(_profiles_dir().glob("*.json"))) >= _MAX_PROFILES:
        raise ValueError(f"Máximo {_MAX_PROFILES} perfiles")
    branding = dict(branding_admin_snapshot()["branding"])
    _write_profile(slug, label, branding, user)
    return {"ok": True, "slug": slug, "name": label, **list_branding_profiles()}


def apply_branding_profile(slug: str, *, user: Optional[str] = None) -> Dict[str, Any]:
    """Aplica un perfil: respalda el branding vigente y lo sustituye."""
    path = _profile_path(slug)
    if not path.is_file():
        raise ValueError("Perfil no encontrado")
    raw = json.loads(path.read_text(encoding="utf-8"))
    branding = raw.get("branding") if isinstance(raw, dict) else None
    if not isinstance(branding, dict):
        raise ValueError("Perfil dañado")
    if slug != AUTO_BACKUP_PROFILE:
        _write_profile(
            AUTO_BACKUP_PROFILE,
            "Respaldo automático (antes de aplicar un perfil)",
            dict(branding_admin_snapshot()["branding"]),
            user,
        )
    result = save_branding_admin(dict(branding))
    on_disk = {p.name for p in resolve_logo_paths()}
    missing = [x for x in branding.get("logos") or [] if x not in on_disk]
    return {
        **result,
        "applied": slug,
        "missing_logos": missing,
        **list_branding_profiles(),
    }


def delete_branding_profile(slug: str) -> Dict[str, Any]:
    path = _profile_path(slug)
    if not path.is_file():
        raise ValueError("Perfil no encontrado")
    path.unlink()
    return {"ok": True, "deleted": slug, **list_branding_profiles()}


_LOGO_EXTS = (".png", ".jpg", ".jpeg", ".webp")
_LOGO_MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def _sha256(content: bytes) -> str:
    import hashlib

    return hashlib.sha256(content).hexdigest()


def _image_size(path: Path) -> tuple[Optional[int], Optional[int]]:
    try:
        from PIL import Image

        with Image.open(path) as im:
            return int(im.width), int(im.height)
    except Exception:
        return None, None


def list_logo_files() -> Dict[str, Any]:
    """Galería: logos en ``assets/logos`` con huella, dimensiones y si están en uso."""
    from datetime import datetime, timezone

    in_use = [str(x) for x in (get_branding().get("logos") or [])]
    items: List[Dict[str, Any]] = []
    for path in sorted(_logos_dir().iterdir(), key=lambda p: p.name.lower()):
        if not path.is_file() or path.suffix.lower() not in _LOGO_EXTS:
            continue
        try:
            content = path.read_bytes()
            stat = path.stat()
        except OSError:
            continue
        w, h = _image_size(path)
        items.append(
            {
                "name": path.name,
                "bytes": len(content),
                "sha256": _sha256(content),
                "width": w,
                "height": h,
                "mtime": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
                .replace(microsecond=0)
                .isoformat(),
                "in_use": path.name in in_use,
                "order": in_use.index(path.name) + 1 if path.name in in_use else None,
            }
        )
    by_hash: Dict[str, List[str]] = {}
    for it in items:
        by_hash.setdefault(it["sha256"], []).append(it["name"])
    for it in items:
        it["duplicates"] = [n for n in by_hash[it["sha256"]] if n != it["name"]]
    missing = [n for n in in_use if n not in {it["name"] for it in items}]

    from cartography_engine.logo_processing import analyze_logo, current_bg_mode, primary_logo_path

    bg_mode = current_bg_mode()
    primary = primary_logo_path()
    primary_name = primary.name if primary else None
    logos_dir = _logos_dir()
    for it in items:
        it["primary"] = it["name"] == primary_name
        it["check"] = analyze_logo(logos_dir / it["name"], bg_mode)
    return {
        "ok": True,
        "logos": items,
        "in_use": in_use,
        "missing_in_use": missing,
        "primary_logo": primary_name,
        "primary_configured": str(get_branding().get("primary_logo") or ""),
        "bg_mode": bg_mode,
        "usage": {
            "tira_croquis_condensado": primary_name,
            "encabezado_hojas": [p.name for p in resolve_logo_paths()],
        },
    }


def update_logo_settings(
    *, primary_logo: Optional[str] = None, bg_mode: Optional[str] = None
) -> Dict[str, Any]:
    """Logo principal (tira/croquis/condensado) y modo de quitar fondo."""
    from cartography_engine.logo_processing import BG_MODES

    snap = branding_admin_snapshot()
    branding = dict(snap["branding"])
    if primary_logo is not None:
        name = str(primary_logo).strip()
        if name:
            logo_file(name)
            logos = list(branding.get("logos") or [])
            if name not in logos:
                logos.insert(0, name)
                branding["logos"] = logos
        branding["primary_logo"] = name
    if bg_mode is not None:
        if bg_mode not in BG_MODES:
            raise ValueError(f"Modo de fondo inválido (use {', '.join(BG_MODES)})")
        branding["logo_bg_mode"] = bg_mode
    save_branding_admin(branding)
    return {"ok": True, **list_logo_files()}


def logo_file(name: str) -> tuple[Path, str]:
    safe = Path(str(name or "")).name
    if not safe or not _SAFE_LOGO.match(safe) or Path(safe).suffix.lower() not in _LOGO_EXTS:
        raise ValueError("Nombre de logo inválido")
    path = _logos_dir() / safe
    if not path.is_file():
        raise FileNotFoundError(safe)
    return path, _LOGO_MEDIA[path.suffix.lower()]


def set_logo_in_use(name: str, in_use: bool) -> Dict[str, Any]:
    """Añade/quita un logo existente de la lista de las tiras (sin subir nada)."""
    logo_file(name)
    snap = branding_admin_snapshot()
    branding = dict(snap["branding"])
    logos = [x for x in branding.get("logos") or [] if x != name]
    if in_use:
        logos.append(name)
    elif not logos:
        raise ValueError("Debe quedar al menos un logo en uso")
    elif branding.get("primary_logo") == name:
        branding["primary_logo"] = ""
    branding["logos"] = logos
    save_branding_admin(branding)
    return {"ok": True, **list_logo_files()}


def save_logo_upload(filename: str, content: bytes, *, overwrite: bool = False) -> Dict[str, Any]:
    name = Path(filename or "").name.strip()
    if not name or not _SAFE_LOGO.match(name):
        raise ValueError("Nombre de archivo inválido")
    lower = name.lower()
    if not lower.endswith(_LOGO_EXTS):
        raise ValueError("Solo PNG/JPG/WEBP")
    if not content or len(content) > 5 * 1024 * 1024:
        raise ValueError("Archivo vacío o demasiado grande (máx. 5 MB)")

    digest = _sha256(content)
    for existing in list_logo_files()["logos"]:
        if existing["sha256"] == digest:
            raise ValueError(
                f"Ese archivo ya existe como «{existing['name']}» (contenido idéntico); no se subió"
            )
    dest = _logos_dir() / name
    if dest.is_file() and not overwrite:
        raise ValueError(
            f"Ya existe un logo llamado «{name}» con otro contenido; confirme para sobrescribir"
        )
    dest.write_bytes(content)

    snap = branding_admin_snapshot()
    branding = dict(snap["branding"])
    logos = list(branding.get("logos") or [])
    if name not in logos:
        logos.append(name)
        branding["logos"] = logos
        save_branding_admin(branding)

    clear_branding_cache()
    return {
        "ok": True,
        "file": name,
        "logos": get_branding().get("logos") or [],
        "logos_on_disk": [p.name for p in resolve_logo_paths()],
    }
