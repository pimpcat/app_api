"""P11 — Checklist de salud del Cartography Studio (bajo demanda, solo lectura).

No publica ni sincroniza nada: valida, compara huellas y opcionalmente genera
un preview real con territorio de prueba.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from cartography_engine.models import CartographyError

# Territorio de prueba por template (preview real opcional).
PREVIEW_DEFAULT_PARAMS: dict[str, Optional[dict[str, Any]]] = {
    "plano_localidad": {"cve_ent": "12", "cve_mun": "029", "cve_loc": "0001"},
    "plano_localidad_urbana": {"cve_ent": "12", "cve_mun": "029", "cve_loc": "0001"},
    "plano_localidad_rural": None,  # requiere localidad rural explícita
    "grosig_croquis_municipal": {"cve_mun": "003"},
    "condensado_estatal": {"cve_ent": "12"},
    "croquis_municipal": {"cve_mun": "001"},
    "croquis_map_focus": {"cve_mun": "001"},
    "atlas_municipal": {"cve_mun_list": ["001"], "cover": False},
}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def template_fingerprint(template: dict[str, Any]) -> str:
    """Huella estable (JSON ordenado) sin meta de runtime."""
    clean = {k: v for k, v in (template or {}).items() if not str(k).startswith("_")}
    raw = json.dumps(clean, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _check(key: str, label: str, status: str, detail: str = "", **extra: Any) -> dict[str, Any]:
    return {"key": key, "label": label, "status": status, "detail": detail, **extra}


def _engine_checks() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        from cartography_engine.services import health_payload

        h = health_payload()
        out.append(
            _check(
                "engine",
                "Motor de cartografía",
                "ok" if h.get("ok", True) else "fail",
                f"v{h.get('version')} · fase {h.get('registry_phase') or '—'}",
            )
        )
    except Exception as exc:
        out.append(_check("engine", "Motor de cartografía", "fail", str(exc)[:200]))

    try:
        from cartography_engine.cartography_data_ops import data_ops_snapshot

        snap = data_ops_snapshot()
        db = snap.get("cartography_db") or {}
        out.append(
            _check(
                "cartography_db",
                "BD GroSIG_Cartography",
                "ok" if db.get("ok") else "fail",
                str(db.get("database") or db.get("error") or "")[:200],
            )
        )
        fdw = snap.get("fdw") or {}
        if snap.get("enabled"):
            out.append(
                _check(
                    "amigo_fdw",
                    "Conexión AMIGO (CORE + entidad) para «Actualizar»",
                    "ok" if fdw.get("ready") else "warn",
                    str(fdw.get("error") or ("lista" if fdw.get("ready") else "no disponible"))[:200],
                )
            )
    except Exception as exc:
        out.append(_check("cartography_db", "BD GroSIG_Cartography", "fail", str(exc)[:200]))
    return out


def _symbology_checks(template: dict[str, Any]) -> list[dict[str, Any]]:
    """P13/P14: simbología del panel lateral o de la tira coherente con las capas."""
    from cartography_engine.panel_symbology_check import check_symbology

    try:
        rep = check_symbology(template)
    except Exception as exc:  # la revisión nunca debe tumbar el checklist
        return [_check("panel_symbology", "Simbología coherente con el mapa", "warn", f"no se pudo revisar: {exc}")]
    if not rep.get("applies"):
        return []
    if rep.get("target") == "strip":
        key, label, hidden_msg = "strip_symbology", "Simbología de la tira coherente con el mapa", "tira desactivada"
    else:
        key, label, hidden_msg = "panel_symbology", "Simbología del panel coherente con el mapa", "bloque SIMBOLOGÍA oculto"
    if rep.get("hidden"):
        return [_check(key, label, "ok", hidden_msg)]
    issues = rep.get("issues") or []
    warns = [i for i in issues if i["level"] == "warn"]
    infos = len(issues) - len(warns)

    def fmt(i: dict[str, Any]) -> str:
        return f"{i['label']}: {i['msg']}" if i.get("label") else i["msg"]

    if warns:
        detail = "; ".join(fmt(i) for i in warns[:3])
        if len(warns) > 3:
            detail += f" (+{len(warns) - 3})"
        return [_check(key, label, "warn", detail, issues=issues)]
    detail = f"{infos} observación(es) informativa(s)" if infos else "sin diferencias"
    return [_check(key, label, "ok", detail, issues=issues)]


def _template_checks(
    tid: str, *, include_preview: bool, params_override: Optional[dict[str, Any]]
) -> dict[str, Any]:
    from cartography_engine import product_store as ps
    from cartography_engine.templates_loader import load_template

    checks: list[dict[str, Any]] = []
    info: dict[str, Any] = {"template_id": tid}
    try:
        ps.ensure_editable_template(tid)
    except CartographyError as exc:
        checks.append(_check("editable", "Plantilla publicada", "fail", exc.message))
        return {**info, "checks": checks}

    try:
        active = ps.load_active_template(tid)
        validation = ps.validate_template_payload(active, template_id=tid)
        errs = (validation.get("report") or {}).get("errors") or []
        warns = (validation.get("report") or {}).get("warnings") or []
        status = "fail" if not validation.get("ok") else ("warn" if warns else "ok")
        detail = "; ".join(errs[:3]) if errs else (f"{len(warns)} aviso(s)" if warns else "válida")
        checks.append(_check("valid", "Plantilla publicada válida", status, detail))
    except CartographyError as exc:
        active = None
        checks.append(_check("valid", "Plantilla publicada válida", "fail", exc.message))

    try:
        load_template(tid)
        checks.append(_check("visor_load", "Carga para el Visor", "ok", "se carga igual que en producción"))
    except CartographyError as exc:
        checks.append(_check("visor_load", "Carga para el Visor", "fail", exc.message))

    meta = ps._load_meta(tid)
    ver = int(meta.get("active_version") or 0)
    info["active_version"] = ver
    if active is not None:
        fp = template_fingerprint(active)
        info["fingerprint"] = fp[:12]
        if ver <= 0:
            checks.append(
                _check("aligned", "Visor alineado con la última publicación", "ok", "sin publicaciones desde Studio (plantilla base)")
            )
        else:
            try:
                published = ps.load_version(tid, ver)
                same = template_fingerprint(published) == fp
                checks.append(
                    _check(
                        "aligned",
                        "Visor alineado con la última publicación",
                        "ok" if same else "warn",
                        f"coincide con v{ver}"
                        if same
                        else f"el archivo activo difiere de v{ver} (¿editado a mano o reinstalado?)",
                    )
                )
            except CartographyError as exc:
                checks.append(_check("aligned", "Visor alineado con la última publicación", "warn", exc.message))

    if active is not None:
        checks.extend(_symbology_checks(active))

    has_draft = bool(meta.get("has_draft"))
    checks.append(
        _check(
            "draft",
            "Draft pendiente",
            "warn" if has_draft else "ok",
            f"hay cambios sin publicar (desde {meta.get('draft_updated_at') or '—'})" if has_draft else "sin draft",
        )
    )

    if include_preview:
        params = params_override if params_override is not None else PREVIEW_DEFAULT_PARAMS.get(tid)
        if params is None:
            checks.append(_check("preview", "Preview real", "skip", "sin territorio de prueba definido"))
        else:
            from cartography_engine.models import GenerateMapRequest
            from cartography_engine.services import generate_map

            t0 = time.perf_counter()
            try:
                pdf, _name, _media = generate_map(
                    GenerateMapRequest(template_id=tid, params=dict(params), format="pdf")
                )
                secs = time.perf_counter() - t0
                checks.append(
                    _check(
                        "preview",
                        "Preview real",
                        "ok" if pdf.startswith(b"%PDF") else "fail",
                        f"{secs:.1f} s · {len(pdf) / 1024:.0f} KB · {json.dumps(params, ensure_ascii=False)}",
                        seconds=round(secs, 2),
                        bytes=len(pdf),
                    )
                )
            except CartographyError as exc:
                checks.append(_check("preview", "Preview real", "fail", exc.message))
            except Exception as exc:  # noqa: BLE001 — reporte, no romper checklist
                checks.append(_check("preview", "Preview real", "fail", str(exc)[:200]))
    return {**info, "checks": checks}


def _overall(statuses: list[str]) -> str:
    if "fail" in statuses:
        return "fail"
    if "warn" in statuses:
        return "warn"
    return "ok"


def _last_path() -> Path:
    from cartography_engine import product_store as ps

    return ps._store_root() / "_checklist_last.json"


def run_checklist(
    *,
    include_preview: bool = False,
    params_by_template: Optional[dict[str, dict[str, Any]]] = None,
    user: Optional[str] = None,
) -> dict[str, Any]:
    from cartography_engine.product_registry import OFFICIAL_PRODUCTS

    t0 = time.perf_counter()
    engine = _engine_checks()
    products = []
    overrides = params_by_template or {}
    for key, meta in sorted(OFFICIAL_PRODUCTS.items()):
        if not meta.get("enabled", True):
            continue
        templates = [
            _template_checks(
                tid,
                include_preview=include_preview,
                params_override=overrides.get(tid),
            )
            for tid in meta["template_ids"]
        ]
        statuses = [c["status"] for t in templates for c in t["checks"]]
        products.append(
            {
                "product_key": key,
                "name": meta["name"],
                "status": _overall(statuses),
                "templates": templates,
            }
        )
    statuses = [c["status"] for c in engine] + [p["status"] for p in products]
    result = {
        "ok": True,
        "status": _overall(statuses),
        "ran_at": _now(),
        "ran_by": user,
        "include_preview": bool(include_preview),
        "seconds": round(time.perf_counter() - t0, 2),
        "engine": engine,
        "products": products,
    }
    try:
        from cartography_engine import product_store as ps

        ps._write_json(_last_path(), result)
    except Exception:
        pass
    return result


def last_checklist() -> dict[str, Any]:
    path = _last_path()
    if not path.is_file():
        return {"ok": True, "empty": True}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"ok": True, "empty": True}
