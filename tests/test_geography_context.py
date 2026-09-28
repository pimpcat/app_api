"""Geography Context: resolución de entidad y cache por territorio."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture
def mock_settings():
    with patch("amigo.settings.get_amigo_settings") as get_settings:
        get_settings.return_value = {
            "indicators_data_source": "amigo",
            "deployment_mode": "nacional",
            "default_ent": "12",
        }
        yield get_settings


@pytest.fixture
def mock_catalog():
    with patch("geography_context.services.load_geography_catalog_raw") as load_cat:
        load_cat.return_value = {
            "defaults": {
                "ent_column": "ent",
                "ent_value": "12",
                "key_column": "cve_mun",
            },
            "tabs": [],
        }
        yield load_cat


def test_resolve_contexto_ent_from_query(mock_settings, mock_catalog):
    from geography_context.services import resolve_contexto_ent

    assert resolve_contexto_ent("17") == "17"
    assert resolve_contexto_ent("017") == "17"


def test_resolve_contexto_ent_via_territory_resolver(mock_settings, mock_catalog):
    from geography_context.services import resolve_contexto_ent

    ctx = MagicMock()
    ctx.cve_ent = "17"
    with patch("amigo.territory_resolver.TerritoryResolver") as Resolver:
        Resolver.return_value.resolve.return_value = ctx
        assert resolve_contexto_ent(None) == "17"
        Resolver.return_value.resolve.assert_called_once_with(cve_ent=None)


def test_resolve_contexto_ent_estatal_default(mock_settings, mock_catalog):
    from geography_context.services import resolve_contexto_ent

    mock_settings.return_value = {
        "indicators_data_source": "legacy",
        "deployment_mode": "estatal",
        "default_ent": "17",
    }
    assert resolve_contexto_ent(None) == "17"


def test_get_contexto_row_scoped_by_ent(mock_settings, mock_catalog):
    from geography_context.services import get_contexto_row, invalidate_texto_cache

    invalidate_texto_cache()
    mock_catalog.return_value["tabs"] = [
        {
            "id": "ubicacion",
            "enabled": True,
            "text": {
                "table": "c_contexto",
                "field": "ubicacion",
                "key_column": "cve_mun",
            },
        }
    ]

    rows_by_ent = {
        "12": {"001": {"ubicacion": "Acapulco"}},
        "17": {"001": {"ubicacion": "Amacuzac"}},
    }

    def fake_load(cve_ent=None):
        from geography_context import services as svc

        ent = svc.resolve_contexto_ent(cve_ent)
        return rows_by_ent.get(ent, {})

    with patch("geography_context.services._load_bulk_rows", side_effect=fake_load):
        assert get_contexto_row("001", "12")["ubicacion"] == "Acapulco"
        assert get_contexto_row("001", "17")["ubicacion"] == "Amacuzac"
        assert get_contexto_row("001", "17") != get_contexto_row("001", "12")
