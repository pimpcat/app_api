"""Adaptador AGEEML tabular → SHP POINT → paquete c_loc_punto.zip."""

from __future__ import annotations

import csv
import json
import re
import shutil
import struct
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.ageeml_fetch import (
    latest_tabular_path,
    normalize_ambito,
    tabular_staging_dir,
)
from inegi_watcher.context import get_source_id
from inegi_watcher.download import staging_root
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources import package_prefix
from inegi_watcher.territory import require_territory


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pad(val: Any, width: int) -> str:
    s = re.sub(r"\D", "", str(val or ""))
    if not s:
        return ""
    return s.zfill(width)[-width:]


def _norm_key(k: str) -> str:
    t = (k or "").strip().lower()
    t = (
        t.replace("á", "a")
        .replace("é", "e")
        .replace("í", "i")
        .replace("ó", "o")
        .replace("ú", "u")
        .replace("ñ", "n")
    )
    t = re.sub(r"[^a-z0-9]+", "_", t).strip("_")
    return t


# aliases normalizados → campo canónico interno
_FIELD_ALIASES = {
    "cvegeo": "cvegeo",
    "cve_geo": "cvegeo",
    "clave_geoestadistica": "cvegeo",
    "cve_ent": "cve_ent",
    "clave_de_agee": "cve_ent",
    "clave_agee": "cve_ent",
    "cve_mun": "cve_mun",
    "clave_de_agem": "cve_mun",
    "clave_agem": "cve_mun",
    "cve_loc": "cve_loc",
    "clave_localidad_geoestadistica": "cve_loc",
    "clave_localidad": "cve_loc",
    "nomgeo": "nomgeo",
    "nom_loc": "nomgeo",
    "nombre_localidad_geoestadistica": "nomgeo",
    "nombre_localidad": "nomgeo",
    "ambito": "ambito",
    "latitud": "lat",
    "lat_decimal": "lat",
    "latitud_decimal": "lat",
    "longitud": "lon",
    "lon_decimal": "lon",
    "longitud_decimal": "lon",
}


def _map_row(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    mapped: Dict[str, Any] = {}
    for k, v in raw.items():
        canon = _FIELD_ALIASES.get(_norm_key(str(k)))
        if canon:
            mapped[canon] = v
    ent = _pad(mapped.get("cve_ent"), 2)
    mun = _pad(mapped.get("cve_mun"), 3)
    loc = _pad(mapped.get("cve_loc"), 4)
    cvegeo = str(mapped.get("cvegeo") or "").strip()
    if not cvegeo and ent and mun and loc:
        cvegeo = f"{ent}{mun}{loc}"
    if len(cvegeo) >= 9 and not ent:
        ent, mun, loc = cvegeo[:2], cvegeo[2:5], cvegeo[5:9]
    try:
        lat = float(str(mapped.get("lat") or "").replace(",", "."))
        lon = float(str(mapped.get("lon") or "").replace(",", "."))
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    if abs(lat) < 1e-8 and abs(lon) < 1e-8:
        return None
    nom = str(mapped.get("nomgeo") or "").strip()
    if not cvegeo or not nom:
        return None
    return {
        "cvegeo": cvegeo[:16],
        "cve_ent": ent,
        "cve_mun": mun,
        "cve_loc": loc,
        "nomgeo": nom[:120],
        "ambito": normalize_ambito(mapped.get("ambito")),
        "lat": lat,
        "lon": lon,
    }


def _read_csv_rows(path: Path) -> List[Dict[str, Any]]:
    # Probar utf-8-sig y latin-1
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            with path.open("r", encoding=enc, newline="") as fh:
                sample = fh.read(4096)
                fh.seek(0)
                try:
                    dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
                except csv.Error:
                    dialect = csv.excel
                reader = csv.DictReader(fh, dialect=dialect)
                rows = [dict(r) for r in reader]
                if rows:
                    return rows
        except UnicodeDecodeError:
            continue
    return []


def _read_dbf_rows(path: Path) -> List[Dict[str, Any]]:
    """Lectura DBF mínima (dBase III/IV) sin dependencias externas."""
    data = path.read_bytes()
    if len(data) < 32:
        raise ValueError("DBF demasiado corto")
    num_records = struct.unpack_from("<I", data, 4)[0]
    header_len = struct.unpack_from("<H", data, 8)[0]
    record_len = struct.unpack_from("<H", data, 10)[0]
    fields: List[Tuple[str, str, int]] = []
    offset = 32
    while offset < header_len - 1:
        if data[offset] == 0x0D:
            break
        name = data[offset : offset + 11].split(b"\x00", 1)[0].decode("latin-1", errors="replace")
        ftype = chr(data[offset + 11])
        flen = data[offset + 16]
        fields.append((name.strip(), ftype, flen))
        offset += 32
    rows: List[Dict[str, Any]] = []
    pos = header_len
    for _ in range(num_records):
        if pos + record_len > len(data):
            break
        rec = data[pos : pos + record_len]
        pos += record_len
        if rec[0:1] == b"*":
            continue
        cur = 1
        row: Dict[str, Any] = {}
        for name, _ftype, flen in fields:
            raw = rec[cur : cur + flen]
            cur += flen
            try:
                text = raw.decode("cp1252", errors="replace").strip()
            except Exception:  # noqa: BLE001
                text = raw.decode("latin-1", errors="replace").strip()
            row[name] = text
        rows.append(row)
    return rows


def load_normalized_rows(
    path: Path, *, cve_ent: Optional[str] = None
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    low = path.suffix.lower()
    if low == ".dbf":
        raw_rows = _read_dbf_rows(path)
    else:
        raw_rows = _read_csv_rows(path)
    out: List[Dict[str, Any]] = []
    skipped = 0
    want = _pad(cve_ent, 2) if cve_ent else ""
    for raw in raw_rows:
        row = _map_row(raw)
        if not row:
            skipped += 1
            continue
        if want and row["cve_ent"] and row["cve_ent"] != want:
            skipped += 1
            continue
        if want and not row["cve_ent"]:
            row["cve_ent"] = want
        out.append(row)
    meta = {
        "source_rows": len(raw_rows),
        "kept": len(out),
        "skipped": skipped,
        "format": "dbf" if low == ".dbf" else "csv",
        "path": str(path),
    }
    return out, meta


def _write_point_shp(rows: List[Dict[str, Any]], dest_dir: Path, stem: str = "c_loc_punto") -> Path:
    """
    Escribe SHP de puntos vía ogr2ogr (GeoJSON temporal) o fallback shapefile mínimo.
    Preferimos GeoJSON + ogr2ogr si está en PATH (mismo stack que Data Refresh).
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    geojson_path = dest_dir / f"{stem}.geojson"
    features = []
    for i, r in enumerate(rows, start=1):
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "gid": i,
                    "cvegeo": r["cvegeo"],
                    "cve_ent": r["cve_ent"],
                    "cve_mun": r["cve_mun"],
                    "cve_loc": r["cve_loc"],
                    "nomgeo": r["nomgeo"],
                    "ambito": r["ambito"],
                },
                "geometry": {
                    "type": "Point",
                    "coordinates": [r["lon"], r["lat"]],
                },
            }
        )
    geojson_path.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False),
        encoding="utf-8",
    )

    shp_path = dest_dir / f"{stem}.shp"
    # Intentar ogr2ogr (mismo stack que Data Refresh)
    import shutil as _shutil
    import subprocess

    ogr = _shutil.which("ogr2ogr")
    if ogr:
        cmd = [
            ogr,
            "-f",
            "ESRI Shapefile",
            "-nlt",
            "POINT",
            "-a_srs",
            "EPSG:4326",
            "-nln",
            stem,
            "-overwrite",
            str(dest_dir),
            str(geojson_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0 or not shp_path.is_file():
            raise RuntimeError(
                f"ogr2ogr falló ({proc.returncode}): {(proc.stderr or proc.stdout)[:800]}"
            )
        return shp_path

    # Fallback: pyshp si está instalado
    try:
        import shapefile  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Ni ogr2ogr ni pyshp disponibles para escribir el SHP de puntos"
        ) from exc

    w = shapefile.Writer(str(dest_dir / stem), shapeType=shapefile.POINT)
    w.field("gid", "N", 10, 0)
    w.field("cvegeo", "C", 16)
    w.field("cve_ent", "C", 2)
    w.field("cve_mun", "C", 3)
    w.field("cve_loc", "C", 4)
    w.field("nomgeo", "C", 120)
    w.field("ambito", "C", 1)
    for i, r in enumerate(rows, start=1):
        w.point(r["lon"], r["lat"])
        w.record(
            i,
            r["cvegeo"],
            r["cve_ent"],
            r["cve_mun"],
            r["cve_loc"],
            r["nomgeo"][:120],
            r["ambito"][:1],
        )
    w.close()
    # .prj WGS84
    (dest_dir / f"{stem}.prj").write_text(
        'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
        'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]',
        encoding="utf-8",
    )
    (dest_dir / f"{stem}.cpg").write_text("UTF-8", encoding="utf-8")
    return shp_path


def _safe_package_id(edition: Optional[str], cve_ent: str) -> str:
    ed = re.sub(r"[^0-9A-Za-z]", "", str(edition or ""))[:12] or "corte"
    prefix = package_prefix(get_source_id())
    return f"{prefix}-{ed}-{cve_ent}-loc"


def package_ageeml_loc_punto(
    *,
    tabular_path: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Lee CSV/DBF → normaliza → SHP puntos → packages/.../c_loc_punto.zip + manifest.
    """
    profile = load_profile()
    try:
        terr = require_territory(profile)
    except ValueError as exc:
        return {
            "ok": False,
            "status": "territory_missing",
            "message": str(exc),
            "ran_at": _utc_now_iso(),
        }
    cve_ent = terr["cve_ent"]

    src: Optional[Path] = Path(tabular_path) if tabular_path else latest_tabular_path(profile)
    if not src or not src.is_file():
        return {
            "ok": False,
            "status": "no_tabular",
            "message": (
                "No hay CSV/DBF en staging AGEEML. "
                "Ejecute descarga GAIA o suba un archivo."
            ),
            "staging_hint": str(tabular_staging_dir(profile)),
            "ran_at": _utc_now_iso(),
        }

    rows, meta = load_normalized_rows(src, cve_ent=cve_ent)
    if not rows:
        return {
            "ok": False,
            "status": "no_rows",
            "message": "Ninguna fila válida con lat/lon decimal y claves.",
            "meta": meta,
            "ran_at": _utc_now_iso(),
        }

    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    edition = (
        (latest or {}).get("corte")
        or (profile.get("last_known") or {}).get("corte")
        or (profile.get("last_download") or {}).get("edition")
    )
    package_id = _safe_package_id(edition, cve_ent)
    out_dir = staging_root() / "packages" / package_id
    if out_dir.is_dir() and not force:
        return {
            "ok": True,
            "status": "package_already_present",
            "message": f"Paquete ya existe en {out_dir}. Use force=true para regenerar.",
            "package_id": package_id,
            "package_dir": str(out_dir),
            "ran_at": _utc_now_iso(),
        }
    if out_dir.is_dir() and force:
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="ageeml_shp_") as tmp:
        tmp_path = Path(tmp)
        try:
            shp = _write_point_shp(rows, tmp_path, stem="c_loc_punto")
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "status": "shp_failed",
                "message": str(exc),
                "meta": meta,
                "ran_at": _utc_now_iso(),
            }
        layer_zip = out_dir / "c_loc_punto.zip"
        with zipfile.ZipFile(layer_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
                f = shp.with_suffix(ext)
                if f.is_file():
                    zf.write(f, arcname=f"c_loc_punto{ext}")

    items = [
        {
            "amigo_key": "c_loc_punto",
            "file": "c_loc_punto.zip",
            "bytes": layer_zip.stat().st_size,
            "path": str(layer_zip),
            "feature_count": len(rows),
        }
    ]
    day = datetime.now(timezone.utc).date().isoformat()
    sid = get_source_id()
    manifest = {
        "package_id": package_id,
        "created_at": day,
        "publisher": "inegi_watcher",
        "notes": (
            f"Paquete {sid} → c_loc_punto (puntos AGEEML). "
            "Entregar con POST …/deliver (incluye municipio_conteos)."
        ),
        "source": {
            "cve_ent": cve_ent,
            "slug": terr["slug"],
            "edition": edition,
            "corte": edition,
            "tabular": str(src),
            "source_id": sid,
            "source_key": profile.get("source_key") or sid,
            "rows": len(rows),
        },
        "items": items,
        "post_apply": "municipio_conteos",
    }
    man_path = out_dir / "manifest.json"
    man_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "package_id": package_id,
        "package_dir": str(out_dir),
        "manifest_path": str(man_path),
        "items_count": 1,
        "feature_count": len(rows),
        "tabular_meta": meta,
    }
    profile["last_package"] = {
        **summary,
        "upc": None,
        "edition": edition,
        "status": "packaged",
        "packaged_at": _utc_now_iso(),
    }
    save_profile(profile)
    return {
        "ok": True,
        "status": "packaged",
        "message": (
            f"Paquete {package_id}: {len(rows)} localidades → c_loc_punto.zip. "
            "Al aplicar, se recalcula municipio_conteos."
        ),
        "package": summary,
        "package_id": package_id,
        "package_dir": str(out_dir),
        "ran_at": _utc_now_iso(),
        "source_id": sid,
    }
