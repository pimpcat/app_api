"""Dry-run + descarga DENUE para el indicador Unidades económicas (reusa denue)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from inegi_watcher.context import source_context
from inegi_watcher.denue_fetch import (
    download_denue_zip,
    latest_denue_zip_paths,
    run_denue_dry_run,
)
from inegi_watcher.profile import load_profile, save_profile


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sync_edition_hint_to_denue(ue_profile: Dict[str, Any]) -> None:
    """Propaga denue_edition_hint del perfil UE → perfil espacial denue (si hay)."""
    hint = ue_profile.get("denue_edition_hint")
    if not hint:
        return
    with source_context("denue"):
        dp = load_profile()
        if str(dp.get("denue_edition_hint") or "") != str(hint):
            dp["denue_edition_hint"] = hint
            save_profile(dp)


def run_ue_denue_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    """Olfatea edición DENUE en contexto espacial; refleja last_run en perfil UE."""
    ue_profile = load_profile()
    _sync_edition_hint_to_denue(ue_profile)

    with source_context("denue"):
        result = run_denue_dry_run(force=force, accept_latest=accept_latest)

    # Persist mirror on indicator profile (Studio / historial UE).
    profile = load_profile()
    last_run = result if isinstance(result, dict) else {}
    profile["last_run"] = {
        "ran_at": last_run.get("ran_at") or _utc_now_iso(),
        "ok": bool(last_run.get("ok")),
        "status": last_run.get("status"),
        "message": last_run.get("message"),
        "items_count": last_run.get("items_count"),
        "items_preview": (last_run.get("items") or [])[:8],
        "latest": (last_run.get("comparison") or {}).get("latest")
        or last_run.get("latest"),
        "is_new": bool(last_run.get("comparison", {}).get("is_new") or last_run.get("is_new")),
        "accepted_latest": bool(last_run.get("accepted_latest")),
        "edition": ((last_run.get("comparison") or {}).get("latest") or {}).get("edition"),
        "periodo": None,
        "source": "denue",
    }
    latest = profile["last_run"].get("latest") or {}
    if latest.get("edition"):
        ed = str(latest["edition"])
        profile["last_run"]["edition"] = ed
        # Periodo = año de la edición DENUE YYYY/MM
        profile["last_run"]["periodo"] = ed.split("/")[0] if "/" in ed else ed[:4]
    if accept_latest and latest.get("edition"):
        profile["last_known"] = {
            "title": latest.get("title") or f"DENUE {latest.get('edition')}",
            "edition": latest.get("edition"),
            "upc": latest.get("upc"),
            "corte": latest.get("edition"),
            "content_length": latest.get("content_length"),
            "last_modified": latest.get("last_modified"),
            "published_at": None,
        }
        profile["denue_edition_hint"] = latest.get("edition")
    save_profile(profile)
    return {**result, "source_id": "indicadores_unidades_economicas", "mirrored": True}


def download_ue_denue_zip(*, force: bool = False) -> Dict[str, Any]:
    """Reusa ZIP DENUE del staging espacial; descarga solo si falta."""
    with source_context("denue"):
        existing = latest_denue_zip_paths()
        if existing and not force:
            denue_prof = load_profile()
            ld = (
                denue_prof.get("last_download")
                if isinstance(denue_prof.get("last_download"), dict)
                else {}
            )
            lr = denue_prof.get("last_run") if isinstance(denue_prof.get("last_run"), dict) else {}
            latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
            edition = str(ld.get("edition") or latest.get("edition") or "").strip() or None
            result = {
                "ok": True,
                "status": "already_present",
                "message": (
                    f"ZIP DENUE ya en staging espacial: {len(existing)} partes"
                    if len(existing) > 1
                    else f"ZIP DENUE ya en staging espacial: {existing[0].name}"
                ),
                "path": str(existing[0]),
                "paths": [str(p) for p in existing],
                "bytes": sum(p.stat().st_size for p in existing),
                "edition": edition,
                "upc": ld.get("upc") or latest.get("upc"),
                "reused_from": "denue",
                "ran_at": _utc_now_iso(),
            }
        else:
            result = download_denue_zip(force=force)
            if result.get("ok"):
                art = result.get("artifact") if isinstance(result.get("artifact"), dict) else {}
                result = {
                    **result,
                    "path": art.get("path") or result.get("path"),
                    "paths": art.get("paths"),
                    "bytes": art.get("bytes") or result.get("bytes"),
                    "edition": art.get("edition") or result.get("edition"),
                    "upc": art.get("upc") or result.get("upc"),
                    "reused_from": None,
                }

    # Mirror last_download on UE profile
    profile = load_profile()
    if result.get("ok"):
        profile["last_download"] = {
            "ran_at": result.get("ran_at") or _utc_now_iso(),
            "ok": True,
            "status": result.get("status"),
            "edition": result.get("edition"),
            "upc": result.get("upc"),
            "path": result.get("path"),
            "bytes": result.get("bytes"),
            "reused_from": result.get("reused_from") or "denue_download",
        }
        if result.get("edition"):
            profile["denue_edition_hint"] = result.get("edition")
        save_profile(profile)
    return {**result, "source_id": "indicadores_unidades_economicas"}


def latest_ue_denue_zip_paths(
    profile: Optional[Dict[str, Any]] = None,
) -> List[Path]:
    """Partes del ZIP: last_download UE → staging espacial denue."""
    prof = profile or load_profile()
    ld = prof.get("last_download") if isinstance(prof.get("last_download"), dict) else {}
    hint = ld.get("path")
    if hint and Path(str(hint)).is_file():
        return [Path(str(hint))]
    with source_context("denue"):
        return latest_denue_zip_paths()


def latest_ue_denue_zip_path(
    profile: Optional[Dict[str, Any]] = None,
) -> Optional[Path]:
    """Path del ZIP: last_download UE → staging espacial denue."""
    paths = latest_ue_denue_zip_paths(profile)
    return paths[0] if paths else None
