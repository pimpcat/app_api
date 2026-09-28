"""P12 — perfiles de branding (guardar / aplicar / borrar) sobre carpeta temporal."""

from __future__ import annotations

import json

import pytest

from cartography_engine import branding, branding_admin


@pytest.fixture()
def tmp_branding(monkeypatch, tmp_path):
    path = tmp_path / "branding.json"
    path.write_text(
        json.dumps(
            {
                "brand_line": "Original",
                "engine_line": "Engine",
                "logos": ["cesieg.png"],
                "fallback_labels": ["CESIEG"],
                "advertencia": "Aviso",
                "fecha_actualizacion": "ENERO 2026",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(branding, "branding_file_path", lambda: path)
    monkeypatch.setattr(branding_admin, "branding_file_path", lambda: path)
    branding.clear_branding_cache()
    yield path
    branding.clear_branding_cache()


def test_slug():
    assert branding_admin.profile_slug("CEIEG Guerrero 2026") == "ceieg-guerrero-2026"
    assert branding_admin.profile_slug("Comité Estatal") == "comite-estatal"
    with pytest.raises(ValueError):
        branding_admin.profile_slug("   ")


def test_save_apply_delete(tmp_branding):
    saved = branding_admin.save_branding_profile("Perfil A", user="tester")
    assert saved["slug"] == "perfil-a"
    assert [p["slug"] for p in saved["profiles"]] == ["perfil-a"]

    with pytest.raises(ValueError):
        branding_admin.save_branding_profile("Perfil A")
    branding_admin.save_branding_profile("Perfil A", overwrite=True)

    branding_admin.save_branding_admin(
        {"brand_line": "Cambiado", "advertencia": "X", "fecha_actualizacion": "HOY"}
    )
    applied = branding_admin.apply_branding_profile("perfil-a", user="tester")
    assert applied["branding"]["brand_line"] == "Original"
    slugs = {p["slug"] for p in applied["profiles"]}
    assert branding_admin.AUTO_BACKUP_PROFILE in slugs

    backup = branding_admin.apply_branding_profile(branding_admin.AUTO_BACKUP_PROFILE)
    assert backup["branding"]["brand_line"] == "Cambiado"

    deleted = branding_admin.delete_branding_profile("perfil-a")
    assert "perfil-a" not in {p["slug"] for p in deleted["profiles"]}


def test_reserved_and_invalid(tmp_branding):
    with pytest.raises(ValueError):
        branding_admin.save_branding_profile("Respaldo automático")
    with pytest.raises(ValueError):
        branding_admin.apply_branding_profile("../etc")
