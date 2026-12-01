"""Exportación de lectura del paquete bandeja → XLSX (atributos SHP).

No modifica manifest ni amigo_key.zip: solo lee y escribe caché en
staging/exports/{package_id}.xlsx. Fuera del pipe «Correr todo».
"""

from __future__ import annotations

import re
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.deliver import load_local_manifest, resolve_package_dir
from inegi_watcher.download import staging_root


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def exports_root() -> Path:
    return staging_root() / "exports"


def _safe_sheet_name(name: str, used: set) -> str:
    raw = re.sub(r"[\[\]\*\/\\\?\:]", "_", str(name or "capa").strip()) or "capa"
    base = raw[:31]
    candidate = base
    n = 2
    while candidate.lower() in used:
        suffix = f"_{n}"
        candidate = (base[: 31 - len(suffix)] + suffix)[:31]
        n += 1
    used.add(candidate.lower())
    return candidate


def _shape_xy(shape) -> Tuple[Optional[float], Optional[float]]:
    """Centroide simple / punto: útil sin inflar el XLSX con WKT."""
    try:
        points = getattr(shape, "points", None) or []
        if not points:
            return None, None
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        return (sum(xs) / len(xs), sum(ys) / len(ys))
    except Exception:  # noqa: BLE001
        return None, None


def _zip_shp_to_rows(zip_path: Path) -> Tuple[List[str], List[List[Any]]]:
    """Lee un amigo_key.zip (SHP+sidecars) → headers + filas (attrs + x/y)."""
    import shapefile  # pyshp

    with tempfile.TemporaryDirectory(prefix="iw_pkg_xlsx_") as tmp:
        tmp_p = Path(tmp)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(tmp_p)
        shp = next(tmp_p.rglob("*.shp"), None)
        if shp is None:
            raise ValueError(f"SHP_MISSING_IN_ZIP:{zip_path.name}")
        encoding = "utf-8"
        cpg = shp.with_suffix(".cpg")
        if cpg.is_file():
            try:
                encoding = cpg.read_text(encoding="ascii", errors="ignore").strip() or "utf-8"
            except Exception:  # noqa: BLE001
                encoding = "utf-8"
        # pyshp: stem sin extensión; encoding del .cpg si existe
        try:
            reader = shapefile.Reader(
                str(shp.with_suffix("")),
                encoding=encoding,
                encodingErrors="replace",
            )
        except TypeError:
            # pyshp antiguo sin encodingErrors
            reader = shapefile.Reader(str(shp.with_suffix("")), encoding=encoding)
        try:
            field_names = [f[0] for f in reader.fields[1:]]  # skip DeletionFlag
            headers = list(field_names) + ["x", "y"]
            rows: List[List[Any]] = []
            for sr in reader.iterShapeRecords():
                attrs = list(sr.record)
                flat = []
                for v in attrs:
                    if isinstance(v, bytes):
                        try:
                            flat.append(v.decode(encoding, errors="replace"))
                        except Exception:  # noqa: BLE001
                            flat.append(v.decode("latin-1", errors="replace"))
                    else:
                        flat.append(v)
                x, y = _shape_xy(sr.shape)
                flat.extend([x, y])
                rows.append(flat)
            return headers, rows
        finally:
            try:
                reader.close()
            except Exception:  # noqa: BLE001
                pass


def build_package_xlsx(
    *,
    package_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Genera (o reutiliza) XLSX multi-hoja desde los ZIP del paquete.
    Una hoja por amigo_key. No toca el contenido del paquete.
    """
    pkg_dir = resolve_package_dir(package_id=package_id, package_dir=package_dir)
    manifest = load_local_manifest(pkg_dir)
    pid = str(manifest.get("package_id") or pkg_dir.name).strip() or pkg_dir.name

    out_dir = exports_root()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{pid}.xlsx"

    if out_path.is_file() and not force:
        return {
            "ok": True,
            "status": "export_cached",
            "package_id": pid,
            "package_dir": str(pkg_dir),
            "xlsx_path": str(out_path),
            "bytes": out_path.stat().st_size,
            "cached": True,
            "message": "XLSX ya generado (caché). Use force=true para regenerar.",
        }

    # Paquete indicador: el molde ya es XLSX descargable.
    mold_name = str(manifest.get("mold_file") or "").strip()
    kind_m = str(manifest.get("kind") or "")
    if mold_name or kind_m in (
        "indicator_poblacion",
        "indicator_crecimiento",
        "indicator_edad_mediana",
    ):
        mold_path = pkg_dir / (
            mold_name
            or f"molde_{manifest.get('template_id') or 'socio_poblacion'}.xlsx"
        )
        if not mold_path.is_file():
            cands = list(pkg_dir.glob("molde_*.xlsx"))
            if not cands:
                raise ValueError(f"INDICATOR_MOLD_MISSING:{pkg_dir}")
            mold_path = cands[0]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(mold_path.read_bytes())
        return {
            "ok": True,
            "status": "export_ready",
            "package_id": pid,
            "package_dir": str(pkg_dir),
            "xlsx_path": str(out_path),
            "bytes": out_path.stat().st_size,
            "cached": False,
            "sheets": [{"amigo_key": "molde", "sheet": "molde", "file": mold_path.name}],
            "built_at": _utc_now_iso(),
            "message": f"Molde indicador listo desde {mold_path.name}.",
        }

    items = manifest.get("items") or []
    if not isinstance(items, list) or not items:
        raise ValueError("MANIFEST_EMPTY_ITEMS")

    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    used_sheets: set = set()
    sheets_meta: List[Dict[str, Any]] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        amigo_key = str(item.get("amigo_key") or item.get("key") or "").strip()
        file_name = str(item.get("file") or item.get("zip") or "").strip()
        if not amigo_key and file_name:
            amigo_key = Path(file_name).stem
        if not file_name:
            file_name = f"{amigo_key}.zip" if amigo_key else ""
        if not file_name:
            continue
        zip_path = pkg_dir / file_name
        if not zip_path.is_file():
            alt = next(pkg_dir.glob(f"{amigo_key}.zip"), None) if amigo_key else None
            if alt is None:
                raise ValueError(f"PACKAGE_ZIP_MISSING:{file_name}")
            zip_path = alt

        headers, rows = _zip_shp_to_rows(zip_path)
        sheet_name = _safe_sheet_name(amigo_key or zip_path.stem, used_sheets)
        ws = wb.create_sheet(title=sheet_name)
        ws.append(headers)
        for row in rows:
            ws.append(row)
        sheets_meta.append(
            {
                "amigo_key": amigo_key or zip_path.stem,
                "sheet": sheet_name,
                "file": zip_path.name,
                "rows": len(rows),
                "columns": len(headers),
            }
        )

    if not sheets_meta:
        raise ValueError("NO_LAYERS_TO_EXPORT")

    # atomic replace
    tmp_path = out_path.with_suffix(".xlsx.partial")
    if tmp_path.is_file():
        tmp_path.unlink()
    wb.save(tmp_path)
    tmp_path.replace(out_path)

    return {
        "ok": True,
        "status": "export_ready",
        "package_id": pid,
        "package_dir": str(pkg_dir),
        "xlsx_path": str(out_path),
        "bytes": out_path.stat().st_size,
        "cached": False,
        "sheets": sheets_meta,
        "built_at": _utc_now_iso(),
        "message": f"XLSX listo ({len(sheets_meta)} hoja(s)) desde paquete {pid}.",
    }


def ensure_package_xlsx(
    *,
    package_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    force: bool = False,
) -> Path:
    """Devuelve Path al XLSX (genera si falta)."""
    payload = build_package_xlsx(
        package_id=package_id, package_dir=package_dir, force=force
    )
    path = Path(str(payload["xlsx_path"]))
    if not path.is_file():
        raise ValueError(f"EXPORT_XLSX_MISSING:{path}")
    return path
