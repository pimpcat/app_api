"""Verificador de enlaces CPV por entidad (sondeo sin descarga)."""

from __future__ import annotations


def test_candidates_cover_variants():
    from inegi_watcher.cpv_links import url_candidates

    cands = url_candidates("20", lambda c, a: f"https://x/cpv2020_b_{a}_01.xlsx")
    assert "https://x/cpv2020_b_oax_01.xlsx" in cands
    assert "https://x/cpv2020_b_Oax_01.xlsx" in cands
    assert "https://x/cpv2020_b_m_oax_01.xlsx" in cands
    assert "https://x/cpv2020_b_eum_01.xlsx" in cands
    assert len(cands) == len(set(cands))


def test_verify_finds_first_existing(monkeypatch):
    from inegi_watcher import cpv_links as cl

    monkeypatch.setattr(
        cl,
        "FILE_SPECS",
        (("2020", "01_poblacion", "xlsx", lambda c, a: f"https://x/cpv2020_b_{a}_01.xlsx"),),
    )
    out = cl.verify(
        ["20"],
        exists=lambda u, k: u.endswith("_m_oax_01.xlsx"),
        delay=0,
        sleep=lambda s: None,
    )
    assert out["rows"][0]["url"].endswith("_m_oax_01.xlsx")
    assert out["missing"] == {}


def test_verify_reports_missing(monkeypatch):
    from inegi_watcher import cpv_links as cl

    monkeypatch.setattr(
        cl,
        "FILE_SPECS",
        (("2020", "01_poblacion", "xlsx", lambda c, a: f"https://x/cpv2020_b_{a}_01.xlsx"),),
    )
    out = cl.verify(["15"], exists=lambda u, k: False, delay=0, sleep=lambda s: None)
    assert out["rows"][0]["url"] is None
    assert out["missing"] == {"2020/01_poblacion": ["15"]}


def test_magic_rejects_soft_404_html():
    from inegi_watcher.cpv_links import _magic_ok

    html = b"<!doctype html><html>"
    assert _magic_ok("xlsx", html) is False
    assert _magic_ok("xls", html) is False
    assert _magic_ok("zip", html) is False
    assert _magic_ok("xlsx", b"PK\x03\x04resto") is True
    assert _magic_ok("zip", b"PK\x03\x04resto") is True
    assert _magic_ok("xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1resto") is True
    assert _magic_ok("xls", b"PK\x03\x04") is False
