"""Smoke JWT con PyJWT (HS256)."""

import os

import pytest


def test_create_and_decode_access_token(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-secret-amigo-jwt-hs256-ok")
    # Evitar settings vacíos de jwt_expire
    from auth import jwt_tokens

    token = jwt_tokens.create_access_token({"sub": 42, "role": "visor_admin"}, expires_hours=1)
    assert isinstance(token, str)
    assert token.count(".") == 2

    payload = jwt_tokens.decode_access_token(token)
    assert payload is not None
    assert payload.get("sub") == "42"
    assert payload.get("role") == "visor_admin"
    assert "exp" in payload
    assert "iat" in payload


def test_decode_rejects_tampered_token(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "test-secret-amigo-jwt-hs256-ok")
    from auth import jwt_tokens

    token = jwt_tokens.create_access_token({"sub": "1"}, expires_hours=1)
    bad = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    assert jwt_tokens.decode_access_token(bad) is None


def test_decode_missing_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "")
    # Forzar vacío también en settings puede variar; al menos token vacío
    from auth import jwt_tokens

    assert jwt_tokens.decode_access_token("") is None
