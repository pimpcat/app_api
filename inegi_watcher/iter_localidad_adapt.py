"""XLSX ITER → paquete de localidades (CSV de texto, claves ya normalizadas)."""

from __future__ import annotations

import csv
import json
import logging
import re
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from openpyxl import load_workbook

from inegi_watcher.adapt import packages_root
from inegi_watcher.iter_localidad_fetch import active_cve, zip_dest
from inegi_watcher.iter_localidad_rows import iter_locality_rows, workbook_kind
from inegi_watcher.package_progress import write_package_progress
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.iter_localidades import PACKAGE_PREFIX

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _xlsx_member(zf: zipfile.ZipFile) -> zipfile.ZipInfo:
    members = [
        info
        for info in zf.infolist()
        if info.filename.lower().endswith(".xlsx")
        and "diccionario" not in info.filename.lower()
        and not info.filename.endswith("/")
    ]
    if not members:
        raise ValueError("ITER_XLSX_MISSING: el ZIP no trae un libro xlsx")
    members.sort(key=lambda info: (("iter" not in info.filename.lower()), -info.file_size))
    return members[0]


def _header_and_rows(sheet) -> Tuple[List[Any], List[Tuple[Any, ...]]]:
    rows = sheet.iter_rows(values_only=True)
    buffered: List[Tuple[Any, ...]] = []
    header: Optional[Tuple[Any, ...]] = None
    for i, row in enumerate(rows):
        if i > 25 and header is None:
            break
        values = tuple(row)
        names = [str(c or "").strip().casefold() for c in values]
        joined = " ".join(names)
        if "nom_loc" in joined and (
            "mun" in names or "cve_mun" in names or "loc" in names or "cvegeo" in names
        ):
            header = values
            break
        buffered.append(values)
    if header is None:
        raise ValueError("ITER_HEADER_ROW_MISSING")
    data = [tuple(r) for r in rows]
    return list(header), data


def read_iter_xlsx(path: Path) -> Tuple[str, List[Any], List[Tuple[Any, ...]]]:
    """Abre el XLSX de INEGI, venga suelto o dentro de un ZIP."""
    name = path.name
    book = None
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            kind = workbook_kind(zf.namelist())
            if kind == "wrapper":
                member = _xlsx_member(zf)
                payload = zf.read(member)
                name = member.filename
                book = load_workbook(BytesIO(payload), read_only=True, data_only=True)
    if book is None:
        book = load_workbook(path, read_only=True, data_only=True)
    try:
        last_error = "ITER_HEADER_ROW_MISSING"
        for sheet in book.worksheets:
            try:
                header, data = _header_and_rows(sheet)
            except ValueError as exc:
                last_error = str(exc)
                continue
            return f"{name}#{sheet.title}", header, data
        raise ValueError(last_error)
    finally:
        book.close()


def _iter_download_path(profile: Dict[str, Any]) -> Optional[Path]:
    """Ruta del XLSX o del ZIP que lo envuelve. Busca last_download y el staging."""
    last = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    candidates: List[Path] = []
    raw = str(last.get("path") or "").strip()
    if raw:
        candidates.append(Path(raw))
    year = str(last.get("program_year") or "")
    if year:
        try:
            candidates.append(zip_dest({"program_year": year, "cve_ent": active_cve(profile)}))
        except Exception:
            pass
    folders = []
    try:
        from inegi_watcher.iter_localidad_fetch import staging_iter_dir
        from inegi_watcher.download import staging_root

        folders.append(staging_iter_dir())
        folders.append(staging_root())
    except Exception:
        pass
    for folder in folders:
        if not folder.is_dir():
            continue
        for item in folder.iterdir():
            if not item.is_file():
                continue
            if item.suffix.lower() not in {".xlsx", ".xlsm", ".zip"}:
                continue
            if "iter" not in item.name.lower():
                continue
            candidates.append(item)
    seen = set()
    files: List[Path] = []
    for path in candidates:
        key = str(path)
        if key in seen or not path.is_file():
            continue
        seen.add(key)
        files.append(path)
    if not files:
        return None
    files.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    return files[0]


def package_iter_localidades(*, force: bool = False) -> Dict[str, Any]:
    del force
    profile = load_profile()
    path = _iter_download_path(profile)
    if path is None:
        return {
            "ok": False,
            "status": "error",
            "message": "No está el XLSX de ITER en staging. Descargue el archivo primero.",
        }
    last = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}

    write_package_progress(
        {
            "status": "packaging",
            "phase": "read",
            "percent": 15,
            "progress": 15,
            "message": "Leyendo el XLSX de ITER…",
            "source_id": "iter_localidades",
        }
    )
    try:
        cve = active_cve(profile)
        member, header, data = read_iter_xlsx(path)
        columns, rows, stats = iter_locality_rows(header, data, cve_ent=cve)
    except Exception as exc:  # noqa: BLE001
        logger.exception("paquete ITER")
        return {"ok": False, "status": "error", "message": str(exc)[:300]}

    if not rows:
        return {
            "ok": False,
            "status": "error",
            "message": "El XLSX no dejó localidades después de quitar totales.",
            "stats": stats,
        }

    year = str(last.get("program_year") or "")
    if not year:
        match = re.search(r"(20\d{2}|19\d{2})", path.name)
        year = match.group(1) if match else "x"
    package_id = f"{PACKAGE_PREFIX}-{year}"
    out_dir = packages_root() / package_id
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "iter_localidades.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({col: "" if row.get(col) is None else row.get(col) for col in columns})

    manifest = {
        "package_id": package_id,
        "source_id": "iter_localidades",
        "pipeline_kind": "iter_localidad",
        "target_table": "iter",
        "created_at": _utc_now_iso(),
        "cve_ent": cve,
        "program_year": year,
        "edition": last.get("edition"),
        "source_zip": str(path),
        "source_member": member,
        "source_url": last.get("url"),
        "columns": columns,
        "rows": len(rows),
        "stats": stats,
        "items": [
            {
                "amigo_key": "iter",
                "file": "iter_localidades.csv",
                "target_table": "iter",
            }
        ],
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    message = (
        f"ITER {year} · {len(rows)} localidades · "
        f"quitados nom_loc={stats['dropped_nom_loc']} "
        f"mun000={stats['dropped_mun_000']} loc0000={stats['dropped_loc_0000']}"
    )
    profile["last_package"] = {
        "at": _utc_now_iso(),
        "status": "packaged",
        "package_id": package_id,
        "package_dir": str(out_dir),
        "rows": len(rows),
        "columns": len(columns),
        "cve_ent": cve,
        "program_year": year,
        "edition": last.get("edition"),
        "stats": stats,
        "message": message,
    }
    save_profile(profile)
    write_package_progress(
        {
            "status": "packaged",
            "phase": "done",
            "percent": 100,
            "progress": 100,
            "message": message,
            "package_id": package_id,
            "source_id": "iter_localidades",
            "result_ok": True,
        }
    )
    return {
        "ok": True,
        "status": "packaged",
        "message": message,
        "package_id": package_id,
        "package_dir": str(out_dir),
        "rows": len(rows),
        "stats": stats,
        "package": {"package_id": package_id, "package_dir": str(out_dir)},
    }
