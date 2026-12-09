"""CSV CONEVAL IRS → molde municipio_resumen (solo grado_rezago_social)."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from openpyxl import Workbook

from inegi_watcher.adapt import packages_root
from inegi_watcher.explorador_rezago_fetch import csv_path
from inegi_watcher.explorador_rezago_rows import municipal_rezago_rows
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.explorador_rezago import (
    DATA_YEAR,
    PACKAGE_PREFIX,
    RESUMEN_FIELD,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_rezago_csv(path: Path) -> Tuple[List[str], List[List[str]]]:
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ";" if sample.count(";") >= sample.count(",") else ","
    reader = csv.reader(text.splitlines(), delimiter=delimiter)
    try:
        headers = [str(h or "").strip() for h in next(reader)]
    except StopIteration as exc:
        raise ValueError("REZAGO_CSV_EMPTY") from exc
    rows = [list(r) for r in reader if any(str(c or "").strip() for c in r)]
    if not rows:
        raise ValueError("REZAGO_CSV_SIN_FILAS")
    return headers, rows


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


def package_explorador_rezago(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    try:
        terr = require_territory(profile)
    except ValueError as exc:
        return {"ok": False, "status": "territory_missing", "message": str(exc)}
    cve = str(terr["cve_ent"]).zfill(2)[-2:]
    path = csv_path()
    if not path.is_file():
        return {
            "ok": False,
            "status": "csv_not_found",
            "message": "No hay CSV de rezago en staging. Descargue el archivo completo primero.",
        }
    try:
        headers, data = read_rezago_csv(path)
        rows, stats = municipal_rezago_rows(headers, data, cve_ent=cve)
    except ValueError as exc:
        return {"ok": False, "status": "parse_failed", "message": str(exc)}
    if not rows:
        return {
            "ok": False,
            "status": "empty",
            "message": f"El CSV no trajo grs para la entidad {cve}.",
            "stats": stats,
        }
    year = str(stats.get("year") or DATA_YEAR)
    last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    package_id = f"{PACKAGE_PREFIX}-{year}-{cve}"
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
        "kind": "resumen_rezago",
        "template_id": TEMPLATE_ID,
        "resumen_field": RESUMEN_FIELD,
        "source_id": profile.get("source_id"),
        "edition": year,
        "periodo": year,
        "program_year": year,
        "cve_ent": cve,
        "slug": terr.get("slug"),
        "upc": last_dl.get("upc"),
        "title": "Grado de rezago social",
        "mold_file": mold_name,
        "rows": len(rows),
        "stats": stats,
        "metrics": [RESUMEN_FIELD],
        "created_at": _utc_now_iso(),
        "notes": (
            "CSV nacional CONEVAL IRS municipal 2020. "
            "clave_municipio a 5 dígitos: entidad = 2 izquierda, municipio = 3 derecha. "
            "grado_rezago_social = grs. Solo escribe esa columna en municipio_resumen."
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
        "edition": year,
        "finished_at": _utc_now_iso(),
    }
    profile["last_package"] = last_pkg
    save_profile(profile)
    return {
        "ok": True,
        "status": "packaged",
        "message": (
            f"Molde de rezago listo: {len(rows)} municipios, año {year} ({package_id})."
        ),
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "package": {"package_id": package_id, "path": str(pkg_dir)},
        "rows": len(rows),
        "stats": stats,
        "last_package": last_pkg,
    }
