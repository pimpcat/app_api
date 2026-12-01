"""Indicators Studio (pulido pre-16/10): validación gráfica/perfil, resumen de datos,
versiones del catálogo y vista previa de borrador.

Requiere psycopg (imagen API): ``docker compose exec api_backend python -m pytest
tests/test_indicators_studio_polish.py -q``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))

pytest.importorskip("psycopg")


def _entry(template: str = "horizontal_bars", profile: str = "ranking_municipal", **extra):
    ind = {
        "id": "prueba_polish",
        "label": "Prueba",
        "group_id": "socio",
        "fields": [
            {"key": "pob_2020", "column": "pob_2020", "label": "Población 2020", "type": "integer"}
        ],
        "presentation": {
            "template": template,
            "sort_by": "pob_2020",
            "bar_metrics": ["pob_2020"],
            "chart_metrics": ["pob_2020"],
        },
        "api": {"response_profile": profile},
    }
    ind.update(extra)
    return ind


def _groups():
    return [{"id": "socio", "label": "Sociodemográfico"}]


# --- Validación gráfica / perfil de datos ---


def test_template_profile_compatible_ok():
    from indicators_catalog_writer import _validate_template_profile

    _validate_template_profile("x", "horizontal_bars", "ranking_municipal")
    _validate_template_profile("x", "multi_column_table", "ranking_entity_only")
    _validate_template_profile("x", "vertical_bars", "national_state_municipio")


def test_template_profile_incompatible_raises():
    from indicators_catalog_writer import _validate_template_profile

    with pytest.raises(ValueError) as exc:
        _validate_template_profile("x", "vertical_bars", "ranking_municipal")
    assert "no admite" in str(exc.value)


def test_template_profile_unknown_template_is_ignored():
    from indicators_catalog_writer import _validate_template_profile

    _validate_template_profile("x", "plantilla_que_no_existe", "ranking_municipal")


def test_validate_entry_rejects_incompatible_combo():
    from indicators_catalog_writer import validate_indicator_entry

    with pytest.raises(ValueError):
        validate_indicator_entry(
            _entry(template="entity_bars_municipal_table", profile="ranking_municipal"),
            _groups(),
        )


def test_current_catalog_combos_are_all_valid():
    """Ningún indicador ya publicado debe quedar bloqueado por la nueva validación."""
    from indicators_catalog_loader import load_indicators_catalog_raw
    from indicators_catalog_writer import _validate_template_profile

    catalog = load_indicators_catalog_raw()
    for ind in catalog.get("indicators") or []:
        tpl = (ind.get("presentation") or {}).get("template")
        prof = (ind.get("api") or {}).get("response_profile")
        if tpl and prof:
            _validate_template_profile(ind.get("id", "?"), tpl, prof)


# --- Resumen de datos del payload ---


def test_payload_data_summary_counts_numbers():
    from indicators_admin_service import payload_data_summary

    s = payload_data_summary(
        {
            "top5": [{"nom_mun": "A", "v": 10}, {"nom_mun": "B", "v": 5.5}],
            "bottom5": [{"nom_mun": "C", "v": None}],
            "nacional": {"v": 1, "w": 2},
            "ok": True,
        }
    )
    assert s == {"rows": 3, "values": 4, "has_data": True}


def test_payload_data_summary_empty_and_booleans():
    from indicators_admin_service import payload_data_summary

    s = payload_data_summary({"top5": [{"highlight": True, "nom_mun": "A"}], "estatal": None})
    assert s["has_data"] is False
    assert s["values"] == 0


# --- Versiones del catálogo ---


@pytest.fixture()
def tmp_catalog(tmp_path, monkeypatch):
    import indicators_admin_service as ias
    from config_io import save_json_atomic

    path = tmp_path / "catalog.json"
    current = {"version": 1, "groups": _groups(), "indicators": [{"id": "a"}, {"id": "b"}]}
    path.write_text(json.dumps(current), encoding="utf-8")
    old = {"version": 1, "groups": _groups(), "indicators": [{"id": "a"}, {"id": "c"}]}
    (tmp_path / "catalog.json.bak.20260101T120000Z").write_text(json.dumps(old), encoding="utf-8")
    (tmp_path / "catalog.json.bak.20260102T120000Z").write_text("{roto", encoding="utf-8")

    monkeypatch.setattr(ias, "indicators_catalog_path", lambda: str(path))
    monkeypatch.setattr(
        ias, "load_indicators_catalog_raw", lambda: json.loads(path.read_text(encoding="utf-8"))
    )
    monkeypatch.setattr(ias, "save_indicators_catalog", lambda data: save_json_atomic(path, data))
    audits = []
    monkeypatch.setattr(ias, "record_audit", lambda *a, **k: audits.append(a))
    return path, audits


def test_list_catalog_versions_newest_first_with_diff(tmp_catalog):
    import indicators_admin_service as ias

    out = ias.list_catalog_versions()
    assert out["ok"] is True
    names = [v["name"] for v in out["versions"]]
    assert names[0].endswith("20260102T120000Z")
    broken, good = out["versions"][0], out["versions"][1]
    assert broken["valid"] is False
    assert good["valid"] is True
    assert good["indicators_count"] == 2
    assert good["added"] == ["c"]
    assert good["removed"] == ["b"]
    assert good["created_at"].startswith("2026-01-01T12:00:00")


def test_restore_catalog_version_backs_up_current_and_audits(tmp_catalog):
    import indicators_admin_service as ias

    path, audits = tmp_catalog
    ias.restore_catalog_version("catalog.json.bak.20260101T120000Z", user_id=7)
    ids = [i["id"] for i in json.loads(path.read_text(encoding="utf-8"))["indicators"]]
    assert ids == ["a", "c"]
    assert len(audits) == 1 and audits[0][1] == "restore_catalog"
    assert audits[0][4]["restored_from_at"] == "01/01/2026 12:00 UTC"
    # La versión que estaba publicada quedó respaldada.
    backups = [json.loads(p.read_text(encoding="utf-8")) for p in path.parent.glob("catalog.json.bak.*T*Z")
               if p.read_text(encoding="utf-8").startswith("{\"")]
    assert any([i["id"] for i in b.get("indicators", [])] == ["a", "b"] for b in backups)


def test_restore_rejects_unknown_or_path_names(tmp_catalog):
    import indicators_admin_service as ias

    for bad in ("", "../catalog.json", "catalog.json", "catalog.json.bak.20990101T000000Z"):
        with pytest.raises(ValueError):
            ias.restore_catalog_version(bad, user_id=1)


# --- Edición de metadatos desde el panel del Atlas ---


@pytest.fixture()
def meta_catalog(tmp_catalog):
    path, audits = tmp_catalog
    entry = _entry(metadata={"enabled": True, "title": "Ficha", "show": {"fecha_final": False}})
    entry["presentation"]["footer"] = "Fuente: INEGI"
    path.write_text(
        json.dumps({"version": 1, "groups": _groups(), "indicators": [entry]}), encoding="utf-8"
    )
    return path, audits


def test_update_metadata_only_touches_metadata(meta_catalog):
    import indicators_admin_service as ias

    path, audits = meta_catalog
    ias.update_indicator_metadata(
        "prueba_polish",
        {
            "periodicidad": "  Decenal ",
            "fuente": "INEGI 2020",
            "notas": [{"periodo": "2020", "texto": "Censo"}, {"periodo": "x", "texto": "  "}],
            "ajeno": "ignorado",
        },
        user_id=3,
    )
    ind = json.loads(path.read_text(encoding="utf-8"))["indicators"][0]
    md = ind["metadata"]
    assert md["periodicidad"] == "Decenal"
    assert md["fuente"] == "INEGI 2020"
    assert md["notas"] == [{"periodo": "2020", "texto": "Censo"}]
    assert "ajeno" not in md
    assert md["title"] == "Ficha" and md["show"] == {"fecha_final": False}
    assert ind["presentation"]["footer"] == "Fuente: INEGI"
    assert ind["presentation"]["template"] == "horizontal_bars"
    assert len(audits) == 1 and audits[0][1] == "update_metadata"


def test_update_metadata_rejects_bad_input(meta_catalog):
    import indicators_admin_service as ias

    with pytest.raises(LookupError):
        ias.update_indicator_metadata("no_existe", {"fuente": "x"})
    with pytest.raises(ValueError):
        ias.update_indicator_metadata("prueba_polish", {"fuente": 123})
    with pytest.raises(ValueError):
        ias.update_indicator_metadata("prueba_polish", {"fuente": "x" * 5000})
    with pytest.raises(ValueError):
        ias.update_indicator_metadata("prueba_polish", {"notas": "no es lista"})


# --- Vista previa de borrador ---


def test_preview_draft_rejects_invalid_entry():
    from indicators_admin_service import preview_draft_indicator

    with pytest.raises(ValueError):
        preview_draft_indicator({"id": "sin_label"})
    with pytest.raises(ValueError):
        preview_draft_indicator(_entry(template="vertical_bars", profile="ranking_municipal"))
