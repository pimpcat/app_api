"""Imágenes del portal (Theme Studio): subida validada, lugares, borrado protegido."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402


def _png(color=(255, 0, 0), size=(120, 120)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def tpa(tmp_path, monkeypatch):
    cat = tmp_path / "catalog.json"
    cat.write_text(json.dumps({"version": 1, "default_theme": "claro", "themes": {}}), encoding="utf-8")
    monkeypatch.setenv("THEME_CATALOG_PATH", str(cat))
    import theme_portal_assets as mod

    return mod


def test_upload_list_and_duplicate(tpa):
    out = tpa.save_asset_upload("logo_estado.png", _png())
    assert out["file"] == "logo_estado.png"
    items = tpa.list_assets()["assets"]
    assert items[0]["width"] == 120 and items[0]["used_in"] == []
    with pytest.raises(ValueError, match="ya existe"):
        tpa.save_asset_upload("otro.png", _png())


def test_upload_rejects_fake_and_bad_names(tpa):
    with pytest.raises(ValueError, match="no es una imagen"):
        tpa.save_asset_upload("falso.png", b"<svg onload=alert(1)>")
    with pytest.raises(ValueError, match="Nombre de imagen"):
        tpa.save_asset_upload("logo.svg", _png())
    with pytest.raises(ValueError, match="Nombre de imagen"):
        tpa.save_asset_upload(".oculto.png", _png())
    assert tpa.safe_asset_name("../../etc/x.png") == "x.png"
    with pytest.raises(ValueError, match="no es una imagen JPEG"):
        tpa.save_asset_upload("foto.jpg", _png())


def test_overwrite_requires_confirmation(tpa):
    tpa.save_asset_upload("a.png", _png((1, 2, 3)))
    with pytest.raises(ValueError, match="confirme"):
        tpa.save_asset_upload("a.png", _png((4, 5, 6)))
    tpa.save_asset_upload("a.png", _png((4, 5, 6)), overwrite=True)


def test_branding_slots_and_public_payload(tpa):
    tpa.save_asset_upload("banner.png", _png(size=(600, 200)))
    saved = tpa.save_portal_branding(
        {"slots": {"home_banner": {"file": "banner.png", "alt": "Censo", "link": "https://inegi.org.mx"},
                   "favicon": {"file": ""}}}
    )
    assert list(saved["slots"]) == ["home_banner"]
    pub = tpa.public_branding_payload()["slots"]
    assert pub["home_banner"]["url"].startswith("/api/theme/assets/banner.png?v=")
    assert pub["home_banner"]["link"] == "https://inegi.org.mx"


def test_branding_validation_errors(tpa):
    tpa.save_asset_upload("b.png", _png())
    with pytest.raises(ValueError, match="SLOT_UNKNOWN"):
        tpa.validate_portal_branding({"slots": {"otro": {"file": "b.png"}}})
    with pytest.raises(FileNotFoundError):
        tpa.validate_portal_branding({"slots": {"favicon": {"file": "nope.png"}}})
    with pytest.raises(ValueError, match="enlace"):
        tpa.validate_portal_branding({"slots": {"home_banner": {"file": "b.png", "link": "javascript:alert(1)"}}})


def test_delete_in_use_is_blocked(tpa):
    tpa.save_asset_upload("l.png", _png())
    tpa.save_portal_branding({"slots": {"logo_left_claro": {"file": "l.png"}}})
    with pytest.raises(ValueError, match="en uso"):
        tpa.delete_asset("l.png")
    tpa.save_portal_branding({"slots": {}})
    assert tpa.delete_asset("l.png")["assets"] == []
