"""Compare municipal — specs unificados C3 + catálogo data-driven."""

from amigo.indicator_compare import (
    _normalize_compare_spec,
    build_indicator_compare,
    compare_enabled_payload,
    supported_compare_indicator_ids,
)


def test_supported_compare_indicator_ids_count():
    ids = supported_compare_indicator_ids()
    assert len(ids) == 17
    assert "socio_poblacion" in ids
    assert "viv_servicios_vivh" in ids
    assert "geo_superficie_comparativa" not in ids


def test_compare_enabled_payload():
    payload = compare_enabled_payload()
    assert payload["ok"] is True
    assert payload["count"] == 17
    assert len(payload["indicator_ids"]) == 17


def test_normalize_compare_spec_municipal():
    spec = _normalize_compare_spec("socio_poblacion")
    assert spec
    assert spec["core_clave"] == "poblacion"
    assert spec["sort_key"] == "pob_tot"
    assert "pob_tot_2010" in spec["metric_keys"]


def test_normalize_compare_spec_from_catalog_only(monkeypatch):
    """Indicador nuevo solo en catálogo (sin dict legacy)."""
    fake = {
        "id": "eco_test_compare",
        "core_indicator_key": "test_core",
        "compare": {"enabled": True},
        "presentation": {
            "sort_by": "m1",
            "bar_metrics": ["m1", "m2"],
        },
        "fields": [{"key": "m1"}, {"key": "m2"}],
    }

    def fake_by_id(iid):
        return fake if iid == "eco_test_compare" else None

    monkeypatch.setattr(
        "amigo.indicator_compare.indicator_by_id",
        fake_by_id,
    )
    spec = _normalize_compare_spec("eco_test_compare")
    assert spec
    assert spec["core_clave"] == "test_core"
    assert spec["sort_key"] == "m1"
    assert spec["metric_keys"] == ["m1", "m2"]


def test_compare_spec_from_catalog_disabled(monkeypatch):
    fake = {
        "id": "socio_poblacion",
        "compare": {"enabled": False},
    }

    def fake_by_id(iid):
        return fake if iid == "socio_poblacion" else None

    monkeypatch.setattr(
        "amigo.indicator_compare.indicator_by_id",
        fake_by_id,
    )
    assert _normalize_compare_spec("socio_poblacion") is None


def test_normalize_compare_spec_states_ranking():
    spec = _normalize_compare_spec("socio_nacimientos")
    assert spec
    assert spec["core_clave"] == "nacimientos"
    assert spec["sort_key"] == "por_naci_2024_redo"


def test_normalize_compare_spec_national_state():
    spec = _normalize_compare_spec("gov_inversion_publica")
    assert spec
    assert spec["sort_key"] == "total_inv"
    assert "gob_inv" in spec["metric_keys"]


def test_normalize_compare_spec_final():
    spec = _normalize_compare_spec("socio_unidades_medicas")
    assert spec
    assert spec["sort_key"] == "total"


def test_normalize_compare_spec_unknown():
    assert _normalize_compare_spec("geo_superficie_comparativa") is None


def test_build_compare_variation_temporal_from_catalog(monkeypatch):
    """Variación temporal declarada en compare.temporal (Studio avanzado)."""
    fake = {
        "id": "socio_demo_temporal",
        "label": "Demo temporal",
        "core_indicator_key": "demo_core",
        "compare": {
            "enabled": True,
            "temporal": {"from": "m2010", "to": "m2020"},
        },
        "presentation": {"sort_by": "m2020", "bar_metrics": ["m2010", "m2020"]},
        "fields": [
            {"key": "m2010", "label": "2010"},
            {"key": "m2020", "label": "2020"},
        ],
    }

    def fake_by_id(iid):
        return fake if iid == "socio_demo_temporal" else None

    class FakeValueRepo:
        def get_municipal_metric_map(self, ent, metric_keys):
            return {
                "001": {"m2010": 100.0, "m2020": 120.0},
                "029": {"m2010": 200.0, "m2020": 180.0},
            }

    class FakeCoreRepo:
        def list_municipalities(self, ent):
            return [
                {"cve_mun": "001", "nomgeo": "A"},
                {"cve_mun": "029", "nomgeo": "B"},
            ]

    monkeypatch.setattr("amigo.indicator_compare.indicator_by_id", fake_by_id)
    monkeypatch.setattr("amigo.indicator_compare.ValueRepository", FakeValueRepo)
    monkeypatch.setattr("amigo.indicator_compare.CoreRepository", FakeCoreRepo)
    monkeypatch.setattr(
        "amigo.settings.get_amigo_settings",
        lambda: {"default_ent": "12"},
    )

    payload = build_indicator_compare(
        "socio_demo_temporal",
        [{"cve_ent": "12", "cve_mun": "001"}, {"cve_ent": "12", "cve_mun": "029"}],
        default_ent="12",
    )
    assert payload["variation"]["kind"] == "temporal"
    assert payload["variation"]["from_metric"] == "m2010"
    assert payload["variation"]["to_metric"] == "m2020"
