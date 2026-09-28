"""Tests Fase B — ciclo de vida de capas (geo_layer_lifecycle)."""

from __future__ import annotations

from typing import Any, Dict, Optional
from unittest.mock import MagicMock

from visor_layer_lifecycle import (
    can_transition,
    public_payload,
    record_after_shp_import,
    set_state,
    shp_advance_states,
    ui_group,
    ui_label,
)


def test_shp_advance_with_geometry_ends_ready():
    assert shp_advance_states("polygon") == ["INGESTED", "DETECTED", "READY"]
    assert shp_advance_states("point") == ["INGESTED", "DETECTED", "READY"]


def test_shp_advance_without_geometry_is_invalid():
    assert shp_advance_states("") == ["INGESTED", "INVALID"]
    assert shp_advance_states("   ") == ["INGESTED", "INVALID"]


def test_can_transition_happy_path():
    assert can_transition(None, "INGESTED")
    assert can_transition("INGESTED", "DETECTED")
    assert can_transition("DETECTED", "READY")
    assert can_transition("READY", "PUBLISHING")
    assert can_transition("PUBLISHING", "PUBLISHED")
    assert can_transition("PUBLISHED", "UNPUBLISHED")
    assert can_transition("UNPUBLISHED", "READY")


def test_can_transition_idempotent():
    assert can_transition("READY", "READY")
    assert can_transition("PUBLISHED", "PUBLISHED")


def test_can_transition_rejects_skip():
    assert not can_transition("INGESTED", "PUBLISHED")
    assert not can_transition("PUBLISHED", "READY")
    assert not can_transition("READY", "UNPUBLISHED")
    assert not can_transition(None, "PUBLISHING")


def test_ui_labels_spanish():
    assert ui_label("READY") == "Lista para publicar"
    assert ui_label("PUBLISHED") == "Publicada"
    assert ui_label("INGESTED") == "Importada"
    assert ui_group("READY") == "listas"
    assert ui_group("PUBLISHED") == "activas"
    assert ui_group("INVALID") == "problemas"
    assert ui_group("UNPUBLISHED") == "inactivas"
    assert ui_group("CONFIGURING") == "en_trabajo"


def test_public_payload_shape():
    payload = public_payload(
        {
            "state": "READY",
            "layer_id": None,
            "source": "studio_shp",
            "filename": "lote.zip",
            "feature_count": 12,
            "geometry_type": "polygon",
            "error_message": None,
            "previous_state": "DETECTED",
            "updated_at": None,
            "created_at": None,
        }
    )
    assert payload["state"] == "READY"
    assert payload["label"] == "Lista para publicar"
    assert payload["group"] == "listas"
    assert payload["source"] == "studio_shp"
    assert payload["feature_count"] == 12
    assert public_payload(None) is None


class _FakeCursor:
    def __init__(self, store: Dict[str, Dict[str, Any]]):
        self.store = store
        self._last: Optional[Dict[str, Any]] = None
        self._many: list = []
        self.sql = ""
        self.params = None

    def execute(self, sql: str, params=None):
        self.sql = sql
        self.params = params
        upper = sql.upper()
        if "SELECT" in upper and "ANY(" in upper:
            names = list(params[0]) if params else []
            self._many = [dict(self.store[n]) for n in names if n in self.store]
            self._last = None
            return
        if "SELECT" in upper:
            name = params[0] if params else ""
            self._last = dict(self.store[name]) if name in self.store else None
            return
        if "DELETE" in upper:
            name = params[0] if params else ""
            self.store.pop(name, None)
            self._last = None
            return
        if "INSERT" in upper:
            name = params[0]
            dest = params[1]
            layer_id = params[2]
            source = params[3]
            filename = params[4]
            feature_count = params[5]
            geometry_type = params[6]
            error_message = params[7]
            prev = self.store.get(name)
            prev_state = prev["state"] if prev else None
            clear_error = bool(params[-1])
            row = {
                "table_name": name,
                "state": dest,
                "layer_id": layer_id or (prev or {}).get("layer_id"),
                "source": source or (prev or {}).get("source"),
                "filename": filename or (prev or {}).get("filename"),
                "feature_count": feature_count
                if feature_count is not None
                else (prev or {}).get("feature_count"),
                "geometry_type": geometry_type or (prev or {}).get("geometry_type"),
                "error_message": None
                if clear_error
                else (error_message or (prev or {}).get("error_message")),
                "metadata": {},
                "previous_state": prev_state,
                "created_at": None,
                "updated_at": None,
                "updated_by": params[9],
            }
            self.store[name] = row
            self._last = dict(row)

    def fetchone(self):
        return self._last

    def fetchall(self):
        return self._many


class _FakeConn:
    def __init__(self, store: Dict[str, Dict[str, Any]]):
        self.store = store
        self.cursor_obj = _FakeCursor(store)

    def cursor(self):
        return self

    def __enter__(self):
        return self.cursor_obj

    def __exit__(self, *args):
        return False

    def rollback(self):
        return None


def _patch_db(monkeypatch, store: Dict[str, Dict[str, Any]]):
    conn = _FakeConn(store)

    def fake_get_db():
        cm = MagicMock()
        cm.__enter__.return_value = conn
        cm.__exit__.return_value = False
        return cm

    monkeypatch.setattr("visor_layer_lifecycle.get_db", fake_get_db)
    return store


def test_record_after_shp_import_reaches_ready(monkeypatch):
    store: Dict[str, Dict[str, Any]] = {}
    _patch_db(monkeypatch, store)
    row = record_after_shp_import(
        "c_Test_Capa",
        user_id=1,
        filename="capa.zip",
        feature_count=9,
        geometry="polygon",
    )
    assert row is not None
    assert row["state"] == "READY"
    assert row["table_name"] == "c_test_capa"
    assert row["previous_state"] == "DETECTED"
    assert row["source"] == "studio_shp"
    assert row["feature_count"] == 9


def test_record_after_shp_import_invalid_without_geom(monkeypatch):
    store: Dict[str, Dict[str, Any]] = {}
    _patch_db(monkeypatch, store)
    row = record_after_shp_import("c_vacia", user_id=1, filename="x.shp", geometry="")
    assert row is not None
    assert row["state"] == "INVALID"
    assert row["error_message"] == "Sin geometría válida"


def test_set_state_rejects_illegal_transition(monkeypatch):
    store = {
        "c_foo": {
            "table_name": "c_foo",
            "state": "INGESTED",
            "layer_id": None,
            "source": "studio_shp",
            "filename": "a.shp",
            "feature_count": 1,
            "geometry_type": "point",
            "error_message": None,
            "metadata": {},
            "previous_state": None,
            "created_at": None,
            "updated_at": None,
            "updated_by": 1,
        }
    }
    _patch_db(monkeypatch, store)
    row = set_state("c_foo", "PUBLISHED", user_id=1)
    assert row is not None
    assert row["state"] == "INGESTED"


def test_set_state_force_allows_illegal(monkeypatch):
    store = {
        "c_foo": {
            "table_name": "c_foo",
            "state": "INGESTED",
            "layer_id": None,
            "source": "studio_shp",
            "filename": "a.shp",
            "feature_count": 1,
            "geometry_type": "point",
            "error_message": None,
            "metadata": {},
            "previous_state": None,
            "created_at": None,
            "updated_at": None,
            "updated_by": 1,
        }
    }
    _patch_db(monkeypatch, store)
    row = set_state("c_foo", "PUBLISHED", user_id=1, layer_id="mi_capa", force=True)
    assert row is not None
    assert row["state"] == "PUBLISHED"
    assert row["layer_id"] == "mi_capa"


def test_evaluate_discovery_detected_even_if_not_3857():
    from visor_layer_lifecycle import evaluate_discovery

    state, err = evaluate_discovery(
        {
            "has_geometry": True,
            "has_gid": True,
            "srid": 4326,
            "geometry_type": "polygon",
        }
    )
    assert state == "DETECTED"
    assert err is None


def test_evaluate_discovery_invalid_cases():
    from visor_layer_lifecycle import evaluate_discovery

    assert evaluate_discovery({"has_geometry": False, "has_gid": True, "srid": 3857})[0] == "INVALID"
    assert evaluate_discovery({"has_geometry": True, "has_gid": False, "srid": 3857})[1] == "Falta columna gid"
    assert evaluate_discovery({"has_geometry": True, "has_gid": True, "srid": 0})[1] == "SRID desconocido o no resuelto"


def test_discover_skips_existing_lifecycle(monkeypatch):
    store = {
        "c_ya": {
            "table_name": "c_ya",
            "state": "READY",
            "layer_id": None,
            "source": "studio_shp",
            "filename": "a.shp",
            "feature_count": 1,
            "geometry_type": "point",
            "error_message": None,
            "metadata": {},
            "previous_state": "DETECTED",
            "created_at": None,
            "updated_at": None,
            "updated_by": 1,
        }
    }
    _patch_db(monkeypatch, store)
    monkeypatch.setattr("visor_layer_lifecycle.probe_geo_tables", lambda names: {})
    from visor_layer_lifecycle import discover_external_tables

    result = discover_external_tables(["c_ya", "c_mun"], skip=["c_mun"])
    assert result["created"] == 0
    assert result["skipped"] == 1
    assert store["c_ya"]["state"] == "READY"


def test_discover_registers_detected(monkeypatch):
    store: Dict[str, Dict[str, Any]] = {}
    _patch_db(monkeypatch, store)
    monkeypatch.setattr(
        "visor_layer_lifecycle.probe_geo_tables",
        lambda names: {
            "c_qgis": {
                "has_geometry": True,
                "has_gid": True,
                "srid": 4326,
                "geometry_type": "polygon",
                "geom_column": "the_geom",
            }
        },
    )
    from visor_layer_lifecycle import discover_external_tables

    result = discover_external_tables(["c_qgis"])
    assert result["created"] == 1
    assert result["invalid"] == 0
    assert store["c_qgis"]["state"] == "DETECTED"
    assert store["c_qgis"]["source"] == "discovery"
    assert store["c_qgis"]["previous_state"] == "INGESTED"


def test_discover_invalid_without_gid(monkeypatch):
    store: Dict[str, Dict[str, Any]] = {}
    _patch_db(monkeypatch, store)
    monkeypatch.setattr(
        "visor_layer_lifecycle.probe_geo_tables",
        lambda names: {
            "c_mala": {
                "has_geometry": True,
                "has_gid": False,
                "srid": 3857,
                "geometry_type": "point",
                "geom_column": "the_geom",
            }
        },
    )
    from visor_layer_lifecycle import discover_external_tables

    result = discover_external_tables(["c_mala"])
    assert result["invalid"] == 1
    assert store["c_mala"]["state"] == "INVALID"
    assert store["c_mala"]["error_message"] == "Falta columna gid"
