"""Dry-run y descarga del ITER de la entidad para el KPI de viviendas."""

from __future__ import annotations

from typing import Any, Dict

from inegi_watcher.iter_localidad_fetch import (
    download_iter_localidades,
    list_editions,
    run_iter_localidades_dry_run,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_viviendas_particulares import SOURCE_ID


def download_viviendas_particulares(
    *, force: bool = False, background: bool = False
) -> Dict[str, Any]:
    """Mismo XLSX de «Principales resultados por localidad» de la entidad activa."""
    result = download_iter_localidades(force=force, background=background)
    if isinstance(result, dict):
        result["source_id"] = SOURCE_ID
    return result


def run_viviendas_particulares_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    result = run_iter_localidades_dry_run(force=force, accept_latest=accept_latest)
    if not isinstance(result, dict):
        return result
    result["source_id"] = SOURCE_ID
    message = str(result.get("message") or "")
    message = message.replace("ITER localidad", "Viviendas ITER")
    result["message"] = message
    profile = load_profile()
    last = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else None
    if last is not None:
        last["message"] = message
        profile["last_run"] = last
        save_profile(profile)
    return result


def peek_editions(profile: Dict[str, Any] | None = None) -> Dict[str, Any]:
    return list_editions(profile)
