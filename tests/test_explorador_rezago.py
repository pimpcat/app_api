"""Filtro municipal de rezago social CONEVAL, sin red ni base."""

from inegi_watcher.explorador_rezago_rows import municipal_rezago_rows
from inegi_watcher.sources import normalize_source_id, pipeline_kind


def test_rezago_source_is_registered():
    assert normalize_source_id("explorador_rezago") == "explorador_rezago"
    assert normalize_source_id("grado_rezago_social") == "explorador_rezago"
    assert normalize_source_id("grs") == "explorador_rezago"
    assert pipeline_kind("explorador_rezago") == "resumen_rezago"


def test_keeps_only_active_entity_and_normalizes_grade():
    headers = [
        "clave_entidad",
        "entidad_federativa",
        "clave_municipio",
        "municipio",
        "grs",
    ]
    rows = [
        ["1", "Aguascalientes", "1001", "Aguascalientes", "Muy bajo"],
        ["1", "Aguascalientes", "1002", "Asientos", "medio"],
        ["12", "Guerrero", "12001", "Acapulco de Juárez", "Alto"],
        ["12", "Guerrero", "12000", "Guerrero", "Medio"],
        ["12", "Guerrero", "12029", "Chilpancingo", "MUY ALTO"],
    ]
    kept, stats = municipal_rezago_rows(headers, rows, cve_ent="12")
    assert stats["year"] == 2020
    assert stats["dropped_other_entity"] == 2
    assert stats["dropped_entidad"] == 1
    assert kept == [
        {
            "cve_mun": "001",
            "nom_mun": "Acapulco de Juárez",
            "grado_rezago_social": "Alto",
        },
        {
            "cve_mun": "029",
            "nom_mun": "Chilpancingo",
            "grado_rezago_social": "Muy alto",
        },
    ]


def test_five_digit_code_splits_entity_and_municipality():
    headers = ["clave_municipio", "municipio", "grs"]
    rows = [["12001", "Acapulco", "Bajo"]]
    kept, stats = municipal_rezago_rows(headers, rows, cve_ent="12")
    assert stats["dropped_entidad"] == 0
    assert kept[0]["cve_mun"] == "001"
    assert kept[0]["grado_rezago_social"] == "Bajo"
