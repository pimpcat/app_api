"""ITER de la entidad → molde home_kpi_viviendas (vivpar_hab, tvivpar)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional

from openpyxl import Workbook

from inegi_watcher.adapt import packages_root
from inegi_watcher.indicator_viviendas_particulares_rows import municipal_vivienda_rows
from inegi_watcher.iter_localidad_adapt import _iter_download_path, read_iter_xlsx
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_viviendas_particulares import (
    DEFAULT_METRIC_KEYS,
    PACKAGE_PREFIX,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_molde_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(["cve_mun", "nom_mun", *DEFAULT_METRIC_KEYS])
    for row in rows:
        ws.append(
            [
                str(row.get("cve_mun") or ""),
                row.get("nom_mun") or "",
                row.get("vivpar_hab"),
                row.get("tvivpar"),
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


def package_indicator_viviendas_particulares(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    try:
        terr = require_territory(profile)
    except ValueError as exc:
        return {"ok": False, "status": "territory_missing", "message": str(exc)}
    cve = str(terr["cve_ent"]).zfill(2)[-2:]
    path = _iter_download_path(profile)
    if path is None or not path.is_file():
        return {
            "ok": False,
            "status": "xlsx_not_found",
            "message": "No hay XLSX de ITER en staging. Descargue el archivo de la entidad primero.",
        }
    try:
        _name, headers, data = read_iter_xlsx(path)
        rows, stats = municipal_vivienda_rows(headers, data, cve_ent=cve)
    except ValueError as exc:
        return {"ok": False, "status": "parse_failed", "message": str(exc)}
    if not rows:
        return {
            "ok": False,
            "status": "empty",
            "message": f"El ITER no trajo totales municipales de viviendas para la entidad {cve}.",
            "stats": stats,
        }

    last = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    year = str(last.get("program_year") or last.get("edition") or "").strip()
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
        "kind": "indicator_viviendas_particulares",
        "template_id": TEMPLATE_ID,
        "source_id": profile.get("source_id"),
        "edition": year,
        "periodo": year,
        "program_year": year,
        "cve_ent": cve,
        "slug": terr.get("slug"),
        "upc": last.get("upc"),
        "title": last.get("title"),
        "mold_file": mold_name,
        "rows": len(rows),
        "stats": stats,
        "metrics": list(DEFAULT_METRIC_KEYS),
        "created_at": _utc_now_iso(),
        "notes": (
            "Totales municipales del ITER (LOC 0000). "
            "vivpar_hab = VIVPAR_HAB. tvivpar = TVIVPAR. "
            "No incluye localidades ni el total de la entidad."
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
        "message": f"Molde de viviendas listo: {len(rows)} municipios ({package_id}).",
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "package": {"package_id": package_id, "path": str(pkg_dir)},
        "rows": len(rows),
        "stats": stats,
        "last_package": last_pkg,
    }
