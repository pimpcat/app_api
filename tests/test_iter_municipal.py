"""ITER como respaldo de población municipal (cadena de proveedores, opción 1)."""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path


def _iter_zip(tmp_path, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["entidad", "nom_ent", "mun", "nom_mun", "loc", "nom_loc", "pobtot"])
    for r in rows:
        w.writerow(r)
    zp = tmp_path / "cgpv2000_iter_20_csv.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("iter_20.csv", buf.getvalue().encode("cp1252"))
    return zp


def test_extract_municipal_poblacion_iter(tmp_path):
    from inegi_watcher.iter_municipal import extract_municipal_poblacion_iter

    zp = _iter_zip(
        tmp_path,
        [
            ["20", "Oaxaca", "1", "Abejones", "0", "TOTAL MUNICIPAL", "841"],
            ["20", "Oaxaca", "1", "Abejones", "1", "Otra localidad", "100"],
            ["20", "Oaxaca", "2", "Acatlán", "0", "TOTAL MUNICIPAL", "45167"],
            ["12", "Guerrero", "1", "Acapulco", "0", "TOTAL MUNICIPAL", "999"],
        ],
    )
    data = extract_municipal_poblacion_iter(zp, {"cve_ent": "20"})
    assert set(data) == {"001", "002"}
    assert data["001"]["pob_tot"] == 841
    assert data["002"]["pob_tot"] == 45167


def test_iter_url_2000(monkeypatch):
    from inegi_watcher import iter_municipal as im

    monkeypatch.setattr(
        im, "require_territory", lambda p: {"cve_ent": "20", "slug": "oaxaca"}
    )
    assert im.iter_csv_url({}, 2000) == (
        "https://www.inegi.org.mx/contenidos/programas/ccpv/2000/datosabiertos/"
        "cgpv2000_iter_20_csv.zip"
    )


def test_extract_for_year_falls_back_to_iter(monkeypatch):
    from inegi_watcher import indicator_crecimiento_adapt as ca

    def _boom(*a, **k):
        raise ValueError("HEADER_NOT_FOUND")

    monkeypatch.setattr(ca, "extract_municipal_poblacion", _boom)
    monkeypatch.setattr(
        "inegi_watcher.iter_municipal.municipal_population_from_iter",
        lambda y, prof, force=False: {
            "001": {"cve_mun": "001", "nom_mun": "A", "pob_tot": 10, "cve_ent": None}
        },
    )
    prof = {"cve_ent": "20", "municipal_pop_providers": ["cpv_tabulado", "iter_csv"]}
    data = ca._extract_for_year(None, prof, 2000)
    assert data["001"]["pob_tot"] == 10


def test_extract_for_year_prefers_tabulado(monkeypatch, tmp_path):
    from inegi_watcher import indicator_crecimiento_adapt as ca

    src = tmp_path / "cpv2020_poblacion_20.xlsx"
    src.write_text("x", encoding="utf-8")
    calls = []
    monkeypatch.setattr(
        ca,
        "extract_municipal_poblacion",
        lambda p, prof: calls.append("cpv")
        or {"001": {"cve_mun": "001", "pob_tot": 5, "cve_ent": "20"}},
    )
    monkeypatch.setattr(
        "inegi_watcher.iter_municipal.municipal_population_from_iter",
        lambda *a, **k: calls.append("iter") or {},
    )
    prof = {"cve_ent": "20", "municipal_pop_providers": ["cpv_tabulado", "iter_csv"]}
    ca._extract_for_year(src, prof, 2020)
    assert calls == ["cpv"]


def test_extract_for_year_raises_when_all_providers_fail(monkeypatch):
    import pytest

    from inegi_watcher import indicator_crecimiento_adapt as ca

    monkeypatch.setattr(
        ca, "extract_municipal_poblacion", lambda *a, **k: (_ for _ in ()).throw(ValueError("CPV malo"))
    )
    monkeypatch.setattr(
        "inegi_watcher.iter_municipal.municipal_population_from_iter",
        lambda *a, **k: (_ for _ in ()).throw(ValueError("ITER malo")),
    )
    prof = {"cve_ent": "20", "municipal_pop_providers": ["cpv_tabulado", "iter_csv"]}
    with pytest.raises(ValueError, match="ITER malo"):
        ca._extract_for_year(None, prof, 2000)
