"""XLS CONAPO → molde municipio_resumen (solo grado_marginacion)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from openpyxl import Workbook

from inegi_watcher.adapt import packages_root
from inegi_watcher.explorador_marginacion_fetch import xls_path
from inegi_watcher.explorador_marginacion_rows import municipal_marginacion_rows
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.explorador_marginacion import (
    FALLBACK_YEAR,
    PACKAGE_PREFIX,
    RESUMEN_FIELD,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory

_YEAR = re.compile(r"(?:19|20)\d{2}")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _find_staging_book(year: Optional[int] = None) -> Path:
    last = load_profile().get("last_download")
    if isinstance(last, dict):
        raw = str(last.get("path") or "").strip()
        if raw:
            p = Path(raw)
            if p.is_file():
                return p
    y = year or FALLBACK_YEAR
    for cand in (xls_path(year=y), xls_path(year=y).with_suffix(".xlsx")):
        if cand.is_file():
            return cand
    # Cualquier IMM_* en staging.
    staging = xls_path(year=y).parent
    hits = sorted(staging.glob("IMM_*.xls*"), reverse=True)
    if hits:
        return hits[0]
    raise FileNotFoundError("MARGINACION_XLS_NOT_FOUND")


def _sheet_rows_xls(path: Path) -> Tuple[List[str], List[List[Any]], Optional[int]]:
    import xlrd

    book = xlrd.open_workbook(str(path), formatting_info=False)
    sh = book.sheet_by_index(0)
    raw_rows: List[List[Any]] = []
    for r in range(sh.nrows):
        raw_rows.append([sh.cell_value(r, c) for c in range(sh.ncols)])
    return _split_header(raw_rows)


def _sheet_rows_xlsx(path: Path) -> Tuple[List[str], List[List[Any]], Optional[int]]:
    from openpyxl import load_workbook

    wb = load_workbook(str(path), read_only=True, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        raw_rows = [list(row) for row in ws.iter_rows(values_only=True)]
    finally:
        wb.close()
    return _split_header(raw_rows)


def _split_header(
    raw_rows: Sequence[Sequence[Any]],
) -> Tuple[List[str], List[List[Any]], Optional[int]]:
    header_i = None
    year: Optional[int] = None
    for i, row in enumerate(raw_rows[:30]):
        cells = [str(c or "").strip() for c in row]
        folded = [re.sub(r"[^a-z0-9_]+", "", c.lower()) for c in cells]
        if "cve_mun" in folded and any(c.startswith("gm") for c in folded):
            header_i = i
            for c in folded:
                hit = _YEAR.search(c)
                if c.startswith("gm") and hit:
                    year = int(hit.group(0))
                    break
            break
    if header_i is None:
        raise ValueError("MARGINACION_HEADER_MISSING: no hay fila CVE_MUN / GM_YYYY")
    headers = [str(h or "").strip() for h in raw_rows[header_i]]
    data = [list(r) for r in raw_rows[header_i + 1 :] if any(str(c or "").strip() for c in r)]
    if not data:
        raise ValueError("MARGINACION_XLS_SIN_FILAS")
    return headers, data, year


def read_marginacion_book(path: Path) -> Tuple[List[str], List[List[Any]], Optional[int]]:
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        return _sheet_rows_xlsx(path)
    if suffix in {".xls", ".xlsm"}:
        # .xlsm raro; prueba xlsx si falla xlrd.
        try:
            return _sheet_rows_xls(path)
        except Exception:
            if suffix == ".xls":
                raise
            return _sheet_rows_xlsx(path)
    # Sin extensión clara: intenta xlrd y luego openpyxl.
    try:
        return _sheet_rows_xls(path)
    except Exception:
        return _sheet_rows_xlsx(path)


def write_molde_xlsx(rows: Sequence[Dict[str, Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(["cve_mun", "nom_mun", RESUMEN_FIELD])
    for row in rows:
        ws.append(
            [
                str(row.get("cve_mun") or ""),
                row.get("nom_mun") or "",
                row.get(RESUMEN_FIELD) or "",
            ]
        )
    for cell in ws["A"][1:]:
        val = str(cell.value or "").strip()
        if val.isdigit():
            cell.number_format = "@"
            cell.value = val.zfill(3)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_explorador_marginacion(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    try:
        terr = require_territory(profile)
    except ValueError as exc:
        return {"ok": False, "status": "territory_missing", "message": str(exc)}
    cve = str(terr["cve_ent"]).zfill(2)[-2:]
    last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    year_hint = last_dl.get("year") or last_dl.get("edition")
    try:
        year_hint_i = int(year_hint) if year_hint else None
    except (TypeError, ValueError):
        year_hint_i = None
    try:
        path = _find_staging_book(year_hint_i)
        headers, data, year_from_file = read_marginacion_book(path)
        year = year_from_file or year_hint_i or FALLBACK_YEAR
        rows, stats = municipal_marginacion_rows(
            headers, data, cve_ent=cve, year=int(year)
        )
    except FileNotFoundError:
        return {
            "ok": False,
            "status": "xls_not_found",
            "message": "No hay base de marginación en staging. Descargue IMM primero.",
        }
    except ValueError as exc:
        return {"ok": False, "status": "parse_failed", "message": str(exc)}
    if not rows:
        return {
            "ok": False,
            "status": "empty",
            "message": f"El Excel no trajo GM para la entidad {cve}.",
            "stats": stats,
        }
    year_s = str(stats.get("year") or year)
    package_id = f"{PACKAGE_PREFIX}-{year_s}-{cve}"
    pkg_dir = packages_root() / package_id
    mold_name = f"molde_{TEMPLATE_ID}.xlsx"
    mold_path = pkg_dir / mold_name
    if mold_path.is_file() and (pkg_dir / "manifest.json").is_file() and not force:
        return {
            "ok": True,
            "status": "package_already_present",
            "package_id": package_id,
            "package": {"package_id": package_id, "path": str(pkg_dir)},
            "message": f"Paquete {package_id} ya existe.",
        }
    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(write_molde_xlsx(rows))
    manifest = {
        "package_id": package_id,
        "kind": "resumen_marginacion",
        "template_id": TEMPLATE_ID,
        "resumen_field": RESUMEN_FIELD,
        "source_id": profile.get("source_id"),
        "edition": year_s,
        "periodo": year_s,
        "program_year": year_s,
        "cve_ent": cve,
        "slug": terr.get("slug"),
        "upc": last_dl.get("upc"),
        "title": "Grado de marginación",
        "mold_file": mold_name,
        "rows": len(rows),
        "stats": stats,
        "metrics": [RESUMEN_FIELD],
        "source_path": str(path),
        "created_at": _utc_now_iso(),
        "notes": (
            "Base nacional CONAPO IMM. "
            "CVE_MUN a 5 dígitos: entidad = 2 izquierda, municipio = 3 derecha. "
            f"grado_marginacion = GM_{year_s}. Solo escribe esa columna en municipio_resumen."
        ),
    }
    (pkg_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    last_pkg = {
        "status": "packaged",
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "rows": len(rows),
        "edition": year_s,
        "finished_at": _utc_now_iso(),
    }
    profile["last_package"] = last_pkg
    save_profile(profile)
    return {
        "ok": True,
        "status": "packaged",
        "message": (
            f"Molde de marginación listo: {len(rows)} municipios, año {year_s} ({package_id})."
        ),
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "package": {"package_id": package_id, "path": str(pkg_dir)},
        "rows": len(rows),
        "stats": stats,
        "last_package": last_pkg,
    }
