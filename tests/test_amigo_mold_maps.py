"""Unit tests P2/H4: mold_maps → indicadores.valor + flag DATA_REFRESH_AMIGO_WRITE."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))

EXPECTED_BASES = [
    "socio_poblacion",
    "socio_crecimiento",
    "socio_edad_mediana",
    "socio_nacimientos",
    "socio_defunciones",
    "socio_unidades_medicas",
    "socio_escolaridad",
    "socio_analfabetismo",
    "viv_participacion_vivh",
    "viv_servicios_vivh",
    "eco_poblacion_ocupada",
    "eco_caracteristicas_economicas",
    "eco_unidades_economicas",
    "eco_superficie_agricultura",
    "gov_inversion_publica",
    "gov_instituciones_admin_publica",
    "gov_habitantes_por_policia",
    "home_kpi_viviendas",
    "home_kpi_pobreza",
]


def test_mold_to_valor_has_home_kpi_bases():
    from amigo.mold_maps import MOLD_TO_VALOR

    assert sorted(MOLD_TO_VALOR.keys()) == sorted(EXPECTED_BASES)
    assert len(MOLD_TO_VALOR) == 19


def test_supported_refresh_templates_includes_nacional_variants():
    from amigo.mold_maps import supported_refresh_templates

    tids = supported_refresh_templates()
    # ≥38: 19 municipales + 19 nacionales; P5 puede sumar ids con core_indicator_key
    assert len(tids) >= 38
    for base in EXPECTED_BASES:
        assert base in tids
        assert f"{base}__nacional" in tids


@pytest.mark.parametrize("base", EXPECTED_BASES)
def test_mold_spec_municipal_and_nacional_inheritance(base: str):
    from amigo.mold_maps import mold_spec_for_template

    mun = mold_spec_for_template(base)
    assert mun is not None
    assert mun["scope"] == "municipal"
    assert mun.get("core_clave")
    assert mun.get("metrics")

    nat = mold_spec_for_template(f"{base}__nacional")
    assert nat is not None
    assert nat["scope"] == "nacional"
    assert nat["core_clave"] == mun["core_clave"]
    assert set(nat["metrics"].keys()) == set(mun["metrics"].keys())


def test_mold_spec_unknown_returns_none():
    from amigo.mold_maps import mold_spec_for_template

    assert mold_spec_for_template("") is None
    assert mold_spec_for_template("no_existe") is None
    assert mold_spec_for_template("fantasma__nacional") is None


def test_resolve_metric_aliases_nacimientos():
    from amigo.mold_maps import mold_spec_for_template, resolve_metric_clave

    spec = mold_spec_for_template("socio_nacimientos")
    assert resolve_metric_clave("por_naci_mun", spec) == ("por_naci_mun", "")
    assert resolve_metric_clave("por_naci_2024_redo", spec) == ("por_naci_mun", "")
    assert resolve_metric_clave("porc_naci_2024_redo", spec) == ("por_naci_mun", "")
    assert resolve_metric_clave("por_naci_2024", spec) == ("por_naci_mun", "")
    assert resolve_metric_clave("naci", spec) == ("naci", "")
    assert resolve_metric_clave("naci_24", spec) == ("naci", "")
    assert resolve_metric_clave("por_naci_ent", spec) == ("por_naci_ent", "")
    assert resolve_metric_clave("por_naci_24", spec) == ("por_naci_ent", "")


def test_resolve_metric_aliases_defunciones_and_escolaridad():
    from amigo.mold_maps import mold_spec_for_template, resolve_metric_clave

    defu = mold_spec_for_template("socio_defunciones")
    assert resolve_metric_clave("defu", defu) == ("defu", "")
    assert resolve_metric_clave("por_def_mun", defu) == ("por_def_mun", "")
    assert resolve_metric_clave("por_def_2024_redo", defu) == ("por_def_mun", "")
    assert resolve_metric_clave("porc_def_2024_redo", defu) == ("por_def_mun", "")
    assert resolve_metric_clave("defu_por", defu) == ("por_def_ent", "")
    assert resolve_metric_clave("por_def24", defu) == ("por_def_ent", "")
    assert resolve_metric_clave("por_def_ent", defu) == ("por_def_ent", "")

    esc = mold_spec_for_template("socio_escolaridad__nacional")
    assert esc["scope"] == "nacional"
    # Periodo vacío: writer usa periodo_override (año CPV latest).
    assert resolve_metric_clave("graproes", esc) == ("graproes", "")
    assert resolve_metric_clave("GRAPROES", esc) == ("graproes", "")


def test_escolaridad_core_clave():
    from amigo.mold_maps import mold_spec_for_template

    spec = mold_spec_for_template("socio_escolaridad")
    assert spec["core_clave"] == "grado_promedio_escolaridad"


def test_mold_spec_from_catalog_refresh_mold(monkeypatch: pytest.MonkeyPatch):
    """P5: sin mapa estático, usa refresh_mold del catálogo."""
    from amigo import mold_maps

    fake = {
        "indicators": [
            {
                "id": "piloto_p5_demo",
                "enabled": True,
                "core_indicator_key": "piloto_p5",
                "refresh_mold": {
                    "core_clave": "piloto_p5",
                    "metrics": {
                        "valor_demo": {"periodo": "2024", "metrica_clave": "valor_demo"},
                    },
                },
            }
        ]
    }
    monkeypatch.setattr(
        "indicators_catalog_loader.load_indicators_catalog_raw",
        lambda: fake,
    )
    # También parchea el import local dentro de _spec_from_catalog
    import indicators_catalog_loader as icl

    monkeypatch.setattr(icl, "load_indicators_catalog_raw", lambda: fake)
    # Sin CORE en unit test: fuerza fallo de _spec_from_core_clave
    monkeypatch.setattr(mold_maps, "_spec_from_core_clave", lambda *_a, **_k: None)

    assert "piloto_p5_demo" not in mold_maps.MOLD_TO_VALOR
    spec = mold_maps.mold_spec_for_template("piloto_p5_demo")
    assert spec is not None
    assert spec["scope"] == "municipal"
    assert spec["core_clave"] == "piloto_p5"
    assert "catalog" in str(spec.get("source") or "")
    assert mold_maps.resolve_metric_clave("valor_demo", spec) == ("valor_demo", "2024")

    nat = mold_maps.mold_spec_for_template("piloto_p5_demo__nacional")
    assert nat is not None
    assert nat["scope"] == "nacional"


def test_role_metric_keys_prefers_core_order(monkeypatch: pytest.MonkeyPatch):
    from amigo import mold_maps

    monkeypatch.setattr(
        mold_maps,
        "mold_spec_for_template",
        lambda *_a, **_k: {
            "core_clave": "participacion_viviendas",
            "metrics": {
                "part_x": {"periodo": "2020"},
                "cagr_a": {"periodo": "2010"},
                "cagr_b": {"periodo": "2020"},
            },
            "source": "core",
        },
    )

    class _FakeRepo:
        def get_indicator_metrics(self, _clave):
            return [
                {"metrica_clave": "cagr_a", "principal": False, "orden": 2},
                {"metrica_clave": "part_x", "principal": True, "orden": 1},
                {"metrica_clave": "cagr_b", "principal": False, "orden": 3},
            ]

    monkeypatch.setattr(
        "amigo.catalog_repository.CatalogRepository",
        lambda: _FakeRepo(),
    )
    keys = mold_maps.role_metric_keys(
        "viv_participacion_vivh",
        defaults=("part_por_vivh", "creci_viv_pp_prev", "creci_viv_prev_latest"),
        min_roles=3,
    )
    assert keys == ("part_x", "cagr_a", "cagr_b")


def test_role_metric_keys_fallback_defaults(monkeypatch: pytest.MonkeyPatch):
    from amigo import mold_maps

    monkeypatch.setattr(mold_maps, "mold_spec_for_template", lambda *_a, **_k: None)
    keys = mold_maps.role_metric_keys(
        "viv_participacion_vivh",
        defaults=("part_por_vivh", "creci_viv_pp_prev", "creci_viv_prev_latest"),
        min_roles=3,
    )
    assert keys == ("part_por_vivh", "creci_viv_pp_prev", "creci_viv_prev_latest")


@pytest.mark.parametrize(
    "flag,write_atlas,write_amigo",
    [
        ("off", True, False),
        ("dual", True, True),
        ("amigo_only", False, True),
        ("INVALID", True, False),  # settings normaliza a off
    ],
)
def test_data_refresh_amigo_write_modes(
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
    write_atlas: bool,
    write_amigo: bool,
):
    from amigo import settings as amigo_settings

    monkeypatch.setenv("DATA_REFRESH_AMIGO_WRITE", flag)
    amigo_settings.clear_amigo_settings_cache()
    try:
        mode = amigo_settings.get_amigo_settings().get("data_refresh_amigo_write")
        expected_mode = flag if flag in ("off", "dual", "amigo_only") else "off"
        assert mode == expected_mode
        assert (mode != "amigo_only") is write_atlas
        assert (mode in ("dual", "amigo_only")) is write_amigo
    finally:
        amigo_settings.clear_amigo_settings_cache()
