"""Tests multicarga SHP (discover + batch)."""

from __future__ import annotations

import io
import zipfile

import pytest


def _make_shape_zip(names: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name in names:
            base = name.replace(".shp", "")
            zf.writestr(f"capas/{name}", b"fake shp")
            zf.writestr(f"capas/{base}.dbf", b"fake dbf")
            zf.writestr(f"capas/{base}.shx", b"fake shx")
    return buf.getvalue()


def test_discover_zip_lists_all_shapes(monkeypatch):
    monkeypatch.setattr("visor_shp_import._table_exists", lambda *a, **k: False)
    from visor_shp_import import discover_shapefiles

    content = _make_shape_zip(["uno.shp", "dos.shp", "tres.shp"])
    items = discover_shapefiles(content, "lote.zip")
    assert len(items) == 3
    stems = {i["shp_stem"] for i in items}
    assert stems == {"uno", "dos", "tres"}
    tables = [i["suggested_table"] for i in items]
    assert len(tables) == len(set(tables))


def test_discover_uploads_dedupes_suggested_tables(monkeypatch):
    monkeypatch.setattr("visor_shp_import._table_exists", lambda *a, **k: False)
    from visor_shp_import import discover_uploads

    z1 = _make_shape_zip(["capa.shp"])
    z2 = _make_shape_zip(["capa.shp"])
    items = discover_uploads([(z1, "a.zip"), (z2, "b.zip")])
    assert len(items) == 2
    assert items[0]["suggested_table"] != items[1]["suggested_table"]


def test_batch_rejects_duplicate_table_names(monkeypatch):
    monkeypatch.setattr("visor_shp_import._ogr2ogr_import", lambda *a, **k: None)
    monkeypatch.setattr("visor_shp_import._table_exists", lambda *a, **k: False)
    monkeypatch.setattr("visor_shp_import._geometry_type", lambda *a, **k: "point")
    monkeypatch.setattr("visor_shp_import._list_columns", lambda *a, **k: [])
    monkeypatch.setattr("visor_shp_import._feature_count", lambda *a, **k: 1)
    monkeypatch.setattr("visor_shp_import._sidecar_status", lambda *a, **k: (True, []))
    from visor_shp_import import import_shapefile_batch

    uploads = {"a.shp": (b"x", "a.shp")}
    batch = import_shapefile_batch(
        uploads,
        [
            {"source_file": "a.shp", "shp_path": "a.shp", "table_name": "c_dup"},
            {"source_file": "a.shp", "shp_path": "a.shp", "table_name": "c_dup"},
        ],
    )
    assert batch["ok_count"] == 1
    assert batch["error_count"] == 1
    assert batch["results"][1]["error"] == "DUPLICATE_TABLE"


def test_discover_single_shp_with_sidecars(monkeypatch, tmp_path):
    monkeypatch.setattr("visor_shp_import._table_exists", lambda *a, **k: False)
    from visor_shp_import import discover_uploads

    base = tmp_path / "mi_capa"
    shp = base.with_suffix(".shp")
    shp.write_bytes(b"fake")
    dbf = base.with_suffix(".dbf")
    dbf.write_bytes(b"fake")
    shx = base.with_suffix(".shx")
    shx.write_bytes(b"fake")
    items = discover_uploads(
        [
            (shp.read_bytes(), "mi_capa.shp"),
            (dbf.read_bytes(), "mi_capa.dbf"),
            (shx.read_bytes(), "mi_capa.shx"),
        ]
    )
    assert len(items) == 1
    assert items[0]["suggested_table"] == "c_mi_capa"
    assert items[0]["sidecars_ok"] is True


def test_epsg_from_prj_reads_epsg(tmp_path):
    from visor_shp_import import _epsg_from_prj

    shp = tmp_path / "capa.shp"
    shp.write_bytes(b"x")
    prj = tmp_path / "capa.prj"
    prj.write_text(
        'PROJCS["WGS_1984_Web_Mercator_Auxiliary_Sphere",'
        'GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",'
        'SPHEROID["WGS_1984",6378137.0,298.257223563]],'
        'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]],'
        'PROJECTION["Mercator_Auxiliary_Sphere"],'
        'PARAMETER["False_Easting",0.0],PARAMETER["False_Northing",0.0],'
        'PARAMETER["Central_Meridian",0.0],PARAMETER["Standard_Parallel_1",0.0],'
        'PARAMETER["Auxiliary_Sphere_Type",0.0],UNIT["Meter",1.0],'
        'AUTHORITY["EPSG","3857"]]',
        encoding="utf-8",
    )
    assert _epsg_from_prj(shp) == 3857


def test_build_shp_import_summary_aggregates():
    from visor_shp_import import build_shp_import_summary

    rows = [
        {"ok": True, "geometry": "polygon", "feature_count": 10, "in_martin": True},
        {"ok": True, "geometry": "point", "feature_count": 5, "pending_martin": True},
        {"ok": False, "error": "FAIL"},
    ]
    summary = build_shp_import_summary(rows, waited_ms=1200)
    assert summary["imported"] == 2
    assert summary["failed"] == 1
    assert summary["total_features"] == 15
    assert summary["by_geometry"] == {"polygon": 1, "point": 1}
    assert summary["in_martin"] == 1
    assert summary["pending_martin"] == 1
    assert summary["waited_ms"] == 1200


def test_normalize_and_resolve_dbf_encoding_cp1252(tmp_path):
    from visor_shp_import import normalize_dbf_encoding, resolve_shape_encoding

    assert normalize_dbf_encoding("auto") is None
    assert normalize_dbf_encoding("windows-1252") == "CP1252"
    assert normalize_dbf_encoding("UTF8") == "UTF-8"

    shp = tmp_path / "denue.shp"
    shp.write_bytes(b"x")
    # Cabecera DBF mínima: header_len=32 en bytes 8-9; cuerpo CP1252
    header = bytearray(32)
    header[8:10] = (32).to_bytes(2, "little")
    body = "Fabricaci\xf3n ma\xedz PI\xd1ATA".encode("latin-1")
    dbf = tmp_path / "denue.dbf"
    dbf.write_bytes(bytes(header) + body)
    (tmp_path / "denue.shx").write_bytes(b"x")

    meta = resolve_shape_encoding(shp)
    assert meta["encoding"] == "CP1252"

    # .cpg mentiroso UTF-8 + cuerpo CP1252 → CP1252 (no confiar en CPG)
    (tmp_path / "denue.cpg").write_text("UTF-8", encoding="ascii")
    meta2 = resolve_shape_encoding(shp)
    assert meta2["encoding"] == "CP1252"
    assert meta2.get("warning")

    forced = resolve_shape_encoding(shp, override="UTF-8")
    assert forced["encoding"] == "UTF-8"
    assert forced["source"] == "override"
