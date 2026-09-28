"""Tratamiento único de logos: equivalencia con el histórico, modo bordes, caché y logo principal."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest

from cartography_engine import branding, branding_admin, logo_processing


def _logo(path: Path, size=(60, 40)) -> Path:
    """Lienzo blanco con marco negro, bloque rojo y «letra» negra interna."""
    from PIL import Image, ImageDraw

    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, size[0] - 1, 3], fill="black")
    d.rectangle([15, 10, 45, 30], fill=(200, 30, 40))
    d.rectangle([25, 15, 35, 25], fill="black")
    im.save(path)
    return path


def _legacy_strip(path_str: str) -> bytes:
    from PIL import Image

    im = Image.open(path_str).convert("RGBA")
    cleaned = []
    for r, g, b, a in im.getdata():
        cleaned.append((0, 0, 0, 0) if (r < 28 and g < 28 and b < 28) else (r, g, b, a))
    im.putdata(cleaned)
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _legacy_croquis(path_str: str) -> bytes:
    from PIL import Image

    def bg(r, g, b, a):
        return a < 10 or (r < 30 and g < 30 and b < 30) or (r > 248 and g > 248 and b > 248)

    im = Image.open(path_str).convert("RGBA")
    im.putdata([(0, 0, 0, 0) if bg(*p) else p for p in im.getdata()])
    bbox = im.getbbox()
    if bbox:
        im0 = Image.open(path_str).convert("RGBA").crop(bbox)
        im0.putdata([(0, 0, 0, 0) if bg(*p) else p for p in im0.getdata()])
        im = im0
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _pixels(png: bytes):
    from PIL import Image

    with Image.open(io.BytesIO(png)) as im:
        return im.size, list(im.convert("RGBA").getdata())


def test_umbral_matches_legacy(tmp_path):
    path = _logo(tmp_path / "l.png")
    assert _pixels(logo_processing.processed_logo_png(path, "strip", "umbral")) == _pixels(
        _legacy_strip(str(path))
    )
    assert _pixels(logo_processing.processed_logo_png(path, "croquis", "umbral")) == _pixels(
        _legacy_croquis(str(path))
    )


def test_bordes_keeps_interior_black(tmp_path):
    path = _logo(tmp_path / "l.png")
    _size, umbral = _pixels(logo_processing.processed_logo_png(path, "croquis", "umbral"))
    _size, bordes = _pixels(logo_processing.processed_logo_png(path, "croquis", "bordes"))
    black_opaque = lambda px: px[3] > 0 and px[0] < 30 and px[1] < 30 and px[2] < 30  # noqa: E731
    assert not any(black_opaque(p) for p in umbral)
    assert any(black_opaque(p) for p in bordes)


def test_cache_invalidates_on_overwrite(tmp_path):
    path = _logo(tmp_path / "l.png")
    first = logo_processing.processed_logo_png(path, "strip", "umbral")
    _logo(path, size=(90, 50))
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    second = logo_processing.processed_logo_png(path, "strip", "umbral")
    assert _pixels(first)[0] != _pixels(second)[0]


def test_analyze_flags_holes(tmp_path):
    path = _logo(tmp_path / "l.png")
    umbral = logo_processing.analyze_logo(path, "umbral")
    bordes = logo_processing.analyze_logo(path, "bordes")
    assert umbral["background"] == "blanco"
    assert any("huecos" in c["msg"] for c in umbral["checks"])
    assert not any("huecos" in c["msg"] for c in bordes["checks"])
    assert umbral["level"] in ("warn", "bad")


def test_invalid_variant(tmp_path):
    with pytest.raises(ValueError):
        logo_processing.processed_logo_png(_logo(tmp_path / "l.png"), "otro")


def test_primary_logo_path(monkeypatch, tmp_path):
    a, cesieg = tmp_path / "a.png", tmp_path / "cesieg.png"
    monkeypatch.setattr(logo_processing, "resolve_logo_paths", lambda: [a, cesieg])
    monkeypatch.setattr(logo_processing, "get_branding", lambda: {})
    assert logo_processing.primary_logo_path() == cesieg
    monkeypatch.setattr(logo_processing, "get_branding", lambda: {"primary_logo": "a.png"})
    assert logo_processing.primary_logo_path() == a
    monkeypatch.setattr(logo_processing, "get_branding", lambda: {"primary_logo": "no_en_uso.png"})
    assert logo_processing.primary_logo_path() == cesieg


@pytest.fixture()
def tmp_brand(monkeypatch, tmp_path):
    path = tmp_path / "branding.json"
    logos = tmp_path / "logos"
    logos.mkdir()
    _logo(logos / "a.png")
    _logo(logos / "b.png", size=(80, 40))
    path.write_text(
        json.dumps({"brand_line": "B", "logos": ["a.png"], "advertencia": "X", "fecha_actualizacion": "HOY"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(branding, "branding_file_path", lambda: path)
    monkeypatch.setattr(branding_admin, "branding_file_path", lambda: path)
    monkeypatch.setattr(branding_admin, "_logos_dir", lambda: logos)
    branding.clear_branding_cache()
    yield path
    branding.clear_branding_cache()


def test_settings_persist_and_survive_form_save(tmp_brand):
    branding_admin.update_logo_settings(primary_logo="b.png", bg_mode="bordes")
    raw = json.loads(tmp_brand.read_text(encoding="utf-8"))
    assert raw["primary_logo"] == "b.png"
    assert raw["logo_bg_mode"] == "bordes"
    assert raw["logos"][0] == "b.png"

    branding_admin.save_branding_admin(
        {"brand_line": "Otro", "advertencia": "Y", "fecha_actualizacion": "MAÑANA"}
    )
    raw = json.loads(tmp_brand.read_text(encoding="utf-8"))
    assert raw["primary_logo"] == "b.png"
    assert raw["logo_bg_mode"] == "bordes"

    with pytest.raises(ValueError):
        branding_admin.update_logo_settings(bg_mode="magia")

    branding_admin.set_logo_in_use("b.png", False)
    raw = json.loads(tmp_brand.read_text(encoding="utf-8"))
    assert "primary_logo" not in raw
