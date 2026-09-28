"""Tests sync Martin tras save_catalog / update_layer (Studio)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock

import pytest


def _layer_catalog(table: str, style_field: str) -> Dict[str, Any]:
    return {
        "groups": [{"id": "test_grp", "label": "Test", "layers": ["test_capa"]}],
        "layers": {
            "test_capa": {
                "origin": "studio",
                "data": {"table": table},
                "style": {"field": style_field},
            }
        },
    }


def test_save_catalog_clears_attribute_contract_cache(tmp_path, monkeypatch):
    catalog_path = tmp_path / "catalog.json"
    catalog_path.write_text(
        json.dumps(_layer_catalog("c_foo", "color_a"), ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setenv("VISOR_CATALOG_PATH", str(catalog_path))

    from amigo.martin.attribute_contract import buckets_for_table, invalidate_attribute_contract_cache

    invalidate_attribute_contract_cache()
    assert "color_a" in buckets_for_table("c_foo").style

    catalog_path.write_text(
        json.dumps(_layer_catalog("c_foo", "color_b"), ensure_ascii=False),
        encoding="utf-8",
    )
    from visor_catalog_writer import save_catalog

    save_catalog(json.loads(catalog_path.read_text(encoding="utf-8")))
    assert "color_b" in buckets_for_table("c_foo").style
    assert "color_a" not in buckets_for_table("c_foo").style


def test_update_layer_publishes_martin(monkeypatch):
    import time

    calls: list[Dict[str, Any]] = []

    def fake_sync(payload: Dict[str, Any]) -> bool:
        calls.append(dict(payload))
        return True

    def fake_wait(table: str, timeout_s=None):
        return {
            "table": table,
            "in_martin": True,
            "martin_available": True,
            "needs_martin_reload": True,
            "message": "View tiles actualizada; Martin recargará en ~10s",
        }

    existing = {
        "origin": "studio",
        "data": {"table": "c_edit_me"},
        "style": {"field": "old_col"},
    }
    payload = {
        "group_id": "test_grp",
        "layer_id": "test_capa",
        "label": "Capa test",
        "data": {"table": "c_edit_me"},
        "style": {"field": "new_col"},
    }
    built_entry = {
        **existing,
        "style": {"field": "new_col"},
        "data": {"table": "c_edit_me"},
    }

    monkeypatch.setattr(
        "visor_catalog_admin_service.load_visor_catalog_raw",
        lambda: {"layers": {"test_capa": existing}, "groups": []},
    )
    monkeypatch.setattr("visor_catalog_admin_service._layer_origin", lambda lid, entry: "studio")
    monkeypatch.setattr("visor_catalog_admin_service._studio_created_cached", lambda: {"test_capa"})
    monkeypatch.setattr("visor_catalog_admin_service.can_edit_in_studio", lambda *a, **k: True)
    monkeypatch.setattr("visor_catalog_admin_service.validate_layer_update_payload", lambda *a, **k: [])
    monkeypatch.setattr("visor_catalog_admin_service.build_layer_entry", lambda p: built_entry)
    monkeypatch.setattr(
        "visor_catalog_admin_service.load_catalog_mutable",
        lambda: {"layers": {"test_capa": existing}, "groups": []},
    )
    monkeypatch.setattr(
        "visor_catalog_admin_service.replace_layer_entry",
        lambda catalog, lid, entry, group_id: (catalog, lid, existing),
    )
    monkeypatch.setattr("visor_catalog_admin_service.save_catalog", lambda catalog: Path("/tmp/catalog.json"))
    monkeypatch.setattr("visor_catalog_admin_service.record_audit", lambda *a, **k: None)
    monkeypatch.setattr("visor_catalog_admin_service.get_db", MagicMock())
    monkeypatch.setattr("visor_catalog_admin_service._upsert_layer_publication", lambda *a, **k: None)
    monkeypatch.setattr(
        "visor_catalog_admin_service._rebuild_tiles_view_now",
        lambda entry: {"ok": True, "resource_id": "c_edit_me", "field_map": {"gid": "gid"}},
    )
    monkeypatch.setattr("visor_catalog_admin_service.record_catalog_published", lambda *a, **k: None)
    monkeypatch.setattr("visor_catalog_admin_service.get_lifecycle", lambda *a, **k: None)
    monkeypatch.setattr("visor_catalog_admin_service.lifecycle_public_payload", lambda *a, **k: None)
    monkeypatch.setattr("visor_catalog_admin_service.load_icons_meta", lambda: [])
    monkeypatch.setattr("visor_martin_sync.sync_martin_properties_from_payload", fake_sync)
    monkeypatch.setattr(
        "visor_catalog_admin_service.table_publish_status",
        lambda table, include_lifecycle=True: fake_wait(table),
    )

    from visor_catalog_admin_service import update_layer_from_payload

    result = update_layer_from_payload("test_capa", payload, user_id=1)

    # Guardar responde al instante; Martin corre en background.
    assert result["pending_martin"] is True
    assert result["needs_martin_reload"] is True
    deadline = time.time() + 2.0
    while not calls and time.time() < deadline:
        time.sleep(0.05)
    assert calls, "update_layer debe invocar sync_martin_properties_from_payload en background"
    assert calls[0]["style"]["field"] == "new_col"
