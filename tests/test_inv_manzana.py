"""Selección del shape de manzanas INV, sin red ni base."""

import io
import zipfile
from pathlib import Path

from amigo_inbox.targets import resolve_spatial_target
from inegi_watcher.inv_manzana_adapt import _pick_stem
from inegi_watcher.inv_manzana_fetch import (
    area_code,
    file_url,
    is_manzanas_row,
    pick_manzanas,
    shp_suffix,
)
from inegi_watcher.sources import normalize_source_id, pipeline_kind


def test_inv_source_is_registered():
    assert normalize_source_id("inv_manzanas") == "inv_manzanas"
    assert normalize_source_id("c_inv") == "inv_manzanas"
    assert pipeline_kind("inv_manzanas") == "inv_manzana"
    assert resolve_spatial_target("c_inv")["target_table"] == "c_inv"


def test_area_code_drops_the_leading_zero():
    assert area_code("01") == "1"
    assert area_code("12") == "12"
    assert area_code("17") == "17"


def test_pick_manzanas_ignores_frentes_and_scince():
    rows = [
        {
            "titulo": "Otros|INV|Frentes de manzana",
            "anioInfo": "|2020",
            "pathLogico": "/masiva/indicadores/inv/12_Frentes_INV2020",
            "extensiones": "_shp.zip&26.6 MB&SIN_ESTANDAR|",
        },
        {
            "titulo": "Otros|INV|Manzanas",
            "anioInfo": "|2020",
            "pathLogico": "/masiva/indicadores/inv/12_Manzanas_INV2020",
            "extensiones": "_shp.zip&17.1 MB&SIN_ESTANDAR|",
        },
        {
            "titulo": "Otros|INV|SCINCE 2010",
            "anioInfo": "|2016",
            "pathLogico": "/masiva/indicadores/inv/2016/12_SCINCE_zip",
            "extensiones": ".zip&44.3 MB&SIN_ESTANDAR|",
        },
        {
            "titulo": "Otros|INV|Manzanas",
            "anioInfo": "|2020",
            "pathLogico": "/masiva/indicadores/inv/17_Manzanas_INV2020",
            "extensiones": "_shp.zip&1 MB&SIN_ESTANDAR|",
        },
    ]
    assert is_manzanas_row(rows[1], "12")
    assert not is_manzanas_row(rows[0], "12")
    assert not is_manzanas_row(rows[2], "12")
    assert shp_suffix(rows[2]["extensiones"]) is None
    chosen = pick_manzanas(rows, "12")
    assert chosen["year"] == 2020
    assert chosen["upc"] == "inv_mza_12_2020"
    assert chosen["url"] == file_url(
        "/masiva/indicadores/inv/12_Manzanas_INV2020", "_shp.zip"
    )
    assert "17_Manzanas" not in chosen["url"]
    assert pick_manzanas(rows, "01") is None


def test_polygon_export_keeps_every_field_and_skips_rings():
    import shapefile

    from inegi_watcher.package_export import _zip_shp_to_rows

    root = Path(__file__).resolve().parent / "_tmp_inv_poly"
    root.mkdir(exist_ok=True)
    base = root / "c_inv"
    try:
        with shapefile.Writer(str(base)) as writer:
            writer.field("CVEGEO", "C", 20)
            writer.field("POBTOT", "C", 8)
            writer.field("NOM_MUN", "C", 40)
            ring = [(float(i), float(i % 5)) for i in range(400)]
            ring.append(ring[0])
            writer.poly([ring])
            writer.record("1200100010010001", "001698", "Acapulco")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for ext in (".shp", ".shx", ".dbf"):
                zf.write(base.with_suffix(ext), arcname=f"c_inv{ext}")
        buf.seek(0)
        zip_path = root / "c_inv.zip"
        zip_path.write_bytes(buf.getvalue())
        headers, rows = _zip_shp_to_rows(zip_path)
    finally:
        for p in root.glob("*"):
            p.unlink(missing_ok=True)
        root.rmdir()

    assert headers == ["CVEGEO", "POBTOT", "NOM_MUN"]
    assert "x" not in headers
    assert rows == [["1200100010010001", "001698", "Acapulco"]]


def test_package_stem_skips_frentes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("12_Frentes_INV2020_shp/frentes.shp", b"x")
        zf.writestr("12_Manzanas_INV2020_shp/INV2020_IND_PVEU_MZA_12.shp", b"x")
        zf.writestr("12_Manzanas_INV2020_shp/INV2020_IND_PVEU_MZA_12.dbf", b"x")
    buf.seek(0)
    with zipfile.ZipFile(buf, "r") as zf:
        stems = [
            n.replace("\\", "/").split("/")[-1].lower()[:-4]
            for n in zf.namelist()
            if n.lower().endswith(".shp")
        ]
        assert _pick_stem(stems) == "inv2020_ind_pveu_mza_12"
