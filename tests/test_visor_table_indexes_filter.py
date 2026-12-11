"""Índices sugeridos desde data.filter del catálogo (sin hardcode por tabla)."""

from __future__ import annotations

import visor_table_indexes as vti


def _cols(items):
    return {(i["column"], i["method"]) for i in items}


def test_codigo_act_filter_suggests_btree(monkeypatch):
    monkeypatch.setattr(vti, "_schema", lambda: "geo")
    items = vti.suggest_indexes(
        "c_denue",
        {"data": {"table": "c_denue", "filter": {"codigo_act": [311611]}}},
    )
    assert ("codigo_act", "btree") in _cols(items)
    hit = next(i for i in items if i["column"] == "codigo_act")
    assert hit["index_name"] == "idx_c_denue_codigo_act"


def test_codigo_act_filter_applies_to_any_table(monkeypatch):
    monkeypatch.setattr(vti, "_schema", lambda: "geo")
    items = vti.suggest_indexes(
        "c_otra", {"data": {"table": "c_otra", "filter": {"codigo_act": [1]}}}
    )
    assert ("codigo_act", "btree") in _cols(items)


def test_no_codigo_act_without_filter(monkeypatch):
    monkeypatch.setattr(vti, "_schema", lambda: "geo")
    items = vti.suggest_indexes("c_denue", {"data": {"table": "c_denue"}})
    assert "codigo_act" not in {c for c, _ in _cols(items)}
