"""Modo del filtro codigo_act en vistas filtered (direct vs normalized)."""

from __future__ import annotations

from amigo.martin import publication_view_builder as pvb

_ENTRY = {
    "publication": {"tile_strategy": "filtered", "published_id": "denue_rastros"},
    "data": {"table": "c_denue", "filter": {"codigo_act": [311611]}},
}


def _fake_field_map(conn, schema, table, extra_fields=None):
    return {"gid": "gid", "codigo_act": "codigo_act"}, []


def _build(monkeypatch, profile):
    monkeypatch.setattr(pvb, "resolve_publication_field_map", _fake_field_map)
    monkeypatch.setattr(pvb, "_geo_schema", lambda: "geo")
    monkeypatch.setattr(pvb, "codigo_act_profile", lambda *a, **k: profile)
    return pvb.build_spec_for_catalog_layer(object(), "denue_rastros", _ENTRY)


def test_clean_column_uses_direct_predicate(monkeypatch):
    spec = _build(monkeypatch, {"digits_only": True, "has_index": True})
    assert spec.filter_mode == "direct"
    assert spec.where_sql == "codigo_act IN ('311611')"
    assert spec.warnings == []


def test_dirty_column_keeps_normalized_predicate(monkeypatch):
    spec = _build(monkeypatch, {"digits_only": False, "has_index": True})
    assert spec.filter_mode == "normalized"
    assert spec.where_sql.startswith("regexp_replace(")
    assert spec.warnings


def test_clean_without_index_warns(monkeypatch):
    spec = _build(monkeypatch, {"digits_only": True, "has_index": False})
    assert spec.filter_mode == "direct"
    assert any("sin índice" in w for w in spec.warnings)


def test_shared_layer_has_no_filter_mode(monkeypatch):
    monkeypatch.setattr(pvb, "resolve_publication_field_map", _fake_field_map)
    monkeypatch.setattr(pvb, "_geo_schema", lambda: "geo")
    spec = pvb.build_spec_for_catalog_layer(
        object(), "c_denue", {"data": {"table": "c_denue"}}
    )
    assert spec.filter_mode == ""
    assert spec.where_sql is None
