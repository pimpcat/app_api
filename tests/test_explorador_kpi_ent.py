"""KPIs del explorador se resuelven por cve_ent de la instancia, no por default 12."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_norm_ent_uses_request_not_default_guerrero():
    from amigo import explorador_slice as sl

    with patch("amigo.settings.get_amigo_settings", return_value={"default_ent": "12"}):
        assert sl._norm_ent("17") == "17"
        assert sl._norm_ent("7") == "07"


def test_norm_ent_fallback_only_when_missing():
    from amigo import explorador_slice as sl

    with patch("amigo.explorador_slice.get_amigo_settings", return_value={"default_ent": "17"}):
        assert sl._norm_ent(None) == "17"
        assert sl._norm_ent("") == "17"


def test_invalidate_cache_by_ent():
    from amigo import explorador_slice as sl

    sl._cache_by_ent.clear()
    sl._cache_set("17", {"status": "OK"})
    sl._cache_set("12", {"status": "OK"})
    sl.invalidate_explorador_amigo_caches("17")
    assert "17" not in sl._cache_by_ent
    assert "12" in sl._cache_by_ent
    sl.invalidate_explorador_amigo_caches()
    assert sl._cache_by_ent == {}


def test_cache_expires_and_never_stores_negatives(monkeypatch):
    from types import SimpleNamespace

    from amigo import explorador_slice as sl

    sl._cache_by_ent.clear()
    now = {"t": 1000.0}
    monkeypatch.setenv(sl._CACHE_TTL_ENV, "60")
    monkeypatch.setattr(sl, "time", SimpleNamespace(monotonic=lambda: now["t"]))

    sl._cache_set("20", {"status": "OK", "x": 1})
    assert sl._cache_get("20")["x"] == 1
    now["t"] += 61
    assert sl._cache_get("20") is None
    assert "20" not in sl._cache_by_ent

    # Un NO_INSTANCE no se guarda: la instancia nueva se ve de inmediato.
    sl._cache_set("21", {"status": "NO_INSTANCE"})
    assert "21" not in sl._cache_by_ent
    assert sl._cache_get("21") is None
    sl._cache_by_ent.clear()


def test_ttl_zero_disables_cache(monkeypatch):
    from amigo import explorador_slice as sl

    sl._cache_by_ent.clear()
    monkeypatch.setenv(sl._CACHE_TTL_ENV, "0")
    sl._cache_set("20", {"status": "OK"})
    assert sl._cache_by_ent == {}


def test_load_bundle_retries_after_no_instance(monkeypatch):
    from amigo import explorador_slice as sl
    from amigo.territory_resolver import TerritoryNotFoundError

    sl._cache_by_ent.clear()
    calls = {"n": 0}

    class _Ctx:
        connection_key = "amigo_20_oax"
        entidad = "Oaxaca"

    class _R:
        def resolve_strict(self, ent, mun):
            calls["n"] += 1
            if calls["n"] == 1:
                raise TerritoryNotFoundError("sin instancia")
            return _Ctx()

    monkeypatch.setattr(sl, "TerritoryResolver", _R)
    monkeypatch.setattr(sl, "_build_municipio_rows", lambda ent, connection_key=None: [])
    monkeypatch.setattr(
        sl,
        "_context_core",
        lambda ent: {"nom_ent": "Oaxaca", "municipio_count": 570, "cve_ent": ent},
    )

    assert sl._load_ent_bundle("20")["status"] == "NO_INSTANCE"
    # El negativo no quedó pegado: la segunda lectura ya ve la instancia.
    assert sl._load_ent_bundle("20")["status"] == "OK"
    sl._cache_by_ent.clear()
