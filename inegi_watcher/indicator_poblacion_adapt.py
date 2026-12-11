"""Receta CPV Excel → molde_socio_poblacion.xlsx (pob_tot / pob_tot_2010)."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.indicator_poblacion_fetch import staging_cpv_dir
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_poblacion import PACKAGE_PREFIX, TEMPLATE_ID

logger = logging.getLogger(__name__)

_DIGITS_PREFIX = re.compile(r"^(\d+)")
_TOTAL_RE = re.compile(r"^\s*total\s*$", re.I)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm(s: Any) -> str:
    return " ".join(str(s or "").replace("\n", " ").split()).strip()


def _norm_key(s: Any) -> str:
    t = _norm(s).lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ü", "u")):
        t = t.replace(a, b)
    return t


def _read_workbook_sheets(path: Path) -> Dict[str, List[List[Any]]]:
    """Devuelve {sheet_name: rows} — openpyxl (xlsx) o pandas/xlrd (xls)."""
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        out: Dict[str, List[List[Any]]] = {}
        for name in wb.sheetnames:
            ws = wb[name]
            out[name] = [list(row) for row in ws.iter_rows(values_only=True)]
        wb.close()
        return out

    # .xls legacy — xlrd directo (pandas a veces lanza ImportError engañoso).
    try:
        import sys
        import xlrd
    except ImportError as exc:
        raise RuntimeError(
            "XLRD_REQUIRED: no se pudo importar xlrd en el worker "
            f"(python={getattr(sys, 'executable', '?')}: {exc}). "
            "En el host: docker exec fastapi_backend pip install 'xlrd==1.2.0' "
            "&& docker restart fastapi_backend"
        ) from exc

    try:
        book = xlrd.open_workbook(str(path), formatting_info=False)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"No se pudo abrir el tabulado .xls ({path.name}): {exc}"
        ) from exc

    out: Dict[str, List[List[Any]]] = {}
    for sheet in book.sheets():
        rows: List[List[Any]] = []
        for r in range(sheet.nrows):
            row: List[Any] = []
            for c in range(sheet.ncols):
                cell = sheet.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_EMPTY:
                    row.append(None)
                elif cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        row.append(xlrd.xldate_as_datetime(cell.value, book.datemode))
                    except Exception:  # noqa: BLE001
                        row.append(cell.value)
                else:
                    row.append(cell.value)
            rows.append(row)
        out[str(sheet.name)] = rows
    return out


def _pick_sheet(
    sheets: Dict[str, List[List[Any]]],
    *,
    hints: Optional[List[str]] = None,
    title_include: str = "",
) -> Tuple[str, List[List[Any]]]:
    names = list(sheets.keys())
    # 1) hoja índice / "Índice" con referencia a 02
    title_n = _norm_key(title_include) if title_include else ""
    for name, rows in sheets.items():
        nk = _norm_key(name)
        if "indice" in nk or "índice" in _norm(name).lower():
            blob = " ".join(_norm_key(c) for row in rows[:40] for c in (row or []) if c)
            if title_n and title_n in blob:
                # buscar código de hoja 02
                for hint in hints or ["02", "2"]:
                    if hint in names:
                        return hint, sheets[hint]
                    for n in names:
                        if _norm_key(n) == hint or n.strip().startswith(hint):
                            return n, sheets[n]

    # 2) hints directos
    for hint in hints or ["02", "2"]:
        for n in names:
            if n.strip() == hint or _norm_key(n) == hint:
                return n, sheets[n]

    # 2b) hint como substring (≥3 chars: p. ej. POB2 ∈ CPyV2000_Gro_POB2)
    for hint in hints or []:
        hk = _norm_key(hint)
        if len(hk) < 3:
            continue
        for n in names:
            if hk in _norm_key(n):
                return n, sheets[n]

    # 3) hoja cuyo contenido mencione el título
    if title_n:
        for n, rows in sheets.items():
            sample = " ".join(
                _norm_key(c) for row in (rows or [])[:15] for c in (row or []) if c
            )
            if title_n[:40] in sample:
                return n, rows

    # 4) primera hoja de datos (no índice)
    for n, rows in sheets.items():
        if "indice" in _norm_key(n):
            continue
        return n, rows
    # fallback
    n0 = names[0]
    return n0, sheets[n0]


def _find_header_row(rows: List[List[Any]]) -> Tuple[int, Dict[str, int]]:
    """Localiza fila de encabezados con entidad/municipio/sexo/edad/población."""
    wanted = {
        "entidad": ("entidad federativa", "entidad"),
        "municipio": ("municipio",),
        "sexo": ("sexo",),
        "edad": ("grupos quinquenales", "grupo quinquenal", "edad"),
        "pob": ("poblacion total", "población total", "poblacion"),
    }
    best_i = -1
    best_map: Dict[str, int] = {}
    for i, row in enumerate(rows[:40]):
        cells = [_norm_key(c) for c in (row or [])]
        found: Dict[str, int] = {}
        for key, needles in wanted.items():
            for j, cell in enumerate(cells):
                if not cell:
                    continue
                # CPV 2000: "Distribución según sexo" no es la dimensión Sexo=Total.
                if key == "sexo" and "distribucion" in cell:
                    continue
                if any(n in cell for n in needles):
                    found[key] = j
                    break
        if {"municipio", "pob"}.issubset(found.keys()) and len(found) >= 3:
            if len(found) > len(best_map):
                best_i, best_map = i, found
    if best_i < 0 or "municipio" not in best_map or "pob" not in best_map:
        raise ValueError("HEADER_NOT_FOUND: no se halló fila con Municipio + Población total")
    return best_i, best_map


def _parse_cve_prefix(value: Any, width: int) -> Optional[str]:
    s = _norm(value)
    if not s or _TOTAL_RE.match(s):
        return None
    m = _DIGITS_PREFIX.match(s)
    if not m:
        return None
    digits = m.group(1)
    if len(digits) < width:
        return digits.zfill(width)
    return digits[:width].zfill(width)


def _parse_pob(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    s = _norm(value).replace(",", "").replace(" ", "")
    if not s:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def extract_municipal_poblacion(path: Path, profile: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """
    Filtra filas: municipio≠Total, sexo=Total, edad=Total.
    Retorna {cve_mun: {cve_mun, nom_mun, pob_tot}}.
    """
    profile = profile or {}
    sheets = _read_workbook_sheets(path)
    hints = list(profile.get("cpv_sheet_hints") or ["02", "2"])
    title_include = str(
        profile.get("cpv_title_include")
        or "población total por municipio, sexo y grupos quinquenales"
    )
    sheet_name, rows = _pick_sheet(sheets, hints=hints, title_include=title_include)
    header_i, cols = _find_header_row(rows)
    i_mun = cols["municipio"]
    i_pob = cols["pob"]
    i_sexo = cols.get("sexo")
    i_edad = cols.get("edad")
    i_ent = cols.get("entidad")

    out: Dict[str, Dict[str, Any]] = {}
    for row in rows[header_i + 1 :]:
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        mun_raw = row[i_mun] if i_mun < len(row) else None
        cve_mun = _parse_cve_prefix(mun_raw, 3)
        if not cve_mun:
            continue  # Total u otros
        if i_sexo is not None and i_sexo < len(row):
            if not _TOTAL_RE.match(_norm(row[i_sexo])):
                continue
        if i_edad is not None and i_edad < len(row):
            if not _TOTAL_RE.match(_norm(row[i_edad])):
                continue
        pob = _parse_pob(row[i_pob] if i_pob < len(row) else None)
        if pob is None:
            continue
        nom = _norm(mun_raw)
        # quitar prefijo "001 "
        nom = re.sub(r"^\d+\s*", "", nom).strip() or nom
        cve_ent = None
        if i_ent is not None and i_ent < len(row):
            cve_ent = _parse_cve_prefix(row[i_ent], 2)
        out[cve_mun] = {
            "cve_mun": cve_mun,
            "nom_mun": nom,
            "pob_tot": pob,
            "cve_ent": cve_ent,
            "sheet": sheet_name,
        }
    if not out:
        raise ValueError(f"NO_MUNICIPAL_ROWS:{path.name}:sheet={sheet_name}")
    return out


def _resolve_year_path(year: int, cve_ent: str) -> Path:
    root = staging_cpv_dir()
    for ext in (".xlsx", ".xls"):
        p = root / f"cpv{year}_poblacion_{cve_ent}{ext}"
        if p.is_file():
            return p
    raise FileNotFoundError(f"CPV_FILE_MISSING:{year}:{cve_ent}")


def build_molde_rows(
    *,
    latest_map: Dict[str, Dict[str, Any]],
    prev_map: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    keys = sorted(set(latest_map) | set(prev_map), key=lambda k: int(k))
    rows = []
    for cve in keys:
        a = latest_map.get(cve) or {}
        b = prev_map.get(cve) or {}
        rows.append(
            {
                "cve_mun": cve,
                "nom_mun": a.get("nom_mun") or b.get("nom_mun") or "",
                "pob_tot": a.get("pob_tot"),
                "pob_tot_2010": b.get("pob_tot"),
            }
        )
    return rows


def write_molde_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    headers = ["cve_mun", "nom_mun", "pob_tot", "pob_tot_2010"]
    ws.append(headers)
    for r in rows:
        ws.append(
            [
                str(r.get("cve_mun") or ""),
                r.get("nom_mun") or "",
                r.get("pob_tot"),
                r.get("pob_tot_2010"),
            ]
        )
    # cve_mun como texto
    for cell in ws["A"][1:]:
        cell.number_format = "@"
        cell.value = str(cell.value or "").zfill(3)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_indicator_poblacion(*, force: bool = False) -> Dict[str, Any]:
    """Empaqueta molde_socio_poblacion.xlsx listo para Data Refresh / descarga."""
    profile = load_profile()
    from inegi_watcher.cpv_abbr import cve_ent_from_profile

    cve = cve_ent_from_profile(profile)
    last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    edition = str(last_dl.get("edition") or "").strip()
    if not edition or "|" not in edition:
        # intentar inferir de archivos en staging
        files = sorted(staging_cpv_dir().glob(f"cpv*_poblacion_{cve}.*"))
        years = []
        for f in files:
            m = re.search(r"cpv(\d{4})_", f.name)
            if m:
                years.append(int(m.group(1)))
        years = sorted(set(years), reverse=True)
        if len(years) < 2:
            return {
                "ok": False,
                "status": "missing_downloads",
                "message": "Faltan tabulados CPV en staging (latest+prev). Descargue primero.",
            }
        edition = f"{years[0]}|{years[1]}"

    ly_s, py_s = edition.split("|", 1)
    ly, py = int(ly_s), int(py_s)
    latest_path = _resolve_year_path(ly, cve)
    prev_path = _resolve_year_path(py, cve)

    package_id = f"{PACKAGE_PREFIX}-{edition.replace('|', '-')}"
    pkg_dir = packages_root() / package_id
    mold_name = f"molde_{TEMPLATE_ID}.xlsx"
    mold_path = pkg_dir / mold_name
    manifest_path = pkg_dir / "manifest.json"

    if mold_path.is_file() and manifest_path.is_file() and not force:
        return {
            "ok": True,
            "status": "package_already_present",
            "package_id": package_id,
            "package": {"package_id": package_id, "path": str(pkg_dir)},
            "message": f"Paquete {package_id} ya existe.",
        }

    latest_map = extract_municipal_poblacion(latest_path, profile)
    prev_map = extract_municipal_poblacion(prev_path, profile)
    rows = build_molde_rows(latest_map=latest_map, prev_map=prev_map)
    blob = write_molde_xlsx(rows)

    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(blob)
    manifest = {
        "package_id": package_id,
        "kind": "indicator_poblacion",
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "year_latest": ly,
        "year_prev": py,
        "cve_ent": cve,
        "rows": len(rows),
        "mold_file": mold_name,
        "note": (
            "Contrato fijo: pob_tot=latest, pob_tot_2010=prev "
            "(nombre de columna histórico; renombrar dinámico = pendiente)."
        ),
        "built_at": _utc_now_iso(),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    profile = load_profile()
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "rows": len(rows),
        "mold_path": str(mold_path),
    }
    save_profile(profile)

    return {
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "package": {
            "package_id": package_id,
            "path": str(pkg_dir),
            "mold_path": str(mold_path),
            "rows": len(rows),
            "edition": edition,
        },
        "message": f"Molde {TEMPLATE_ID}: {len(rows)} municipios ({edition}).",
        "manifest": manifest,
    }
