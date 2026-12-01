"""Smoke / unit tests Fase 0: config_io atómico + prune."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_save_json_atomic_creates_file_and_rolling_bak(tmp_path: Path):
    from config_io import save_json_atomic

    target = tmp_path / "catalog.json"
    r1 = save_json_atomic(target, {"version": 1, "a": 1})
    assert target.is_file()
    assert json.loads(target.read_text(encoding="utf-8"))["a"] == 1
    assert r1["ok"] is True
    assert r1["backup"] is None  # primera escritura sin archivo previo

    r2 = save_json_atomic(target, {"version": 1, "a": 2})
    assert json.loads(target.read_text(encoding="utf-8"))["a"] == 2
    rolling = tmp_path / "catalog.json.bak"
    assert rolling.is_file()
    assert json.loads(rolling.read_text(encoding="utf-8"))["a"] == 1
    assert r2["backup"] is not None
    assert Path(r2["backup"]).is_file()


def test_save_json_atomic_prunes_stamped_backups(tmp_path: Path, monkeypatch):
    from config_io import list_stamped_backups, save_json_atomic

    monkeypatch.setenv("CONFIG_JSON_BAK_KEEP", "3")
    target = tmp_path / "catalog.json"
    save_json_atomic(target, {"n": 0})
    for i in range(1, 8):
        save_json_atomic(target, {"n": i}, keep_backups=3)

    stamped = list_stamped_backups(target)
    assert len(stamped) <= 3
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["n"] == 7


def test_save_json_atomic_rejects_non_object(tmp_path: Path):
    from config_io import save_json_atomic

    with pytest.raises(ValueError):
        save_json_atomic(tmp_path / "x.json", [1, 2, 3])  # type: ignore[arg-type]


def test_validate_explorer_defaults_roundtrip():
    from explorer_catalog_validate import (
        DEFAULT_EXPLORER_CATALOG,
        validate_explorer_catalog,
    )

    out = validate_explorer_catalog(DEFAULT_EXPLORER_CATALOG)
    assert out["estado"]["line_color"].startswith("#")
    assert 0.5 <= out["municipios"]["line_width"] <= 12
    assert out["home_view"]["mode"] == "auto"


def test_validate_explorer_home_view():
    import pytest

    from explorer_catalog_validate import DEFAULT_EXPLORER_CATALOG, validate_explorer_catalog

    box = [-102.184351, 16.315953, -98.007276, 18.887847]
    out = validate_explorer_catalog(
        {**DEFAULT_EXPLORER_CATALOG, "home_view": {"mode": "fixed", "entidad": box, "entidad_cve": "12"}}
    )
    assert out["home_view"] == {"mode": "fixed", "entidad": box, "pais": None, "entidad_cve": "12"}
    empty = validate_explorer_catalog({**DEFAULT_EXPLORER_CATALOG, "home_view": {"mode": "fixed"}})
    assert empty["home_view"]["mode"] == "auto"
    with pytest.raises(ValueError, match="fuera de rango"):
        validate_explorer_catalog(
            {**DEFAULT_EXPLORER_CATALOG, "home_view": {"mode": "fixed", "pais": [10, 0, 5, 1]}}
        )
    with pytest.raises(ValueError, match="auto o fixed"):
        validate_explorer_catalog({**DEFAULT_EXPLORER_CATALOG, "home_view": {"mode": "bloqueado"}})


def test_cartography_health_payload_shape():
    """Smoke sin BD: el módulo health debe importar (puede fallar DB en runtime real)."""
    from cartography_engine import ENGINE_NAME, __version__

    assert ENGINE_NAME
    assert __version__


def test_load_json_and_list_backups(tmp_path: Path):
    from config_io import list_backups, load_json, save_json_atomic

    target = tmp_path / "catalog.json"
    save_json_atomic(target, {"v": 1})
    save_json_atomic(target, {"v": 2})
    assert load_json(target)["v"] == 2
    info = list_backups(target)
    assert info["rolling"] is not None
    assert info["stamped_count"] >= 1


def test_json_file_cache_invalidates_on_mtime(tmp_path: Path):
    from config_io import JsonFileCache, save_json_atomic

    target = tmp_path / "catalog.json"
    save_json_atomic(target, {"n": 1})
    cache = JsonFileCache(lambda: target)
    assert cache.load()["n"] == 1
    assert cache.load()["n"] == 1  # hit

    save_json_atomic(target, {"n": 2})
    # El mtime del kernel es grueso (ms); dos escrituras seguidas pueden empatar.
    st = target.stat()
    os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
    assert cache.load()["n"] == 2


def test_resolve_config_path_and_candidates(tmp_path: Path, monkeypatch):
    from config_io import catalog_candidate_paths, resolve_config_path

    fake = tmp_path / "via_env.json"
    fake.write_text('{"ok": true}', encoding="utf-8")
    monkeypatch.setenv("TEST_CATALOG_PATH", str(fake))
    paths = catalog_candidate_paths(
        "TEST_CATALOG_PATH",
        "theme",
        module_file=str(APP_API / "theme_catalog_loader.py"),
        levels_to_repo=1,
    )
    assert paths[0] == fake
    assert resolve_config_path(paths, label="test") == fake


def test_indicators_writer_module_exists():
    """No importar el writer aquí: tira de indicator_profiles → database → psycopg
    (no instalado en el host de pytest; sí en la imagen API)."""
    writer = APP_API / "indicators_catalog_writer.py"
    assert writer.is_file()
    text = writer.read_text(encoding="utf-8")
    assert "def save_indicators_catalog" in text
    assert "def validate_indicator_entry" in text
    assert "save_json_atomic" in text
