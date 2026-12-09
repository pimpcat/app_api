"""Filtro municipal de pobreza CONEVAL, sin red ni base."""

from inegi_watcher.explorador_pobreza_rows import municipal_pobreza_rows
from inegi_watcher.sources import normalize_source_id, pipeline_kind


def test_pobreza_source_is_registered():
    assert normalize_source_id("explorador_pobreza") == "explorador_pobreza"
    assert normalize_source_id("pob_pobre") == "explorador_pobreza"
    assert pipeline_kind("explorador_pobreza") == "indicator_pobreza"


def test_keeps_latest_year_of_the_active_entity():
    headers = [
        "clave_entidad",
        "entidad_federativa",
        "clave_municipio",
        "municipio",
        "pobreza_porcentaje",
        "pobreza_poblacion",
        "periodo",
    ]
    rows = [
        ["1", "Aguascalientes", "1001", "Aguascalientes", "30", "100", "2010-01-01"],
        ["1", "Aguascalientes", "1001", "Aguascalientes", "23.7", "218414", "2020-01-01"],
        ["12", "Guerrero", "12001", "Acapulco de Juárez", "50", "400000", "2020-01-01"],
        ["12", "Guerrero", "12001", "Acapulco de Juárez", "55", "450000", "2015-01-01"],
        ["12", "Guerrero", "12000", "Guerrero", "40", "999", "2020-01-01"],
    ]
    kept, stats = municipal_pobreza_rows(headers, rows, cve_ent="01")
    assert stats["year"] == 2020
    assert stats["dropped_other_entity"] == 3
    assert stats["dropped_other_year"] == 1
    assert kept == [
        {"cve_mun": "001", "nom_mun": "Aguascalientes", "pob_pobre": 218414}
    ]


def test_five_digit_code_splits_entity_and_municipality():
    headers = ["clave_municipio", "municipio", "pobreza_poblacion", "periodo"]
    rows = [["12001", "Acapulco", "400000.0", "2020-01-01"]]
    kept, stats = municipal_pobreza_rows(headers, rows, cve_ent="12")
    assert stats["dropped_entidad"] == 0
    assert kept[0]["cve_mun"] == "001"
    assert kept[0]["pob_pobre"] == 400000
