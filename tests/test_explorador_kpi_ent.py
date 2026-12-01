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

    sl._cache_by_ent["17"] = {"status": "OK"}
    sl._cache_by_ent["12"] = {"status": "OK"}
    sl.invalidate_explorador_amigo_caches("17")
    assert "17" not in sl._cache_by_ent
    assert "12" in sl._cache_by_ent
    sl.invalidate_explorador_amigo_caches()
    assert sl._cache_by_ent == {}
