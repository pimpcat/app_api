"""Escritura atómica del catálogo de indicadores (Indicators Studio).

Simétrico a ``theme_catalog_writer`` / ``visor_catalog_writer``: valida +
``save_json_atomic`` + invalida caches. La auditoría queda en
``indicators_admin_service``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from config_io import save_json_atomic
from indicator_profiles import list_handlers, list_profiles
from indicators_catalog_loader import (
    indicators_catalog_path,
    invalidate_indicators_catalog_cache,
)
from presentation_presets_loader import invalidate_presentation_presets_cache


def _validate_template_profile(iid: str, template: str, profile: str) -> None:
    """La gráfica elegida debe aceptar el perfil de datos (``response_profiles`` del preset)."""
    try:
        from presentation_presets_loader import preset_by_id

        preset = preset_by_id(template) or {}
    except (FileNotFoundError, ValueError, OSError):
        return
    allowed = preset.get("response_profiles") or []
    if allowed and profile not in allowed:
        label = preset.get("label") or template
        raise ValueError(
            f"{iid}: la gráfica «{label}» no admite el tipo de datos '{profile}' "
            f"(admite: {', '.join(allowed)})"
        )


def validate_indicator_entry(
    ind: Dict[str, Any], groups: List[Dict[str, Any]]
) -> None:
    if not ind.get("id"):
        raise ValueError("Indicador sin id")
    iid = str(ind["id"]).strip()
    if not iid.replace("_", "").isalnum() or not iid[0].isalpha():
        raise ValueError(f"id inválido: {iid}")
    if not ind.get("label"):
        raise ValueError(f"{iid}: falta label")
    gid = ind.get("group_id")
    group_ids = {g.get("id") for g in groups}
    if gid and gid not in group_ids:
        raise ValueError(f"{iid}: group_id desconocido '{gid}'")
    api = ind.get("api") or {}
    profile = api.get("response_profile")
    if not profile:
        raise ValueError(f"{iid}: falta api.response_profile")
    if profile not in list_profiles():
        raise ValueError(f"{iid}: response_profile desconocido '{profile}'")
    handler = (api.get("handler") or "").strip()
    if handler and handler not in list_handlers():
        raise ValueError(f"{iid}: handler desconocido '{handler}'")
    pres = ind.get("presentation") or {}
    if not pres.get("template"):
        raise ValueError(f"{iid}: falta presentation.template")
    _validate_template_profile(iid, str(pres.get("template")), profile)
    fields = ind.get("fields") or []
    if not fields:
        raise ValueError(f"{iid}: se requiere al menos un field")
    # Misma regla que el loader al leer catalog.json.
    from indicators_catalog_loader import _known_templates, _validate_presentation

    _validate_presentation(ind, Path("indicators-studio"), _known_templates())


def save_indicators_catalog(catalog: Dict[str, Any]) -> Dict[str, Any]:
    """Valida y escribe catalog.json (sin auditoría)."""
    if not isinstance(catalog, dict):
        raise ValueError("Catálogo inválido")
    groups = catalog.get("groups") or []
    indicators = catalog.get("indicators") or []
    if not groups:
        raise ValueError("groups vacío")
    if not indicators:
        raise ValueError("indicators vacío")

    seen = set()
    for ind in indicators:
        if not isinstance(ind, dict):
            raise ValueError("indicador debe ser objeto")
        validate_indicator_entry(ind, groups)
        iid = ind["id"]
        if iid in seen:
            raise ValueError(f"id duplicado: {iid}")
        seen.add(iid)

    path = Path(indicators_catalog_path())
    io_result = save_json_atomic(path, catalog)
    invalidate_indicators_catalog_cache()
    invalidate_presentation_presets_cache()
    return {
        "ok": True,
        "path": io_result["path"],
        "indicators_count": len(indicators),
        "backup": io_result.get("backup") or io_result.get("rolling_backup"),
    }
