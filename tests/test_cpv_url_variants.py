"""Variantes de URL CPV de INEGI: infijo _m_ y respaldo EUM (multi-entidad)."""

from __future__ import annotations


def test_cpv_url_variants_expands_infix_and_eum():
    from inegi_watcher.cpv_abbr import cpv_url_variants

    u = "https://x/contenidos/programas/ccpv/2020/tabulados/cpv2020_b_oax_01_poblacion.xlsx"
    out = cpv_url_variants([u])
    assert out[0] == u
    assert "https://x/contenidos/programas/ccpv/2020/tabulados/cpv2020_b_m_oax_01_poblacion.xlsx" in out
    assert "https://x/contenidos/programas/ccpv/2020/tabulados/cpv2020_b_eum_01_poblacion.xlsx" in out
    # Sin duplicados y con el original primero.
    assert len(out) == len(set(out))
    # El EUM va después de la variante _m_.
    assert out.index("https://x/contenidos/programas/ccpv/2020/tabulados/cpv2020_b_m_oax_01_poblacion.xlsx") < out.index(
        "https://x/contenidos/programas/ccpv/2020/tabulados/cpv2020_b_eum_01_poblacion.xlsx"
    )


def test_cpv_url_variants_from_m_url_drops_infix_for_eum():
    from inegi_watcher.cpv_abbr import cpv_url_variants

    u = "https://x/tabulados/cpv2020_b_m_oax_16_vivienda.xlsx"
    out = cpv_url_variants([u])
    assert out == [u, "https://x/tabulados/cpv2020_b_eum_16_vivienda.xlsx"]


def test_cpv_url_variants_does_not_invent_m_eum():
    from inegi_watcher.cpv_abbr import cpv_url_variants

    u = "https://x/tabulados/cpv2020_b_eum_01_poblacion.xlsx"
    assert cpv_url_variants([u]) == [u]


def test_cpv_url_variants_ignores_2010_pattern():
    from inegi_watcher.cpv_abbr import cpv_url_variants

    u = "https://x/Basico/01_02B_MUNICIPAL_20.xls"
    assert cpv_url_variants([u]) == [u]


def test_cpv_url_variants_adds_d_infix_for_2000():
    from inegi_watcher.cpv_abbr import cpv_url_variants

    u = "https://x/tabulados/CPyV2000_Oax_Poblacion.xlsx"
    out = cpv_url_variants([u])
    assert out[0] == u
    assert "https://x/tabulados/CPyV2000_Oax_D_Poblacion.xlsx" in out
    # Ya con _D_ no se duplica ni se inventan otras variantes.
    u2 = "https://x/tabulados/CPyV2000_Oax_D_Poblacion.xlsx"
    assert cpv_url_variants([u2]) == [u2]


def test_cpv_url_variants_dedupes_multiple_base_urls():
    from inegi_watcher.cpv_abbr import cpv_url_variants

    a = "https://x/cpv2020_b_oax_01_poblacion.xlsx"
    b = "https://x/cpv2020_b_Oax_01_poblacion.xlsx"
    out = cpv_url_variants([a, b, a])
    assert out[:2] == [a, b]
    assert len(out) == len(set(out))
