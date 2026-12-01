from io import BytesIO

import pytest

from data_refresh import dictionary as dic


def _layers():
    return [
        (
            "denue",
            {
                "label": "DENUE",
                "data": {"table": "c_denue", "export_columns": ["nom_estab", "cve_mun"]},
                "search": {"enabled": True, "id_column": "id", "name_column": "nom_estab"},
                "identify": {"fields": [{"column": "raz_social", "label": "Razón"}, "localidad"]},
                "hover": {"fields": ["nom_estab"]},
            },
        ),
        ("otra", {"label": "Otra", "data": {"table": "c_agua"}}),
        ("rios", {"label": "Ríos", "data": {"table": "C_DENUE", "mun_filter": False}, "style": {"field": "tipo"}}),
    ]


def test_catalog_usage_collects_layers_and_columns():
    layers, usage = dic.catalog_usage_for_table("c_denue", _layers())
    assert [l["id"] for l in layers] == ["denue", "rios"]
    assert usage["cve_mun"] == ["Filtro municipal [DENUE]", "Exportación [DENUE]"]
    assert "Buscador (texto) [DENUE]" in usage["nom_estab"]
    assert "Hover [DENUE]" in usage["nom_estab"]
    assert usage["raz_social"] == ["Identificar (popup) [DENUE]"]
    assert usage["localidad"] == ["Identificar (popup) [DENUE]"]
    assert usage["tipo"] == ["Estilo por atributo [Ríos]"]
    assert usage["codigo_act"] == ["Filtro DENUE por actividad [DENUE]", "Filtro DENUE por actividad [Ríos]"]


def test_catalog_usage_without_layers():
    layers, usage = dic.catalog_usage_for_table("c_nada", _layers())
    assert layers == [] and usage == {}


@pytest.mark.parametrize(
    "args,expected",
    [
        (("character varying", 5, None, None), "Texto (C, ancho 5)"),
        (("integer", None, 32, 0), "Número entero (N)"),
        (("numeric", None, 10, 2), "Número decimal (N 10,2)"),
        (("double precision", None, 53, None), "Número decimal (N/F)"),
        (("date", None, None, None), "Fecha (D)"),
    ],
)
def test_shp_type_hint(args, expected):
    assert dic.shp_type_hint(*args) == expected


def test_column_warnings():
    assert dic.column_warnings("cve_mun", "character varying", "001")
    assert dic.column_warnings("cve_mun", "integer", 1) == []
    assert dic.column_warnings("nombre_actividad", "text", "x")
    assert dic.column_warnings("gid", "integer", 1) == []


def test_xlsx_from_dictionary(monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    fake = {
        "ok": True,
        "table": "c_denue",
        "schema": "geo",
        "geometry": "point",
        "srid": 3857,
        "feature_count": 10,
        "key": "gid",
        "layers": [{"id": "denue", "label": "DENUE"}],
        "catalog_columns_missing": ["inexistente"],
        "columns": [
            {
                "name": "gid", "type": "integer", "udt": "int4", "length": None, "precision": 32,
                "scale": 0, "nullable": False, "shp_type": "Número entero (N)", "sample": "1",
                "uses": [], "is_key": True, "auto": dic.AUTO_COLUMNS["gid"], "warnings": [],
            },
            {
                "name": "cve_mun", "type": "character varying", "udt": "varchar", "length": 3,
                "precision": None, "scale": None, "nullable": True, "shp_type": "Texto (C, ancho 3)",
                "sample": "001", "uses": ["Filtro municipal [DENUE]"], "martin_views": ["c_denue"],
                "is_key": False, "auto": None,
                "warnings": ["Texto con ceros a la izquierda: en el SHP debe ser Texto, no número."],
            },
        ],
    }
    monkeypatch.setattr(dic, "build_target_dictionary", lambda table: fake)
    filename, blob = dic.build_target_dictionary_xlsx("c_denue")
    assert filename == "diccionario_c_denue.xlsx"
    wb = openpyxl.load_workbook(BytesIO(blob))
    ws = wb["Diccionario"]
    assert ws.cell(row=2, column=2).value == "gid"
    assert "Llave de comparación" in ws.cell(row=2, column=10).value
    assert ws.cell(row=3, column=4).value == "3"
    assert ws.cell(row=3, column=8).value == "Filtro municipal [DENUE]"
    assert ws.cell(row=3, column=9).value == "c_denue"
    capa = wb["Capa"]
    values = [capa.cell(row=r, column=2).value for r in range(1, 10)]
    assert "geo.c_denue" in values
    assert "inexistente" in values
