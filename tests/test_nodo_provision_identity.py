"""Identidad de instancia derivada de (cve_ent, clave): sin nombres desalineados (revisión 3.3)."""

from __future__ import annotations

import pytest

from amigo import nodo_provision as np
from amigo.nodo_provision import ProvisionError, _validate_identity


def _body(**over):
    base = {
        "cve_ent": "22",
        "clave": "QUE",
        "database_name": "AMIGO-22-QUE",
        "connection_key": "amigo_22_que",
        "modo": "FEDERADA",
        "nombre": "Querétaro",
    }
    base.update(over)
    return base


def test_identity_derived_when_names_omitted():
    ident = _validate_identity({"cve_ent": "22", "clave": "QUE"})
    assert ident["database_name"] == "AMIGO-22-QUE"
    assert ident["connection_key"] == "amigo_22_que"


@pytest.mark.parametrize(
    "over, field",
    [
        ({"database_name": "AMIGO-17-MOR"}, "database_name"),
        ({"connection_key": "amigo_22_qro"}, "connection_key"),
        (
            {"database_name": "AMIGO-17-MOR", "connection_key": "amigo_22_qro"},
            "database_name",
        ),
    ],
)
def test_provision_identity_mismatch_rejected(over, field):
    with pytest.raises(ProvisionError) as exc:
        _validate_identity(_body(**over))
    assert exc.value.code == "IDENTITY_MISMATCH"
    assert field in exc.value.message


def test_provision_identity_keeps_format_errors():
    with pytest.raises(ProvisionError) as exc:
        _validate_identity(_body(database_name="malo"))
    assert exc.value.code == "INVALID_DB"
    with pytest.raises(ProvisionError) as exc:
        _validate_identity(_body(connection_key="malo"))
    assert exc.value.code == "INVALID_KEY"


def test_provision_identity_custom_clave_requires_flag():
    body = _body(
        clave="QRO", database_name="AMIGO-22-QRO", connection_key="amigo_22_qro"
    )
    with pytest.raises(ProvisionError) as exc:
        _validate_identity(body)
    assert exc.value.code == "IDENTITY_MISMATCH"
    assert "clave oficial: QUE" in exc.value.message
    ident = _validate_identity({**body, "allow_custom_clave": True})
    assert ident["clave"] == "QRO"
    # Un valor distinto de true no cuenta como autorización explícita.
    with pytest.raises(ProvisionError):
        _validate_identity({**body, "allow_custom_clave": "yes"})


def test_provision_identity_custom_clave_audited(monkeypatch):
    calls = []
    monkeypatch.setattr(np, "_audit", lambda *a: calls.append(a))
    custom = {"cve_ent": "22", "clave": "QRO", "allow_custom_clave": True}
    np._audit_custom_clave(7, _validate_identity(custom), custom)
    # Con la clave oficial no se audita nada.
    np._audit_custom_clave(7, _validate_identity(_body()), _body())
    assert len(calls) == 1
    assert calls[0][:3] == (7, "provision_custom_clave", "22")
    assert calls[0][4] == {"clave": "QRO", "clave_oficial": "QUE"}
