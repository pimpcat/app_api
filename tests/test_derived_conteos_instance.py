"""Recálculo municipio_conteos por instancia (sin default 12)."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_rewrite_conteos_merges_denue_without_loc():
    from data_refresh.derived_refresh import _rewrite_conteos

    cur = MagicMock()
    n = _rewrite_conteos(
        cur,
        cve_ent="17",
        loc_map={},
        den_map={"001": 10, "029": 99},
    )
    assert n == 2
    cur.execute.assert_called()
    assert cur.executemany.called
    rows = cur.executemany.call_args[0][1]
    assert ("17", "001", 0, 10) in rows
    assert ("17", "029", 0, 99) in rows


def test_rewrite_conteos_rejects_empty_ent():
    from data_refresh.derived_refresh import _rewrite_conteos
    import pytest

    with pytest.raises(ValueError, match="CVE_ENT_REQUIRED"):
        _rewrite_conteos(MagicMock(), cve_ent="", loc_map={}, den_map={"001": 1})


def test_connection_key_for_ent_prefers_matching_jwt():
    from amigo.instance_geo import connection_key_for_ent

    with patch("amigo.instance_geo.get_instance_key", return_value="amigo_17_mor"):
        with patch("amigo.territory_resolver.TerritoryResolver") as Resolver:
            assert connection_key_for_ent("17") == "amigo_17_mor"
            Resolver.assert_not_called()
