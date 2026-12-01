import pytest

import visor_analysis_admin as svc
import visor_analysis_loader as loader
from analysis_rule_filter import describe_rule_filter, rule_filter_where_sql, validate_rule_filter
from spatial_analysis import _sql_filtros_capa_meta

COLS = {"codigo_act": {}, "nom_estab": {}, "per_ocu": {}, "tamano": {}}


def _f(*groups):
    return {"groups": [{"rules": list(g)} for g in groups]}


def test_validate_normalizes_rules():
    out = validate_rule_filter(
        _f(
            [{"field": "CODIGO_ACT", "op": "in", "values": [" 461110 ", "461110", "", "461121"]}],
            [{"field": "tamano", "op": "between", "values": ["10", "2"]}, {"field": "nom_estab", "op": "empty", "values": ["x"]}],
        ),
        COLS,
    )
    assert out["groups"][0]["rules"][0] == {"field": "codigo_act", "op": "in", "values": ["461110", "461121"]}
    assert out["groups"][1]["rules"][0]["values"] == ["2", "10"]
    assert out["groups"][1]["rules"][1]["values"] == []


@pytest.mark.parametrize(
    "filt, code",
    [
        ({}, "FILTER_EMPTY"),
        (_f([]), "FILTER_GROUP_EMPTY"),
        (_f([{"field": "nope", "op": "in", "values": ["1"]}]), "COLUMN_NOT_FOUND"),
        (_f([{"field": "codigo_act; drop", "op": "in", "values": ["1"]}]), "COLUMN_NOT_FOUND"),
        (_f([{"field": "codigo_act", "op": "regex", "values": ["1"]}]), "RULE_OP_INVALID"),
        (_f([{"field": "codigo_act", "op": "in", "values": []}]), "RULE_VALUES_EMPTY"),
        (_f([{"field": "tamano", "op": "gt", "values": ["abc"]}]), "RULE_VALUE_NOT_NUMERIC"),
        (_f([{"field": "tamano", "op": "between", "values": ["1"]}]), "RULE_BETWEEN_TWO_VALUES"),
    ],
)
def test_validate_rejects(filt, code):
    with pytest.raises(ValueError, match=code):
        validate_rule_filter(filt, COLS)


def test_sql_and_within_group_or_between_groups_with_binds():
    filt = _f(
        [
            {"field": "codigo_act", "op": "starts_with", "values": ["6111"]},
            {"field": "nom_estab", "op": "contains", "values": ["50%_off"]},
        ],
        [{"field": "codigo_act", "op": "not_in", "values": ["46-1110"]}],
    )
    sql, params = rule_filter_where_sql(filt, alias="pt", param_prefix="rf")
    assert " AND " in sql and " OR " in sql
    assert "6111" not in sql and "50" not in sql
    assert params["rf_0_0"] == ["6111%"]
    assert params["rf_0_1"] == ["%50\\%\\_off%"]
    assert params["rf_1_0"] == ["461110"]
    assert "regexp_replace" in sql


def test_sql_numeric_ops():
    sql, params = rule_filter_where_sql(
        _f([{"field": "tamano", "op": "between", "values": ["2", "10"]}, {"field": "tamano", "op": "lt", "values": ["5"]}]),
        alias="t",
    )
    assert "BETWEEN" in sql and "<" in sql
    assert params == {"rf_0_0_a": 2.0, "rf_0_0_b": 10.0, "rf_0_1": 5.0}


def test_empty_filter_compiles_to_nothing_and_meta_to_false():
    assert rule_filter_where_sql({"groups": []}, alias="t") == ("", {})
    parts = _sql_filtros_capa_meta({"id": "elem_x", "element_filter": {"groups": []}}, "pt", None, {})
    assert "FALSE" in parts


def test_meta_filter_adds_binds():
    params = {}
    meta = {"id": "elem_esc", "element_filter": _f([{"field": "codigo_act", "op": "in", "values": ["611111"]}])}
    parts = _sql_filtros_capa_meta(meta, "pt", None, params)
    assert any("ANY(%(rf_elem_esc_0_0)s)" in p for p in parts)
    assert params["rf_elem_esc_0_0"] == ["611111"]


def test_describe():
    txt = describe_rule_filter(
        _f([{"field": "codigo_act", "op": "starts_with", "values": ["6111"]}], [{"field": "per_ocu", "op": "not_empty"}])
    )
    assert "empieza con 6111" in txt and " — o — " in txt


def test_build_element_capas(monkeypatch):
    raw = {
        "layers": {},
        "shared": {"denue": {"breakdown": {"columna": "per_ocu"}}},
        "elements": {
            "escuelas": {
                "etiqueta": "Escuelas",
                "familia": "denue",
                "filter": _f([{"field": "codigo_act", "op": "starts_with", "values": ["611"]}]),
            },
            "apagado": {"etiqueta": "X", "enabled": False, "filter": _f([{"field": "a", "op": "empty"}])},
            "sin_filtro": {"etiqueta": "Y", "filter": {"groups": []}},
        },
    }
    monkeypatch.setattr(loader, "load_analysis_catalog_raw", lambda cve_ent=None: raw)
    capas = loader.build_element_capas()
    assert list(capas) == ["elem_escuelas"]
    meta = capas["elem_escuelas"]
    assert meta["grupo"] == "denue" and meta["modo"] == "conteo" and meta["personalizado"]
    assert meta["breakdown"] == {"columna": "per_ocu"}
    assert "codigo_act" not in meta


def test_validate_element_and_slug(monkeypatch):
    monkeypatch.setattr(svc, "table_columns", lambda table: [{"name": n} for n in COLS])
    out = svc.validate_element(
        {"etiqueta": " Escuelas básicas ", "familia": "denue", "filter": _f([{"field": "codigo_act", "op": "in", "values": ["611111"]}])}
    )
    assert out["etiqueta"] == "Escuelas básicas" and out["enabled"] is True
    assert svc._slug("Escuelas básicas / privadas") == "escuelas_basicas_privadas"
    with pytest.raises(ValueError, match="ELEMENT_LABEL_EMPTY"):
        svc.validate_element({"etiqueta": "", "filter": out["filter"]})
    with pytest.raises(ValueError, match="FAMILY_INVALID"):
        svc.validate_element({"etiqueta": "a", "familia": "inv", "filter": out["filter"]})
