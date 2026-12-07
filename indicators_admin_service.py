"""Servicio admin del catálogo de indicadores (Indicators Studio, Fase 11)."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from auth.users import ADMIN_SCHEMA
from column_resolver import clear_column_cache
from config_io import list_stamped_backups
from database import get_db
from indicator_profiles import (
    ProfileError,
    build_from_catalog_indicator,
    list_handlers,
    list_profiles,
)
from indicators_catalog_loader import (
    indicators_catalog_path,
    load_indicators_catalog_raw,
)
from indicators_catalog_writer import (
    save_indicators_catalog,
    validate_indicator_entry,
)
from presentation_presets_loader import load_presentation_presets_raw
from tables import SCHEMA, T_MUN, T_TAB_MUNICIPAL, T_TAB_NACIONAL
from visor_catalog_admin_service import record_audit

# Acciones de Indicators Studio en atlas_admin.catalog_audit (misma tabla que Visor).
INDICATOR_AUDIT_ACTIONS = (
    "create_indicator",
    "update_indicator",
    "update_metadata",
    "delete_indicator",
    "replace_catalog",
    "restore_catalog",
)

INDICATOR_AUDIT_ACTION_LABELS: Dict[str, str] = {
    "create_indicator": "Creó indicador",
    "update_indicator": "Publicó cambios",
    "update_metadata": "Editó ficha técnica",
    "delete_indicator": "Eliminó indicador",
    "replace_catalog": "Reemplazó catálogo",
    "restore_catalog": "Restauró versión anterior",
}

_TABLE_MAP = {
    "tab_municipal": T_TAB_MUNICIPAL,
    "tab_nacional": T_TAB_NACIONAL,
    "c_mun": T_MUN,
}


def admin_meta() -> Dict[str, Any]:
    catalog = load_indicators_catalog_raw()
    presets = load_presentation_presets_raw()
    return {
        "ok": True,
        "groups": catalog.get("groups") or [],
        "profiles": list_profiles(),
        "handlers": list_handlers(),
        "presets": [
            {
                "id": p.get("id"),
                "label": p.get("label"),
                "status": p.get("status"),
                "response_profiles": p.get("response_profiles") or [],
                "config": p.get("config") or {},
            }
            for p in (presets.get("presets") or [])
            if p.get("status") == "implemented"
        ],
        "tables": [
            {"id": "tab_municipal", "label": "atlas.tab_municipal"},
            {"id": "tab_nacional", "label": "atlas.tab_nacional"},
            {"id": "c_mun", "label": "atlas.c_mun"},
        ],
        "catalog_path": indicators_catalog_path(),
        "indicators_count": len(catalog.get("indicators") or []),
    }


def get_admin_catalog() -> Dict[str, Any]:
    data = load_indicators_catalog_raw()
    # Copia superficial de indicadores + vínculo SVTI desde BD (no mutar caché del JSON).
    indicators_out = []
    try:
        from vigencia.store import map_source_keys_for_consumers

        by_id = map_source_keys_for_consumers("indicator")
    except Exception:  # noqa: BLE001
        by_id = {}
    for ind in data.get("indicators") or []:
        if not isinstance(ind, dict):
            continue
        row = dict(ind)
        iid = str(row.get("id") or "").strip()
        if iid:
            # BD es la fuente de verdad del vínculo.
            row["vigencia_source_key"] = by_id.get(iid) or ""
        indicators_out.append(row)
    catalog = dict(data)
    catalog["indicators"] = indicators_out
    return {
        "ok": True,
        "catalog": catalog,
        "path": indicators_catalog_path(),
        "core_links": publication_core_links(),
    }


def list_table_columns(table_key: str) -> Dict[str, Any]:
    table = _TABLE_MAP.get((table_key or "").strip())
    if not table:
        raise ValueError(f"Tabla desconocida: {table_key}")
    clear_column_cache(SCHEMA, table)
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name, data_type
                  FROM information_schema.columns
                 WHERE table_schema = %s AND table_name = %s
                 ORDER BY ordinal_position
                """,
                (SCHEMA, table),
            )
            rows = cur.fetchall()
    columns = [
        {"name": r["column_name"], "data_type": r["data_type"]}
        for r in rows
        if r.get("column_name")
    ]
    return {"ok": True, "table": table_key, "schema": SCHEMA, "columns": columns}


def _catalog_audit_snapshot(catalog: Dict[str, Any]) -> Dict[str, Any]:
    indicators = catalog.get("indicators") or []
    return {
        "indicators_count": len(indicators),
        "indicator_ids": [ind.get("id") for ind in indicators if isinstance(ind, dict)],
        "groups": [
            {"id": g.get("id"), "label": g.get("label")}
            for g in (catalog.get("groups") or [])
            if isinstance(g, dict)
        ],
    }


def _indicator_audit_snapshot(ind: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(ind, dict):
        return None
    # Copia profunda para no mutar el catálogo en memoria.
    return json.loads(json.dumps(ind))


def _indicator_audit_summary(
    action: str, indicator_id: Optional[str], after_json: Optional[Dict[str, Any]]
) -> str:
    after = after_json if isinstance(after_json, dict) else {}
    if action == "restore_catalog":
        when = after.get("restored_from_at") or after.get("restored_from") or ""
        return f"Versión del {when}" if when else "Versión anterior"
    if action == "replace_catalog":
        n = after.get("indicators_count")
        return f"Catálogo completo ({n} indicadores)" if n is not None else "Catálogo completo"
    label = after.get("label") or indicator_id or "—"
    group = after.get("group_id")
    if group:
        return f"{label} · {group}"
    return str(label)


def save_admin_catalog(
    catalog: Dict[str, Any], *, user_id: Optional[int] = None
) -> Dict[str, Any]:
    before_catalog = load_indicators_catalog_raw()
    before_snap = _catalog_audit_snapshot(before_catalog)
    result = save_indicators_catalog(catalog)
    after_snap = _catalog_audit_snapshot(catalog)
    if user_id is not None:
        record_audit(int(user_id), "replace_catalog", None, before_snap, after_snap)
    return result


def upsert_indicator(
    entry: Dict[str, Any], *, user_id: Optional[int] = None
) -> Dict[str, Any]:
    catalog = load_indicators_catalog_raw()
    catalog = json.loads(json.dumps(catalog))
    groups = catalog.get("groups") or []
    validate_indicator_entry(entry, groups)
    indicators = catalog.get("indicators") or []
    iid = entry["id"]
    before_entry: Optional[Dict[str, Any]] = None
    found = False
    for i, ind in enumerate(indicators):
        if ind.get("id") == iid:
            before_entry = ind
            indicators[i] = entry
            found = True
            break
    if not found:
        indicators.append(entry)
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["indicator_id"] = iid
    result["created"] = not found
    if user_id is not None:
        action = "create_indicator" if not found else "update_indicator"
        record_audit(
            int(user_id),
            action,
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    # P5/H5: si el entry trae core_contract, upsert también en CORE.
    core_pub = entry.get("core_contract")
    if not core_pub and isinstance(entry.get("amigo"), dict):
        core_pub = entry["amigo"].get("core_contract")
    if isinstance(core_pub, dict) and core_pub.get("clave"):
        try:
            from amigo.core_indicator_writer import upsert_core_indicator

            result["core"] = upsert_core_indicator(core_pub)
            if not entry.get("core_indicator_key"):
                entry["core_indicator_key"] = str(core_pub["clave"]).strip()
                # re-save vínculo presentación → CORE
                for i, ind in enumerate(catalog.get("indicators") or []):
                    if ind.get("id") == iid:
                        catalog["indicators"][i] = entry
                        break
                save_indicators_catalog(catalog)
                result["core_indicator_key"] = entry["core_indicator_key"]
        except Exception as exc:
            result["core_error"] = str(exc)[:400]
            result["ok_core"] = False
    # SVTI: vincular indicador a fuente si el entry trae vigencia_source_key
    try:
        from vigencia.service import sync_indicator_consumer

        vkey = sync_indicator_consumer(
            indicator_id=iid,
            source_key=str(entry.get("vigencia_source_key") or "").strip() or None,
        )
        if vkey:
            result["vigencia_source_key"] = vkey
            if entry.get("vigencia_source_key") != vkey:
                entry["vigencia_source_key"] = vkey
                for i, ind in enumerate(catalog.get("indicators") or []):
                    if ind.get("id") == iid:
                        catalog["indicators"][i] = entry
                        break
                save_indicators_catalog(catalog)
    except Exception as vig_exc:  # noqa: BLE001
        result["vigencia_warning"] = str(vig_exc)[:200]
    return result


METADATA_TEXT_KEYS = (
    "periodicidad",
    "unidad_medida",
    "fuente",
    "nota_general",
    "fecha_inicial",
    "fecha_final",
    "ultima_actualizacion",
)
_METADATA_MAX_LEN = 4000
_METADATA_MAX_NOTAS = 30


def _clean_meta_text(value: Any, key: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"'{key}' debe ser texto")
    text = value.strip()
    if len(text) > _METADATA_MAX_LEN:
        raise ValueError(f"'{key}' es demasiado largo (máx. {_METADATA_MAX_LEN} caracteres)")
    return text


def update_indicator_metadata(
    indicator_id: str, patch: Dict[str, Any], *, user_id: Optional[int] = None
) -> Dict[str, Any]:
    """Actualiza solo los textos de la ficha técnica (panel Metadatos del Atlas)."""
    if not isinstance(patch, dict):
        raise ValueError("Metadatos inválidos")
    iid = (indicator_id or "").strip()
    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))
    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    for key in METADATA_TEXT_KEYS:
        if key in patch:
            md[key] = _clean_meta_text(patch[key], key)
    if "notas" in patch:
        raw = patch["notas"]
        if not isinstance(raw, list) or len(raw) > _METADATA_MAX_NOTAS:
            raise ValueError(f"'notas' debe ser una lista (máx. {_METADATA_MAX_NOTAS})")
        notas = []
        for n in raw:
            if not isinstance(n, dict):
                raise ValueError("Cada nota debe tener periodo y texto")
            texto = _clean_meta_text(n.get("texto"), "nota")
            if texto:
                notas.append({"periodo": _clean_meta_text(n.get("periodo"), "periodo"), "texto": texto})
        md["notas"] = notas
        md.pop("notes", None)
    entry["metadata"] = md
    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["indicator_id"] = iid
    result["metadata"] = md
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_metadata",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def patch_indicator_enr_presentation(
    indicator_id: str,
    *,
    data_year: int,
    published_at: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Watcher ENR: actualiza encabezado (presentation.title), ficha (metadata),
    labels de fields y columnas estables + aliases legacy.
    """
    return _patch_indicator_vital_presentation(
        indicator_id or "socio_nacimientos",
        kind="nacimientos",
        data_year=data_year,
        published_at=published_at,
        user_id=user_id,
    )


def patch_indicator_edr_presentation(
    indicator_id: str,
    *,
    data_year: int,
    published_at: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Watcher EDR defunciones: misma forma que ENR con claves defu / por_def_*."""
    return _patch_indicator_vital_presentation(
        indicator_id or "socio_defunciones",
        kind="defunciones",
        data_year=data_year,
        published_at=published_at,
        user_id=user_id,
    )


def patch_indicator_um_presentation(
    indicator_id: str,
    *,
    label_corto: str,
    label_largo: str,
    periodo: str,
    published_at: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Watcher Unidades médicas (CLUES): subtitle/footer/ficha con mes-año del XLSX.
    Conserva columnas IMSS…SSA + Total.
    """
    iid = (indicator_id or "").strip() or "socio_unidades_medicas"
    corto = _clean_meta_text(label_corto, "label_corto") or "CLUES"
    largo = _clean_meta_text(label_largo, "label_largo") or corto
    year = str(periodo or "").strip()
    # CLUES/DGIS solo publica mes-año del corte (YYYYMM). No inventar día (p. ej. 31).
    # Si viene published_at (texto scrape o mes-año), usarlo; si no, label_largo.
    pub = (
        _clean_meta_text(published_at, "ultima_actualizacion") if published_at else ""
    ) or largo
    fuente = f'"CLUES Secretaría de Salud- {largo} (depurando bajas)".'
    subtitle = f"CLUES Secretaría de Salud · {corto}"
    title_table = "Unidades médicas en servicio por municipio"

    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))

    entry["subtitle"] = subtitle
    presentation = (
        entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    )
    presentation["title"] = title_table
    presentation["footer"] = f"Fuente: {fuente}"
    presentation["sort_by"] = presentation.get("sort_by") or "total"
    entry["presentation"] = presentation

    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["title"] = md.get("title") or "Unidades médicas en servicio"
    md["periodicidad"] = md.get("periodicidad") or "Mensual"
    md["unidad_medida"] = md.get("unidad_medida") or "Establecimientos de salud"
    md["fuente"] = fuente
    if year:
        md["fecha_final"] = year
    md["ultima_actualizacion"] = pub
    entry["metadata"] = md

    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = f"Fuente: {fuente}"
    entry["export"] = export

    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["subtitle"] = subtitle
    result["fuente"] = fuente
    result["periodo"] = year or None
    result["published_at"] = pub or None
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def patch_indicator_escolaridad_presentation(
    indicator_id: str,
    *,
    data_year: int,
    published_at: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Watcher Grado promedio de escolaridad (CPV):
    subtitle/footer/ficha con año del censo + ultima_actualizacion (fecha elaboración si existe).
    """
    year = int(data_year)
    if year < 1900 or year > 2100:
        raise ValueError(f"data_year inválido: {data_year}")
    iid = (indicator_id or "").strip() or "socio_escolaridad"
    pub = (
        _clean_meta_text(published_at, "ultima_actualizacion") if published_at else ""
    )
    fuente = (
        f"INEGI. Censo de Población y Vivienda {year}. "
        "Tabulados del cuestionario básico. Educación 14. "
        "Principales resultados por localidad (ITER)."
    )
    subtitle = f"INEGI · Censo {year}"
    title_table = (
        f"Grado promedio de escolaridad por entidad y municipios seleccionados"
    )
    footer = f"Fuente: {fuente}"

    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))

    entry["subtitle"] = subtitle
    presentation = (
        entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    )
    presentation["title"] = title_table
    presentation["footer"] = footer
    presentation["sort_by"] = presentation.get("sort_by") or "graproes"
    entry["presentation"] = presentation

    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["title"] = md.get("title") or "Grado promedio de escolaridad"
    md["periodicidad"] = md.get("periodicidad") or "Quinquenal"
    md["unidad_medida"] = md.get("unidad_medida") or "Grado promedio de escolaridad"
    md["fuente"] = fuente
    md["fecha_final"] = str(year)
    if pub:
        md["ultima_actualizacion"] = pub
    if not md.get("nota_general"):
        md["nota_general"] = (
            "Esta información se actualiza cada cinco años mediante los "
            "Censos y Conteos de población y vivienda."
        )
    entry["metadata"] = md

    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = footer
    entry["export"] = export

    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["subtitle"] = subtitle
    result["fuente"] = fuente
    result["periodo"] = str(year)
    result["published_at"] = pub or None
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def patch_indicator_caracteristicas_economicas_presentation(
    indicator_id: str,
    *,
    program_year: int,
    data_year: int,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Watcher Características económicas (CE): ficha/fuente con program_year + data_year."""
    py = int(program_year)
    dy = int(data_year)
    if py < 1990 or py > 2100 or dy < 1990 or dy > 2100:
        raise ValueError(f"años inválidos: program={program_year} data={data_year}")
    iid = (indicator_id or "").strip() or "eco_caracteristicas_economicas"
    fuente = (
        f"INEGI. Censos Económicos {py}. Datos abiertos "
        f"(referencia {dy}). https://www.inegi.org.mx/programas/ce/{py}/"
    )
    subtitle = f"UE, empleo y producción bruta (INEGI · Censos Económicos {py})"
    title_table = f"Características económicas por municipios seleccionados {dy}"
    footer = f"Fuente: {fuente}"

    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))

    entry["subtitle"] = subtitle
    presentation = (
        entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    )
    presentation["title"] = title_table
    presentation["footer"] = footer
    presentation["sort_by"] = presentation.get("sort_by") or "prod_brut"
    entry["presentation"] = presentation

    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["title"] = md.get("title") or "Características económicas"
    md["periodicidad"] = md.get("periodicidad") or "Quinquenal"
    md["unidad_medida"] = md.get("unidad_medida") or ""
    md["fuente"] = fuente
    md["fecha_final"] = str(dy)
    if not md.get("nota_general"):
        md["nota_general"] = (
            "Los Censos Económicos se realizan cada cinco años (años terminados en 4 y 9). "
            f"El programa {py} reporta la actividad económica del año {dy}."
        )
    entry["metadata"] = md

    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = footer
    entry["export"] = export

    entry["core_indicator_key"] = entry.get("core_indicator_key") or "caracteristicas_economicas"
    amigo = entry.get("amigo") if isinstance(entry.get("amigo"), dict) else {}
    amigo["core_clave"] = "caracteristicas_economicas"
    entry["amigo"] = amigo
    entry["refresh_mold"] = {
        "core_clave": "caracteristicas_economicas",
        "metrics": {
            "ue": {"metrica_clave": "ue", "periodo": str(dy)},
            "pers_ocup": {"metrica_clave": "pers_ocup", "periodo": str(dy)},
            "prod_brut": {"metrica_clave": "prod_brut", "periodo": str(dy)},
        },
    }

    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["subtitle"] = subtitle
    result["fuente"] = fuente
    result["periodo"] = str(dy)
    result["program_year"] = py
    result["data_year"] = dy
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def patch_indicator_unidades_economicas_presentation(
    indicator_id: str,
    *,
    label_corto: str,
    label_largo: str,
    periodo: str,
    edition: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Watcher Unidades económicas (DENUE): ficha/fuente con edición YYYY/MM."""
    iid = (indicator_id or "").strip() or "eco_unidades_economicas"
    corto = _clean_meta_text(label_corto, "label_corto") or "DENUE"
    largo = _clean_meta_text(label_largo, "label_largo") or corto
    year = str(periodo or "").strip()
    ed = _clean_meta_text(edition, "edition") if edition else ""
    pub = largo
    fuente = (
        f"INEGI. Directorio Estadístico Nacional de Unidades Económicas (DENUE) "
        f"Interactivo, {largo.lower()}."
    )
    subtitle = f"DENUE por municipio · {corto}"
    title_table = (
        f"Unidades económicas por municipios seleccionados {year or corto}"
    )

    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))

    entry["subtitle"] = subtitle
    presentation = (
        entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    )
    presentation["title"] = title_table
    presentation["footer"] = f"Fuente: {fuente}"
    presentation["sort_by"] = presentation.get("sort_by") or "ue_den"
    entry["presentation"] = presentation

    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["title"] = md.get("title") or "Unidades económicas"
    md["periodicidad"] = md.get("periodicidad") or "Semestral"
    md["unidad_medida"] = md.get("unidad_medida") or "Unidades económicas"
    md["fuente"] = fuente
    if year:
        md["fecha_final"] = year
    md["ultima_actualizacion"] = pub
    if not md.get("nota_general"):
        md["nota_general"] = (
            "Conteo de establecimientos DENUE por municipio "
            f"(edición {ed or corto}). Nacional no aplica (ZIP estatal)."
        )
    entry["metadata"] = md

    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = f"Fuente: {fuente}"
    entry["export"] = export

    entry["core_indicator_key"] = entry.get("core_indicator_key") or "unidades_economicas"
    amigo = entry.get("amigo") if isinstance(entry.get("amigo"), dict) else {}
    amigo["core_clave"] = "unidades_economicas"
    entry["amigo"] = amigo
    entry["refresh_mold"] = {
        "core_clave": "unidades_economicas",
        "metrics": {
            "ue_den": {"metrica_clave": "ue_den", "periodo": year or ""},
        },
    }

    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["subtitle"] = subtitle
    result["fuente"] = fuente
    result["periodo"] = year or None
    result["edition"] = ed or None
    result["published_at"] = pub or None
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def patch_indicator_superficie_agricultura_presentation(
    indicator_id: str,
    *,
    periodo: str,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Watcher Superficie con agricultura (AMCA): ficha/fuente cuadro 07."""
    iid = (indicator_id or "").strip() or "eco_superficie_agricultura"
    year = str(periodo or "").strip() or "2016"
    fuente = (
        "INEGI. Actualización del marco censal agropecuario "
        f"{year}. Cuadro AMCA_{year}_07."
    )
    subtitle = f"AMCA {year} · hectáreas"
    title_table = "Superficie con agricultura por municipios seleccionados"

    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))

    entry["subtitle"] = subtitle
    presentation = (
        entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    )
    presentation["title"] = title_table
    presentation["footer"] = f"Fuente: {fuente}"
    presentation["sort_by"] = presentation.get("sort_by") or "sup_sembrieg"
    entry["presentation"] = presentation

    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["title"] = md.get("title") or "Superficie con agricultura"
    md["periodicidad"] = md.get("periodicidad") or "Por evento"
    md["unidad_medida"] = md.get("unidad_medida") or "Hectáreas"
    md["fuente"] = fuente
    md["fecha_final"] = year
    md["ultima_actualizacion"] = f"AMCA {year}"
    if not md.get("nota_general"):
        md["nota_general"] = (
            "Superficie a cielo abierto y sembrada estimada (temporal/riego) "
            f"según AMCA {year} cuadro 07. La sembrada estimada corresponde a "
            "cultivos del cuadro (no inventar día de corte)."
        )
    entry["metadata"] = md

    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = f"Fuente: {fuente}"
    entry["export"] = export

    entry["core_indicator_key"] = entry.get("core_indicator_key") or "superficie_agricultura"
    amigo = entry.get("amigo") if isinstance(entry.get("amigo"), dict) else {}
    amigo["core_clave"] = "superficie_agricultura"
    entry["amigo"] = amigo
    entry["refresh_mold"] = {
        "core_clave": "superficie_agricultura",
        "metrics": {
            "sup_cieloabtot": {"metrica_clave": "sup_cieloabtot", "periodo": year},
            "sup_sembtot": {"metrica_clave": "sup_sembtot", "periodo": year},
            "sup_sembtemp": {"metrica_clave": "sup_sembtemp", "periodo": year},
            "sup_sembrieg": {"metrica_clave": "sup_sembrieg", "periodo": year},
        },
    }

    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["subtitle"] = subtitle
    result["fuente"] = fuente
    result["periodo"] = year
    result["published_at"] = f"AMCA {year}"
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def patch_indicator_inversion_publica_presentation(
    indicator_id: str,
    *,
    periodo: str,
    folder_year: str = "",
    municipal_breakdown: bool = False,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Ficha Inversión pública: año del dato y nota si no hay desglose municipal."""
    iid = (indicator_id or "").strip() or "gov_inversion_publica"
    year = str(periodo or "").strip()
    edition = str(folder_year or year).strip()
    fuente = (
        "INEGI. México en cifras, Tabulados de Integración, "
        f"{edition}. Cuadro 24.10."
    )
    subtitle = f"Miles de pesos · INEGI {year}" if year else "Miles de pesos"
    nota = (
        "Incluye el monto ejercido por municipio según finalidad."
        if municipal_breakdown
        else (
            "Este apartado se refiere a la inversión con cobertura estatal "
            "y no se muestra el desglose para cada municipio."
        )
    )
    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))
    entry["subtitle"] = subtitle
    presentation = entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    presentation["footer"] = f"Fuente: {fuente}"
    entry["presentation"] = presentation
    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["fuente"] = fuente
    md["unidad_medida"] = md.get("unidad_medida") or "Miles de pesos"
    md["fecha_final"] = year
    md["ultima_actualizacion"] = f"INEGI {year}" if year else edition
    md["nota_general"] = nota
    md["notas"] = [{"periodo": year, "texto": nota}]
    entry["metadata"] = md
    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = f"Fuente: {fuente}"
    entry["export"] = export
    if year:
        entry["refresh_mold"] = {
            "core_clave": "inversion_publica",
            "metrics": {
                key: {"metrica_clave": key, "periodo": year}
                for key in (
                    "total_inv",
                    "gob_inv",
                    "desoc_inv",
                    "desec_inv",
                    "otras_inv",
                )
            },
        }
    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["subtitle"] = subtitle
    result["fuente"] = fuente
    result["periodo"] = year
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def patch_indicator_instituciones_admin_presentation(
    indicator_id: str,
    *,
    periodo: str,
    program_year: str = "",
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Ficha instituciones admin: pie de fuente, metadato y periodo del dato."""
    iid = (indicator_id or "").strip() or "gov_instituciones_admin_publica"
    year = str(periodo or "").strip()
    program = str(program_year or year).strip()
    fuente = (
        "INEGI. Censo Nacional de Gobiernos Municipales y Demarcaciones "
        f"Territoriales de la Ciudad de México {program}. Tabulados básicos, "
        f"estructura organizacional y recursos. Cifras {year}."
    )
    subtitle = (
        f"CNGMD {program} · instituciones y personal · {year}"
        if program and year
        else "Instituciones y personal"
    )
    nota = (
        "Total, centralizada y paraestatal cuentan instituciones. "
        f"Personal son personas adscritas. Referencia {year} (CNGMD {program}). "
        "El nacional es CVE_GEO 00000 y el estatal es CVE_MUN 000 de la entidad."
    )
    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))
    entry["subtitle"] = subtitle
    presentation = entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    presentation["footer"] = f"Fuente: {fuente}"
    entry["presentation"] = presentation
    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["fuente"] = fuente
    md["unidad_medida"] = md.get("unidad_medida") or "Instituciones y personas"
    md["fecha_final"] = year
    md["ultima_actualizacion"] = f"CNGMD {program}" if program else year
    md["nota_general"] = nota
    md["notas"] = [{"periodo": year, "texto": nota}]
    entry["metadata"] = md
    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = f"Fuente: {fuente}"
    entry["export"] = export
    if year:
        entry["refresh_mold"] = {
            "core_clave": "instituciones_administracion_publica",
            "metrics": {
                key: {"metrica_clave": key, "periodo": year}
                for key in (
                    "total_inst",
                    "inst_central",
                    "inst_parampal",
                    "personal",
                )
            },
        }
    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["subtitle"] = subtitle
    result["fuente"] = fuente
    result["periodo"] = year
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def patch_indicator_habitantes_por_policia_presentation(
    indicator_id: str,
    *,
    periodo: str,
    program_year: str = "",
    census_year: str = "",
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Ficha habitantes por policía: pie, metadato, botón y periodos del dato."""
    iid = (indicator_id or "").strip() or "gov_habitantes_por_policia"
    year = str(periodo or "").strip()
    program = str(program_year or year).strip()
    census = str(census_year or "").strip()
    fuente = (
        "INEGI. Censo Nacional de Gobiernos Municipales y Demarcaciones "
        f"Territoriales de la Ciudad de México {program}. Datos abiertos, "
        f"Seguridad pública, Recursos humanos. Cifras {year}. "
        f"Censo de Población y Vivienda {census}."
    )
    subtitle = (
        f"CNGMD {program} · habitantes por policía · {year}"
        if program and year
        else "Habitantes por policía"
    )
    nota = (
        f"Habitantes por policía = población del Censo {census} entre policías "
        f"preventivos (suma de sexostt) con corte {year} (CNGMD {program}), "
        "redondeado sin decimales. Si el municipio no reporta policías, "
        "el valor es la población total."
    )
    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))
    entry["subtitle"] = subtitle
    presentation = entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    presentation["footer"] = f"Fuente: {fuente}"
    if year:
        presentation["title"] = (
            f"Número de habitantes por policía en municipios seleccionados {year}"
        )
    entry["presentation"] = presentation
    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["fuente"] = fuente
    md["unidad_medida"] = md.get("unidad_medida") or "Habitantes por policía"
    md["fecha_final"] = year
    md["ultima_actualizacion"] = f"CNGMD {program}" if program else year
    md["nota_general"] = nota
    md["notas"] = [{"periodo": year, "texto": nota}]
    entry["metadata"] = md
    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = f"Fuente: {fuente}"
    entry["export"] = export
    if year:
        pob_periodo = census or year
        entry["refresh_mold"] = {
            "core_clave": "habitantes_por_policia",
            "metrics": {
                "habxpol": {"metrica_clave": "habxpol", "periodo": year},
                "pob_tot": {"metrica_clave": "pob_tot", "periodo": pob_periodo},
                "pol_prev": {"metrica_clave": "pol_prev", "periodo": year},
            },
        }
    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["subtitle"] = subtitle
    result["fuente"] = fuente
    result["periodo"] = year
    result["census_year"] = census
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def patch_indicator_poblacion_ocupada_presentation(
    indicator_id: str,
    *,
    data_year: int,
    published_at: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Watcher Población ocupada (CPV):
    subtitle/footer/ficha con año del censo + ultima_actualizacion.
    """
    year = int(data_year)
    if year < 1900 or year > 2100:
        raise ValueError(f"data_year inválido: {data_year}")
    iid = (indicator_id or "").strip() or "eco_poblacion_ocupada"
    pub = (
        _clean_meta_text(published_at, "ultima_actualizacion") if published_at else ""
    )
    fuente = (
        f"INEGI. Censo de Población y Vivienda {year}. "
        "Tabulados del Cuestionario Básico. Características económicas 4."
    )
    subtitle = f"Por escolaridad y municipio (INEGI {year})"
    title_table = (
        "Población ocupada por entidad federativa según escolaridad "
        f"y municipios seleccionados {year}"
    )
    footer = f"Fuente: {fuente}"

    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))

    entry["subtitle"] = subtitle
    presentation = (
        entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    )
    presentation["title"] = title_table
    presentation["footer"] = footer
    presentation["sort_by"] = presentation.get("sort_by") or "ocupada"
    entry["presentation"] = presentation

    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["title"] = md.get("title") or "Población ocupada"
    md["periodicidad"] = md.get("periodicidad") or "Decenal"
    md["unidad_medida"] = md.get("unidad_medida") or "Personas"
    md["fuente"] = fuente
    md["fecha_final"] = str(year)
    if pub:
        md["ultima_actualizacion"] = pub
    if not md.get("nota_general"):
        md["nota_general"] = (
            "Esta información se actualiza cada diez años mediante los "
            "Censos de población y vivienda."
        )
    entry["metadata"] = md

    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = footer
    entry["export"] = export

    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["subtitle"] = subtitle
    result["fuente"] = fuente
    result["periodo"] = str(year)
    result["published_at"] = pub or None
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def patch_indicator_analfabetismo_presentation(
    indicator_id: str,
    *,
    data_year: int,
    prev_year: Optional[int] = None,
    published_at: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Watcher Tasa de analfabetismo (CPV):
    subtitle/footer/ficha con latest+prev + ultima_actualizacion.
    """
    year = int(data_year)
    if year < 1900 or year > 2100:
        raise ValueError(f"data_year inválido: {data_year}")
    prev = int(prev_year) if prev_year else None
    if prev is not None and (prev < 1900 or prev > 2100):
        raise ValueError(f"prev_year inválido: {prev_year}")
    iid = (indicator_id or "").strip() or "socio_analfabetismo"
    pub = (
        _clean_meta_text(published_at, "ultima_actualizacion") if published_at else ""
    )
    years_label = f"{prev} y {year}" if prev else str(year)
    fuente = (
        f"INEGI. Censos de Población y Vivienda {years_label}. "
        "Tabulados del cuestionario básico. Educación 4."
    )
    subtitle = f"INEGI · Censos {years_label}"
    title_table = (
        "Tasa de analfabetismo de la población de 15 años y más por entidad federativa "
        f"y municipios seleccionados {years_label}"
    )
    footer = f"Fuente: {fuente}"
    table_title = (
        f"Tasa de analfabetismo por municipios seleccionados {year}"
    )

    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))

    entry["subtitle"] = subtitle
    presentation = (
        entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    )
    presentation["title"] = title_table
    presentation["table_title"] = table_title
    presentation["footer"] = footer
    presentation["sort_by"] = presentation.get("sort_by") or "tasa_an_red"
    entry["presentation"] = presentation

    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["title"] = md.get("title") or "Tasa de analfabetismo"
    md["periodicidad"] = md.get("periodicidad") or "Decenal"
    md["unidad_medida"] = md.get("unidad_medida") or "%"
    md["fuente"] = fuente
    md["fecha_final"] = str(year)
    if pub:
        md["ultima_actualizacion"] = pub
    if not md.get("nota_general"):
        md["nota_general"] = (
            "Esta información se actualiza cada diez años mediante los "
            "Censos de población y vivienda."
        )
    entry["metadata"] = md

    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = footer
    entry["export"] = export

    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["subtitle"] = subtitle
    result["fuente"] = fuente
    result["periodo"] = str(year)
    result["prev_year"] = prev
    result["published_at"] = pub or None
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def patch_indicator_participacion_vivh_presentation(
    indicator_id: str,
    *,
    latest_year: int,
    prev_year: int,
    prev_prev_year: int,
    published_at: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Watcher Participación vivh (CPV triple):
    labels de tasas con años reales (prev_prev–prev / prev–latest) + ficha/footer.
    """
    ly = int(latest_year)
    py = int(prev_year)
    ppy = int(prev_prev_year)
    for name, y in (("latest_year", ly), ("prev_year", py), ("prev_prev_year", ppy)):
        if y < 1900 or y > 2100:
            raise ValueError(f"{name} inválido: {y}")
    iid = (indicator_id or "").strip() or "viv_participacion_vivh"
    pub = (
        _clean_meta_text(published_at, "ultima_actualizacion") if published_at else ""
    )
    span_older = f"{ppy}–{py}"
    span_newer = f"{py}–{ly}"
    years_fuente = f"{ppy}, {py} y {ly}"
    fuente = (
        f"INEGI. XII Censo General de Población y Vivienda {ppy}. "
        f"Censos de Población y Vivienda {py} y {ly}. "
        "Tabulados del Cuestionario Básico. Vivienda."
    )
    subtitle = f"Participación % y tasas de crecimiento ({span_older} / {span_newer})"
    footer = f"Fuente: {fuente}"
    label_older = f"Tasa crecimiento viviendas {span_older}"
    label_newer = f"Tasa crecimiento viviendas {span_newer}"

    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))

    entry["subtitle"] = subtitle
    fields = entry.get("fields") if isinstance(entry.get("fields"), list) else []
    for f in fields:
        if not isinstance(f, dict):
            continue
        key = str(f.get("key") or "")
        if key == "creci_viv_pp_prev":
            f["label"] = label_older
        elif key == "creci_viv_prev_latest":
            f["label"] = label_newer
    entry["fields"] = fields

    presentation = (
        entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    )
    presentation["footer"] = footer
    presentation["table_title"] = presentation.get("table_title") or (
        "Tasa de crecimiento (viviendas)"
    )
    entry["presentation"] = presentation

    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["enabled"] = True
    md["title"] = md.get("title") or "Participación viviendas particulares habitadas"
    md["periodicidad"] = md.get("periodicidad") or "Decenal"
    md["unidad_medida"] = md.get("unidad_medida") or "%"
    md["fuente"] = fuente
    md["fecha_final"] = str(ly)
    if pub:
        md["ultima_actualizacion"] = pub
    if not md.get("nota_general"):
        md["nota_general"] = (
            "Esta información se actualiza cada diez años mediante los "
            "Censos de población y vivienda."
        )
    entry["metadata"] = md

    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = footer
    entry["export"] = export

    # Contrato molde / Studio «Datos del indicador» (periodos + nombres con años).
    entry["core_indicator_key"] = entry.get("core_indicator_key") or "participacion_viviendas"
    amigo = entry.get("amigo") if isinstance(entry.get("amigo"), dict) else {}
    amigo["core_clave"] = amigo.get("core_clave") or "participacion_viviendas"
    entry["amigo"] = amigo
    label_part = "Participación porcentual de viviendas particulares"
    entry["refresh_mold"] = {
        "core_clave": "participacion_viviendas",
        "metrics": {
            "part_por_vivh": {
                "periodo": str(ly),
                "metrica_clave": "part_por_vivh",
                "nombre": label_part,
                "niveles": ["ENTIDAD", "MUNICIPIO"],
            },
            "creci_viv_pp_prev": {
                "periodo": str(py),
                "metrica_clave": "creci_viv_pp_prev",
                "nombre": label_older,
                "niveles": ["ENTIDAD", "MUNICIPIO"],
            },
            "creci_viv_prev_latest": {
                "periodo": str(ly),
                "metrica_clave": "creci_viv_prev_latest",
                "nombre": label_newer,
                "niveles": ["ENTIDAD", "MUNICIPIO"],
            },
        },
    }

    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["ok"] = True
    result["indicator_id"] = iid
    result["subtitle"] = subtitle
    result["fuente"] = fuente
    result["label_creci_viv_pp_prev"] = label_older
    result["label_creci_viv_prev_latest"] = label_newer
    result["years"] = {"latest": ly, "prev": py, "prev_prev": ppy}
    result["periodo"] = years_fuente
    result["published_at"] = pub or None

    # Sync AMIGO-00-CORE (Indicators Studio lee de aquí).
    core_sync: Dict[str, Any]
    try:
        from amigo.core_indicator_writer import upsert_core_indicator

        core_sync = upsert_core_indicator(
            {
                "clave": "participacion_viviendas",
                "nombre": md.get("title")
                or "Participación viviendas particulares habitadas",
                "tema": "viv",
                "descripcion": (
                    "Participación % municipal y tasas de crecimiento de viviendas (CPV)"
                ),
                "activo": True,
                "replace_metrics": True,
                "metrics": [
                    {
                        "clave": "part_por_vivh",
                        "nombre": label_part,
                        "principal": True,
                        "orden": 1,
                        "niveles": ["ENTIDAD", "MUNICIPIO"],
                        "periodo": str(ly),
                    },
                    {
                        "clave": "creci_viv_pp_prev",
                        "nombre": label_older,
                        "principal": False,
                        "orden": 2,
                        "niveles": ["ENTIDAD", "MUNICIPIO"],
                        "periodo": str(py),
                    },
                    {
                        "clave": "creci_viv_prev_latest",
                        "nombre": label_newer,
                        "principal": False,
                        "orden": 3,
                        "niveles": ["ENTIDAD", "MUNICIPIO"],
                        "periodo": str(ly),
                    },
                ],
            }
        )
    except Exception as exc:  # noqa: BLE001
        logger = logging.getLogger(__name__)
        logger.warning("upsert CORE participacion_viviendas falló: %s", exc)
        core_sync = {"ok": False, "error": str(exc)}
    result["core_sync"] = core_sync

    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def _patch_indicator_vital_presentation(
    indicator_id: str,
    *,
    kind: str,
    data_year: int,
    published_at: Optional[str] = None,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    year = int(data_year)
    if year < 1900 or year > 2100:
        raise ValueError(f"data_year inválido: {data_year}")
    pub = _clean_meta_text(published_at, "ultima_actualizacion") if published_at else ""
    is_def = (kind or "").lower().startswith("def")
    if is_def:
        iid = (indicator_id or "").strip() or "socio_defunciones"
        title = (
            f"Defunciones por entidad federativa y municipios seleccionados {year}"
        )
        fuente = (
            f"INEGI. Estadísticas de Defunciones Registradas (EDR) {year}. "
            "Consulta interactiva de datos."
        )
        default_title = "Defunciones"
        nota_resid = (
            "La información se presenta por lugar de residencia habitual del fallecido."
        )
        nota_needle = "residencia habitual del fallecido"
        sort_by = "por_def_mun"
        state_metric = "defu"
        stable_fields = [
            {
                "key": "defu",
                "column": "defu",
                "label": f"Defunciones {year}",
                "type": "float",
                "source_table": "tab_nacional",
                "column_aliases": ["DEFU", "def_u", "DEF_U"],
            },
            {
                "key": "por_def_ent",
                "column": "por_def_ent",
                "label": f"% participación entidad {year}",
                "type": "percent",
                "source_table": "tab_nacional",
                "column_aliases": [
                    "defu_por",
                    "DEFU_POR",
                    "por_def_24",
                    "POR_DEF_24",
                    "por_def_2024",
                    "POR_DEF_2024",
                ],
            },
            {
                "key": "por_def_mun",
                "column": "por_def_mun",
                "label": f"% municipal / entidad {year}",
                "type": "percent",
                "source_table": "tab_municipal",
                "column_aliases": [
                    "por_def_2024_redo",
                    "porc_def_2024_redo",
                    "PORC_DEF_2024_REDO",
                    "POR_DEF_2024_REDO",
                    "por_def_2024",
                    "POR_DEF_2024",
                ],
            },
        ]
    else:
        iid = (indicator_id or "").strip() or "socio_nacimientos"
        title = (
            f"Nacimientos registrados por entidad federativa y municipios seleccionados {year}"
        )
        fuente = (
            f"INEGI. Estadísticas de Natalidad {year}. Consulta interactiva de datos."
        )
        default_title = "Nacimientos"
        nota_resid = (
            "La información se presenta por lugar de residencia habitual de la madre."
        )
        nota_needle = "residencia habitual de la madre"
        sort_by = "por_naci_mun"
        state_metric = "naci"
        stable_fields = [
            {
                "key": "naci",
                "column": "naci",
                "label": f"Nacimientos {year}",
                "type": "float",
                "source_table": "tab_nacional",
                "column_aliases": ["naci_24", "NACI_24", "naci24", "NACI24"],
            },
            {
                "key": "por_naci_ent",
                "column": "por_naci_ent",
                "label": f"% participación entidad {year}",
                "type": "percent",
                "source_table": "tab_nacional",
                "column_aliases": [
                    "por_naci24",
                    "POR_NACI24",
                    "por_naci_24",
                    "POR_NACI_24",
                ],
            },
            {
                "key": "por_naci_mun",
                "column": "por_naci_mun",
                "label": f"% municipal / entidad {year}",
                "type": "percent",
                "source_table": "tab_municipal",
                "column_aliases": [
                    "por_naci_2024_redo",
                    "porc_naci_2024_redo",
                    "PORC_NACI_2024_REDO",
                    "POR_NACI_2024_REDO",
                    "por_naci_2024",
                    "POR_NACI_2024",
                ],
            },
        ]

    catalog = json.loads(json.dumps(load_indicators_catalog_raw()))
    indicators = catalog.get("indicators") or []
    idx = next((i for i, ind in enumerate(indicators) if ind.get("id") == iid), None)
    if idx is None:
        raise LookupError(f"Indicador no encontrado: {iid}")
    before_entry = indicators[idx]
    entry = json.loads(json.dumps(before_entry))

    md = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    md["fuente"] = fuente
    md["fecha_final"] = str(year)
    if pub:
        md["ultima_actualizacion"] = pub
    md["title"] = md.get("title") or default_title
    notas = md.get("notas") if isinstance(md.get("notas"), list) else []
    if not any(
        nota_needle in str((n or {}).get("texto") or "").lower()
        for n in notas
        if isinstance(n, dict)
    ):
        notas = list(notas) + [{"periodo": "", "texto": nota_resid}]
    md["notas"] = notas
    if is_def:
        md["nota_general"] = nota_resid
    entry["metadata"] = md

    pres = entry.get("presentation") if isinstance(entry.get("presentation"), dict) else {}
    pres["title"] = title
    pres["footer"] = fuente
    pres["sort_by"] = sort_by
    pres["state_metric"] = state_metric
    entry["presentation"] = pres

    entry["subtitle"] = f"Por entidad y municipio (INEGI {year})"
    export = entry.get("export") if isinstance(entry.get("export"), dict) else {}
    export["footer"] = fuente
    entry["export"] = export
    entry["fields"] = stable_fields

    compare = entry.get("compare") if isinstance(entry.get("compare"), dict) else {}
    if compare:
        compare["sort_by"] = compare.get("sort_by") or sort_by
        entry["compare"] = compare

    validate_indicator_entry(entry, catalog.get("groups") or [])
    indicators[idx] = entry
    catalog["indicators"] = indicators
    result = save_indicators_catalog(catalog)
    result["indicator_id"] = iid
    result["presentation_title"] = title
    result["metadata"] = md
    result["data_year"] = year
    result["published_at"] = pub or None
    if user_id is not None:
        record_audit(
            int(user_id),
            "update_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            _indicator_audit_snapshot(entry),
        )
    return result


def delete_indicator(
    indicator_id: str, *, user_id: Optional[int] = None
) -> Dict[str, Any]:
    catalog = load_indicators_catalog_raw()
    catalog = json.loads(json.dumps(catalog))
    iid = (indicator_id or "").strip()
    before_entry: Optional[Dict[str, Any]] = None
    kept: List[Dict[str, Any]] = []
    for ind in catalog.get("indicators") or []:
        if ind.get("id") == iid:
            before_entry = ind
        else:
            kept.append(ind)
    if before_entry is None:
        raise ValueError(f"Indicador no encontrado: {iid}")
    catalog["indicators"] = kept
    result = save_indicators_catalog(catalog)
    result["deleted"] = iid
    if user_id is not None:
        record_audit(
            int(user_id),
            "delete_indicator",
            iid,
            _indicator_audit_snapshot(before_entry),
            {"id": iid, "label": (before_entry or {}).get("label") or iid},
        )
    return result


def list_indicators_audit(
    *,
    limit: int = 50,
    offset: int = 0,
    action: Optional[str] = None,
    indicator_id: Optional[str] = None,
) -> Dict[str, Any]:
    lim = max(1, min(int(limit or 50), 200))
    off = max(0, int(offset or 0))
    clauses = ["a.action = ANY(%s)"]
    params: List[Any] = [list(INDICATOR_AUDIT_ACTIONS)]
    if action:
        act = action.strip()
        if act not in INDICATOR_AUDIT_ACTIONS:
            raise ValueError(f"Acción de auditoría desconocida: {act}")
        clauses.append("a.action = %s")
        params.append(act)
    if indicator_id:
        clauses.append("LOWER(COALESCE(a.layer_id, '')) = LOWER(%s)")
        params.append(indicator_id.strip())
    where_sql = " AND ".join(clauses)
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT COUNT(*)::int AS n
                  FROM {ADMIN_SCHEMA}.catalog_audit a
                 WHERE {where_sql}
                """,
                params,
            )
            total = int((cur.fetchone() or {}).get("n") or 0)
            cur.execute(
                f"""
                SELECT a.id,
                       a.user_id,
                       a.action,
                       a.layer_id,
                       a.before_json,
                       a.after_json,
                       a.created_at,
                       u.username,
                       u.display_name
                  FROM {ADMIN_SCHEMA}.catalog_audit a
                  LEFT JOIN {ADMIN_SCHEMA}.users u ON u.id = a.user_id
                 WHERE {where_sql}
                 ORDER BY a.created_at DESC, a.id DESC
                 LIMIT %s OFFSET %s
                """,
                [*params, lim, off],
            )
            rows = cur.fetchall()
    entries: List[Dict[str, Any]] = []
    for row in rows:
        act = str(row.get("action") or "")
        after = row.get("after_json")
        if isinstance(after, str):
            try:
                after = json.loads(after)
            except json.JSONDecodeError:
                after = None
        iid = row.get("layer_id")
        entries.append(
            {
                "id": row.get("id"),
                "action": act,
                "action_label": INDICATOR_AUDIT_ACTION_LABELS.get(act, act),
                "indicator_id": iid,
                "summary": _indicator_audit_summary(
                    act, iid, after if isinstance(after, dict) else None
                ),
                "user_id": row.get("user_id"),
                "username": row.get("username"),
                "display_name": row.get("display_name"),
                "created_at": row.get("created_at").isoformat()
                if row.get("created_at")
                else None,
            }
        )
    return {"total": total, "limit": lim, "offset": off, "entries": entries}


# --- Vista previa de borrador (sin publicar) ---


def preview_draft_indicator(
    entry: Dict[str, Any],
    cve_mun: Optional[str] = None,
    nom_mun: Optional[str] = None,
    *,
    cve_ent: Optional[str] = None,
) -> Dict[str, Any]:
    """Datos para dibujar un indicador en borrador, igual que lo haría el Atlas."""
    from indicators_service import (
        IndicatorError,
        _meta_from_catalog,
        _sel,
        _try_amigo_municipal_ranking,
    )

    if not isinstance(entry, dict):
        raise ValueError("Borrador inválido")
    catalog = load_indicators_catalog_raw()
    validate_indicator_entry(entry, catalog.get("groups") or [])
    iid = str(entry["id"]).strip()
    cve, nom = _sel(cve_mun, nom_mun)

    # Indicadores ya cableados a AMIGO leen sus datos de CORE (la gráfica sale del borrador).
    published = any(
        isinstance(ind, dict) and ind.get("id") == iid
        for ind in catalog.get("indicators") or []
    )
    data: Optional[Dict[str, Any]] = None
    if published:
        data = _try_amigo_municipal_ranking(iid, cve, nom, cve_ent=cve_ent)
    if data is None:
        try:
            data = build_from_catalog_indicator(entry, cve, nom)
        except ProfileError as exc:
            raise IndicatorError(exc.code, exc.message, status=exc.status) from exc
    if not isinstance(data, dict):
        raise IndicatorError("QUERY_FAILED", "Respuesta de perfil inválida.")
    out = {**data}
    for k, v in _meta_from_catalog(entry).items():
        out.setdefault(k, v)
    out.setdefault("ok", True)
    if cve_ent:
        out.setdefault("cve_ent", cve_ent)
    out["data_summary"] = payload_data_summary(out)
    return out


_ROW_KEYS = (
    "top5",
    "bottom5",
    "states",
    "rows",
    "middle",
    "nacional",
    "estatal",
    "municipio",
    "entidad",
)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def payload_data_summary(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Cuenta filas y valores numéricos presentes en un payload de indicador."""
    rows = 0
    values = 0

    def _count(row: Any) -> None:
        nonlocal rows, values
        if not isinstance(row, dict):
            return
        nums = sum(1 for v in row.values() if _is_number(v))
        if nums:
            rows += 1
            values += nums

    for key in _ROW_KEYS:
        val = payload.get(key)
        if isinstance(val, list):
            for row in val:
                _count(row)
        else:
            _count(val)
    return {"rows": rows, "values": values, "has_data": values > 0}


# --- Estado por indicador (lista del Studio) ---


def _publication_core_key(ind: Dict[str, Any], amigo: Dict[str, Any]) -> Optional[str]:
    """Indicador CORE de una vista: enlace explícito o, si no, el molde que usa Refresh."""
    explicit = str(ind.get("core_indicator_key") or amigo.get("core_clave") or "").strip()
    if explicit:
        return explicit
    try:
        from amigo.mold_maps import MOLD_TO_VALOR
    except Exception:  # noqa: BLE001 — informativo; sin AMIGO no hay enlace
        return None
    base = str(ind.get("id") or "").removesuffix("__nacional")
    return str((MOLD_TO_VALOR.get(base) or {}).get("core_clave") or "").strip() or None


def publication_core_links() -> Dict[str, str]:
    """id de vista → clave CORE, sin consultar datos (para insignias inmediatas)."""
    out: Dict[str, str] = {}
    for ind in (load_indicators_catalog_raw().get("indicators") or []):
        if not isinstance(ind, dict) or not ind.get("id"):
            continue
        amigo = ind.get("amigo") if isinstance(ind.get("amigo"), dict) else {}
        key = _publication_core_key(ind, amigo)
        if key:
            out[str(ind["id"])] = key
    return out


def indicators_status(
    cve_mun: str = "001", *, cve_ent: Optional[str] = None
) -> Dict[str, Any]:
    """Para cada indicador: visible, enlazado a CORE y si hay datos para dibujarlo."""
    from indicators_service import IndicatorError, build_indicator_payload

    catalog = load_indicators_catalog_raw()
    out: List[Dict[str, Any]] = []
    for ind in catalog.get("indicators") or []:
        if not isinstance(ind, dict) or not ind.get("id"):
            continue
        iid = str(ind["id"])
        amigo = ind.get("amigo") if isinstance(ind.get("amigo"), dict) else {}
        core_key = _publication_core_key(ind, amigo)
        item: Dict[str, Any] = {
            "id": iid,
            "enabled": ind.get("enabled") is not False,
            "core_key": core_key,
            "linked": bool(core_key),
            "has_data": False,
            "rows": 0,
            "error": None,
        }
        try:
            payload = build_indicator_payload(
                iid, cve_mun, None, cve_ent=cve_ent, allow_disabled=True
            )
            summary = payload_data_summary(payload)
            item["has_data"] = summary["has_data"]
            item["rows"] = summary["rows"]
        except (IndicatorError, ProfileError) as exc:
            item["error"] = str(getattr(exc, "message", exc))[:300]
        except Exception as exc:  # noqa: BLE001 — el estado nunca debe tumbar la lista
            item["error"] = str(exc)[:300]
        out.append(item)
    return {"ok": True, "indicators": out}


# --- Versiones anteriores del catálogo ---

_STAMP_NAME_RE = re.compile(r"\.bak\.(\d{8}T\d{6}Z)$")


def _stamp_to_iso(stamp: str) -> Optional[str]:
    try:
        dt = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return dt.isoformat()


def _stamp_label(stamp: str) -> str:
    try:
        dt = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ")
    except ValueError:
        return stamp
    return dt.strftime("%d/%m/%Y %H:%M UTC")


def list_catalog_versions() -> Dict[str, Any]:
    """Copias automáticas del catálogo (se crean en cada publicación), más recientes primero."""
    path = Path(indicators_catalog_path())
    current = load_indicators_catalog_raw()
    current_ids = {
        ind.get("id") for ind in current.get("indicators") or [] if isinstance(ind, dict)
    }
    versions: List[Dict[str, Any]] = []
    for bak in reversed(list_stamped_backups(path)):
        m = _STAMP_NAME_RE.search(bak.name)
        if not m:
            continue
        item: Dict[str, Any] = {
            "name": bak.name,
            "created_at": _stamp_to_iso(m.group(1)),
            "indicators_count": None,
            "added": [],
            "removed": [],
            "valid": False,
        }
        try:
            data = json.loads(bak.read_text(encoding="utf-8"))
            inds = data.get("indicators") if isinstance(data, dict) else None
            if isinstance(inds, list):
                ids = {i.get("id") for i in inds if isinstance(i, dict)}
                item["indicators_count"] = len(inds)
                item["removed"] = sorted(x for x in current_ids - ids if x)
                item["added"] = sorted(x for x in ids - current_ids if x)
                item["valid"] = True
        except (OSError, ValueError):
            pass
        versions.append(item)
    return {"ok": True, "versions": versions}


def restore_catalog_version(
    name: str, *, user_id: Optional[int] = None
) -> Dict[str, Any]:
    """Vuelve a una copia anterior; la versión actual queda a su vez respaldada."""
    target_name = (name or "").strip()
    path = Path(indicators_catalog_path())
    match = next(
        (b for b in list_stamped_backups(path) if b.name == target_name), None
    )
    if match is None or not _STAMP_NAME_RE.search(match.name):
        raise ValueError("Versión no encontrada")
    data = json.loads(match.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("La versión elegida no es un catálogo válido")
    before_snap = _catalog_audit_snapshot(load_indicators_catalog_raw())
    result = save_indicators_catalog(data)
    stamp = _STAMP_NAME_RE.search(match.name).group(1)
    after_snap = {
        **_catalog_audit_snapshot(data),
        "restored_from": match.name,
        "restored_from_at": _stamp_label(stamp),
    }
    if user_id is not None:
        record_audit(int(user_id), "restore_catalog", None, before_snap, after_snap)
    result["restored_from"] = match.name
    return result
