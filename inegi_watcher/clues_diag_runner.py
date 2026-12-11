# -*- coding: utf-8 -*-
"""Diagnóstico one-shot origen XLSX vs SHP empaquetado. Se ejecuta al importarse."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

OUT = Path("/data/inegi_watcher/clues_compare_out.json")
OUT_TXT = Path("/data/inegi_watcher/_compare_out.txt")
OUT_TXT_HOST = Path(r"C:\Stack_Martin\docs\test clues\_compare_out.txt")
FLAG = Path("/data/inegi_watcher/clues_compare_ran.flag")

ORIGEN_CANDIDATES = [
    Path("/data/inegi_watcher/clues/staging/clues/12_guerrero/ESTABLECIMIENTO_SALUD_202610.xlsx"),
    Path(r"C:\Stack_Martin\docs\test clues\origenclues.xlsx"),
    Path("/stack/docs/test clues/origenclues.xlsx"),
]
EMPAQ_XLSX_CANDIDATES = [
    Path(r"C:\Stack_Martin\docs\test clues\empaquetado_shp.xlsx"),
    Path("/stack/docs/test clues/empaquetado_shp.xlsx"),
    Path("/data/inegi_watcher/empaquetado_shp.xlsx"),
]
PKG_ZIP = Path(
    "/data/inegi_watcher/clues/staging/packages/"
    "clues-202610-12-cff02d2e797ff31e/c_clues.zip"
)

FOCUS = [
    "clues",
    "ent",
    "mun",
    "loc",
    "nom_insti",
    "nom_comer",
    "cve_ent",
    "cve_mun",
    "cve_loc",
    "estruni",
    "ultmov",
]


def _empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "") or v == ""


def _pad(val: Any, width: int) -> str:
    import re

    s = re.sub(r"\D", "", str(val or ""))
    if not s:
        return ""
    return s.zfill(width)[-width:]


def _read_xlsx(path: Path):
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    it = ws.iter_rows(values_only=True)
    headers = list(next(it))
    rows = [list(r) for r in it]
    wb.close()
    return headers, rows


def _shp_to_xlsx_via_ogr(zip_path: Path, dest_xlsx: Path) -> Path:
    dest_xlsx.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="clues_diag_") as tmp:
        tmp_p = Path(tmp)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(tmp_p)
        shp = next(tmp_p.rglob("*.shp"))
        csv_path = tmp_p / "attrs.csv"
        cmd = [
            "ogr2ogr",
            "-f",
            "CSV",
            "-lco",
            "GEOMETRY=AS_WKT",
            str(csv_path),
            str(shp),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0 or not csv_path.is_file():
            raise RuntimeError(
                f"ogr2ogr CSV failed: {(proc.stderr or proc.stdout)[:500]}"
            )
        # CSV → xlsx with openpyxl for uniform reader
        import csv

        from openpyxl import Workbook

        wb = Workbook(write_only=True)
        ws = wb.create_sheet("Sheet1")
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            for row in reader:
                ws.append(row)
        if "Sheet" in wb.sheetnames:
            del wb["Sheet"]
        wb.save(dest_xlsx)
    return dest_xlsx


def run() -> Dict[str, Any]:
    from inegi_watcher.clues_adapt import (
        TABLE_ATTR_COLUMNS,
        _build_header_map,
        _norm_header,
        _resolve_db_column,
        xlsx_to_features,
    )

    report: Dict[str, Any] = {"ok": False, "note": "clues_diag_runner"}

    origen = next((p for p in ORIGEN_CANDIDATES if p.is_file()), None)
    empaq = next((p for p in EMPAQ_XLSX_CANDIDATES if p.is_file()), None)
    report["origen_path"] = str(origen) if origen else None
    report["empaq_path_initial"] = str(empaq) if empaq else None

    if empaq is None and PKG_ZIP.is_file():
        try:
            empaq = Path("/data/inegi_watcher/_empaquetado_from_shp.xlsx")
            _shp_to_xlsx_via_ogr(PKG_ZIP, empaq)
            report["empaq_built_from_zip"] = str(PKG_ZIP)
        except Exception as exc:  # noqa: BLE001
            report["empaq_build_error"] = str(exc)[:500]

    report["empaq_path"] = str(empaq) if empaq else None
    if not origen or not empaq or not empaq.is_file():
        report["error"] = "missing_files"
        OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return report

    oh, orows = _read_xlsx(origen)
    eh, erows = _read_xlsx(empaq)

    report["origen_headers"] = {
        "count": len(oh),
        "names": [None if h is None else str(h) for h in oh],
    }
    report["empaquetado_headers"] = {
        "count": len(eh),
        "names": [None if h is None else str(h) for h in eh],
    }

    colmap = _build_header_map(oh)
    mapped = {
        str(i): {"header": str(oh[i]), "norm": _norm_header(oh[i]), "db": db}
        for i, db in sorted(colmap.items())
    }
    unmapped = []
    for i, h in enumerate(oh):
        if i in colmap or not str(h or "").strip():
            continue
        resolved = _resolve_db_column(h)
        unmapped.append(
            {
                "idx": i,
                "header": str(h),
                "norm": _norm_header(h),
                "resolve_db_column": resolved,
                "reason": "duplicate_db_target" if resolved else "no_mapping",
            }
        )
    report["mapping"] = {
        "mapped_count": len(colmap),
        "mapped": mapped,
        "unmapped": unmapped,
        "mapped_db_columns": sorted(set(colmap.values())),
        "missing_table_cols": [
            c for c in TABLE_ATTR_COLUMNS if c not in set(colmap.values())
        ],
    }

    # DBF 10-char
    collisions: Dict[str, List[str]] = {}
    for c in TABLE_ATTR_COLUMNS:
        collisions.setdefault(c[:10], []).append(c)
    report["dbf_10char"] = {
        "collisions": {k: v for k, v in collisions.items() if len(v) > 1},
        "empaquetado_vs_table": {
            "in_table_exact": [str(h) for h in eh if str(h) in TABLE_ATTR_COLUMNS],
            "not_in_table": [
                str(h) for h in eh if h and str(h) not in TABLE_ATTR_COLUMNS
            ],
            "table_missing_in_empaq": [
                c for c in TABLE_ATTR_COLUMNS if c not in {str(h) for h in eh}
            ],
        },
    }

    o_db_to_idx = {db: i for i, db in colmap.items()}
    e_db_to_idx: Dict[str, int] = {}
    for i, h in enumerate(eh):
        name = str(h or "").strip()
        if name in TABLE_ATTR_COLUMNS:
            e_db_to_idx[name] = i
        else:
            db = _resolve_db_column(h)
            if db and db not in e_db_to_idx:
                e_db_to_idx[db] = i

    o_clues = o_db_to_idx.get("clues")
    o_ent = o_db_to_idx.get("cve_ent")
    e_clues = e_db_to_idx.get("clues")

    from inegi_watcher.territory import default_watcher_cve_ent

    home_ent = default_watcher_cve_ent()
    guerrero = []
    for row in orows:
        if o_ent is None or o_clues is None:
            break
        if _pad(row[o_ent] if o_ent < len(row) else "", 2) != home_ent:
            continue
        clues = str(row[o_clues] if o_clues < len(row) else "" or "").strip()
        if clues:
            guerrero.append((clues, row))

    e_by = {}
    for row in erows:
        if e_clues is None:
            break
        clues = str(row[e_clues] if e_clues < len(row) else "" or "").strip()
        if clues:
            e_by[clues] = row

    report["guerrero_origen_count"] = len(guerrero)

    counts: Counter = Counter()
    samples = []
    checked = 0
    for clues, orow in guerrero[:200]:
        erow = e_by.get(clues)
        if not erow:
            continue
        checked += 1
        empty_here = []
        for db in TABLE_ATTR_COLUMNS:
            oi, ei = o_db_to_idx.get(db), e_db_to_idx.get(db)
            ov = orow[oi] if oi is not None and oi < len(orow) else None
            ev = erow[ei] if ei is not None and ei < len(erow) else None
            if not _empty(ov) and _empty(ev):
                counts[db] += 1
                empty_here.append(db)
        if len(samples) < 5:
            focus = {}
            for db in FOCUS:
                oi, ei = o_db_to_idx.get(db), e_db_to_idx.get(db)
                focus[db] = {
                    "origen": orow[oi] if oi is not None and oi < len(orow) else None,
                    "empaquetado": erow[ei]
                    if ei is not None and ei < len(erow)
                    else None,
                    "origen_mapped": oi is not None,
                    "empaq_col_present": ei is not None,
                }
            extras = {
                db: {
                    "origen": orow[o_db_to_idx[db]]
                    if db in o_db_to_idx and o_db_to_idx[db] < len(orow)
                    else None,
                    "empaquetado": erow[e_db_to_idx[db]]
                    if db in e_db_to_idx and e_db_to_idx[db] < len(erow)
                    else None,
                }
                for db in empty_here
                if db not in FOCUS
            }
            samples.append(
                {
                    "clues": clues,
                    "focus": focus,
                    "origen_filled_empaq_empty": empty_here,
                    "extras_empty_in_empaq": extras,
                }
            )

    report["sample_rows"] = samples
    report["aggregate"] = {
        "guerrero_matched_checked": checked,
        "fields_origen_filled_empaq_empty_counts": dict(counts.most_common()),
        "systematic_empty": [
            f
            for f, c in counts.most_common()
            if checked and c >= max(1, int(checked * 0.8))
        ],
    }
    report["empty_vs_unmapped_correlation"] = {
        "systematic_empty_also_missing_from_map": [
            f
            for f in report["aggregate"]["systematic_empty"]
            if f not in set(colmap.values())
        ],
        "unmapped_header_norms": [u["norm"] for u in unmapped],
    }
    report["proposed_EXCEL_TO_DB_aliases"] = [
        {
            "excel_header": u["header"],
            "norm_key_for_EXCEL_TO_DB": u["norm"],
            "reason": u["reason"],
        }
        for u in unmapped
        if u["reason"] == "no_mapping"
    ]

    try:
        feats, stats = xlsx_to_features(origen, cve_ent="12", exclude_mov=["BAJA"])
        report["xlsx_to_features_stats"] = {
            k: stats.get(k)
            for k in (
                "kept",
                "ent_match",
                "excluded_baja",
                "missing_coords",
                "mapped_db_count",
                "unmapped_headers",
                "headers_mapped",
            )
        }
        if samples:
            target = samples[0]["clues"]
            for f in feats:
                if str(f["properties"].get("clues") or "") == target:
                    props = f["properties"]
                    report["feature_pipeline_sample"] = {
                        "clues": target,
                        "props_non_null": {
                            k: v for k, v in props.items() if not _empty(v)
                        },
                        "focus": {k: props.get(k) for k in FOCUS},
                    }
                    break
    except Exception as exc:  # noqa: BLE001
        report["xlsx_to_features_error"] = str(exc)[:500]

    report["ok"] = True
    OUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    FLAG.write_text("ok\n", encoding="utf-8")
    _write_txt_report(report)
    return report


def _write_txt_report(report: Dict[str, Any]) -> None:
    lines = [
        "=" * 72,
        "CLUES COMPARE REPORT (clues_diag_runner)",
        "=" * 72,
        f"origen_path: {report.get('origen_path')}",
        f"empaq_path: {report.get('empaq_path')}",
        f"origen_headers: {(report.get('origen_headers') or {}).get('count')}",
        f"empaq_headers: {(report.get('empaquetado_headers') or {}).get('count')}",
        f"guerrero_origen_count: {report.get('guerrero_origen_count')}",
        f"mapped_count: {(report.get('mapping') or {}).get('mapped_count')}",
        f"unmapped: {len((report.get('mapping') or {}).get('unmapped') or [])}",
        f"missing_table_cols: {(report.get('mapping') or {}).get('missing_table_cols')}",
        f"aggregate: {report.get('aggregate')}",
        f"empty_vs_unmapped: {report.get('empty_vs_unmapped_correlation')}",
        f"xlsx_to_features_stats: {report.get('xlsx_to_features_stats')}",
        "",
        "origen header sample:",
    ]
    for h in ((report.get("origen_headers") or {}).get("names") or [])[:30]:
        lines.append(f"  - {h}")
    lines.append("empaq header sample:")
    for h in ((report.get("empaquetado_headers") or {}).get("names") or [])[:30]:
        lines.append(f"  - {h}")
    lines.append("samples:")
    for s in report.get("sample_rows") or []:
        lines.append(f"  clues={s.get('clues')} empty={s.get('origen_filled_empaq_empty')}")
        focus = s.get("focus") or {}
        for k in ("ent", "mun", "loc", "nom_insti", "ultmov", "estruni"):
            if k in focus:
                lines.append(
                    f"    {k}: origen={focus[k].get('origen')!r} "
                    f"empaq={focus[k].get('empaquetado')!r}"
                )
    text = "\n".join(lines) + "\n"
    for dest in (OUT_TXT, OUT_TXT_HOST):
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
        except Exception:
            pass


def run_safe() -> Dict[str, Any]:
    try:
        return run()
    except Exception as exc:  # noqa: BLE001
        payload = {"ok": False, "import_error": str(exc)[:800]}
        try:
            OUT.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass
        return payload


# If this module is freshly imported/reloaded, run diagnosis immediately.
if __name__ != "__main__":
    # Only auto-run when explicitly requested via env to avoid circular import
    # during clues_adapt import. Callers should use run_safe().
    import os as _os

    if _os.environ.get("CLUES_DIAG_AUTORUN") == "1":
        run_safe()
