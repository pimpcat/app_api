"""CPV Educación (hoja 14) + ITER GRAPROES → moldes socio_escolaridad (+ __nacional)."""

from __future__ import annotations

import csv
import json
import logging
import re
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.cpv_abbr import cve_ent_from_profile
from inegi_watcher.indicator_escolaridad_fetch import latest_escolaridad_paths
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_escolaridad import (
    PACKAGE_PREFIX,
    TEMPLATE_ID,
    TEMPLATE_ID_NACIONAL,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_FECHA_ELAB_RE = re.compile(
    r"Fecha\s+de\s+elaboraci[oó]n\s*:\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
    re.I,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pad2(v: Any) -> str:
    s = re.sub(r"\D", "", str(v or ""))
    return s.zfill(2)[-2:] if s else ""


def _pad3(v: Any) -> str:
    s = re.sub(r"\D", "", str(v or ""))
    return s.zfill(3)[-3:] if s else ""


def _round1(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return round(float(str(v).replace(",", ".")), 1)
    except (TypeError, ValueError):
        return None


def _norm_loc(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "").strip())


def parse_fecha_elaboracion_xlsx(xlsx_path: Path) -> Optional[str]:
    """Lee 'Fecha de elaboración: DD/MM/YYYY' de la hoja 14 (o primera)."""
    try:
        from openpyxl import load_workbook

        wb = load_workbook(xlsx_path, read_only=True, data_only=True)
        sheet = wb["14"] if "14" in wb.sheetnames else wb[wb.sheetnames[0]]
        for row in sheet.iter_rows(min_row=1, max_row=8, max_col=4, values_only=True):
            for cell in row:
                if not cell:
                    continue
                m = _FECHA_ELAB_RE.search(str(cell))
                if m:
                    raw = m.group(1).replace("-", "/")
                    parts = raw.split("/")
                    if len(parts) == 3:
                        d, mo, y = parts
                        if len(y) == 2:
                            y = f"20{y}"
                        return f"{int(d):02d}/{int(mo):02d}/{y}"
                    return raw
    except Exception as exc:  # noqa: BLE001
        logger.warning("fecha elaboración Educación: %s", exc)
    return None


def extract_nacional_graproes(
    xlsx_path: Path,
    *,
    sheet_hints: Optional[Iterable[str]] = None,
    graproes_col: int = 13,
) -> Tuple[List[Dict[str, Any]], Optional[float], Dict[str, Any]]:
    """
    Hoja 14: Sexo=Total, Grupos=Total, sin 'Estados Unidos Mexicanos'.
    Col A → cve_ent (2 dígitos) + nombre; col N → grado promedio.
    """
    from openpyxl import load_workbook

    hints = [str(h).strip() for h in (sheet_hints or ["14"]) if str(h).strip()]
    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    sheet_name = None
    for h in hints:
        for name in wb.sheetnames:
            if name.strip() == h or name.strip().startswith(h):
                sheet_name = name
                break
        if sheet_name:
            break
    if not sheet_name:
        raise ValueError(f"SHEET_14_NOT_FOUND:{xlsx_path.name}:{wb.sheetnames}")

    sh = wb[sheet_name]
    rows_out: List[Dict[str, Any]] = []
    nacional_val: Optional[float] = None
    for row in sh.iter_rows(min_row=1, max_col=max(graproes_col + 1, 14), values_only=True):
        ent_raw = row[0] if len(row) > 0 else None
        sexo = row[1] if len(row) > 1 else None
        grp = row[2] if len(row) > 2 else None
        if str(sexo or "").strip() != "Total" or str(grp or "").strip() != "Total":
            continue
        ent_s = str(ent_raw or "").strip()
        if not ent_s:
            continue
        val = _round1(row[graproes_col] if len(row) > graproes_col else None)
        if ent_s == "Estados Unidos Mexicanos":
            nacional_val = val
            continue
        m = re.match(r"^(\d{2})\s+(.+)$", ent_s)
        if not m:
            continue
        rows_out.append(
            {
                "ent": m.group(1),
                "nom_ent": m.group(2).strip(),
                "graproes": val,
            }
        )

    stats = {
        "sheet": sheet_name,
        "entities": len(rows_out),
        "nacional_graproes": nacional_val,
        "graproes_col": graproes_col,
    }
    return rows_out, nacional_val, stats


def extract_municipal_graproes_from_iter_zip(
    zip_path: Path,
    *,
    cve_ent: str,
    nom_loc_totals: Optional[Iterable[str]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    ITER CSV: NOM_LOC in {Total del Municipio, …} → GRAPROES por municipio.
    """
    wanted = {
        _norm_loc(x).casefold()
        for x in (nom_loc_totals or ["Total del Municipio", "Total de municipio"])
    }
    ent = _pad2(cve_ent)
    members: List[str] = []
    with zipfile.ZipFile(zip_path) as zf:
        members = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not members:
            raise ValueError(f"ITER_ZIP_NO_CSV:{zip_path.name}")
        # Prefer conjunto_de_datos
        preferred = [n for n in members if "conjunto_de_datos" in n.lower()] or members
        raw = zf.read(preferred[0])

    text = None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("latin-1", errors="replace")

    reader = csv.DictReader(text.splitlines())
    fieldnames = [str(f or "").strip() for f in (reader.fieldnames or [])]
    # Normalizar keys case-insensitive
    key_map = {f.casefold(): f for f in fieldnames}

    def col(*names: str) -> Optional[str]:
        for n in names:
            if n.casefold() in key_map:
                return key_map[n.casefold()]
        return None

    k_ent = col("ENTIDAD", "CVE_ENT")
    k_mun = col("MUN", "CVE_MUN", "MUNICIPIO")
    k_nom_mun = col("NOM_MUN", "NOM_MUNICIPIO")
    k_loc = col("NOM_LOC")
    k_gra = col("GRAPROES", "gra_proes")
    if not k_loc or not k_gra or not k_mun:
        raise ValueError(
            f"ITER_CSV_MISSING_COLS: loc={k_loc} gra={k_gra} mun={k_mun} fields={fieldnames[:20]}"
        )

    rows: List[Dict[str, Any]] = []
    kept = 0
    for row in reader:
        loc = _norm_loc(row.get(k_loc))
        if loc.casefold() not in wanted:
            continue
        if k_ent:
            row_ent = _pad2(row.get(k_ent))
            if row_ent and row_ent != ent:
                continue
        mun = _pad3(row.get(k_mun))
        if not mun or mun == "000":
            continue
        rows.append(
            {
                "cve_mun": mun,
                "nom_mun": str(row.get(k_nom_mun) or "").strip() if k_nom_mun else "",
                "graproes": _round1(row.get(k_gra)),
            }
        )
        kept += 1

    rows.sort(key=lambda r: int(r["cve_mun"]))
    stats = {
        "csv_member": preferred[0],
        "kept": kept,
        "cve_ent": ent,
        "nom_loc_filter": sorted(wanted),
    }
    return rows, stats


def _load_mun_names(cve_ent: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        from data_refresh.template_columns import municipal_skeleton_rows

        rows, _special = municipal_skeleton_rows(cve_ent)
        for r in rows:
            mun = _pad3(r.get("cve_mun"))
            nom = str(r.get("nom_mun") or "").strip()
            if mun:
                out[mun] = nom
    except Exception as exc:  # noqa: BLE001
        logger.warning("skeleton municipal escolaridad: %s", exc)
    return out


def build_municipal_rows(
    iter_rows: List[Dict[str, Any]],
    *,
    cve_ent: str,
    estatal_graproes: Optional[float],
) -> List[Dict[str, Any]]:
    names = _load_mun_names(cve_ent)
    by_mun = {r["cve_mun"]: r for r in iter_rows}
    mun_keys = set(names.keys()) | set(by_mun.keys())
    rows: List[Dict[str, Any]] = []
    for mun in sorted(mun_keys, key=lambda x: int(x)):
        src = by_mun.get(mun) or {}
        rows.append(
            {
                "cve_mun": mun,
                "nom_mun": names.get(mun) or src.get("nom_mun") or "",
                "graproes": src.get("graproes"),
            }
        )
    rows.append({"cve_mun": "", "nom_mun": "Nacional", "graproes": None})
    rows.append({"cve_mun": "", "nom_mun": "Estatal", "graproes": estatal_graproes})
    return rows


def build_nacional_rows(
    nat_rows: List[Dict[str, Any]], *, nacional_graproes: Optional[float]
) -> List[Dict[str, Any]]:
    rows = [
        {
            "ent": r["ent"],
            "nom_ent": r.get("nom_ent") or "",
            "graproes": r.get("graproes"),
        }
        for r in sorted(nat_rows, key=lambda x: int(x["ent"]))
    ]
    rows.append({"ent": "", "nom_ent": "Nacional", "graproes": nacional_graproes})
    return rows


def write_molde_municipal_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(["cve_mun", "nom_mun", "graproes"])
    for r in rows:
        ws.append([str(r.get("cve_mun") or ""), r.get("nom_mun") or "", r.get("graproes")])
    for cell in ws["A"][1:]:
        val = str(cell.value or "")
        if val.isdigit():
            cell.number_format = "@"
            cell.value = val.zfill(3)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def write_molde_nacional_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(["ent", "nom_ent", "graproes"])
    for r in rows:
        ws.append([str(r.get("ent") or ""), r.get("nom_ent") or "", r.get("graproes")])
    for cell in ws["A"][1:]:
        val = str(cell.value or "")
        if val.isdigit():
            cell.number_format = "@"
            cell.value = val.zfill(2)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_indicator_escolaridad(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = cve_ent_from_profile(profile)
    paths = latest_escolaridad_paths()
    edu_path = paths.get("educacion")
    iter_path = paths.get("iter")
    if not edu_path or not iter_path:
        return {
            "ok": False,
            "status": "inputs_missing",
            "message": "Faltan Educación XLSX o ITER ZIP en staging (ejecute descarga).",
            "paths": {k: str(v) if v else None for k, v in paths.items()},
        }

    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    year = int(ld.get("data_year") or ld.get("edition") or 0)
    if year < 1990:
        m = re.search(r"cpv(\d{4})", edu_path.name)
        year = int(m.group(1)) if m else 0
    if year < 1990:
        return {"ok": False, "status": "year_missing", "message": "No se pudo resolver año CPV."}

    published_at = parse_fecha_elaboracion_xlsx(edu_path)
    package_id = f"{PACKAGE_PREFIX}-{year}"[:80]
    pkg_dir = packages_root() / package_id
    mold_mun_name = f"molde_{TEMPLATE_ID}.xlsx"
    mold_nat_name = f"molde_{TEMPLATE_ID_NACIONAL}.xlsx"
    mold_mun_path = pkg_dir / mold_mun_name
    mold_nat_path = pkg_dir / mold_nat_name
    manifest_path = pkg_dir / "manifest.json"

    if (
        mold_mun_path.is_file()
        and mold_nat_path.is_file()
        and manifest_path.is_file()
        and not force
    ):
        return {
            "ok": True,
            "status": "package_already_present",
            "package_id": package_id,
            "package": {"package_id": package_id, "path": str(pkg_dir)},
            "message": f"Paquete {package_id} ya existe.",
        }

    sheet_hints = profile.get("cpv_sheet_hints") or ["14"]
    gra_col = int(profile.get("cpv_graproes_col_index") or 13)
    nat_rows, nacional_val, nat_stats = extract_nacional_graproes(
        edu_path, sheet_hints=sheet_hints, graproes_col=gra_col
    )
    if len(nat_rows) < 30:
        return {
            "ok": False,
            "status": "nacional_sparse",
            "message": f"Solo {len(nat_rows)} entidades en hoja 14 (se esperan 32).",
            "stats": nat_stats,
        }

    estatal_val = next(
        (r.get("graproes") for r in nat_rows if r.get("ent") == cve), None
    )
    iter_rows, iter_stats = extract_municipal_graproes_from_iter_zip(
        iter_path,
        cve_ent=cve,
        nom_loc_totals=profile.get("iter_nom_loc_totals"),
    )
    if not iter_rows:
        return {
            "ok": False,
            "status": "iter_empty",
            "message": "ITER sin filas 'Total del Municipio'.",
            "stats": iter_stats,
        }

    mun_rows = build_municipal_rows(
        iter_rows, cve_ent=cve, estatal_graproes=estatal_val
    )
    nac_rows = build_nacional_rows(nat_rows, nacional_graproes=nacional_val)

    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_mun_path.write_bytes(write_molde_municipal_xlsx(mun_rows))
    mold_nat_path.write_bytes(write_molde_nacional_xlsx(nac_rows))

    manifest = {
        "package_id": package_id,
        "kind": "indicator_escolaridad",
        "template_id": TEMPLATE_ID,
        "template_id_nacional": TEMPLATE_ID_NACIONAL,
        "edition": str(year),
        "data_year": year,
        "upc": str(year),
        "periodo": str(year),
        "published_at": published_at,
        "cve_ent": cve,
        "slug": terr.get("slug"),
        "rows_municipal": len([r for r in mun_rows if str(r.get("cve_mun") or "").isdigit()]),
        "rows_nacional": len([r for r in nac_rows if str(r.get("ent") or "").isdigit()]),
        "mold_file": mold_mun_name,
        "mold_file_nacional": mold_nat_name,
        "nacional_graproes": nacional_val,
        "estatal_graproes": estatal_val,
        "educacion_path": str(edu_path),
        "iter_path": str(iter_path),
        "nat_stats": nat_stats,
        "iter_stats": iter_stats,
        "note": (
            f"CPV {year}: tabulado Educación hoja 14 (entidades) + ITER GRAPROES "
            f"(Total del Municipio) para cve_ent={cve}; valores a 1 decimal."
        ),
        "packaged_at": _utc_now_iso(),
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    result = {
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "package": {"package_id": package_id, "path": str(pkg_dir)},
        "template_id": TEMPLATE_ID,
        "template_id_nacional": TEMPLATE_ID_NACIONAL,
        "edition": str(year),
        "data_year": year,
        "published_at": published_at,
        "cve_ent": cve,
        "rows_municipal": manifest["rows_municipal"],
        "rows_nacional": manifest["rows_nacional"],
        "mold_path": str(mold_mun_path),
        "mold_path_nacional": str(mold_nat_path),
        "message": (
            f"Paquete {package_id}: {manifest['rows_municipal']} mun + "
            f"{manifest['rows_nacional']} ents (graproes 1 dec)."
        ),
    }
    profile = load_profile()
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "template_id": TEMPLATE_ID,
        "template_id_nacional": TEMPLATE_ID_NACIONAL,
        "edition": str(year),
        "periodo": str(year),
        "data_year": year,
        "published_at": published_at,
        "rows_municipal": manifest["rows_municipal"],
        "rows_nacional": manifest["rows_nacional"],
        "mold_path": str(mold_mun_path),
        "mold_path_nacional": str(mold_nat_path),
    }
    save_profile(profile)
    return result
