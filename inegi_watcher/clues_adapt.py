"""CLUES: XLSX nacional → SHP c_clues (filtro cve_ent + sin BAJA)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from inegi_watcher.clues_fetch import latest_clues_xlsx_path
from inegi_watcher.context import get_source_id
from inegi_watcher.download import staging_root
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources import package_prefix
from inegi_watcher.territory import require_territory

AMIGO_KEY = "c_clues"

_SHP_SIDECARS = (
    ".shp",
    ".shx",
    ".dbf",
    ".prj",
    ".cpg",
    ".sbn",
    ".sbx",
)

# Atributos de geo.c_clues (sin gid / the_geom). El SHP debe replicar la tabla.
TABLE_ATTR_COLUMNS: Tuple[str, ...] = (
    "x",
    "y",
    "clues",
    "cve_inst",
    "nom_insti",
    "cve_ent",
    "ent",
    "cve_mun",
    "mun",
    "cve_loc",
    "loc",
    "cve_juris",
    "juris",
    "cve_tipoes",
    "nom_est",
    "cve_tipolo",
    "nom_tipolo",
    "cve_subtip",
    "nom_subtip",
    "nom_uni",
    "nom_comer",
    "cve_vial",
    "tipo_vial",
    "vial",
    "num_ext",
    "num_int",
    "cve_tipoas",
    "tipo_ase",
    "asenta",
    "cp",
    "ref_domi",
    "cve_status",
    "status_ope",
    "rfc_esta",
    "tel_esta1",
    "ext_esta1",
    "tel_esta2",
    "ext_esta2",
    "fecha_cons",
    "fech_incio",
    "cve_unimov",
    "unimovil",
    "unimovil_e",
    "unimov_mod",
    "cve_unim_1",
    "unimovilp",
    "cve_unitip",
    "unimov_tip",
    "cve_unim_2",
    "unimovil_t",
    "cve_insadm",
    "nom_insadm",
    "cve_nivate",
    "nivate",
    "cve_estrun",
    "estruni",
    "cve_tipobr",
    "tipobra",
    "cve_propin",
    "proinm",
    "obs_regi",
    "cve_ultmov",
    "ultmov",
    "fecha_ultm",
    "com_vali",
    "cve_motbaj",
    "motbaja",
    "fecha_baja",
)

# Equivalencia oficial XLSX → geo.c_clues (68 attrs). Incluye alias DGIS largos.
# Varias claves pueden apuntar a la misma columna BD.
EXCEL_TO_DB: Dict[str, str] = {
    # Identificación
    "clues": "clues",
    "clave_institucion": "cve_inst",
    "clave_de_la_institucion": "cve_inst",
    "clave_de_institucion": "cve_inst",
    "nombre_de_la_institucion": "nom_insti",
    "nombre_institucion": "nom_insti",
    "clave_de_la_entidad": "cve_ent",
    "clave_entidad": "cve_ent",
    "nombre_de_la_entidad": "ent",
    "nombre_entidad": "ent",
    "entidad": "ent",
    "clave_del_municipio": "cve_mun",
    "clave_municipio": "cve_mun",
    "nombre_del_municipio": "mun",
    "nombre_municipio": "mun",
    "municipio": "mun",
    "clave_de_la_localidad": "cve_loc",
    "clave_localidad": "cve_loc",
    "nombre_de_la_localidad": "loc",
    "nombre_localidad": "loc",
    "localidad": "loc",
    "clave_de_la_jurisdiccion": "cve_juris",
    "clave_jurisdiccion": "cve_juris",
    "nombre_de_la_jurisdiccion": "juris",
    "nombre_jurisdiccion": "juris",
    "jurisdiccion": "juris",
    # Tipo establecimiento / tipología / subtipología (orden BD)
    "clave_de_tipo_establecimiento": "cve_tipoes",
    "clave_tipo_establecimiento": "cve_tipoes",
    "clave_del_tipo_establecimiento": "cve_tipoes",
    "nombre_de_tipo_establecimiento": "nom_est",
    "nombre_tipo_establecimiento": "nom_est",
    "clave_de_tipologia": "cve_tipolo",
    "clave_tipologia": "cve_tipolo",
    "nombre_de_tipologia": "nom_tipolo",
    "nombre_tipologia": "nom_tipolo",
    "clave_de_subtipologia": "cve_subtip",
    "clave_subtipologia": "cve_subtip",
    "nombre_de_subtipologia": "nom_subtip",
    "nombre_subtipologia": "nom_subtip",
    "clave_de_clasificacion_pertenencia": "cve_subtip",
    "nombre_de_la_unidad": "nom_uni",
    "nombre_unidad": "nom_uni",
    "nombre_comercial": "nom_comer",
    # Domicilio
    "clave_tipo_vialidad": "cve_vial",
    "clave_de_tipo_de_vialidad": "cve_vial",
    "clave_de_tipo_vialidad": "cve_vial",
    "tipo_vialidad": "tipo_vial",
    "tipo_de_vialidad": "tipo_vial",
    "vialidad": "vial",
    "numero_exterior": "num_ext",
    "numero_interior": "num_int",
    "clave_tipo_asentamiento": "cve_tipoas",
    "clave_de_tipo_de_asentamiento": "cve_tipoas",
    "clave_de_tipo_asentamiento": "cve_tipoas",
    "tipo_asentamiento": "tipo_ase",
    "tipo_de_asentamiento": "tipo_ase",
    "asentamiento": "asenta",
    "codigo_postal": "cp",
    "referencia_domicilio": "ref_domi",
    "referencia_domiciliaria": "ref_domi",
    "referencia_de_ubicacion": "ref_domi",
    "referencias_del_domicilio": "ref_domi",
    # Operación / contacto (headers reales DGIS 202610)
    "clave_de_estado_de_operacion": "cve_status",
    "clave_estado_de_operacion": "cve_status",
    "clave_de_estatus_de_operacion": "cve_status",
    "clave_estatus_de_operacion": "cve_status",
    "nombre_de_estado_de_operacion": "status_ope",
    "nombre_estado_de_operacion": "status_ope",
    "nombre_de_estatus_de_operacion": "status_ope",
    "estatus_de_operacion": "status_ope",
    "rfc_de_la_unidad": "rfc_esta",
    "rfc_del_establecimiento": "rfc_esta",
    "rfc": "rfc_esta",
    "telefono_de_la_unidad": "tel_esta1",
    "telefono_1": "tel_esta1",
    "telefono1": "tel_esta1",
    "telefono_1_del_establecimiento": "tel_esta1",
    "extension_de_la_unidad": "ext_esta1",
    "extension_1": "ext_esta1",
    "extension1": "ext_esta1",
    "extension_telefonica_1_del_establecimiento": "ext_esta1",
    "telefono_2_de_la_unidad": "tel_esta2",
    "telefono_2": "tel_esta2",
    "telefono2": "tel_esta2",
    "telefono_2_del_establecimiento": "tel_esta2",
    "extension_2_de_la_unidad": "ext_esta2",
    "extension_2": "ext_esta2",
    "extension2": "ext_esta2",
    "extension_telefonica_2_del_establecimiento": "ext_esta2",
    "fecha_de_construccion": "fecha_cons",
    "fecha_de_inicio_de_operacion": "fech_incio",
    # Unidad móvil (headers reales DGIS)
    "clave_unidad_movil": "cve_unimov",
    "clave_de_unidad_movil": "cve_unimov",
    "clave_unidad_movil_marca": "cve_unimov",
    "nombre_unidad_movil": "unimovil",
    "unidad_movil": "unimovil",
    "unidad_movil_marca": "unimovil",
    "establecimiento_unidad_movil": "unimovil_e",
    "unidad_movil_especifica": "unimovil_e",
    "unidad_movil_especifique": "unimovil_e",
    "unidad_movil_marca_especifica": "unimovil_e",
    "modelo_unidad_movil": "unimov_mod",
    "unidad_movil_modelo": "unimov_mod",
    "clave_programa_unidad_movil": "cve_unim_1",
    "clave_de_unidad_movil_programa": "cve_unim_1",
    "clave_unidad_movil_programa": "cve_unim_1",
    "programa_unidad_movil": "unimovilp",
    "unidad_movil_programa": "unimovilp",
    "clave_tipo_unidad_movil": "cve_unitip",
    "clave_de_tipo_de_unidad_movil": "cve_unitip",
    "clave_unidad_movil_tipo": "cve_unitip",
    "tipo_unidad_movil": "unimov_tip",
    "tipo_de_unidad_movil": "unimov_tip",
    "unidad_movil_tipo": "unimov_tip",
    "clave_tipologia_unidad_movil": "cve_unim_2",
    "clave_de_unidad_movil_tipo": "cve_unim_2",
    "clave_unidad_movil_tipologia": "cve_unim_2",
    "tipologia_unidad_movil": "unimovil_t",
    "unidad_movil_tipologia": "unimovil_t",
    # Institución administradora / nivel / estrato / obra / inmueble
    "clave_institucion_administradora": "cve_insadm",
    "clave_de_institucion_administradora": "cve_insadm",
    "clave_de_la_ins_adm": "cve_insadm",
    "nombre_institucion_administradora": "nom_insadm",
    "nombre_de_la_institucion_administradora": "nom_insadm",
    "nombre_de_institucion_administradora": "nom_insadm",
    "nombre_de_la_ins_adm": "nom_insadm",
    "clave_nivel_de_atencion": "cve_nivate",
    "clave_de_nivel_de_atencion": "cve_nivate",
    "clave_nivel_atencion": "cve_nivate",
    "nivel_de_atencion": "nivate",
    "nombre_de_nivel_de_atencion": "nivate",
    "nivel_atencion": "nivate",
    "clave_estrato_unidad": "cve_estrun",
    "clave_de_estrato_de_la_unidad": "cve_estrun",
    "estrato_unidad": "estruni",
    "nombre_de_estrato_de_la_unidad": "estruni",
    "clave_tipo_obra": "cve_tipobr",
    "clave_de_tipo_de_obra": "cve_tipobr",
    "tipo_obra": "tipobra",
    "nombre_de_tipo_de_obra": "tipobra",
    "clave_propiedad_del_inmueble": "cve_propin",
    "clave_de_propiedad_del_inmueble": "cve_propin",
    "propiedad_del_inmueble": "proinm",
    "nombre_de_propiedad_del_inmueble": "proinm",
    "observaciones_de_registro": "obs_regi",
    "observaciones_al_registro": "obs_regi",
    "observaciones": "obs_regi",
    # Movimientos / baja
    "clave_ultimo_movimiento": "cve_ultmov",
    "clave_de_ultimo_movimiento": "cve_ultmov",
    "ultimo_movimiento": "ultmov",
    "fecha_de_ultimo_movimiento": "fecha_ultm",
    "fecha_ultimo_movimiento": "fecha_ultm",
    "comentario_de_validacion": "com_vali",
    "comentarios_de_la_validacion": "com_vali",
    "clave_motivo_de_baja": "cve_motbaj",
    "clave_de_motivo_de_baja": "cve_motbaj",
    "clave_motivo_baja": "cve_motbaj",
    "motivo_de_baja": "motbaja",
    "motivo_baja": "motbaja",
    "fecha_de_baja": "fecha_baja",
    "fecha_efectiva_de_baja": "fecha_baja",
    # Coordenadas
    "latitud": "y",
    "longitud": "x",
}

PACKAGE_FIELDS = TABLE_ATTR_COLUMNS


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm_header(h: Any) -> str:
    s = str(h or "").strip().lower()
    s = (
        s.replace("á", "a")
        .replace("é", "e")
        .replace("í", "i")
        .replace("ó", "o")
        .replace("ú", "u")
        .replace("ü", "u")
        .replace("ñ", "n")
    )
    s = re.sub(r"[^a-z0-9]+", "_", s)
    return s.strip("_")


def _pad(val: Any, width: int) -> str:
    s = re.sub(r"\D", "", str(val or ""))
    if not s:
        return ""
    return s.zfill(width)[-width:]


def packages_root() -> Path:
    return staging_root() / "packages"


def _exclude_movimientos(profile: Dict[str, Any]) -> set[str]:
    raw = profile.get("exclude_ultimo_movimiento") or ["BAJA"]
    out: set[str] = set()
    if isinstance(raw, (list, tuple, set)):
        for x in raw:
            t = str(x or "").strip().upper()
            if t:
                out.add(t)
    elif raw:
        out.add(str(raw).strip().upper())
    return out or {"BAJA"}


def _resolve_db_column(header: Any) -> Optional[str]:
    """Resuelve encabezado Excel → columna BD (exacto, sin DE, o ya abreviado)."""
    key = _norm_header(header)
    if not key:
        return None
    if key in EXCEL_TO_DB:
        return EXCEL_TO_DB[key]
    # Quitar "de_" repetidos: "clave_de_la_institucion" ya cubierto; también
    # "clave_de_institucion" vs variantes.
    compact = re.sub(r"_de_(la|el|los|las)_", "_", key)
    compact = re.sub(r"_de_", "_", compact)
    if compact in EXCEL_TO_DB:
        return EXCEL_TO_DB[compact]
    if key in TABLE_ATTR_COLUMNS:
        return key
    if compact in TABLE_ATTR_COLUMNS:
        return compact
    return None


def _build_header_map(headers: Iterable[Any]) -> Dict[int, str]:
    """índice Excel → nombre DB (1 columna BD por primer encabezado que gane)."""
    mapping: Dict[int, str] = {}
    used_db: set[str] = set()
    for idx, h in enumerate(headers):
        db = _resolve_db_column(h)
        if not db or db in used_db:
            continue
        mapping[idx] = db
        used_db.add(db)
    return mapping


def _empty_table_props() -> Dict[str, Any]:
    """Schema fijo 68 attrs. Strings vacías (no null) → ogr/DBF no pierde tipos."""
    return {k: "" for k in TABLE_ATTR_COLUMNS}


def _to_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(str(val).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None


def xlsx_to_features(
    xlsx_path: Path,
    *,
    cve_ent: str,
    exclude_mov: Optional[Iterable[str]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Lee XLSX → features GeoJSON (Point 4326) filtrados."""
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("openpyxl requerido para CLUES") from exc

    ent = _pad(cve_ent, 2)
    exclude = {str(x).strip().upper() for x in (exclude_mov or ["BAJA"]) if x}

    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    try:
        headers = list(next(rows))
    except StopIteration:
        wb.close()
        return [], {"total_rows": 0, "kept": 0, "message": "XLSX vacío"}

    colmap = _build_header_map(headers)
    # índices directos por nombre DB
    inv = {v: k for k, v in colmap.items()}
    idx_ent = inv.get("cve_ent")
    idx_mov = inv.get("ultmov")
    idx_x = inv.get("x")
    idx_y = inv.get("y")
    # fallback por encabezado crudo
    if idx_ent is None:
        for i, h in enumerate(headers):
            if _norm_header(h) == "clave_de_la_entidad":
                idx_ent = i
                colmap[i] = "cve_ent"
                break
    if idx_mov is None:
        for i, h in enumerate(headers):
            if _norm_header(h) == "ultimo_movimiento":
                idx_mov = i
                colmap[i] = "ultmov"
                break
    if idx_x is None or idx_y is None:
        for i, h in enumerate(headers):
            n = _norm_header(h)
            if n == "longitud" and idx_x is None:
                idx_x = i
                colmap[i] = "x"
            elif n == "latitud" and idx_y is None:
                idx_y = i
                colmap[i] = "y"

    stats = {
        "total_rows": 0,
        "ent_match": 0,
        "excluded_baja": 0,
        "missing_coords": 0,
        "kept": 0,
        "by_ultmov": {},
        "headers_mapped": {str(headers[i]): db for i, db in sorted(colmap.items())},
        "unmapped_headers": [
            str(h)
            for i, h in enumerate(headers)
            if i not in colmap and str(h or "").strip()
        ],
    }

    features: List[Dict[str, Any]] = []
    for row in rows:
        stats["total_rows"] += 1
        if not row:
            continue
        row_ent = _pad(row[idx_ent] if idx_ent is not None else "", 2)
        if row_ent != ent:
            continue
        stats["ent_match"] += 1

        mov = ""
        if idx_mov is not None:
            mov = str(row[idx_mov] or "").strip().upper()
        stats["by_ultmov"][mov or "(vacío)"] = (
            stats["by_ultmov"].get(mov or "(vacío)", 0) + 1
        )
        if mov and mov in exclude:
            stats["excluded_baja"] += 1
            continue

        lon = _to_float(row[idx_x] if idx_x is not None else None)
        lat = _to_float(row[idx_y] if idx_y is not None else None)
        if lon is None or lat is None:
            stats["missing_coords"] += 1
            continue
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            stats["missing_coords"] += 1
            continue

        # Siempre las 68 columnas de geo.c_clues ("" si vacío) → SHP/DBF completo.
        props = _empty_table_props()
        for i, db in colmap.items():
            if i >= len(row) or db not in props:
                continue
            val = row[i]
            if val is None or val == "":
                continue
            if db == "cve_ent":
                props[db] = _pad(val, 2)
            elif db == "cve_mun":
                props[db] = _pad(val, 3)
            elif db == "cve_loc":
                props[db] = _pad(val, 4)
            elif db in ("x", "y"):
                f = _to_float(val)
                if f is not None:
                    props[db] = f
            else:
                props[db] = str(val).strip()

        props["cve_ent"] = ent
        props["x"] = lon
        props["y"] = lat
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": props,
            }
        )
        stats["kept"] += 1

    stats["table_attr_columns"] = len(TABLE_ATTR_COLUMNS)
    stats["mapped_db_columns"] = sorted(set(colmap.values()))
    stats["mapped_db_count"] = len(set(colmap.values()))
    # Muestra de no-vacíos en memoria (antes de ogr) para diagnosticar pérdidas SHP.
    if features:
        sample = features[0]["properties"]
        stats["sample_clues"] = sample.get("clues")
        stats["sample_nonempty"] = {
            k: sample[k]
            for k in ("clues", "ent", "mun", "loc", "nom_insti", "nom_comer", "ultmov")
            if str(sample.get(k) or "").strip()
        }
        nonempty_counts: Dict[str, int] = {}
        for feat in features:
            for k, v in (feat.get("properties") or {}).items():
                if v is None or v == "":
                    continue
                nonempty_counts[k] = nonempty_counts.get(k, 0) + 1
        stats["nonempty_attr_counts"] = {
            k: nonempty_counts.get(k, 0) for k in ("ent", "mun", "loc", "nom_insti", "clues")
        }
    wb.close()
    return features, stats


def _features_to_shp(features: List[Dict[str, Any]], dest_dir: Path, stem: str = AMIGO_KEY) -> Path:
    """CSV (attrs) → SHP vía ogr2ogr. Más fiable que GeoJSON con muchos null."""
    import csv

    ogr = shutil.which("ogr2ogr")
    if not ogr:
        raise RuntimeError("ogr2ogr no está en PATH (requerido para CLUES)")
    dest_dir.mkdir(parents=True, exist_ok=True)
    for ext in _SHP_SIDECARS:
        p = dest_dir / f"{stem}{ext}"
        if p.exists():
            p.unlink()

    csv_path = dest_dir / f"{stem}.csv"
    fieldnames = list(TABLE_ATTR_COLUMNS)
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for feat in features:
            props = dict(feat.get("properties") or {})
            row: Dict[str, Any] = {}
            for k in fieldnames:
                v = props.get(k)
                if v is None:
                    row[k] = ""
                else:
                    row[k] = v
            writer.writerow(row)

    out_shp = dest_dir / f"{stem}.shp"
    cmd = [
        ogr,
        "-f",
        "ESRI Shapefile",
        "-lco",
        "ENCODING=UTF-8",
        "-a_srs",
        "EPSG:4326",
        "-oo",
        "X_POSSIBLE_NAMES=x",
        "-oo",
        "Y_POSSIBLE_NAMES=y",
        "-oo",
        "KEEP_GEOM_COLUMNS=YES",
        "-oo",
        "AUTODETECT_TYPE=NO",
        str(out_shp),
        str(csv_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0 or not out_shp.is_file():
        raise RuntimeError(
            f"ogr2ogr CSV→SHP falló ({proc.returncode}): "
            f"{(proc.stderr or proc.stdout)[:800]}"
        )
    return out_shp


def _zip_shp(shp: Path, zip_path: Path) -> Path:
    stem = shp.stem
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for ext in _SHP_SIDECARS:
            p = shp.parent / f"{stem}{ext}"
            if p.is_file():
                zf.write(p, arcname=p.name)
    return zip_path


def _safe_package_id(edition: Optional[str], cve_ent: str, upc: str) -> str:
    prefix = package_prefix(get_source_id()) or "clues"
    if prefix in ("mg", "pkg", ""):
        prefix = "clues"
    ed = re.sub(r"[^0-9A-Za-z]+", "", str(edition or "na"))[:12] or "na"
    upc_s = re.sub(r"[^0-9A-Za-z]+", "", str(upc or "x"))[:16] or "x"
    return f"{prefix}-{ed}-{cve_ent}-{upc_s}"


def package_clues_c_clues(
    *,
    xlsx_path: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """XLSX → filtro territorio/BAJA → c_clues.zip (paquete Visor)."""
    profile = load_profile()
    sid = get_source_id()
    terr = require_territory(profile)

    path: Optional[Path] = Path(xlsx_path) if xlsx_path else latest_clues_xlsx_path(profile)
    if not path or not path.is_file():
        return {
            "ok": False,
            "status": "no_xlsx",
            "message": "Sin XLSX CLUES en staging; descargue o suba el catálogo.",
        }

    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    edition = str(ld.get("edition") or latest.get("edition") or "").strip() or None
    upc = str(ld.get("upc") or latest.get("upc") or path.stem).strip()
    package_id = _safe_package_id(edition, terr["cve_ent"], upc)
    pkg_dir = packages_root() / package_id
    zip_out = pkg_dir / f"{AMIGO_KEY}.zip"
    manifest_path = pkg_dir / "manifest.json"

    if zip_out.is_file() and manifest_path.is_file() and not force:
        return {
            "ok": True,
            "status": "already_packaged",
            "message": f"Paquete ya existe: {package_id}",
            "package_id": package_id,
            "package_dir": str(pkg_dir),
            "ran_at": _utc_now_iso(),
        }

    exclude = _exclude_movimientos(profile)
    try:
        features, stats = xlsx_to_features(
            path, cve_ent=str(terr["cve_ent"]), exclude_mov=exclude
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "xlsx_failed",
            "message": str(exc)[:800],
            "ran_at": _utc_now_iso(),
        }

    if not features:
        return {
            "ok": False,
            "status": "empty_after_filter",
            "message": (
                f"Sin features para cve_ent={terr['cve_ent']} "
                f"(ent_match={stats.get('ent_match')}, "
                f"excluded={stats.get('excluded_baja')}, "
                f"no_coords={stats.get('missing_coords')})."
            ),
            "stats": stats,
            "ran_at": _utc_now_iso(),
        }

    # Guardrail: si el mapeo llenó ent/mun en memoria pero saldría vacío, fallar claro.
    ne = (stats.get("nonempty_attr_counts") or {}) if isinstance(stats, dict) else {}
    if features and int(ne.get("ent") or 0) == 0:
        return {
            "ok": False,
            "status": "attrs_empty_in_memory",
            "message": (
                "Tras mapear XLSX, 'ent' quedó vacío en todos los features. "
                "Revise aliases EXCEL_TO_DB (ENTIDAD→ent). "
                f"sample={stats.get('sample_nonempty')}"
            ),
            "stats": stats,
            "ran_at": _utc_now_iso(),
        }

    pkg_dir.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="clues_pkg_") as tmp:
            tmp_path = Path(tmp)
            shp_dir = tmp_path / "shp"
            shp = _features_to_shp(features, shp_dir, stem=AMIGO_KEY)
            _zip_shp(shp, zip_out)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "shp_write_failed",
            "message": str(exc)[:800],
            "stats": stats,
            "ran_at": _utc_now_iso(),
        }

    manifest = {
        "package_id": package_id,
        "source_id": sid,
        "cve_ent": terr["cve_ent"],
        "slug": terr["slug"],
        "edition": edition,
        "upc": upc,
        "created_at": _utc_now_iso(),
        "items": [
            {
                "amigo_key": AMIGO_KEY,
                "file": f"{AMIGO_KEY}.zip",
                "label": "Establecimientos de salud",
            }
        ],
        "feature_count": len(features),
        "stats": stats,
        "exclude_ultimo_movimiento": sorted(exclude),
        "notes": (
            "XLSX DGIS → filtro cve_ent (territorio) + excluye BAJA; "
            "68 attrs = geo.c_clues (sin gid/the_geom); Point lon/lat. "
            "Apply → reconcile Martin tiles.c_clues."
        ),
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    last_pkg = {
        "status": "packaged",
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "upc": upc,
        "edition": edition,
        "amigo_keys": [AMIGO_KEY],
        "features": len(features),
        "finished_at": _utc_now_iso(),
        "source_xlsx": str(path),
        "stats": stats,
    }
    profile["last_package"] = last_pkg
    save_profile(profile, source_id=sid)

    return {
        "ok": True,
        "status": "packaged",
        "message": (
            f"Paquete CLUES listo: {package_id}/{AMIGO_KEY}.zip "
            f"({len(features)} pts, cve_ent={terr['cve_ent']})"
        ),
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "manifest": manifest,
        "last_package": last_pkg,
        "stats": stats,
        "ran_at": _utc_now_iso(),
    }
