"""Fetch XLSX CLUES para el indicador Unidades médicas (reusa clues_fetch)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from inegi_watcher.clues_fetch import (
    download_clues_xlsx,
    latest_clues_xlsx_path,
    run_clues_dry_run,
)
from inegi_watcher.profile import load_profile


def run_um_clues_dry_run(
    *, force: bool = False, accept_latest: bool = False
) -> Dict[str, Any]:
    """Dry-run = mismo scrape/HEAD que el watcher espacial CLUES."""
    return run_clues_dry_run(force=force, accept_latest=accept_latest)


def download_um_clues_xlsx(
    *, force: bool = False, url: Optional[str] = None
) -> Dict[str, Any]:
    """Descarga (o reusa) el XLSX nacional CLUES en staging compartido."""
    return download_clues_xlsx(force=force, url=url)


def latest_um_clues_xlsx_path(
    profile: Optional[Dict[str, Any]] = None,
) -> Optional[Path]:
    return latest_clues_xlsx_path(profile or load_profile())
