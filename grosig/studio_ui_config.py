"""Configuración UI GroSIG Studio: v2 es la única interfaz (legacy retirado)."""

from __future__ import annotations

from typing import Literal

StudioUiMode = Literal["v2"]


def studio_ui_config_payload() -> dict:
    # GROSIG_STUDIO_UI / GROSIG_NODO_STUDIO_UI ya no se leen: los hubs legacy redirigen a v2.
    return {
        "ok": True,
        "studio_ui": "v2",
        "nodo_ui": "v2",
        "version": "2.0.0",
    }
