"""Totales municipales de viviendas del ITER, sin red ni base."""

from inegi_watcher.indicator_viviendas_particulares_rows import municipal_vivienda_rows
from inegi_watcher.sources import normalize_source_id, pipeline_kind


def test_viviendas_source_is_registered():
    assert normalize_source_id("indicadores_viviendas_particulares") == (
        "indicadores_viviendas_particulares"
    )
    assert normalize_source_id("vivpar_hab") == "indicadores_viviendas_particulares"
    assert pipeline_kind("indicadores_viviendas_particulares") == (
        "indicator_viviendas_particulares"
    )


def test_municipal_totals_keep_both_metrics():
    headers = [
        "ENTIDAD",
        "NOM_ENT",
        "MUN",
        "NOM_MUN",
        "LOC",
        "NOM_LOC",
        "VIVPAR_HAB",
        "TVIVPAR",
    ]
    rows = [
        ["12", "Guerrero", "000", "Total de la entidad", "0000", "Total de la Entidad", 10, 12],
        ["12", "Guerrero", "001", "Acapulco de Juárez", "0000", "Total del Municipio", 1698, 1800],
        ["12", "Guerrero", "001", "Acapulco de Juárez", "0001", "Acapulco", 40, 50],
        ["17", "Morelos", "001", "Amacuzac", "0000", "Total del Municipio", 9, 11],
        ["12", "Guerrero", "000", "Guerrero", "0000", "Total de la Entidad", 1, 1],
    ]
    kept, stats = municipal_vivienda_rows(headers, rows, cve_ent="12")
    assert stats["dropped_entidad"] == 2
    assert stats["dropped_localidad"] == 1
    assert stats["dropped_other_entity"] == 1
    assert kept == [
        {
            "cve_mun": "001",
            "nom_mun": "Acapulco de Juárez",
            "vivpar_hab": 1698,
            "tvivpar": 1800,
        }
    ]


def test_tvivparhab_is_the_fallback_name():
    headers = ["MUN", "LOC", "NOM_LOC", "VIVPAR_HAB", "TVIVPARHAB"]
    rows = [["1", "0", "Total del Municipio", "20", "30"]]
    kept, _stats = municipal_vivienda_rows(headers, rows, cve_ent="01")
    assert kept[0]["cve_mun"] == "001"
    assert kept[0]["vivpar_hab"] == 20
    assert kept[0]["tvivpar"] == 30
    assert kept[0]["nom_mun"] == ""
