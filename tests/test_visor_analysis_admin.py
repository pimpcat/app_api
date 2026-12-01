import pytest

import visor_analysis_admin as svc
from spatial_analysis import _conteo_campos_meta
from spatial_analysis_export import _build_rows

COLS = [
    {"name": "pobtot", "type": "character varying", "numeric": False, "aggregatable": True},
    {"name": "vivtot", "type": "integer", "numeric": True, "aggregatable": True},
    {"name": "per_ocu", "type": "character varying", "numeric": False, "aggregatable": True},
    {"name": "fecha", "type": "date", "numeric": False, "aggregatable": False},
]


@pytest.fixture(autouse=True)
def fake_columns(monkeypatch):
    monkeypatch.setattr(svc, "table_columns", lambda table: COLS)
    monkeypatch.setattr(svc, "_source_table", lambda source: "c_inv")


def test_censal_valid_sections_are_cleaned():
    out = svc.validate_censal(
        "c_inv",
        [{"titulo": " Población ", "campos": [{"columna": "POBTOT", "etiqueta": "", "agregacion": "sum"}]}],
        {"unidad_registro": "manzana(s)", "otro": "x"},
    )
    assert out["sections"] == [
        {"titulo": "Población", "campos": [{"columna": "pobtot", "etiqueta": "pobtot", "agregacion": "sum"}]}
    ]
    assert out["ui"] == {"unidad_registro": "manzana(s)"}


@pytest.mark.parametrize(
    "sections, code",
    [
        ([], "SECTIONS_EMPTY"),
        ([{"titulo": "", "campos": [{"columna": "pobtot"}]}], "SECTION_TITLE_EMPTY"),
        ([{"titulo": "A", "campos": []}], "SECTION_EMPTY"),
        ([{"titulo": "A", "campos": [{"columna": "nope"}]}], "COLUMN_NOT_FOUND"),
        ([{"titulo": "A", "campos": [{"columna": "fecha"}]}], "COLUMN_NOT_NUMERIC"),
        (
            [{"titulo": "A", "campos": [{"columna": "pobtot"}]}, {"titulo": "B", "campos": [{"columna": "pobtot"}]}],
            "COLUMN_DUPLICATED",
        ),
        ([{"titulo": "A", "campos": [{"columna": "pobtot", "agregacion": "max"}]}], "AGGREGATION_INVALID"),
    ],
)
def test_censal_rejects_invalid(sections, code):
    with pytest.raises(ValueError, match=code):
        svc.validate_censal("c_inv", sections, {})


def test_shared_denue_config():
    out = svc.validate_shared(
        "denue",
        {
            "detail_columns": [{"columna": "per_ocu", "etiqueta": "Personal"}, {"columna": "per_ocu"}],
            "conteo_campos": [{"columna": "vivtot", "agregacion": "avg"}],
            "breakdown": {"columna": "per_ocu", "etiqueta": "Estrato", "max_items": 500},
        },
    )
    assert out["detail_columns"] == [{"columna": "per_ocu", "etiqueta": "Personal"}]
    assert out["conteo_campos"] == [{"columna": "vivtot", "etiqueta": "vivtot", "agregacion": "avg"}]
    assert out["breakdown"] == {"columna": "per_ocu", "etiqueta": "Estrato", "max_items": 100}


def test_shared_empty_means_legacy():
    assert svc.validate_shared("clues", {"detail_columns": [], "conteo_campos": [], "breakdown": None}) == {}
    with pytest.raises(ValueError, match="FAMILY_INVALID"):
        svc.validate_shared("iter", {})


def test_conteo_campos_skips_unknown_and_reserved():
    meta = {
        "conteo_campos": [
            {"columna": "vivtot"},
            {"columna": "pobtot", "agregacion": "avg"},
            {"columna": "area_m2"},
            {"columna": "nope"},
        ]
    }
    tipos = {"vivtot": "integer", "pobtot": "text", "area_m2": "numeric"}
    out = _conteo_campos_meta(meta, tipos)
    assert [c["columna"] for c in out] == ["vivtot", "pobtot"]
    assert out[1]["cast"] == "text_numeric" and out[1]["agregacion"] == "avg"


def test_export_includes_breakdown_and_sums():
    rows = _build_rows(
        {
            "modo": "conteo_multi",
            "poligono": {},
            "filas": [
                {
                    "etiqueta": "Farmacias",
                    "total": 3,
                    "resumen_campos": [{"columna": "vivtot", "etiqueta": "Viviendas", "agregacion": "sum", "valor": 9}],
                    "desglose": {"etiqueta": "Estrato", "filas": [{"valor": "0 a 5", "total": 3}], "otros": 0},
                }
            ],
        }
    )
    flat = [list(r) for r in rows]
    assert ["Establecimiento", "Total de elementos", "Viviendas (suma)"] in flat
    assert ["Farmacias", 3, 9] in flat
    assert ["0 a 5", 3] in flat
