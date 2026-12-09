"""CSV CONEVAL → molde home_kpi_pobreza (pob_pobre) de la entidad activa."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from openpyxl import Workbook

from inegi_watcher.adapt import packages_root
from inegi_watcher.explorador_pobreza_fetch import csv_path
from inegi_watcher.explorador_pobreza_rows import municipal_pobreza_rows
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.explorador_pobreza import (
    DEFAULT_METRIC_KEYS,
    PACKAGE_PREFIX,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_pobreza_csv(path: Path) -> Tuple[List[str], List[List[str]]]:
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
        raise ValueError("POBREZA_CSV_EMPTY") from exc
    rows = [list(r) for r in reader if any(str(c or "").strip() for c in r)]
    if not rows:
        raise ValueError("POBREZA_CSV_SIN_FILAS")
    return headers, rows


def write_molde_xlsx(rows: Sequence[Dict[str, Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(["cve_mun", "nom_mun", *DEFAULT_METRIC_KEYS])
    for row in rows:
        ws.append(
            [
                str(row.get("cve_mun") or ""),
                row.get("nom_mun") or "",
                row.get("pob_pobre"),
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


def package_explorador_pobreza(*, force: bool = False) -> Dict[str, Any]:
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
            "message": "No hay CSV de pobreza en staging. Descargue el archivo completo primero.",
        }
    try:
        headers, data = read_pobreza_csv(path)
        rows, stats = municipal_pobreza_rows(headers, data, cve_ent=cve)
    except ValueError as exc:
        return {"ok": False, "status": "parse_failed", "message": str(exc)}
    if not rows:
        return {
            "ok": False,
            "status": "empty",
            "message": f"El CSV no trajo pobreza_poblacion para la entidad {cve}.",
            "stats": stats,
        }
    year = str(stats.get("year") or "").strip()
    last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    package_id = f"{PACKAGE_PREFIX}-{year or '0000'}-{cve}"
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
        "kind": "indicator_pobreza",
        "template_id": TEMPLATE_ID,
        "source_id": profile.get("source_id"),
        "edition": year,
        "periodo": year,
        "program_year": year,
        "cve_ent": cve,
        "slug": terr.get("slug"),
        "upc": last_dl.get("upc"),
        "title": "Población en pobreza",
        "mold_file": mold_name,
        "rows": len(rows),
        "stats": stats,
        "metrics": list(DEFAULT_METRIC_KEYS),
        "created_at": _utc_now_iso(),
        "notes": (
            "CSV nacional CONEVAL. Se conserva el año más reciente. "
            "clave_municipio a 5 dígitos: entidad = 2 izquierda, municipio = 3 derecha. "
            "pob_pobre = pobreza_poblacion. Sin total de la entidad ni otras entidades."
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
        "message": f"Molde de pobreza listo: {len(rows)} municipios, año {year or 's/a'} ({package_id}).",
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "package": {"package_id": package_id, "path": str(pkg_dir)},
        "rows": len(rows),
        "stats": stats,
        "last_package": last_pkg,
    }
