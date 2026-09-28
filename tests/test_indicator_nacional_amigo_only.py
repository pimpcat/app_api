"""Refresh nacional no debe exigir atlas.tab_nacional en amigo_only."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_resolve_nat_key_cols_amigo_only_defaults():
    from data_refresh import indicator_nacional as nat

    with patch(
        "amigo.settings.get_amigo_settings",
        return_value={"data_refresh_amigo_write": "amigo_only"},
    ):
        assert nat.resolve_nat_key_cols() == ("ent", "nom_ent")


def test_prod_special_noms_nat_amigo_only_no_atlas_query():
    from data_refresh import indicator_nacional as nat

    def boom(*_a, **_k):
        raise AssertionError("no debe consultar atlas.tab_nacional")

    with patch.object(nat, "_refresh_skips_atlas", return_value=True), patch.object(
        nat, "get_db", side_effect=boom
    ), patch.object(nat, "get_legacy_atlas_db", side_effect=boom):
        assert nat.prod_special_noms_nat("nom_ent") == {
            "nacional": True,
            "estatal": True,
        }


def test_build_report_nacional_amigo_only_without_tab_nacional():
    from data_refresh import indicator_nacional as nat

    def boom(*_a, **_k):
        raise AssertionError("no debe consultar atlas.tab_nacional")

    template = {
        "id": "eco_poblacion_ocupada__nacional",
        "label": "Población ocupada",
    }
    mapped = [
        {
            "key": "pea_ocup",
            "column": "pea_ocup",
            "resolved_column": "pea_ocup",
            "csv_header": "pea_ocup",
            "label": "PEA ocupada",
            "type": "integer",
            "in_database": True,
        }
    ]
    rows = [
        {"ent": "17", "nom_ent": "Morelos", "pea_ocup": "800000"},
        {"ent": "12", "nom_ent": "Guerrero", "pea_ocup": "900000"},
        {"ent": "", "nom_ent": "Nacional", "pea_ocup": "50000000"},
    ]
    headers = ["ent", "nom_ent", "pea_ocup"]

    with patch.object(nat, "_refresh_skips_atlas", return_value=True), patch.object(
        nat, "prod_entity_ents", return_value=[f"{i:02d}" for i in range(1, 33)]
    ), patch.object(nat, "get_db", side_effect=boom), patch.object(
        nat, "get_legacy_atlas_db", side_effect=boom
    ), patch(
        "amigo.mold_fill.load_nacional_mold_values",
        return_value={"source": "amigo", "by_ent": {}},
    ):
        report = nat.build_report_nacional(
            template=template,
            headers=headers,
            rows=rows,
            mapped_metrics=mapped,
            ent_col="ent",
            nom_col="nom_ent",
            col_ent_db="ent",
            col_nom_db="nom_ent",
            cve_ent="17",
        )

    assert report["validation"]["level"] in ("ok", "warn")
    assert report["entities_matched"] == 2
    assert report["special_rows_csv"]["nacional"] is True
