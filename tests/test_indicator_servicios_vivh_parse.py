"""Parser servicios vivh: OLAP CSV + ITER ZIP (sin BD)."""

from __future__ import annotations

import csv
import io
import sys
import zipfile
from pathlib import Path

APP_API = Path(__file__).resolve().parents[1]
if str(APP_API) not in sys.path:
    sys.path.insert(0, str(APP_API))


def test_parse_olap_service_csv_levels(tmp_path: Path):
    from inegi_watcher.indicator_servicios_vivh_adapt import (
        build_molde_rows,
        parse_olap_service_csv,
    )

    csv_text = "\n".join(
        [
            "A,B,C,D",
            ",Total,35156897,34805976",
            "01,Aguascalientes,100,90",
            "12,Guerrero,939989,920890",
            "12 001,Acapulco de Juárez,223481,219951",
            "12 002,Ahuacuotzingo,1000,965",
            ",Fila basura,,",
            "13,Hidalgo,50,40",
        ]
    )
    path = tmp_path / "energia.csv"
    path.write_text(csv_text, encoding="utf-8")

    data = parse_olap_service_csv(path, cve_ent="12")
    assert data["nacional"]["pct"] == 99.0
    assert data["estatal"]["pct"] == 98.0
    assert "001" in data["municipios"]
    assert data["municipios"]["001"]["pct"] == 98.4
    assert "002" in data["municipios"]
    assert "013" not in data["municipios"]

    rows = build_molde_rows(energia=data, agua=data, drenaje=data)
    assert any(r.get("nom_mun") == "Nacional" for r in rows)
    assert any(r.get("nom_mun") == "Estatal" for r in rows)
    assert any(r.get("cve_mun") == "001" for r in rows)


def _write_iter_zip(path: Path, rows: list[dict]) -> None:
    fieldnames = [
        "ENTIDAD",
        "NOM_ENT",
        "MUN",
        "NOM_MUN",
        "LOC",
        "NOM_LOC",
        "VIVPARH_CV",
        "VPH_C_ELEC",
        "VPH_AGUADV",
        "VPH_DRENAJ",
    ]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fieldnames)
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, "") for k in fieldnames})
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("conjunto_de_datos/iter_test.csv", buf.getvalue())


def test_extract_servicios_from_iter_zips(tmp_path: Path):
    from inegi_watcher.indicator_servicios_vivh_adapt import (
        build_molde_rows,
        extract_servicios_from_iter_zips,
    )

    nac = tmp_path / "iter_00.zip"
    ent = tmp_path / "iter_12.zip"
    _write_iter_zip(
        nac,
        [
            {
                "ENTIDAD": "00",
                "NOM_ENT": "Estados Unidos Mexicanos",
                "MUN": "000",
                "LOC": "0000",
                "NOM_LOC": "Total nacional",
                "VIVPARH_CV": "35156897",
                "VPH_C_ELEC": "34805976",
                "VPH_AGUADV": "33856000",
                "VPH_DRENAJ": "33570000",
            }
        ],
    )
    _write_iter_zip(
        ent,
        [
            {
                "ENTIDAD": "12",
                "NOM_ENT": "Guerrero",
                "MUN": "000",
                "LOC": "0000",
                "NOM_LOC": "Total de la entidad",
                "VIVPARH_CV": "939989",
                "VPH_C_ELEC": "920890",
                "VPH_AGUADV": "831768",
                "VPH_DRENAJ": "824631",
            },
            {
                "ENTIDAD": "12",
                "NOM_ENT": "Guerrero",
                "MUN": "001",
                "NOM_MUN": "Acapulco de Juárez",
                "LOC": "0000",
                "NOM_LOC": "Total del Municipio",
                "VIVPARH_CV": "223481",
                "VPH_C_ELEC": "219951",
                "VPH_AGUADV": "205341",
                "VPH_DRENAJ": "211608",
            },
            {
                "ENTIDAD": "12",
                "MUN": "001",
                "NOM_MUN": "Acapulco de Juárez",
                "LOC": "0001",
                "NOM_LOC": "Acapulco de Juárez",
                "VIVPARH_CV": "100",
                "VPH_C_ELEC": "90",
                "VPH_AGUADV": "80",
                "VPH_DRENAJ": "70",
            },
        ],
    )

    parsed = extract_servicios_from_iter_zips(
        iter_ent=ent, iter_nac=nac, cve_ent="12"
    )
    assert parsed["energia"]["nacional"]["pct"] == 99.0
    assert parsed["energia"]["estatal"]["pct"] == 98.0
    assert parsed["energia"]["municipios"]["001"]["pct"] == 98.4
    assert parsed["agua"]["municipios"]["001"]["pct"] == 91.9
    assert parsed["drenaje"]["municipios"]["001"]["pct"] == 94.7
    # Localidad LOC≠0000 no debe entrar
    assert len(parsed["energia"]["municipios"]) == 1

    rows = build_molde_rows(
        energia=parsed["energia"],
        agua=parsed["agua"],
        drenaje=parsed["drenaje"],
    )
    aca = next(r for r in rows if r.get("cve_mun") == "001")
    assert aca["por_redo_ener"] == 98.4
    assert aca["por_redo_agua"] == 91.9
    assert aca["por_redo_drenaje"] == 94.7
    nat = next(r for r in rows if r.get("nom_mun") == "Nacional")
    assert nat["por_redo_ener"] == 99.0
    est = next(r for r in rows if r.get("nom_mun") == "Estatal")
    assert est["por_redo_ener"] == 98.0
