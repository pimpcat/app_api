"""Filtro y claves del ITER por localidad, sin red ni base."""

from inegi_watcher.iter_localidad_fetch import path_matches_entity, xlsx_zip_suffix
from inegi_watcher.iter_localidad_rows import iter_locality_rows, workbook_kind
from inegi_watcher.sources import normalize_source_id, pipeline_kind


def test_iter_source_is_registered():
    assert normalize_source_id("iter_localidades") == "iter_localidades"
    assert normalize_source_id("cpv_iter_localidades") == "iter_localidades"
    assert pipeline_kind("iter_localidades") == "iter_localidad"


def test_workbook_kind_accepts_direct_xlsx_and_zip():
    assert workbook_kind(["[Content_Types].xml", "xl/workbook.xml", "xl/worksheets/sheet1.xml"]) == "ooxml"
    assert workbook_kind(["ITER_12XLSX20.xlsx"]) == "wrapper"


def test_xlsx_suffix_and_entity_path():
    formato = "_csv.zip&1.37 MB&SIN_ESTANDAR|_xlsx.zip&7.05 MB&SIN_ESTANDAR|"
    assert xlsx_zip_suffix(formato) == "_xlsx.zip"
    assert path_matches_entity("/programas/ccpv/2020/microdatos/iter/iter_12_2020", "12")
    assert path_matches_entity("/programas/ccpv/2020/microdatos/iter/ITER_17_2020", "17")
    assert not path_matches_entity("/programas/ccpv/2020/microdatos/iter/ITER_NAL_2020", "12")
    assert not path_matches_entity("/programas/ccpv/2020/microdatos/iter/iter_01_2020", "12")


def test_locality_rows_drop_totals_and_pad_codes():
    headers = ["ENTIDAD", "NOM_ENT", "MUN", "NOM_MUN", "LOC", "NOM_LOC", "LONGITUD", "POBTOT"]
    rows = [
        [12, "Guerrero", 0, "Total de la Entidad", 0, "Total de la Entidad", None, 3540685],
        [12, "Guerrero", 1, "Acapulco", 0, "Total del Municipio", None, 779566],
        [12, "Guerrero", 0, "Guerrero", 1, "Sobrante de entidad", None, 1],
        [12, "Guerrero", 1, "Acapulco", 0, "Sobrante de municipio", None, 1],
        [12, "Guerrero", 1, "Acapulco", 1, "Acapulco de Juárez", "99°53'11.608\"W", 658609],
        ["01", "Aguascalientes", "001", "Aguascalientes", "0001", "Aguascalientes", None, 10],
        [12, "Guerrero", 1, "Acapulco", 2, "Aguas Blancas", None, "*"],
    ]
    columns, out, stats = iter_locality_rows(headers, rows, cve_ent="12")
    assert stats["dropped_nom_loc"] == 2
    assert stats["dropped_mun_000"] == 1
    assert stats["dropped_loc_0000"] == 1
    assert stats["dropped_other_ent"] == 1
    assert stats["kept"] == 2
    assert out[0]["cve_ent"] == "12"
    assert out[0]["entidad"] == "12"
    assert out[0]["cve_mun"] == "001"
    assert out[0]["mun"] == "001"
    assert out[0]["cve_loc"] == "0001"
    assert out[0]["loc"] == "0001"
    assert out[0]["cvegeo"] == "120010001"
    assert out[0]["longitud"] == "99°53'11.608\"W"
    assert out[0]["pobtot"] == "658609"
    assert out[1]["pobtot"] == "*"
    assert "pobtot" in columns
    assert "nom_ent" in columns
