"""Filtro municipal de marginación CONAPO, sin red ni base."""

from inegi_watcher.explorador_marginacion_rows import municipal_marginacion_rows
from inegi_watcher.sources import normalize_source_id, pipeline_kind


def test_marginacion_source_is_registered():
    assert normalize_source_id("explorador_marginacion") == "explorador_marginacion"
    assert normalize_source_id("grado_marginacion") == "explorador_marginacion"
    assert normalize_source_id("gm_2020") == "explorador_marginacion"
    assert pipeline_kind("explorador_marginacion") == "resumen_marginacion"


def test_keeps_only_active_entity_and_gm_column():
    headers = [
        "CVE_ENT",
        "NOM_ENT",
        "CVE_MUN",
        "NOM_MUN",
        "POB_TOT",
        "GM_2020",
    ]
    rows = [
        ["", "Nacional", "", "", "126014024", "—"],
        ["01", "Aguascalientes", "01001", "Aguascalientes", "948990", "Muy bajo"],
        ["12", "Guerrero", "12001", "Acapulco de Juárez", "779566", "Alto"],
        ["12", "Guerrero", "12000", "Guerrero", "1", "Medio"],
        ["12", "Guerrero", "12029", "Chilpancingo", "283946", "muy alto"],
    ]
    kept, stats = municipal_marginacion_rows(headers, rows, cve_ent="12", year=2020)
    assert stats["year"] == 2020
    assert stats["dropped_nacional"] == 1
    assert stats["dropped_other_entity"] == 1
    assert stats["dropped_entidad"] == 1
    assert kept == [
        {
            "cve_mun": "001",
            "nom_mun": "Acapulco de Juárez",
            "grado_marginacion": "Alto",
        },
        {
            "cve_mun": "029",
            "nom_mun": "Chilpancingo",
            "grado_marginacion": "Muy alto",
        },
    ]


def test_five_digit_code_splits_entity_and_municipality():
    headers = ["CVE_MUN", "NOM_MUN", "GM_2020"]
    rows = [["12001", "Acapulco", "Bajo"]]
    kept, stats = municipal_marginacion_rows(headers, rows, cve_ent="12", year=2020)
    assert stats["dropped_entidad"] == 0
    assert kept[0]["cve_mun"] == "001"
    assert kept[0]["grado_marginacion"] == "Bajo"
