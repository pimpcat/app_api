"""Temas guardados (Theme Studio): guardar, aplicar con respaldo automático, borrar."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def _catalog(text: str) -> dict:
    return {
        "version": 1,
        "default_theme": "claro",
        "themes": {
            "claro": {"label": "Claro", "tokens": {"--text": text, "--shell-bg": "#40cfc6"}},
            "oscuro": {"label": "Oscuro", "tokens": {"--text": "#ecf1f8"}},
        },
    }


@pytest.fixture()
def tp(tmp_path, monkeypatch):
    cat = tmp_path / "catalog.json"
    cat.write_text(json.dumps(_catalog("#111111")), encoding="utf-8")
    monkeypatch.setenv("THEME_CATALOG_PATH", str(cat))
    import theme_catalog_loader
    import theme_profiles

    theme_catalog_loader.invalidate_theme_catalog_cache()
    yield theme_profiles
    theme_catalog_loader.invalidate_theme_catalog_cache()


def test_save_apply_with_auto_backup(tp, tmp_path):
    from theme_catalog_loader import load_theme_catalog_raw
    from theme_catalog_writer import save_theme_catalog

    out = tp.save_theme_profile("Institucional 2026")
    assert out["slug"] == "institucional-2026"
    assert out["profiles"][0]["swatches"]["claro"]["shell"] == "#40cfc6"

    save_theme_catalog(_catalog("#222222"))
    applied = tp.apply_theme_profile("institucional-2026")
    assert load_theme_catalog_raw()["themes"]["claro"]["tokens"]["--text"] == "#111111"
    auto = [p for p in applied["profiles"] if p["auto"]]
    assert auto, "debe existir el respaldo automático"

    tp.apply_theme_profile(tp.AUTO_BACKUP)
    assert load_theme_catalog_raw()["themes"]["claro"]["tokens"]["--text"] == "#222222"


def test_reserved_duplicate_and_delete(tp):
    with pytest.raises(ValueError, match="reservado"):
        tp.save_theme_profile("Respaldo automático")
    tp.save_theme_profile("Azul")
    with pytest.raises(ValueError, match="confirme"):
        tp.save_theme_profile("azul")
    tp.save_theme_profile("azul", overwrite=True)
    assert tp.delete_theme_profile("azul")["profiles"] == []
    with pytest.raises(ValueError):
        tp.apply_theme_profile("../../etc")
