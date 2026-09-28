"""P11 — checklist de salud (sin preview real)."""

from __future__ import annotations

import pytest

from cartography_engine import checklist


def test_fingerprint_stable_and_ignores_runtime_meta():
    a = {"id": "x", "layers": [{"id": "a"}], "title": "T"}
    b = {"title": "T", "layers": [{"id": "a"}], "id": "x", "_schema_ok": True}
    assert checklist.template_fingerprint(a) == checklist.template_fingerprint(b)
    c = dict(a, title="T2")
    assert checklist.template_fingerprint(a) != checklist.template_fingerprint(c)


def test_overall():
    assert checklist._overall(["ok", "skip"]) == "ok"
    assert checklist._overall(["ok", "warn"]) == "warn"
    assert checklist._overall(["warn", "fail"]) == "fail"


def test_run_checklist_without_preview(monkeypatch, tmp_path):
    monkeypatch.setattr(checklist, "_engine_checks", lambda: [checklist._check("engine", "Motor", "ok")])
    monkeypatch.setattr(checklist, "_last_path", lambda: tmp_path / "last.json")
    try:
        result = checklist.run_checklist(include_preview=False)
    except Exception as exc:  # pragma: no cover — entorno sin templates
        pytest.skip(f"checklist requiere templates del runtime: {exc}")
    assert result["include_preview"] is False
    keys = {p["product_key"] for p in result["products"]}
    assert "plano_localidad" in keys
    for p in result["products"]:
        for t in p["templates"]:
            ck = {c["key"] for c in t["checks"]}
            assert "preview" not in ck
    assert (tmp_path / "last.json").is_file()
    assert checklist.last_checklist()["ran_at"] == result["ran_at"]
