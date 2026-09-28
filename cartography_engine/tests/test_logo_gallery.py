"""Galería de logos: listado con huella, anti-duplicado, sobrescritura y uso en tiras."""

from __future__ import annotations

import io
import json

import pytest

from cartography_engine import branding, branding_admin


def _png(color: str, size=(8, 4)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def tmp_logos(monkeypatch, tmp_path):
    path = tmp_path / "branding.json"
    logos = tmp_path / "logos"
    logos.mkdir()
    (logos / "a.png").write_bytes(_png("red"))
    path.write_text(
        json.dumps({"brand_line": "B", "logos": ["a.png"], "advertencia": "X", "fecha_actualizacion": "HOY"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(branding, "branding_file_path", lambda: path)
    monkeypatch.setattr(branding_admin, "branding_file_path", lambda: path)
    monkeypatch.setattr(branding_admin, "_logos_dir", lambda: logos)
    branding.clear_branding_cache()
    yield logos
    branding.clear_branding_cache()


def test_list_logo_files(tmp_logos):
    data = branding_admin.list_logo_files()
    assert [x["name"] for x in data["logos"]] == ["a.png"]
    item = data["logos"][0]
    assert item["in_use"] is True
    assert (item["width"], item["height"]) == (8, 4)
    assert len(item["sha256"]) == 64


def test_upload_rejects_identical_content(tmp_logos):
    with pytest.raises(ValueError, match="contenido idéntico"):
        branding_admin.save_logo_upload("otro.png", _png("red"))
    assert not (tmp_logos / "otro.png").exists()


def test_upload_same_name_requires_overwrite(tmp_logos):
    with pytest.raises(ValueError, match="sobrescribir"):
        branding_admin.save_logo_upload("a.png", _png("blue"))
    branding_admin.save_logo_upload("a.png", _png("blue"), overwrite=True)
    assert (tmp_logos / "a.png").read_bytes() == _png("blue")


def test_set_logo_in_use(tmp_logos):
    (tmp_logos / "b.png").write_bytes(_png("green"))
    data = branding_admin.set_logo_in_use("b.png", True)
    used = {x["name"]: x["in_use"] for x in data["logos"]}
    assert used == {"a.png": True, "b.png": True}
    branding_admin.set_logo_in_use("a.png", False)
    with pytest.raises(ValueError, match="al menos un logo"):
        branding_admin.set_logo_in_use("b.png", False)
    with pytest.raises((ValueError, FileNotFoundError)):
        branding_admin.set_logo_in_use("../x.png", True)
