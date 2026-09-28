"""Instancia de petición: JWT admin vs cve_ent público."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from amigo.instance_session_middleware import (
    is_admin_instance_path,
    resolve_request_instance_key,
)


def test_admin_paths_are_jwt_only():
    assert is_admin_instance_path("/api/data-refresh/jobs")
    assert is_admin_instance_path("/api/visor/admin/layers")
    assert is_admin_instance_path("/api/admin/package/kit-status")
    assert not is_admin_instance_path("/api/visor/catalog")
    assert not is_admin_instance_path("/api/inv/bbox")
    assert not is_admin_instance_path("/api/analisis/capas")
    assert not is_admin_instance_path("/api/buscar")
    assert not is_admin_instance_path("/api/indicators/pob_total")


def test_public_request_uses_cve_ent_connection_key():
    request = MagicMock()
    request.url.path = "/api/visor/export"
    request.query_params.get.return_value = "17"
    request.headers.get.return_value = ""

    with patch(
        "amigo.instance_session_middleware.jwt_connection_key", return_value=None
    ):
        with patch(
            "amigo.instance_geo.connection_key_for_ent", return_value="amigo_17_mor"
        ) as ck:
            assert resolve_request_instance_key(request) == "amigo_17_mor"
            ck.assert_called()


def test_admin_request_ignores_query_cve_ent():
    request = MagicMock()
    request.url.path = "/api/data-refresh/jobs"
    request.query_params.get.return_value = "12"
    with patch(
        "amigo.instance_session_middleware.jwt_connection_key",
        return_value="amigo_17_mor",
    ):
        assert resolve_request_instance_key(request) == "amigo_17_mor"


def test_connection_key_for_ent_without_ent_uses_jwt_not_default():
    from amigo.instance_geo import connection_key_for_ent

    with patch("amigo.instance_geo.get_instance_key", return_value="amigo_17_mor"):
        with patch("amigo.territory_resolver.TerritoryResolver") as Resolver:
            assert connection_key_for_ent(None) == "amigo_17_mor"
            Resolver.assert_not_called()
