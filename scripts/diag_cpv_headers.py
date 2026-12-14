"""Diagnóstico de tabulados CPV descargados: hojas, primeras filas y por qué año falla el adaptador.

Uso (dentro del contenedor API, vía DIAGNOSTICO_CPV.bat):
    python /app/scripts/diag_cpv_headers.py --instance-key amigo_20_oax --cve-ent 20 \
        --source indicadores_crecimiento --years 2000,2010,2020

Solo lee: no descarga, no escribe en la BD.
"""

from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path

# Ejecutado como script: /app debe estar en sys.path para importar inegi_watcher.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_MAX_CELL = 48


def _trim(row) -> list:
    out = []
    for c in row or []:
        if c is None:
            out.append(None)
            continue
        s = " ".join(str(c).split())
        out.append(s[:_MAX_CELL] + ("…" if len(s) > _MAX_CELL else ""))
    return out


def _xlsx_sheets(path: Path, max_rows: int) -> dict:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    return {
        ws.title: [_trim(r) for r in ws.iter_rows(max_row=max_rows, values_only=True)]
        for ws in wb.worksheets
    }


def _xls_sheets(path: Path, max_rows: int) -> dict:
    import xlrd

    book = xlrd.open_workbook(str(path))
    out = {}
    for sh in book.sheets():
        out[sh.name] = [_trim(sh.row_values(i)) for i in range(min(max_rows, sh.nrows))]
    return out


def _read_sheets(path: Path, max_rows: int) -> dict:
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        return _xlsx_sheets(path, max_rows)
    return _xls_sheets(path, max_rows)


def _find_files(root: Path, years: list[int]) -> dict:
    """cpv{year}_poblacion_* en cualquier subcarpeta del staging de la instancia."""
    out = {}
    for y in years:
        prefix = f"cpv{y}_poblacion"
        hits = sorted(
            p
            for p in root.rglob("*")
            if p.is_file()
            and p.suffix.lower() in (".xlsx", ".xlsm", ".xls")
            and p.name.lower().startswith(prefix)
        )
        if hits:
            out[y] = hits[0]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--instance-key", default="")
    ap.add_argument("--source", default="indicadores_crecimiento")
    ap.add_argument("--cve-ent", default="")
    ap.add_argument("--years", default="2000,2010,2020")
    ap.add_argument("--max-rows", type=int, default=10)
    args = ap.parse_args(argv)

    from amigo.session_instance import instance_scope
    from inegi_watcher.context import source_context
    from inegi_watcher.download import staging_root
    from inegi_watcher.profile import load_profile

    years = [int(y) for y in str(args.years).split(",") if y.strip().isdigit()]

    with instance_scope(args.instance_key or None), source_context(args.source):
        profile = load_profile()
        if args.cve_ent:
            profile["cve_ent"] = str(args.cve_ent).zfill(2)[-2:]
        root = staging_root()
        print(f"instance={args.instance_key or 'impl'} source={args.source}")
        print(f"staging={root}")
        print(f"cve_ent={profile.get('cve_ent')} slug={profile.get('slug')}")
        files = _find_files(root, years)
        if not files:
            print("No se encontraron tabulados de población en staging.")
            return 1
        for y, path in files.items():
            print()
            print("=" * 72)
            print(f"AÑO {y}: {path}")
            try:
                sheets = _read_sheets(path, args.max_rows)
            except Exception as exc:  # noqa: BLE001
                print(f"  no se pudo abrir: {exc}")
                continue
            for name, rows in sheets.items():
                print(f"  hoja {name!r} (primeras {len(rows)} filas)")
                for i, row in enumerate(rows, 1):
                    print(f"    {i:2d}: {row}")
            try:
                from inegi_watcher.indicator_poblacion_adapt import (
                    extract_municipal_poblacion,
                )

                parsed = extract_municipal_poblacion(path, profile)
                print(f"  adapt OK: {len(parsed)} municipios")
            except Exception as exc:  # noqa: BLE001
                print(f"  adapt ERROR: {exc}")
                traceback.print_exc(limit=3)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
