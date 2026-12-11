"""Smoke tests del Filter Compiler (Fase B) y resolución published_id."""

from __future__ import annotations

import pytest

from amigo.martin.tile_filter_compiler import (
    compile_catalog_filter,
    normalize_tile_strategy,
    publication_ids_from_layer,
)


def test_normalize_defaults_to_shared():
    assert normalize_tile_strategy(None) == "shared"
    assert normalize_tile_strategy("FILTERED") == "filtered"
    assert normalize_tile_strategy("filtered_shared") == "shared"


def test_compile_codigo_act_in():
    sql, params = compile_catalog_filter({"codigo_act": [611112, 611121]})
    assert "IN (" in sql
    assert params["tf_ca_0"] == "611112"
    assert params["tf_ca_1"] == "611121"


def test_compile_codigo_act_normalized_by_default():
    sql, _ = compile_catalog_filter({"codigo_act": [311611]})
    assert sql.startswith("regexp_replace(")


def test_compile_codigo_act_direct_is_sargable():
    sql, params = compile_catalog_filter(
        {"codigo_act": [611112, "611121"]}, codigo_act_direct=True
    )
    assert sql == "codigo_act IN (%(tf_ca_0)s, %(tf_ca_1)s)"
    assert "regexp_replace" not in sql
    assert params == {"tf_ca_0": "611112", "tf_ca_1": "611121"}


def test_compile_codigo_act_direct_strips_non_digits_from_values():
    _, params = compile_catalog_filter({"codigo_act": ["31-1611"]}, codigo_act_direct=True)
    assert params["tf_ca_0"] == "311611"


def test_compile_codigo_act_direct_rejects_unsafe_values():
    with pytest.raises(ValueError, match="no permitido"):
        compile_catalog_filter({"codigo_act": ["1; DROP"]}, codigo_act_direct=True)


def test_materialize_direct_where():
    from amigo.martin.tile_filter_compiler import materialize_where_for_view

    sql, params = compile_catalog_filter({"codigo_act": [311611]}, codigo_act_direct=True)
    lit, empty = materialize_where_for_view(sql, params)
    assert lit == "codigo_act IN ('311611')"
    assert empty == {}


def test_compile_field_filter_ignores_codigo_act_direct():
    sql, _ = compile_catalog_filter(
        {"field": "tipo", "values": ["a"]}, codigo_act_direct=True
    )
    assert sql == "TRIM(BOTH FROM tipo::text) = %(tf_v_0)s"


def test_compile_empty_list_raises():
    with pytest.raises(ValueError, match="vacía"):
        compile_catalog_filter({"codigo_act": []})


def test_compile_empty_filter_returns_none():
    sql, params = compile_catalog_filter(None)
    assert sql is None
    assert params == {}


def test_publication_filtered_uses_layer_id():
    meta = publication_ids_from_layer(
        "denue_escuelas",
        {
            "publication": {"tile_strategy": "filtered"},
            "data": {"table": "c_denue", "filter": {"codigo_act": [611112]}},
        },
    )
    assert meta["tile_strategy"] == "filtered"
    assert meta["published_id"] == "denue_escuelas"
    assert meta["source_table"] == "c_denue"


def test_publication_shared_uses_table():
    meta = publication_ids_from_layer(
        "denue_escuelas",
        {"data": {"table": "c_denue", "filter": {"codigo_act": [611112]}}},
    )
    assert meta["tile_strategy"] == "shared"
    assert meta["published_id"] == "c_denue"


def test_materialize_where_for_view():
    from amigo.martin.tile_filter_compiler import materialize_where_for_view

    sql, params = compile_catalog_filter({"codigo_act": [611112, 611121]})
    lit, empty = materialize_where_for_view(sql, params)
    assert empty == {}
    assert "'611112'" in lit
    assert "'611121'" in lit
    assert "%(" not in lit
