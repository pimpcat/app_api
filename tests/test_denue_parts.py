"""DENUE en varias partes (1 de 2, 2 de 2): URLs, descarga y unión."""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

import pytest


def test_resolve_denue_zip_urls_uses_existing_parts(monkeypatch):
    from inegi_watcher import denue_fetch as df

    monkeypatch.setattr(df, "build_denue_state_zip_url", lambda p: "https://x/denue_15_shp.zip")
    exists = {"https://x/denue_15_1_shp.zip", "https://x/denue_15_2_shp.zip"}
    monkeypatch.setattr(df, "_http_exists", lambda u, profile=None, timeout=20: u in exists)
    monkeypatch.setattr(df, "_zip_magic_ok", lambda u, profile=None, timeout=20: True)
    assert df.resolve_denue_zip_urls({}) == [
        "https://x/denue_15_1_shp.zip",
        "https://x/denue_15_2_shp.zip",
    ]


def test_resolve_denue_zip_urls_stops_at_non_zip_part(monkeypatch):
    """Un enlace roto que responde 200/HTML no entra como parte."""
    from inegi_watcher import denue_fetch as df

    monkeypatch.setattr(df, "build_denue_state_zip_url", lambda p: "https://x/denue_15_shp.zip")
    exists = {f"https://x/denue_15_{n}_shp.zip" for n in (1, 2, 3)}
    monkeypatch.setattr(df, "_http_exists", lambda u, profile=None, timeout=20: u in exists)
    monkeypatch.setattr(
        df, "_zip_magic_ok", lambda u, profile=None, timeout=20: not u.endswith("_3_shp.zip")
    )
    assert df.resolve_denue_zip_urls({}) == [
        "https://x/denue_15_1_shp.zip",
        "https://x/denue_15_2_shp.zip",
    ]


def test_resolve_denue_zip_urls_single_when_no_parts(monkeypatch):
    from inegi_watcher import denue_fetch as df

    monkeypatch.setattr(df, "build_denue_state_zip_url", lambda p: "https://x/denue_15_shp.zip")
    monkeypatch.setattr(df, "_http_exists", lambda u, profile=None, timeout=20: False)
    assert df.resolve_denue_zip_urls({}) == ["https://x/denue_15_shp.zip"]


def test_part_templates_from_profile(monkeypatch):
    from inegi_watcher import denue_fetch as df

    monkeypatch.setattr(
        df, "require_territory", lambda p: {"cve_ent": "15", "slug": "mexico"}
    )
    prof = {
        "state_zip_url_part_templates": [
            "https://x/{cve_ent}_a.zip",
            "https://x/{cve_ent}_b.zip",
        ]
    }
    assert df.denue_part_url_candidates(prof) == ["https://x/15_a.zip", "https://x/15_b.zip"]


def test_part_paths_keep_first_historic_name(tmp_path):
    from inegi_watcher.denue_fetch import _denue_part_path

    assert _denue_part_path(tmp_path, "15", "mexico", 1).name == "15_mexico_denue_shp.zip"
    assert _denue_part_path(tmp_path, "15", "mexico", 2).name == "15_mexico_denue_shp_part2.zip"


@pytest.mark.skipif(not shutil.which("ogr2ogr"), reason="sin ogr2ogr")
def test_merge_parts_to_zip(tmp_path):
    shapefile = pytest.importorskip("shapefile")
    from inegi_watcher.denue_adapt import _merge_parts_to_zip

    def _part(name, rows):
        shp_dir = tmp_path / name
        shp_dir.mkdir()
        w = shapefile.Writer(str(shp_dir / "denue_15"), shapeType=shapefile.POINT)
        w.field("NOMBRE", "C", 40)
        w.field("CODIGO", "N", 10, 0)
        for i, (nom, cod) in enumerate(rows):
            w.point(-100.0 + i, 20.0)
            w.record(nom, cod)
        w.close()
        zp = tmp_path / f"{name}.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            for f in shp_dir.iterdir():
                zf.write(f, f.name)
        return zp

    p1 = _part("p1", [("A", 1), ("B", 2)])
    p2 = _part("p2", [("C", 3)])
    out = tmp_path / "c_denue.zip"
    res = _merge_parts_to_zip([p1, p2], out)
    assert res["ok"] is True, res
    with zipfile.ZipFile(out) as zf:
        assert {"c_denue.shp", "c_denue.shx", "c_denue.dbf"} <= set(zf.namelist())
        zf.extractall(tmp_path / "out")
    reader = shapefile.Reader(str(tmp_path / "out" / "c_denue"))
    try:
        assert len(reader) == 3
        assert [f[0] for f in reader.fields[1:]] == ["NOMBRE", "CODIGO"]
    finally:
        reader.close()
