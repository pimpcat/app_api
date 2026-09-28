"""
Custom Product Builder (P6) — clones de oficiales, aislados del catálogo cerrado.

Active custom vive en store/custom/{id}/active.json — NUNCA en templates/*.json.
El Visor / generate oficial no cambia; generate custom usa template_override.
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
    OFFICIAL_PRODUCTS,
    product_meta,
    resolve_product_key,
)
from cartography_engine.product_store import (
    load_active_template,
    resolve_template_id_for_product,
)
from cartography_engine.template_schema_v1 import validate_template_v1

_SAFE_CUSTOM = re.compile(r"^custom_[a-z0-9][a-z0-9_]{0,60}$")
_SCHEMA_META = frozenset(
    {"_schema_version", "_schema_ok", "_schema_warnings", "_product_key"}
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _custom_root() -> Path:
    # product_store_dir = .../store/products → custom en .../store/custom
    products: Path = get_cartography_settings()["product_store_dir"]
    root = products.parent / "custom"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _assert_custom_id(custom_id: str) -> str:
    cid = str(custom_id or "").strip().lower()
    if not _SAFE_CUSTOM.match(cid):
        raise CartographyError(
            "INVALID_CUSTOM_ID",
            "custom_id debe ser custom_[a-z0-9_] (prefijo custom_)",
            status_code=400,
        )
    # No colisionar con oficiales
    if cid in OFFICIAL_PRODUCTS or product_meta(cid):
        raise CartographyError(
            "CUSTOM_ID_RESERVED",
            f"ID reservado para producto oficial: {cid}",
            status_code=400,
        )
    return cid


def _dir(custom_id: str) -> Path:
    cid = _assert_custom_id(custom_id)
    d = _custom_root() / cid
    d.mkdir(parents=True, exist_ok=True)
    (d / "versions").mkdir(parents=True, exist_ok=True)
    return d


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CartographyError("NOT_FOUND", f"No encontrado: {path.name}", status_code=404) from exc
    except json.JSONDecodeError as exc:
        raise CartographyError("INVALID_JSON", str(exc), status_code=400) from exc
    if not isinstance(data, dict):
        raise CartographyError("INVALID_JSON", "Debe ser objeto JSON")
    return data


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _strip(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k not in _SCHEMA_META}


def is_custom_id(value: str) -> bool:
    return bool(_SAFE_CUSTOM.match(str(value or "").strip().lower()))


def list_custom_products() -> list[dict[str, Any]]:
    root = _custom_root()
    out: list[dict[str, Any]] = []
    for d in sorted(root.iterdir() if root.is_dir() else []):
        if not d.is_dir():
            continue
        meta_path = d / "meta.json"
        if not meta_path.is_file():
            continue
        try:
            meta = _read_json(meta_path)
        except CartographyError:
            continue
        out.append(
            {
                "custom_id": meta.get("custom_id") or d.name,
                "name": meta.get("name") or d.name,
                "cloned_from": meta.get("cloned_from") or {},
                "has_draft": (d / "draft.json").is_file(),
                "has_active": (d / "active.json").is_file(),
                "updated_at": meta.get("updated_at"),
                "created_at": meta.get("created_at"),
            }
        )
    return out


def get_custom_meta(custom_id: str) -> dict[str, Any]:
    cid = _assert_custom_id(custom_id)
    path = _dir(cid) / "meta.json"
    if not path.is_file():
        raise CartographyError("CUSTOM_NOT_FOUND", f"Custom no existe: {cid}", status_code=404)
    return _read_json(path)


def _load_meta_or_empty(custom_id: str) -> dict[str, Any]:
    path = _dir(custom_id) / "meta.json"
    if path.is_file():
        return _read_json(path)
    return {"custom_id": custom_id}


def clone_from_official(
    product_key: str,
    *,
    template_id: Optional[str] = None,
    name: Optional[str] = None,
    custom_id: Optional[str] = None,
    user: Optional[str] = None,
) -> dict[str, Any]:
    """Clona plantilla oficial activa → nuevo custom (draft + meta). No toca oficiales."""
    tid = resolve_template_id_for_product(product_key, template_id)
    source = load_active_template(tid)
    product = resolve_product_key(tid, source)

    if custom_id:
        cid = _assert_custom_id(custom_id)
    else:
        base = f"custom_{product}_{tid}".lower()
        base = re.sub(r"[^a-z0-9_]+", "_", base)[:50]
        if not base.startswith("custom_"):
            base = "custom_" + base
        cid = base
        # unique
        n = 1
        while (_custom_root() / cid).exists():
            cid = f"{base}_{n}"
            n += 1
            cid = _assert_custom_id(cid)

    if (_dir(cid) / "meta.json").is_file():
        raise CartographyError(
            "CUSTOM_EXISTS",
            f"Ya existe custom: {cid}",
            status_code=409,
        )

    tpl = _strip(dict(source))
    tpl["id"] = cid
    tpl["product"] = product
    tpl["custom"] = True
    tpl["cloned_from"] = {
        "product_key": product,
        "template_id": tid,
    }
    if name:
        tpl["title"] = str(name).strip()[:200]

    display = str(name or "").strip() or f"Custom · {tid}"
    meta = {
        "custom_id": cid,
        "name": display,
        "cloned_from": {"product_key": product, "template_id": tid},
        "created_at": _utc_now_iso(),
        "updated_at": _utc_now_iso(),
        "created_by": user,
        "has_draft": True,
        "has_active": False,
        "active_version": 0,
        "next_version": 1,
    }
    _write_json(_dir(cid) / "draft.json", tpl)
    _write_json(_dir(cid) / "meta.json", meta)
    # Snapshot fábrica del clone (canónico del custom = origen)
    _write_json(_dir(cid) / "factory.json", tpl)
    return {"ok": True, "meta": meta, "template": tpl}


def get_custom_draft(custom_id: str) -> dict[str, Any]:
    cid = _assert_custom_id(custom_id)
    d = _dir(cid)
    if not (d / "meta.json").is_file():
        raise CartographyError("CUSTOM_NOT_FOUND", f"Custom no existe: {cid}", status_code=404)
    draft_path = d / "draft.json"
    active_path = d / "active.json"
    if draft_path.is_file():
        tpl = _strip(_read_json(draft_path))
        source = "draft"
    elif active_path.is_file():
        tpl = _strip(_read_json(active_path))
        source = "active_clone"
    else:
        raise CartographyError("CUSTOM_EMPTY", f"Custom sin plantilla: {cid}", status_code=400)
    tpl.setdefault("id", cid)
    tpl["custom"] = True
    return {
        "ok": True,
        "custom_id": cid,
        "source": source,
        "meta": _read_json(d / "meta.json"),
        "template": tpl,
    }


def save_custom_draft(
    custom_id: str,
    template: dict[str, Any],
    *,
    comment: Optional[str] = None,
    user: Optional[str] = None,
) -> dict[str, Any]:
    cid = _assert_custom_id(custom_id)
    d = _dir(cid)
    if not (d / "meta.json").is_file():
        raise CartographyError("CUSTOM_NOT_FOUND", f"Custom no existe: {cid}", status_code=404)
    data = _strip(dict(template))
    data["id"] = cid
    data["custom"] = True
    meta = _read_json(d / "meta.json")
    cloned = meta.get("cloned_from") or {}
    data.setdefault("product", cloned.get("product_key") or data.get("product"))
    data["cloned_from"] = cloned

    report = validate_template_v1(data, template_id=cid, strict_official=False)
    errors = [i for i in report.issues if i.level == "error"]
    if errors:
        raise CartographyError(
            "TEMPLATE_SCHEMA_INVALID",
            "; ".join(e.message for e in errors[:8]),
            status_code=400,
        )

    _write_json(d / "draft.json", data)
    meta["has_draft"] = True
    meta["updated_at"] = _utc_now_iso()
    meta["updated_by"] = user
    if comment:
        meta["last_comment"] = str(comment).strip()[:500]
    _write_json(d / "meta.json", meta)
    return {
        "ok": True,
        "custom_id": cid,
        "meta": meta,
        "template": data,
        "validation": {
            "ok": True,
            "warnings": [i.message for i in report.issues if i.level == "warning"][:20],
        },
    }


def publish_custom(
    custom_id: str,
    *,
    comment: Optional[str] = None,
    user: Optional[str] = None,
) -> dict[str, Any]:
    """Publica draft → active custom (aislado; no toca templates oficiales)."""
    cid = _assert_custom_id(custom_id)
    d = _dir(cid)
    draft_path = d / "draft.json"
    if not draft_path.is_file():
        raise CartographyError("NO_DRAFT", f"No hay draft custom: {cid}", status_code=400)
    data = _strip(_read_json(draft_path))
    data["id"] = cid
    data["custom"] = True
    # re-validate via save path
    save_custom_draft(cid, data, comment=comment, user=user)

    meta = _read_json(d / "meta.json")
    next_ver = int(meta.get("next_version") or 1)
    if (d / "active.json").is_file():
        prev = _strip(_read_json(d / "active.json"))
        _write_json(d / "versions" / f"v{next_ver:04d}.json", prev)
        _write_json(
            d / "versions" / f"v{next_ver:04d}.meta.json",
            {
                "version": next_ver,
                "status": "ARCHIVED",
                "created_at": _utc_now_iso(),
                "created_by": user,
            },
        )
        next_ver += 1

    _write_json(d / "active.json", data)
    _write_json(d / "versions" / f"v{next_ver:04d}.json", data)
    _write_json(
        d / "versions" / f"v{next_ver:04d}.meta.json",
        {
            "version": next_ver,
            "status": "ACTIVE",
            "comment": (comment or "").strip()[:500] or None,
            "created_at": _utc_now_iso(),
            "created_by": user,
        },
    )
    draft_path.unlink(missing_ok=True)
    meta.update(
        {
            "has_draft": False,
            "has_active": True,
            "active_version": next_ver,
            "next_version": next_ver + 1,
            "published_at": _utc_now_iso(),
            "published_by": user,
            "updated_at": _utc_now_iso(),
        }
    )
    _write_json(d / "meta.json", meta)
    return {"ok": True, "custom_id": cid, "published_version": next_ver, "meta": meta}


def load_custom_template_for_generate(
    custom_id: str, *, prefer_draft: bool = False
) -> dict[str, Any]:
    """Carga plantilla custom para preview/generate (override)."""
    cid = _assert_custom_id(custom_id)
    d = _dir(cid)
    if prefer_draft and (d / "draft.json").is_file():
        tpl = _strip(_read_json(d / "draft.json"))
    elif (d / "active.json").is_file():
        tpl = _strip(_read_json(d / "active.json"))
    elif (d / "draft.json").is_file():
        tpl = _strip(_read_json(d / "draft.json"))
    else:
        raise CartographyError("CUSTOM_EMPTY", f"Custom sin plantilla: {cid}", status_code=404)
    tpl["id"] = cid
    tpl["custom"] = True
    meta = _read_json(d / "meta.json") if (d / "meta.json").is_file() else {}
    cloned = meta.get("cloned_from") or tpl.get("cloned_from") or {}
    if not tpl.get("product") and cloned.get("product_key"):
        tpl["product"] = cloned["product_key"]
    return tpl


def dispatch_template_id_for_custom(template: dict[str, Any]) -> str:
    """template_id que entiende generate_map para despacho (oficial clonado)."""
    cloned = template.get("cloned_from") or {}
    tid = str(cloned.get("template_id") or "").strip()
    if tid:
        return tid
    product = str(template.get("product") or "").strip()
    meta = product_meta(product)
    if meta:
        return str(meta["primary_template_id"])
    raise CartographyError(
        "CUSTOM_NO_DISPATCH",
        "Custom sin cloned_from.template_id / product despachable",
        status_code=400,
    )


def restore_custom_factory(custom_id: str, *, user: Optional[str] = None) -> dict[str, Any]:
    cid = _assert_custom_id(custom_id)
    d = _dir(cid)
    factory = d / "factory.json"
    if not factory.is_file():
        raise CartographyError("NO_FACTORY", f"Sin factory custom: {cid}", status_code=400)
    tpl = _strip(_read_json(factory))
    return save_custom_draft(
        cid, tpl, comment="restore factory custom", user=user
    )


def delete_custom(custom_id: str) -> dict[str, Any]:
    cid = _assert_custom_id(custom_id)
    d = _custom_root() / cid
    if not d.is_dir():
        raise CartographyError("CUSTOM_NOT_FOUND", f"Custom no existe: {cid}", status_code=404)
    shutil.rmtree(d)
    return {"ok": True, "custom_id": cid, "deleted": True}
