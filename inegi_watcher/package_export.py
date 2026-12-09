"""Exportación de lectura del paquete bandeja → XLSX (atributos SHP).

No modifica manifest ni amigo_key.zip: solo lee y escribe caché en
staging/exports/{package_id}.xlsx. Fuera del pipe «Correr todo».
"""

from __future__ import annotations

import csv
import re
import tempfile
import threading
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


def _csv_to_rows(path: Path) -> Tuple[List[str], List[List[str]]]:
    """Lee el CSV del paquete como texto, para no perder ceros en las claves."""
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise ValueError(f"CSV_VACIO:{path.name}") from exc
        rows = [list(row) for row in reader]
    return [str(col) for col in header], rows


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


# Punto / multipunto. Polígono y línea no se recorren: el XLSX es de atributos.
_POINT_TYPES = {1, 8, 11, 18, 21, 28}
_ILLEGAL_XLSX = re.compile(r"[\000-\010\013\014\016-\037]")
_EXPORT_LOCK = threading.Lock()


def _shape_xy(shape) -> Tuple[Optional[float], Optional[float]]:
    """Solo capas de puntos: la primera coordenada, sin recorrer anillos."""
    try:
        points = getattr(shape, "points", None) or []
        if not points:
            return None, None
        x, y = points[0][0], points[0][1]
        return (float(x), float(y))
    except Exception:  # noqa: BLE001
        return None, None


def _xlsx_cell(value: Any, encoding: str) -> Any:
    if isinstance(value, bytes):
        try:
            value = value.decode(encoding, errors="replace")
        except Exception:  # noqa: BLE001
            value = value.decode("latin-1", errors="replace")
    if isinstance(value, str):
        return _ILLEGAL_XLSX.sub("", value)
    return value


def _zip_shp_to_rows(zip_path: Path) -> Tuple[List[str], List[List[Any]]]:
    """Lee un amigo_key.zip.

    Polígono y línea: todas las columnas del DBF, sin geometría.
    Punto: las mismas columnas más x/y del punto.
    """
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
        try:
            reader = shapefile.Reader(
                str(shp.with_suffix("")),
                encoding=encoding,
                encodingErrors="replace",
            )
        except TypeError:
            reader = shapefile.Reader(str(shp.with_suffix("")), encoding=encoding)
        try:
            field_names = [str(f[0]).strip() for f in reader.fields[1:]]
            is_point = int(getattr(reader, "shapeType", 0) or 0) in _POINT_TYPES
            headers = list(field_names) + (["x", "y"] if is_point else [])
            rows: List[List[Any]] = []
            if is_point:
                for sr in reader.iterShapeRecords():
                    flat = [_xlsx_cell(v, encoding) for v in sr.record]
                    x, y = _shape_xy(sr.shape)
                    flat.extend([x, y])
                    rows.append(flat)
            else:
                # iterRecords no abre los anillos del polígono.
                for rec in reader.iterRecords():
                    rows.append([_xlsx_cell(v, encoding) for v in rec])
            return headers, rows
        finally:
            try:
                reader.close()
            except Exception:  # noqa: BLE001
                pass


_INDICATOR_KINDS = frozenset(
    {
        "indicator_poblacion",
        "indicator_crecimiento",
        "indicator_edad_mediana",
        "indicator_escolaridad",
        "indicator_analfabetismo",
        "indicator_poblacion_ocupada",
        "indicator_caracteristicas_economicas",
        "indicator_unidades_economicas",
        "indicator_superficie_agricultura",
        "indicator_inversion_publica",
        "indicator_instituciones_admin",
        "indicator_habitantes_por_policia",
        "indicator_nacimientos",
        "indicator_defunciones",
        "indicator_unidades_medicas",
    }
)


def _normalize_mold_scope(mold: str) -> str:
    scope = (mold or "municipal").strip().lower() or "municipal"
    if scope in ("nacional", "national", "nat", "__nacional", "_nacional"):
        return "nacional"
    return "municipal"


def _resolve_indicator_mold_path(
    pkg_dir: Path, manifest: Dict[str, Any], *, mold: str = "municipal"
) -> Path:
    """Selecciona molde municipal (default) o nacional si el paquete lo trae."""
    scope = _normalize_mold_scope(mold)
    if scope == "nacional":
        nat_name = str(manifest.get("mold_file_nacional") or "").strip()
        if nat_name:
            cand = pkg_dir / nat_name
            if cand.is_file():
                return cand
        cands = list(pkg_dir.glob("molde_*__nacional.xlsx"))
        if cands:
            return cands[0]
        raise ValueError(f"INDICATOR_MOLD_NACIONAL_MISSING:{pkg_dir}")

    mold_name = str(manifest.get("mold_file") or "").strip()
    mold_path = pkg_dir / (
        mold_name or f"molde_{manifest.get('template_id') or 'socio_poblacion'}.xlsx"
    )
    if mold_path.is_file():
        return mold_path
    cands = [
        p
        for p in pkg_dir.glob("molde_*.xlsx")
        if "__nacional" not in p.name.lower()
    ]
    if not cands:
        raise ValueError(f"INDICATOR_MOLD_MISSING:{pkg_dir}")
    return cands[0]


def _xlsx_header_cells(path: Path) -> Tuple[str, ...]:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True)
    try:
        row = next(wb.active.iter_rows(max_row=1, values_only=True), None)
        return tuple(str(c or "").strip().lower() for c in (row or ()))
    finally:
        wb.close()


def _export_cache_matches_mold(path: Path, *, mold_scope: str, kind: str) -> bool:
    """Evita servir caché envenenada (p. ej. cve_mun bajo nombre __nacional)."""
    if not path.is_file():
        return False
    if kind not in (
        "indicator_nacimientos",
        "indicator_defunciones",
        "indicator_escolaridad",
        "indicator_analfabetismo",
        "indicator_poblacion_ocupada",
    ):
        return True
    try:
        headers = set(_xlsx_header_cells(path))
    except Exception:  # noqa: BLE001
        return False
    if mold_scope == "nacional":
        return "ent" in headers and "cve_mun" not in headers
    return "cve_mun" in headers and "ent" not in headers


def build_package_xlsx(
    *,
    package_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    force: bool = False,
    mold: str = "municipal",
) -> Dict[str, Any]:
    """
    Genera (o reutiliza) XLSX multi-hoja desde los ZIP del paquete.
    Una hoja por amigo_key. No toca el contenido del paquete.

    Para indicadores ENR: ``mold=municipal|nacional`` elige cuál xlsx devolver.
    """
    pkg_dir = resolve_package_dir(package_id=package_id, package_dir=package_dir)
    manifest = load_local_manifest(pkg_dir)
    pid = str(manifest.get("package_id") or pkg_dir.name).strip() or pkg_dir.name
    mold_scope = _normalize_mold_scope(mold)
    mold_name = str(manifest.get("mold_file") or "").strip()
    kind_m = str(manifest.get("kind") or "")
    is_indicator = bool(mold_name) or kind_m in _INDICATOR_KINDS

    out_dir = exports_root()
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = "__nacional" if mold_scope == "nacional" else ""
    out_path = out_dir / f"{pid}{suffix}.xlsx"

    # Indicadores: el molde del paquete es la fuente de verdad (archivos chicos).
    # No reutilizar exports/*.xlsx a ciegas: un caché viejo puede mezclar municipal
    # bajo nombre __nacional.
    if is_indicator:
        mold_path = _resolve_indicator_mold_path(pkg_dir, manifest, mold=mold_scope)
        if (
            not force
            and out_path.is_file()
            and _export_cache_matches_mold(
                out_path, mold_scope=mold_scope, kind=kind_m
            )
            and out_path.stat().st_size == mold_path.stat().st_size
        ):
            return {
                "ok": True,
                "status": "export_cached",
                "package_id": pid,
                "package_dir": str(pkg_dir),
                "xlsx_path": str(out_path),
                "bytes": out_path.stat().st_size,
                "cached": True,
                "mold": mold_scope,
                "source_mold": mold_path.name,
                "sheets": [
                    {"amigo_key": "molde", "sheet": "molde", "file": mold_path.name}
                ],
                "message": f"XLSX caché OK ({mold_path.name}).",
            }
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
            "mold": mold_scope,
            "source_mold": mold_path.name,
            "sheets": [{"amigo_key": "molde", "sheet": "molde", "file": mold_path.name}],
            "built_at": _utc_now_iso(),
            "message": f"Molde indicador listo desde {mold_path.name}.",
        }

    if out_path.is_file() and not force:
        return {
            "ok": True,
            "status": "export_cached",
            "package_id": pid,
            "package_dir": str(pkg_dir),
            "xlsx_path": str(out_path),
            "bytes": out_path.stat().st_size,
            "cached": True,
            "mold": mold_scope,
            "message": "XLSX ya generado (caché). Use force=true para regenerar.",
        }

    # Un solo armado a la vez: varios clics no vuelven a leer el mismo shape.
    with _EXPORT_LOCK:
        if out_path.is_file() and not force:
            return {
                "ok": True,
                "status": "export_cached",
                "package_id": pid,
                "package_dir": str(pkg_dir),
                "xlsx_path": str(out_path),
                "bytes": out_path.stat().st_size,
                "cached": True,
                "mold": mold_scope,
                "message": "XLSX ya generado (caché). Use force=true para regenerar.",
            }
        return _write_package_xlsx(
            pkg_dir=pkg_dir,
            manifest=manifest,
            pid=pid,
            out_path=out_path,
            mold_scope=mold_scope,
        )


def _write_package_xlsx(
    *,
    pkg_dir: Path,
    manifest: Dict[str, Any],
    pid: str,
    out_path: Path,
    mold_scope: str,
) -> Dict[str, Any]:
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

        if zip_path.suffix.lower() == ".csv":
            headers, rows = _csv_to_rows(zip_path)
        else:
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
        "mold": mold_scope,
        "sheets": sheets_meta,
        "built_at": _utc_now_iso(),
        "message": f"XLSX listo ({len(sheets_meta)} hoja(s)) desde paquete {pid}.",
    }


def ensure_package_xlsx(
    *,
    package_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    force: bool = False,
    mold: str = "municipal",
) -> Path:
    """Devuelve Path al XLSX (genera si falta)."""
    payload = build_package_xlsx(
        package_id=package_id,
        package_dir=package_dir,
        force=force,
        mold=mold,
    )
    path = Path(str(payload["xlsx_path"]))
    if not path.is_file():
        raise ValueError(f"EXPORT_XLSX_MISSING:{path}")
    return path
