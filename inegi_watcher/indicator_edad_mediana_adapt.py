"""Receta CPV Excel hoja 04 → molde_socio_edad_mediana.xlsx (edad_mediana)."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.cpv_abbr import cve_ent_from_profile
from inegi_watcher.indicator_edad_mediana_fetch import staging_cpv_dir
from inegi_watcher.indicator_poblacion_adapt import (
    _norm,
    _norm_key,
    _parse_cve_prefix,
    _pick_sheet,
    _read_workbook_sheets,
    _TOTAL_RE,
)
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_edad_mediana import PACKAGE_PREFIX, TEMPLATE_ID

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_edad(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    s = _norm(value).replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _find_header_edad_mediana(
    rows: List[List[Any]],
) -> Tuple[int, Dict[str, int]]:
    """Fila con Municipio + Edad mediana (o col F como respaldo)."""
    best_i = -1
    best_map: Dict[str, int] = {}
    for i, row in enumerate(rows[:40]):
        cells = [_norm_key(c) for c in (row or [])]
        found: Dict[str, int] = {}
        for j, cell in enumerate(cells):
            if not cell:
                continue
            if "municipio" in cell and "municipio" not in found:
                found["municipio"] = j
            if "entidad" in cell and "entidad" not in found:
                found["entidad"] = j
            if "edad mediana" in cell or (
                "edad" in cell and "mediana" in cell
            ):
                # Preferir la primera mención (Total), no Hombres/Mujeres sueltos.
                if "edad_mediana" not in found:
                    found["edad_mediana"] = j
        if "municipio" in found and "edad_mediana" in found:
            if len(found) > len(best_map):
                best_i, best_map = i, found
    if best_i < 0:
        # Fallback: buscar solo municipio y usar col F.
        for i, row in enumerate(rows[:40]):
            cells = [_norm_key(c) for c in (row or [])]
            for j, cell in enumerate(cells):
                if cell and "municipio" in cell:
                    return i, {"municipio": j, "edad_mediana": 5, "entidad": 0}
        raise ValueError("HEADER_NOT_FOUND: Municipio / Edad mediana")
    return best_i, best_map


def extract_municipal_edad_mediana(
    path: Path, profile: Optional[Dict[str, Any]] = None
) -> Dict[str, Dict[str, Any]]:
    """
    Hoja 04: Municipio≠Total; cve_mun 3 dígitos; edad mediana (col F / header).
    """
    profile = profile or {}
    sheets = _read_workbook_sheets(path)
    hints = list(profile.get("cpv_sheet_hints") or ["04", "4"])
    title_include = str(profile.get("cpv_title_include") or "edad mediana")
    sheet_name, rows = _pick_sheet(sheets, hints=hints, title_include=title_include)
    header_i, cols = _find_header_edad_mediana(rows)

    # Subfila Total/Hombres/Mujeres bajo Edad mediana → datos empiezan 1–2 filas abajo.
    data_start = header_i + 1
    if data_start < len(rows):
        sub = [_norm_key(c) for c in (rows[data_start] or [])]
        if any(s in ("total", "hombres", "mujeres") for s in sub if s):
            data_start += 1

    i_mun = cols["municipio"]
    i_edad = int(
        cols.get("edad_mediana")
        if cols.get("edad_mediana") is not None
        else profile.get("cpv_edad_mediana_col_index")
        if profile.get("cpv_edad_mediana_col_index") is not None
        else 5
    )
    i_ent = cols.get("entidad")
    want_ent = cve_ent_from_profile(profile)

    out: Dict[str, Dict[str, Any]] = {}
    for row in rows[data_start:]:
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue
        mun_raw = row[i_mun] if i_mun < len(row) else None
        if mun_raw is None or _TOTAL_RE.match(_norm(mun_raw)):
            continue
        if "total" in _norm_key(mun_raw) and not _parse_cve_prefix(mun_raw, 3):
            continue
        cve_mun = _parse_cve_prefix(mun_raw, 3)
        if not cve_mun:
            continue
        cve_ent = None
        if i_ent is not None and i_ent < len(row):
            cve_ent = _parse_cve_prefix(row[i_ent], 2)
        if cve_ent and want_ent and cve_ent != want_ent:
            continue
        edad = _parse_edad(row[i_edad] if i_edad < len(row) else None)
        if edad is None:
            continue
        nom = re.sub(r"^\d+\s*", "", _norm(mun_raw)).strip() or _norm(mun_raw)
        out[cve_mun] = {
            "cve_mun": cve_mun,
            "nom_mun": nom,
            "edad_mediana": edad,
            "cve_ent": cve_ent or want_ent,
            "sheet": sheet_name,
        }
    if not out:
        raise ValueError(f"NO_MUNICIPAL_ROWS:{path.name}:sheet={sheet_name}")
    return out


def write_molde_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(["cve_mun", "nom_mun", "edad_mediana"])
    for r in rows:
        ws.append(
            [
                str(r.get("cve_mun") or ""),
                r.get("nom_mun") or "",
                r.get("edad_mediana"),
            ]
        )
    for cell in ws["A"][1:]:
        cell.number_format = "@"
        cell.value = str(cell.value or "").zfill(3)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_indicator_edad_mediana(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    cve = cve_ent_from_profile(profile)
    last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    edition = str(last_dl.get("edition") or "").strip()
    if not edition:
        files = sorted(staging_cpv_dir().glob(f"cpv*_poblacion_{cve}.*"))
        years = []
        for f in files:
            m = re.search(r"cpv(\d{4})_", f.name)
            if m:
                years.append(int(m.group(1)))
        years = sorted(set(years), reverse=True)
        if not years:
            return {
                "ok": False,
                "status": "missing_downloads",
                "message": "Falta tabulado CPV latest en staging. Descargue primero.",
            }
        edition = str(years[0])

    ly = int(edition.split("|")[0])
    path = None
    for ext in (".xlsx", ".xls"):
        p = staging_cpv_dir() / f"cpv{ly}_poblacion_{cve}{ext}"
        if p.is_file():
            path = p
            break
    if path is None:
        return {
            "ok": False,
            "status": "missing_file",
            "message": f"No está cpv{ly}_poblacion_{cve}.* en staging.",
        }

    package_id = f"{PACKAGE_PREFIX}-{edition}"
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

    data = extract_municipal_edad_mediana(path, profile)
    rows = [
        {
            "cve_mun": k,
            "nom_mun": v.get("nom_mun") or "",
            "edad_mediana": v.get("edad_mediana"),
        }
        for k, v in sorted(data.items(), key=lambda kv: int(kv[0]))
    ]
    blob = write_molde_xlsx(rows)
    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(blob)
    manifest = {
        "package_id": package_id,
        "kind": "indicator_edad_mediana",
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "year_latest": ly,
        "roles": {"latest": ly},
        "cve_ent": cve,
        "rows": len(rows),
        "mold_file": mold_name,
        "sheet": "04",
        "note": "edad_mediana = latest CPV (hoja 04, col F / Edad mediana Total).",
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
