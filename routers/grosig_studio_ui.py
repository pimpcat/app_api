"""API pública: modo UI administrativa GroSIG Studio 2."""

from __future__ import annotations

from fastapi import APIRouter

from grosig.studio_ui_config import studio_ui_config_payload

router = APIRouter(tags=["grosig-studio-ui"])


@router.get("/grosig/studio-ui-config")
@router.get("/api/grosig/studio-ui-config")
def get_studio_ui_config():
    """Bootstrap front: legacy vs v2 para hub GroSIG y Nodo Studio."""
    return studio_ui_config_payload()
