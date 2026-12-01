"""Conexión geo por instancia (cve_ent → AMIGO-NN)."""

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


def test_connection_key_for_ent_from_territory_resolver(mock_settings):
    from amigo.instance_geo import connection_key_for_ent

    ctx = MagicMock()
    ctx.connection_key = "amigo_17_mor"
    with patch("amigo.territory_resolver.TerritoryResolver") as Resolver:
        Resolver.return_value.resolve_strict.return_value = ctx
        with patch("amigo.instance_geo.get_instance_key", return_value=""):
            assert connection_key_for_ent("17") == "amigo_17_mor"
        Resolver.return_value.resolve_strict.assert_called_with(cve_ent="17")


def test_connection_key_for_ent_without_ent_uses_jwt_not_default():
    from amigo.instance_geo import connection_key_for_ent

    with patch("amigo.instance_geo.get_instance_key", return_value="amigo_17_mor"):
        with patch("amigo.territory_resolver.TerritoryResolver") as Resolver:
            assert connection_key_for_ent(None) == "amigo_17_mor"
            Resolver.assert_not_called()


def test_core_db_ignores_instance_key():
    """AMIGO-00-CORE no sigue el DSN estatal aunque haya instance_key."""
    from amigo.session_instance import instance_scope
    from database import connect_core

    with instance_scope("amigo_17_mor"):
        with patch("amigo.connection_manager.ConnectionManager.dsn_for_key") as dsn_inst:
            with patch("amigo.connection_manager.ConnectionManager.core_dsn", return_value="postgresql://core"):
                with patch("database.psycopg.connect") as conn:
                    conn.return_value = MagicMock()
                    connect_core()
                    dsn_inst.assert_not_called()
                    assert conn.call_args.args[0] == "postgresql://core"


def test_load_bulk_rows_uses_instance_geo_db(mock_settings):
    from geography_context.services import get_contexto_all, invalidate_texto_cache

    invalidate_texto_cache()
    mock_catalog = {
        "defaults": {
            "ent_column": "ent",
            "ent_value": "17",
            "key_column": "cve_mun",
        },
        "tabs": [
            {
                "id": "ubicacion",
                "enabled": True,
                "text": {
                    "table": "c_contexto",
                    "field": "ubicacion",
                    "key_column": "cve_mun",
                },
            }
        ],
    }

    captured: dict[str, str] = {}

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql, params):
            captured["ent"] = params[0]

        def fetchall(self):
            return [{"_key": "007", "ubicacion": "Cuernavaca, centro-sur del estado."}]

    class FakeConn:
        def cursor(self):
            return FakeCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    with patch("geography_context.services.load_geography_catalog_raw", return_value=mock_catalog):
        with patch("geography_context.services.resolve_contexto_ent", return_value="17"):
            with patch(
                "geography_context.services.get_geo_db_for_ent"
            ) as geo_for_ent:
                geo_for_ent.return_value.__enter__.return_value = FakeConn()
                rows = get_contexto_all("17")
                geo_for_ent.assert_called()
                assert geo_for_ent.call_args[0][0] in ("17", None)
    assert captured.get("ent") == "17"
    assert rows["007"]["ubicacion"].startswith("Cuernavaca")
