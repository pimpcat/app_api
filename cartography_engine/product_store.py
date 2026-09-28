"""
Product Store P2 — draft / versions / publish / restore (filesystem).

Active = templates/{template_id}.json (lo que consume generate de producción).
Drafts y versiones viven bajo product_store_dir/{template_id}/ y NO afectan
/api/cartography/generate hasta publish explícito.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from cartography_engine.config import get_cartography_settings
from cartography_engine.models import CartographyError
from cartography_engine.product_registry import (
    NON_OFFICIAL_TEMPLATE_IDS,
    OFFICIAL_PRODUCTS,
    product_meta,
    resolve_product_key,
    template_belongs_to_official,
)
from cartography_engine.template_schema_v1 import validate_template_v1
from cartography_engine.templates_loader import load_template

_SAFE_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,120}$")
_SCHEMA_META_KEYS = frozenset(
    {"_schema_version", "_schema_ok", "_schema_warnings", "_product_key"}
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _store_root() -> Path:
    root: Path = get_cartography_settings()["product_store_dir"]
    root.mkdir(parents=True, exist_ok=True)
    return root


def _assert_safe_id(value: str, *, label: str = "id") -> str:
    s = str(value or "").strip()
    if not s or not _SAFE_ID.match(s) or ".." in s:
        raise CartographyError("INVALID_ID", f"{label} inválido: {value}", status_code=400)
    return s


def resolve_template_id_for_product(
    product_key: str,
    template_id: Optional[str] = None,
) -> str:
    """Elige template_id editable: explícito o primary del producto."""
    key = _assert_safe_id(product_key, label="product_key")
    meta = product_meta(key)
    if not meta:
        # Permitir template_id directo si es oficial
        if template_belongs_to_official(key):
            return key
        raise CartographyError(
            "UNSUPPORTED_PRODUCT",
            f"Producto no oficial: {key}",
            status_code=404,
        )
    if template_id:
        tid = _assert_safe_id(template_id, label="template_id")
        if tid not in meta["template_ids"]:
            raise CartographyError(
                "TEMPLATE_NOT_IN_PRODUCT",
                f"Plantilla {tid} no pertenece a {key}",
                status_code=400,
            )
        return tid
    return str(meta["primary_template_id"])


def _template_dir(template_id: str) -> Path:
    tid = _assert_safe_id(template_id, label="template_id")
    d = _store_root() / tid
    d.mkdir(parents=True, exist_ok=True)
    (d / "versions").mkdir(parents=True, exist_ok=True)
    return d


def _meta_path(template_id: str) -> Path:
    return _template_dir(template_id) / "meta.json"


def _draft_path(template_id: str) -> Path:
    return _template_dir(template_id) / "draft.json"


def _factory_path(template_id: str) -> Path:
    """Canónico por plantilla: factory_templates/{id}.json (inmutable ante publish)."""
    root: Path = get_cartography_settings()["factory_templates_dir"]
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{template_id}.json"


def _version_path(template_id: str, version: int) -> Path:
    return _template_dir(template_id) / "versions" / f"v{int(version):04d}.json"


def _active_path(template_id: str) -> Path:
    root: Path = get_cartography_settings()["templates_dir"]
    return root / f"{template_id}.json"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CartographyError(
            "NOT_FOUND", f"Archivo no encontrado: {path.name}", status_code=404
        ) from exc
    except json.JSONDecodeError as exc:
        raise CartographyError(
            "INVALID_JSON", f"JSON inválido en {path.name}: {exc}", status_code=400
        ) from exc
    if not isinstance(data, dict):
        raise CartographyError("INVALID_JSON", f"{path.name} debe ser objeto JSON")
    return data


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def _strip_runtime_meta(template: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in template.items() if k not in _SCHEMA_META_KEYS}


def _load_meta(template_id: str) -> dict[str, Any]:
    path = _meta_path(template_id)
    if not path.is_file():
        return {
            "template_id": template_id,
            "product_key": resolve_product_key(template_id),
            "active_version": 0,
            "next_version": 1,
            "has_draft": False,
            "draft_updated_at": None,
            "published_at": None,
            "published_by": None,
            "last_comment": None,
        }
    meta = _read_json(path)
    meta.setdefault("template_id", template_id)
    meta.setdefault("product_key", resolve_product_key(template_id))
    meta.setdefault("active_version", 0)
    meta.setdefault("next_version", 1)
    meta.setdefault("has_draft", _draft_path(template_id).is_file())
    return meta


def _save_meta(template_id: str, meta: dict[str, Any]) -> dict[str, Any]:
    meta = dict(meta)
    meta["template_id"] = template_id
    meta["product_key"] = resolve_product_key(template_id)
    meta["has_draft"] = _draft_path(template_id).is_file()
    meta["updated_at"] = _utc_now_iso()
    _write_json(_meta_path(template_id), meta)
    return meta


def ensure_editable_template(template_id: str) -> str:
    tid = _assert_safe_id(template_id, label="template_id")
    if tid in NON_OFFICIAL_TEMPLATE_IDS:
        raise CartographyError(
            "NOT_EDITABLE",
            f"Plantilla no editable en Studio: {tid}",
            status_code=400,
        )
    if not template_belongs_to_official(tid):
        raise CartographyError(
            "UNSUPPORTED_PRODUCT",
            f"Plantilla no oficial: {tid}",
            status_code=404,
        )
    if not _active_path(tid).is_file():
        raise CartographyError(
            "TEMPLATE_NOT_FOUND",
            f"Plantilla activa no encontrada: {tid}",
            status_code=404,
        )
    return tid


def load_active_template(template_id: str) -> dict[str, Any]:
    tid = ensure_editable_template(template_id)
    return _strip_runtime_meta(load_template(tid, validate=False))


def ensure_factory_baseline(template_id: str, *, force: bool = False) -> dict[str, Any]:
    """
    Congela una copia canónica la primera vez (desde active actual).
    publish() nunca escribe en factory_templates/. force=True recaptura (ops).
    """
    tid = ensure_editable_template(template_id)
    path = _factory_path(tid)
    seeded = False
    if force or not path.is_file():
        active = load_active_template(tid)
        _write_json(path, active)
        seeded = True
    return {
        "ok": True,
        "template_id": tid,
        "factory_path": str(path),
        "seeded": seeded,
        "forced": bool(force),
    }


def load_factory_template(template_id: str) -> dict[str, Any]:
    tid = ensure_editable_template(template_id)
    ensure_factory_baseline(tid, force=False)
    data = _strip_runtime_meta(_read_json(_factory_path(tid)))
    data.setdefault("id", tid)
    return data


def restore_to_factory(
    template_id: str,
    *,
    comment: Optional[str] = None,
    user: Optional[str] = None,
    as_draft: bool = True,
) -> dict[str, Any]:
    """
    Vuelve al producto canónico GroSIG.
    Por defecto solo draft (no toca active hasta Publicar).
    """
    tid = ensure_editable_template(template_id)
    payload = load_factory_template(tid)
    note = (comment or "restore canónico / fábrica").strip()[:500]
    if as_draft:
        result = save_draft(tid, payload, comment=note, user=user, require_valid=True)
        result["restored_factory"] = True
        result["as_draft"] = True
        return result
    save_draft(tid, payload, comment=note, user=user, require_valid=True)
    result = publish_draft(tid, comment=note, user=user)
    result["restored_factory"] = True
    result["as_draft"] = False
    return result


def get_or_create_draft(template_id: str) -> dict[str, Any]:
    """Devuelve draft existente o clona active (sin escribir hasta save)."""
    tid = ensure_editable_template(template_id)
    ensure_factory_baseline(tid, force=False)
    path = _draft_path(tid)
    if path.is_file():
        draft = _strip_runtime_meta(_read_json(path))
        source = "draft"
    else:
        draft = load_active_template(tid)
        source = "active_clone"
    draft.setdefault("id", tid)
    return {
        "ok": True,
        "template_id": tid,
        "product_key": resolve_product_key(tid),
        "source": source,
        "has_draft": path.is_file(),
        "has_factory": _factory_path(tid).is_file(),
        "meta": _load_meta(tid),
        "template": draft,
    }


def validate_template_payload(
    template: dict[str, Any],
    *,
    template_id: str,
) -> dict[str, Any]:
    tid = ensure_editable_template(template_id)
    data = _strip_runtime_meta(dict(template))
    data["id"] = tid
    report = validate_template_v1(data, template_id=tid, strict_official=True)
    return {
        "ok": report.ok,
        "template_id": tid,
        "product_key": report.product_key or resolve_product_key(tid),
        "report": report.to_dict(),
    }


def save_draft(
    template_id: str,
    template: dict[str, Any],
    *,
    comment: Optional[str] = None,
    user: Optional[str] = None,
    require_valid: bool = True,
) -> dict[str, Any]:
    tid = ensure_editable_template(template_id)
    data = _strip_runtime_meta(dict(template))
    data["id"] = tid
    validation = validate_template_payload(data, template_id=tid)
    if require_valid and not validation["ok"]:
        raise CartographyError(
            "TEMPLATE_SCHEMA_INVALID",
            "Draft no cumple Schema v1: "
            + "; ".join(validation["report"].get("errors") or ["error"]),
            status_code=400,
        )
    _write_json(_draft_path(tid), data)
    meta = _load_meta(tid)
    meta["has_draft"] = True
    meta["draft_updated_at"] = _utc_now_iso()
    meta["draft_updated_by"] = user
    if comment:
        meta["last_comment"] = str(comment).strip()[:500]
    meta = _save_meta(tid, meta)
    return {
        "ok": True,
        "template_id": tid,
        "product_key": resolve_product_key(tid),
        "meta": meta,
        "validation": validation,
        "template": data,
    }


def discard_draft(template_id: str) -> dict[str, Any]:
    tid = ensure_editable_template(template_id)
    path = _draft_path(tid)
    if path.is_file():
        path.unlink()
    meta = _load_meta(tid)
    meta["has_draft"] = False
    meta["draft_updated_at"] = None
    meta = _save_meta(tid, meta)
    return {"ok": True, "template_id": tid, "meta": meta}


def list_versions(template_id: str) -> dict[str, Any]:
    tid = ensure_editable_template(template_id)
    meta = _load_meta(tid)
    versions_dir = _template_dir(tid) / "versions"
    items: list[dict[str, Any]] = []
    if versions_dir.is_dir():
        for path in sorted(versions_dir.glob("v*.json")):
            m = re.match(r"^v(\d+)\.json$", path.name)
            if not m:
                continue
            ver = int(m.group(1))
            sidecar = path.with_suffix(".meta.json")
            info: dict[str, Any] = {
                "version": ver,
                "filename": path.name,
                "bytes": path.stat().st_size,
                "mtime": datetime.fromtimestamp(
                    path.stat().st_mtime, tz=timezone.utc
                )
                .replace(microsecond=0)
                .isoformat(),
                "is_active": ver == int(meta.get("active_version") or 0),
            }
            if sidecar.is_file():
                try:
                    info.update(_read_json(sidecar))
                except CartographyError:
                    pass
            items.append(info)
    return {
        "ok": True,
        "template_id": tid,
        "product_key": resolve_product_key(tid),
        "meta": meta,
        "versions": items,
    }


def load_version(template_id: str, version: int) -> dict[str, Any]:
    tid = ensure_editable_template(template_id)
    path = _version_path(tid, version)
    if not path.is_file():
        raise CartographyError(
            "VERSION_NOT_FOUND",
            f"Versión v{int(version):04d} no existe para {tid}",
            status_code=404,
        )
    return _strip_runtime_meta(_read_json(path))


def load_template_side(template_id: str, side: str) -> tuple[Optional[dict[str, Any]], str]:
    """Solo lectura: ``draft`` | ``active`` | ``factory`` | ``v<N>``. Draft ausente → None."""
    tid = ensure_editable_template(template_id)
    s = str(side or "").strip().lower()
    if s == "draft":
        path = _draft_path(tid)
        if not path.is_file():
            return None, "draft"
        return _strip_runtime_meta(_read_json(path)), "draft"
    if s == "active":
        meta = _load_meta(tid)
        ver = int(meta.get("active_version") or 0)
        return load_active_template(tid), f"publicado (v{ver})" if ver else "publicado"
    if s == "factory":
        return load_factory_template(tid), "canónico (fábrica)"
    m = re.match(r"^v(\d{1,6})$", s)
    if m:
        ver = int(m.group(1))
        return load_version(tid, ver), f"v{ver}"
    raise CartographyError(
        "INVALID_DIFF_SIDE",
        f"Lado de comparación inválido: {side} (draft | active | factory | vN)",
        status_code=400,
    )


def diff_sides(
    template_id: str, *, left: str = "active", right: str = "draft"
) -> dict[str, Any]:
    """Diff legible ``left`` → ``right`` (default: lo publicado → draft)."""
    from cartography_engine.template_diff import diff_templates

    tid = ensure_editable_template(template_id)
    before, left_label = load_template_side(tid, left)
    after, right_label = load_template_side(tid, right)
    base = {
        "template_id": tid,
        "product_key": resolve_product_key(tid),
        "left": {"side": left, "label": left_label},
        "right": {"side": right, "label": right_label},
    }
    if before is None or after is None:
        missing = left_label if before is None else right_label
        return {
            "ok": True,
            **base,
            "missing": missing,
            "total": 0,
            "identical": True,
            "sections": [],
            "layers": {"added": [], "removed": [], "moved": [], "changed": []},
        }
    return {**diff_templates(before, after), **base}


def _archive_active_as_version(
    template_id: str,
    *,
    version: int,
    comment: Optional[str],
    user: Optional[str],
    status: str,
) -> None:
    active = load_active_template(template_id)
    _write_json(_version_path(template_id, version), active)
    _write_json(
        _version_path(template_id, version).with_suffix(".meta.json"),
        {
            "version": version,
            "status": status,
            "comment": (comment or "").strip()[:500] or None,
            "created_by": user,
            "created_at": _utc_now_iso(),
        },
    )


def publish_draft(
    template_id: str,
    *,
    comment: Optional[str] = None,
    user: Optional[str] = None,
) -> dict[str, Any]:
    """
    Publica draft → active (templates/*.json).
    Versiona el active previo (si next>1 o ya hay historial) y archiva el nuevo.
    """
    tid = ensure_editable_template(template_id)
    draft_path = _draft_path(tid)
    if not draft_path.is_file():
        raise CartographyError(
            "NO_DRAFT",
            f"No hay draft para publicar: {tid}",
            status_code=400,
        )
    draft = _strip_runtime_meta(_read_json(draft_path))
    draft["id"] = tid
    validation = validate_template_payload(draft, template_id=tid)
    if not validation["ok"]:
        raise CartographyError(
            "TEMPLATE_SCHEMA_INVALID",
            "No se puede publicar: " + "; ".join(validation["report"].get("errors") or []),
            status_code=400,
        )

    meta = _load_meta(tid)
    next_ver = int(meta.get("next_version") or 1)
    # Archivar active actual antes de sobrescribir (baseline o versión previa)
    if _active_path(tid).is_file():
        prev_label = "BASELINE" if next_ver == 1 else "ARCHIVED"
        _archive_active_as_version(
            tid,
            version=next_ver,
            comment=f"pre-publish snapshot ({prev_label})",
            user=user,
            status=prev_label,
        )
        archived_prev = next_ver
        next_ver += 1
    else:
        archived_prev = None

    # Escribir active
    _write_json(_active_path(tid), draft)
    # Archivar publicado
    _write_json(_version_path(tid, next_ver), draft)
    _write_json(
        _version_path(tid, next_ver).with_suffix(".meta.json"),
        {
            "version": next_ver,
            "status": "ACTIVE",
            "comment": (comment or "").strip()[:500] or None,
            "created_by": user,
            "created_at": _utc_now_iso(),
        },
    )

    draft_path.unlink(missing_ok=True)
    meta.update(
        {
            "active_version": next_ver,
            "next_version": next_ver + 1,
            "has_draft": False,
            "draft_updated_at": None,
            "published_at": _utc_now_iso(),
            "published_by": user,
            "last_comment": (comment or "").strip()[:500] or meta.get("last_comment"),
            "last_archived_before_publish": archived_prev,
        }
    )
    meta = _save_meta(tid, meta)
    return {
        "ok": True,
        "template_id": tid,
        "product_key": resolve_product_key(tid),
        "published_version": next_ver,
        "meta": meta,
        "validation": validation,
    }


def restore_version(
    template_id: str,
    version: int,
    *,
    comment: Optional[str] = None,
    user: Optional[str] = None,
    as_draft: bool = False,
) -> dict[str, Any]:
    """
    Restore: por defecto publica una nueva versión activa derivada de `version`
    (no reescribe historia). Si as_draft=True, solo carga en draft.
    """
    tid = ensure_editable_template(template_id)
    payload = load_version(tid, version)
    payload["id"] = tid
    if as_draft:
        return save_draft(
            tid,
            payload,
            comment=comment or f"restore draft from v{int(version):04d}",
            user=user,
            require_valid=True,
        )

    # Restore → nueva versión activa (vía draft temporal)
    save_draft(
        tid,
        payload,
        comment=comment or f"restore from v{int(version):04d}",
        user=user,
        require_valid=True,
    )
    result = publish_draft(
        tid,
        comment=comment or f"restore from v{int(version):04d}",
        user=user,
    )
    result["restored_from"] = int(version)
    return result


def product_status(product_key: str, template_id: Optional[str] = None) -> dict[str, Any]:
    tid = resolve_template_id_for_product(product_key, template_id)
    tid = ensure_editable_template(tid)
    meta = _load_meta(tid)
    active = load_active_template(tid)
    draft_info = None
    if _draft_path(tid).is_file():
        draft_info = {
            "has_draft": True,
            "updated_at": meta.get("draft_updated_at"),
        }
    return {
        "ok": True,
        "product_key": resolve_product_key(tid),
        "template_id": tid,
        "meta": meta,
        "active": {
            "id": active.get("id") or tid,
            "title": active.get("title"),
            "layers_count": len(active.get("layers") or []),
        },
        "draft": draft_info or {"has_draft": False},
        "versions_count": len(list_versions(tid).get("versions") or []),
    }


def list_products_store_summary() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for key, meta in sorted(OFFICIAL_PRODUCTS.items()):
        primary = meta["primary_template_id"]
        if _active_path(primary).is_file():
            try:
                ensure_factory_baseline(primary, force=False)
            except CartographyError:
                pass
        store_meta = _load_meta(primary) if _active_path(primary).is_file() else {}
        out.append(
            {
                "product_key": key,
                "name": meta["name"],
                "primary_template_id": primary,
                "template_ids": list(meta["template_ids"]),
                "enabled": bool(meta.get("enabled", True)),
                "has_draft": bool(store_meta.get("has_draft")),
                "has_factory": _factory_path(primary).is_file()
                if _active_path(primary).is_file()
                else False,
                "active_version": int(store_meta.get("active_version") or 0),
                "required_params": list(meta.get("required_params") or ()),
            }
        )
    return out


def reset_store_for_tests(template_id: str) -> None:
    """Solo tests: borra draft/versions/meta de un template_id."""
    tid = _assert_safe_id(template_id, label="template_id")
    d = _store_root() / tid
    if d.is_dir():
        shutil.rmtree(d)
