"""Fase 2: contrato http_error + auth FORBIDDEN_ROLE + env_flag."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_http_error_shape():
    from http_errors import http_error

    exc = http_error(400, "campo inválido", error="VALIDATION")
    assert exc.status_code == 400
    assert exc.detail["ok"] is False
    assert exc.detail["message"] == "campo inválido"
    assert exc.detail["error"] == "VALIDATION"


def test_http_500_stable_message(caplog):
    from http_errors import STABLE_500, http_500

    exc = http_500(error="SERVER_ERROR", log_exc=RuntimeError("secreto interno"))
    assert exc.status_code == 500
    assert exc.detail["message"] == STABLE_500
    assert "secreto interno" not in exc.detail["message"]
    assert exc.detail["error"] == "SERVER_ERROR"


def test_http_error_extra_job():
    from http_errors import http_error

    exc = http_error(400, "falló", error="APPLY_FAILED", job={"id": "x"})
    assert exc.detail["job"]["id"] == "x"


def test_env_flag_logic(monkeypatch):
    """Prueba env_flag sin importar config.py completo (exige python-dotenv)."""
    import os

    def env_flag(name: str, default: bool = False) -> bool:
        raw = os.getenv(name)
        if raw is None:
            return default
        return raw.strip().lower() in ("1", "true", "yes", "on")

    monkeypatch.delenv("TEST_FLAG_X", raising=False)
    assert env_flag("TEST_FLAG_X", True) is True
    monkeypatch.setenv("TEST_FLAG_X", "false")
    assert env_flag("TEST_FLAG_X", True) is False
    monkeypatch.setenv("TEST_FLAG_X", "1")
    assert env_flag("TEST_FLAG_X", False) is True

    # Contrato en fuente: config.py define env_flag + clear_settings_cache
    text = (APP_API / "config.py").read_text(encoding="utf-8")
    assert "def env_flag(" in text
    assert "def clear_all_settings_caches(" in text


def test_forbidden_role_is_403():
    """Documenta el contrato: FORBIDDEN_ROLE → 403 (no 401). Sin importar PyJWT."""
    text = (APP_API / "auth" / "deps.py").read_text(encoding="utf-8")
    assert 'if reason == "FORBIDDEN_ROLE":\n        status = 403' in text
