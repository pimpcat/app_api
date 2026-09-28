"""Configuración UI GroSIG Studio 2 (legacy vs v2)."""

from __future__ import annotations

import os
from typing import Literal

StudioUiMode = Literal["legacy", "v2"]

_VALID = frozenset({"legacy", "v2"})


def _read_mode(env_name: str, default: str = "legacy") -> StudioUiMode:
    raw = (os.getenv(env_name) or default).strip().lower()
    return "v2" if raw == "v2" else "legacy"


def studio_ui_config_payload() -> dict:
    return {
        "ok": True,
        "studio_ui": _read_mode("GROSIG_STUDIO_UI"),
        "nodo_ui": _read_mode("GROSIG_NODO_STUDIO_UI"),
        "version": "2.0.0-preview",
    }
