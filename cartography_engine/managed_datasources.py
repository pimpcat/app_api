"""
Managed datasources — alta/baja de fuentes en runtime (Studio / admin API).

Archivo: store/datasources_managed.json

- ``sources``: tablas registradas por el admin (p.ej. aux.ayuntamientos)
- ``disabled_builtins``: builtins del código desactivados (soft-delete)

El hard-gate de seguridad sigue siendo: nombre seguro + schema permitido.
No se ejecuta SQL arbitrario; solo se autoriza la referencia ``schema.tabla``.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from cartography_engine.layers import ALLOWED_LAYER_TABLES, CARTOGRAPHY_SCHEMAS
from cartography_engine.models import CartographyError

# Schemas donde se pueden registrar shapes nuevas (BD Cartography).
REGISTERABLE_SCHEMAS = frozenset(set(CARTOGRAPHY_SCHEMAS) | {"public", "custom"})

SCHEMA_FRIENDLY_LABELS: dict[str, str] = {
    "aux": "Auxiliar · capas propias",
    "marco": "Marco de localidad",
    "mgn": "Marco geoestadístico (MGN)",
    "info50k": "Cartografía 1:50 000",
    "public": "Esquema público",
    "custom": "Personalizado",
}

_SAFE_TABLE = re.compile(
    r"^[a-z][a-z0-9_]{0,62}(\.[a-z][a-z0-9_]{0,62})?$"
)


def humanize_table_label(table_name: str) -> str:
    """ayuntamientos / carreteras_l → Ayuntamientos / Carreteras."""
    raw = str(table_name or "").strip().lower()
    if "." in raw:
        raw = raw.split(".", 1)[-1]
    # quitar sufijos geom comunes
    for suf in ("_a", "_l", "_p", "_ln", "_pt", "_poly"):
        if raw.endswith(suf) and len(raw) > len(suf) + 2:
            raw = raw[: -len(suf)]
            break
    parts = [p for p in re.split(r"[_\s]+", raw) if p]
    return " ".join(p.capitalize() for p in parts) if parts else table_name


def _geom_family(pg_type: str) -> str:
    t = str(pg_type or "").upper()
    if "POINT" in t:
        return "point"
    if "LINE" in t:
        return "line"
    if "POLYGON" in t or "MULTI" in t and "POINT" not in t:
        return "polygon"
    return "auto"


def discover_registerable_tables() -> dict[str, Any]:
    """
    Lista tablas con geometría en schemas registrables (BD cartography).
    Para combos del Studio: el usuario elige carpeta + capa, sin teclear source_id.
    """
    schemas = sorted(REGISTERABLE_SCHEMAS)
    schema_meta = [
        {
            "schema": s,
            "label": SCHEMA_FRIENDLY_LABELS.get(s, s),
        }
        for s in schemas
    ]
    try:
        from database import get_cartography_db
    except Exception as exc:
        return {
            "ok": False,
            "error": f"BD cartography no disponible: {exc}",
            "schemas": schema_meta,
            "tables": [],
        }

    tables: list[dict[str, Any]] = []
    try:
        with get_cartography_db() as conn:
            with conn.cursor() as cur:
                # Preferir geometry_columns (PostGIS)
                cur.execute(
                    """
                    SELECT f_table_schema AS schema_name,
                           f_table_name   AS table_name,
                           f_geometry_column AS geom_column,
                           type AS geom_type,
                           srid
                      FROM geometry_columns
                     WHERE lower(f_table_schema) = ANY(%s)
                     ORDER BY 1, 2
                    """,
                    ([s.lower() for s in schemas],),
                )
                seen: set[str] = set()
                for row in cur.fetchall() or []:
                    sch = str(row.get("schema_name") or "").strip().lower()
                    tbl = str(row.get("table_name") or "").strip().lower()
                    if not sch or not tbl or sch not in REGISTERABLE_SCHEMAS:
                        continue
                    sid = f"{sch}.{tbl}"
                    if sid in seen:
                        continue
                    seen.add(sid)
                    gtype = _geom_family(str(row.get("geom_type") or ""))
                    tables.append(
                        {
                            "schema": sch,
                            "table": tbl,
                            "source_id": sid,
                            "label": humanize_table_label(tbl),
                            "schema_label": SCHEMA_FRIENDLY_LABELS.get(sch, sch),
                            "geom_kind": gtype,
                            "geom_column": str(row.get("geom_column") or "") or None,
                            "srid": int(row["srid"])
                            if row.get("srid") not in (None, "", 0)
                            else None,
                            "already_registered": is_in_effective_allowlist(sid),
                        }
                    )

                # Fallback: tablas en schemas sin geometry_columns pero con col geom típica
                cur.execute(
                    """
                    SELECT c.table_schema AS schema_name,
                           c.table_name   AS table_name,
                           c.column_name  AS geom_column
                      FROM information_schema.columns c
                      JOIN information_schema.tables t
                        ON t.table_schema = c.table_schema
                       AND t.table_name = c.table_name
                     WHERE lower(c.table_schema) = ANY(%s)
                       AND t.table_type = 'BASE TABLE'
                       AND lower(c.column_name) IN ('the_geom', 'geom', 'wkb_geometry', 'geometry')
                     ORDER BY 1, 2
                    """,
                    ([s.lower() for s in schemas],),
                )
                for row in cur.fetchall() or []:
                    sch = str(row.get("schema_name") or "").strip().lower()
                    tbl = str(row.get("table_name") or "").strip().lower()
                    if not sch or not tbl or sch not in REGISTERABLE_SCHEMAS:
                        continue
                    sid = f"{sch}.{tbl}"
                    if sid in seen:
                        continue
                    seen.add(sid)
                    tables.append(
                        {
                            "schema": sch,
                            "table": tbl,
                            "source_id": sid,
                            "label": humanize_table_label(tbl),
                            "schema_label": SCHEMA_FRIENDLY_LABELS.get(sch, sch),
                            "geom_kind": "auto",
                            "geom_column": str(row.get("geom_column") or "") or None,
                            "srid": None,
                            "already_registered": is_in_effective_allowlist(sid),
                        }
                    )
    except Exception as exc:
        return {
            "ok": False,
            "error": f"No se pudieron listar tablas: {exc}",
            "schemas": schema_meta,
            "tables": [],
        }

    tables.sort(key=lambda r: (r["schema"], r["table"]))
    available = [t for t in tables if not t.get("already_registered")]
    return {
        "ok": True,
        "error": None,
        "schemas": schema_meta,
        "tables": tables,
        "available_count": len(available),
        "total_count": len(tables),
    }


_SCHEMA_META = frozenset()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _default_path() -> Path:
    from cartography_engine.config import get_cartography_settings

    settings = get_cartography_settings()
    return Path(settings["managed_datasources_file"]).resolve()


def _empty_doc() -> dict[str, Any]:
    return {"version": 1, "sources": {}, "disabled_builtins": []}


_cache: Optional[dict[str, Any]] = None


def clear_managed_cache() -> None:
    global _cache
    _cache = None


def load_managed_doc(*, force: bool = False) -> dict[str, Any]:
    global _cache
    if _cache is not None and not force:
        return _cache
    path = _default_path()
    if not path.is_file():
        _cache = _empty_doc()
        return _cache
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _cache = _empty_doc()
        return _cache
    if not isinstance(data, dict):
        _cache = _empty_doc()
        return _cache
    if not isinstance(data.get("sources"), dict):
        data["sources"] = {}
    disabled = data.get("disabled_builtins") or []
    if not isinstance(disabled, list):
        disabled = []
    data["disabled_builtins"] = [str(x).strip() for x in disabled if str(x).strip()]
    data.setdefault("version", 1)
    _cache = data
    return _cache


def save_managed_doc(doc: dict[str, Any]) -> dict[str, Any]:
    path = _default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": int(doc.get("version") or 1),
        "sources": dict(doc.get("sources") or {}),
        "disabled_builtins": list(doc.get("disabled_builtins") or []),
        "updated_at": _utc_now_iso(),
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    clear_managed_cache()
    return load_managed_doc(force=True)


def assert_safe_source_id(source_id: str) -> str:
    sid = str(source_id or "").strip().lower()
    if not _SAFE_TABLE.match(sid):
        raise CartographyError(
            "INVALID_SOURCE_ID",
            "source_id inválido (use schema.tabla en minúsculas, p.ej. aux.ayuntamientos)",
            status_code=400,
        )
    if "." in sid:
        schema, _bare = sid.split(".", 1)
        if schema not in REGISTERABLE_SCHEMAS:
            raise CartographyError(
                "SCHEMA_NOT_REGISTERABLE",
                f"Schema no registrable: {schema}. "
                f"Permitidos: {', '.join(sorted(REGISTERABLE_SCHEMAS))}",
                status_code=400,
            )
    return sid


def list_managed_sources(*, include_disabled: bool = True) -> list[dict[str, Any]]:
    doc = load_managed_doc()
    out: list[dict[str, Any]] = []
    for sid, meta in sorted((doc.get("sources") or {}).items()):
        if not isinstance(meta, dict):
            continue
        row = dict(meta)
        row.setdefault("source_id", sid)
        row["origin"] = "managed"
        if not include_disabled and row.get("enabled") is False:
            continue
        out.append(row)
    return out


def disabled_builtins() -> set[str]:
    return set(load_managed_doc().get("disabled_builtins") or [])


def managed_enabled_ids() -> set[str]:
    ids: set[str] = set()
    for row in list_managed_sources(include_disabled=False):
        sid = str(row.get("source_id") or "").strip()
        if sid and row.get("enabled") is not False:
            ids.add(sid)
    return ids


def effective_allowed_tables() -> set[str]:
    """Builtin (menos soft-delete) ∪ managed enabled."""
    base = set(ALLOWED_LAYER_TABLES) - disabled_builtins()
    return base | managed_enabled_ids()


def is_in_effective_allowlist(table_id: str) -> bool:
    tid = str(table_id or "").strip()
    return bool(tid) and tid in effective_allowed_tables()


def register_managed_source(
    source_id: str,
    *,
    label: Optional[str] = None,
    backend: Optional[str] = None,
    geom_kind: str = "auto",
    notes: Optional[str] = None,
    enabled: bool = True,
    user: Optional[str] = None,
    verify: bool = False,
) -> dict[str, Any]:
    """
    Registra una tabla nueva (o reactiva managed).
    Si source_id es builtin desactivado, lo restaura (quita de disabled_builtins).
    """
    sid = assert_safe_source_id(source_id)
    doc = load_managed_doc(force=True)

    # Restaurar builtin soft-deleted
    disabled = list(doc.get("disabled_builtins") or [])
    if sid in ALLOWED_LAYER_TABLES:
        if sid in disabled:
            doc["disabled_builtins"] = [x for x in disabled if x != sid]
            save_managed_doc(doc)
            return {
                "ok": True,
                "action": "restored_builtin",
                "source": {
                    "source_id": sid,
                    "origin": "builtin",
                    "enabled": True,
                    "label": label or sid,
                },
            }
        raise CartographyError(
            "SOURCE_ALREADY_BUILTIN",
            f"{sid} ya es fuente builtin del Engine; no hace falta registrarla",
            status_code=409,
        )

    if verify:
        _verify_table_exists(sid)

    from cartography_engine.data_source_registry import _infer_backend

    gk = str(geom_kind or "auto").strip().lower()
    if gk not in ("auto", "polygon", "line", "point"):
        gk = "auto"

    sources = dict(doc.get("sources") or {})
    prev = sources.get(sid) if isinstance(sources.get(sid), dict) else {}
    meta = {
        "source_id": sid,
        "label": (label or prev.get("label") or sid.replace(".", " · "))[:200],
        "backend": (backend or prev.get("backend") or _infer_backend(sid))[:40],
        "geom_kind": gk,
        "enabled": bool(enabled),
        "notes": (notes if notes is not None else prev.get("notes") or "")[:500],
        "created_at": prev.get("created_at") or _utc_now_iso(),
        "updated_at": _utc_now_iso(),
        "updated_by": user,
        "in_code_allowlist": False,
        "origin": "managed",
    }
    sources[sid] = meta
    doc["sources"] = sources
    save_managed_doc(doc)
    return {"ok": True, "action": "upsert", "source": meta}


def update_managed_source(
    source_id: str,
    *,
    label: Optional[str] = None,
    enabled: Optional[bool] = None,
    geom_kind: Optional[str] = None,
    notes: Optional[str] = None,
    user: Optional[str] = None,
) -> dict[str, Any]:
    sid = assert_safe_source_id(source_id)
    doc = load_managed_doc(force=True)

    # Builtin: solo enable/disable vía disabled_builtins
    if sid in ALLOWED_LAYER_TABLES:
        disabled = set(doc.get("disabled_builtins") or [])
        if enabled is False:
            disabled.add(sid)
        elif enabled is True:
            disabled.discard(sid)
        else:
            raise CartographyError(
                "BUILTIN_UPDATE_LIMITED",
                "Para builtins use enabled=true|false (soft on/off)",
                status_code=400,
            )
        doc["disabled_builtins"] = sorted(disabled)
        save_managed_doc(doc)
        return {
            "ok": True,
            "action": "builtin_toggle",
            "source_id": sid,
            "enabled": sid not in disabled,
        }

    sources = dict(doc.get("sources") or {})
    meta = sources.get(sid)
    if not isinstance(meta, dict):
        raise CartographyError(
            "MANAGED_NOT_FOUND", f"Fuente managed no existe: {sid}", status_code=404
        )
    if label is not None:
        meta["label"] = str(label).strip()[:200]
    if enabled is not None:
        meta["enabled"] = bool(enabled)
    if geom_kind is not None:
        gk = str(geom_kind).strip().lower()
        if gk in ("auto", "polygon", "line", "point"):
            meta["geom_kind"] = gk
    if notes is not None:
        meta["notes"] = str(notes).strip()[:500]
    meta["updated_at"] = _utc_now_iso()
    meta["updated_by"] = user
    sources[sid] = meta
    doc["sources"] = sources
    save_managed_doc(doc)
    return {"ok": True, "action": "update", "source": meta}


def delete_or_disable_source(source_id: str) -> dict[str, Any]:
    """
    Managed → borra del archivo.
    Builtin → soft-delete (disabled_builtins).
    """
    sid = assert_safe_source_id(source_id)
    doc = load_managed_doc(force=True)

    if sid in ALLOWED_LAYER_TABLES:
        disabled = set(doc.get("disabled_builtins") or [])
        disabled.add(sid)
        doc["disabled_builtins"] = sorted(disabled)
        # por si alguien la había duplicado en managed
        sources = dict(doc.get("sources") or {})
        sources.pop(sid, None)
        doc["sources"] = sources
        save_managed_doc(doc)
        return {
            "ok": True,
            "action": "disabled_builtin",
            "source_id": sid,
            "note": "Builtin desactivado (soft). Restaure con POST register o PUT enabled=true.",
        }

    sources = dict(doc.get("sources") or {})
    if sid not in sources:
        raise CartographyError(
            "MANAGED_NOT_FOUND", f"Fuente managed no existe: {sid}", status_code=404
        )
    sources.pop(sid, None)
    doc["sources"] = sources
    save_managed_doc(doc)
    return {"ok": True, "action": "deleted_managed", "source_id": sid}


_GEOM_UDT = frozenset({"geometry", "geography"})


def list_source_columns(source_id: str) -> dict[str, Any]:
    """
    Columnas atributivas (sin geometría) de una fuente, para combos del Studio
    (p. ej. campo de etiqueta). ``schema.tabla`` → BD cartography;
    bare ``c_mun``/``c_ent`` → CORE.geo; otro bare → IMPL.geo.
    """
    from cartography_engine.layers import parse_table_ref

    sid = str(source_id or "").strip().lower()
    if not _SAFE_TABLE.match(sid):
        raise CartographyError("INVALID_TABLE", f"source_id inválido: {source_id}")
    schema, bare = parse_table_ref(sid)
    try:
        if schema:
            from database import get_cartography_db as _cm

            db_label = "cartography"
        else:
            from tables import GEO_SCHEMA

            schema = str(GEO_SCHEMA or "geo").strip() or "geo"
            if bare in ("c_mun", "c_ent"):
                from database import get_core_db as _cm

                db_label = "core"
            else:
                from database import get_db as _cm

                db_label = "impl"
    except Exception as exc:
        raise CartographyError(
            "COLUMNS_UNAVAILABLE", f"Sin conexión para columnas: {exc}", status_code=503
        ) from exc

    try:
        with _cm() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT column_name, data_type, udt_name
                      FROM information_schema.columns
                     WHERE table_schema = %s AND table_name = %s
                     ORDER BY ordinal_position
                    """,
                    (schema, bare),
                )
                rows = cur.fetchall() or []
    except Exception as exc:
        raise CartographyError(
            "COLUMNS_FAILED", f"Error al leer columnas de {sid}: {exc}", status_code=503
        ) from exc

    if not rows:
        raise CartographyError(
            "TABLE_NOT_FOUND", f"No existe {schema}.{bare} ({db_label})", status_code=404
        )
    cols = [
        {"name": str(r.get("column_name")), "type": str(r.get("data_type") or "")}
        for r in rows
        if str(r.get("udt_name") or "").lower() not in _GEOM_UDT
    ]
    return {"ok": True, "source_id": sid, "db": db_label, "columns": cols}


def _verify_table_exists(source_id: str) -> None:
    """Comprueba que la relación existe en la BD cartography (PostGIS)."""
    from cartography_engine.layers import parse_table_ref

    schema, bare = parse_table_ref(source_id)
    if not schema:
        # bare → geo/CORE: verificación débil omitida en register sin schema
        return
    try:
        from database import get_cartography_db
    except Exception as exc:
        raise CartographyError(
            "VERIFY_UNAVAILABLE",
            f"No se pudo verificar tabla (sin DB): {exc}",
            status_code=503,
        ) from exc

    sql = """
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = %s AND table_name = %s
        LIMIT 1
    """
    try:
        with get_cartography_db() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (schema, bare))
                row = cur.fetchone()
    except Exception as exc:
        raise CartographyError(
            "VERIFY_FAILED",
            f"Error al verificar {source_id}: {exc}",
            status_code=503,
        ) from exc
    if not row:
        raise CartographyError(
            "TABLE_NOT_FOUND",
            f"No existe {schema}.{bare} en la BD cartography. "
            "Cargue el shape/tabla antes de registrarla (o use verify=false).",
            status_code=404,
        )
