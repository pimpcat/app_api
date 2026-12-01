"""RSU: ZIP nacional (4 SHP) → una capa c_residuo_solido (tipo + filtro cve_ent)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.aps_adapt import (
    normalize_feature_props,
    packages_root,
)
from inegi_watcher.context import get_source_id
from inegi_watcher.download import staging_root
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources import package_prefix
from inegi_watcher.sources.residuos_solidos import TIPO_FROM_STEM
from inegi_watcher.territory import require_territory

_SHP_SIDECARS = (
    ".shp",
    ".shx",
    ".dbf",
    ".prj",
    ".cpg",
    ".sbn",
    ".sbx",
)

AMIGO_KEY = "c_residuo_solido"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rsu_staging_dir(profile: Optional[Dict[str, Any]] = None) -> Path:
    profile = profile or load_profile()
    terr = require_territory(profile)
    return staging_root() / "rsu" / f"{terr['cve_ent']}_{terr['slug']}"


def latest_rsu_zip_path(profile: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    profile = profile or load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    path_hint = ld.get("path")
    if path_hint and Path(str(path_hint)).is_file():
        return Path(str(path_hint))
    upc = str(ld.get("upc") or "").strip()
    terr = require_territory(profile)
    if upc:
        d = staging_root() / "".join(ch for ch in upc if ch.isalnum()) / (
            f"{terr['cve_ent']}_{terr['slug']}"
        )
        if d.is_dir():
            zips = sorted(d.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
            if zips:
                return zips[0]
    d = rsu_staging_dir(profile)
    if d.is_dir():
        zips = sorted(d.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        if zips:
            return zips[0]
    return None


def resolve_tipo_from_stem(stem: str) -> Optional[str]:
    low = re.sub(r"[^a-z0-9_]+", "_", (stem or "").lower())
    keys = sorted(TIPO_FROM_STEM.keys(), key=len, reverse=True)
    for key in keys:
        if key in low:
            return TIPO_FROM_STEM[key]
    return None


def _list_shp_stems(extract_dir: Path) -> List[Path]:
    return [p for p in sorted(extract_dir.rglob("*.shp")) if p.is_file()]


def _ogr2ogr_to_geojson(shp: Path, dest: Path) -> None:
    ogr = shutil.which("ogr2ogr")
    if not ogr:
        raise RuntimeError("ogr2ogr no está en PATH (requerido para RSU merge)")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    cmd = ["ogr2ogr", "-f", "GeoJSON", "-t_srs", "EPSG:4326", str(dest), str(shp)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0 or not dest.is_file():
        raise RuntimeError(
            f"ogr2ogr→GeoJSON falló ({proc.returncode}): "
            f"{(proc.stderr or proc.stdout)[:800]}"
        )


def _geojson_to_shp(geojson: Path, dest_dir: Path, stem: str = AMIGO_KEY) -> Path:
    ogr = shutil.which("ogr2ogr")
    if not ogr:
        raise RuntimeError("ogr2ogr no está en PATH")
    dest_dir.mkdir(parents=True, exist_ok=True)
    for ext in _SHP_SIDECARS:
        p = dest_dir / f"{stem}{ext}"
        if p.exists():
            p.unlink()
    out_shp = dest_dir / f"{stem}.shp"
    cmd = [
        "ogr2ogr",
        "-f",
        "ESRI Shapefile",
        "-lco",
        "ENCODING=UTF-8",
        str(out_shp),
        str(geojson),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0 or not out_shp.is_file():
        raise RuntimeError(
            f"ogr2ogr→SHP falló ({proc.returncode}): "
            f"{(proc.stderr or proc.stdout)[:800]}"
        )
    return out_shp


def _zip_shp_sidecars(shp: Path, out_zip: Path) -> None:
    stem = shp.stem
    parent = shp.parent
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    if out_zip.exists():
        out_zip.unlink()
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for ext in _SHP_SIDECARS:
            p = parent / f"{stem}{ext}"
            if p.is_file():
                zf.write(p, arcname=f"{AMIGO_KEY}{ext}")


def _safe_package_id(edition: Optional[str], cve_ent: str, upc: str) -> str:
    ed = re.sub(r"[^0-9]", "", str(edition or ""))[:6] or "000000"
    upc_s = re.sub(r"[^a-zA-Z0-9]", "", str(upc or ""))[-8:] or "upc"
    prefix = package_prefix(get_source_id())
    return f"{prefix}-{ed}-{cve_ent}-{upc_s}"


def merge_rsu_zip_to_features(
    zip_path: Path, *, cve_ent: str
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    stats: Dict[str, Any] = {
        "layers": [],
        "features_in": 0,
        "features_out": 0,
        "skipped_no_tipo": [],
    }
    features: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="rsu_merge_") as tmp:
        tmp_path = Path(tmp)
        extract_dir = tmp_path / "in"
        extract_dir.mkdir()
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)
        shps = _list_shp_stems(extract_dir)
        if not shps:
            raise RuntimeError("El ZIP RSU no contiene .shp")
        gj_dir = tmp_path / "gj"
        gj_dir.mkdir()
        for shp in shps:
            stem = shp.stem
            tipo = resolve_tipo_from_stem(stem)
            layer_stat = {
                "stem": stem,
                "tipo": tipo,
                "path": str(shp.relative_to(extract_dir)).replace("\\", "/"),
            }
            if not tipo:
                stats["skipped_no_tipo"].append(stem)
                stats["layers"].append(layer_stat)
                continue
            gj = gj_dir / f"{stem}.geojson"
            _ogr2ogr_to_geojson(shp, gj)
            data = json.loads(gj.read_text(encoding="utf-8"))
            feats = data.get("features") if isinstance(data, dict) else None
            if not isinstance(feats, list):
                layer_stat["error"] = "geojson_sin_features"
                stats["layers"].append(layer_stat)
                continue
            kept = 0
            for feat in feats:
                if not isinstance(feat, dict):
                    continue
                stats["features_in"] += 1
                props = normalize_feature_props(
                    feat.get("properties") or {}, tipo=tipo, cve_ent=cve_ent
                )
                if not props:
                    continue
                geom = feat.get("geometry")
                if not geom:
                    continue
                features.append(
                    {"type": "Feature", "geometry": geom, "properties": props}
                )
                kept += 1
            layer_stat["kept"] = kept
            stats["layers"].append(layer_stat)
        stats["features_out"] = len(features)
    return features, stats


def package_rsu_c_residuo_solido(
    *,
    force: bool = False,
    zip_path: Optional[str] = None,
) -> Dict[str, Any]:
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

    path: Optional[Path] = Path(zip_path) if zip_path else latest_rsu_zip_path(profile)
    if not path or not path.is_file():
        return {
            "ok": False,
            "status": "zip_not_found",
            "message": (
                "No hay ZIP RSU en staging. Ejecute descarga (ficha UPC) "
                "o suba el ZIP nacional SHP."
            ),
            "ran_at": _utc_now_iso(),
        }

    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    upc = str(ld.get("upc") or latest.get("upc") or "rsu").strip()
    edition = str(
        ld.get("edition") or latest.get("edition") or latest.get("corte") or ""
    ).strip() or None

    package_id = _safe_package_id(edition, terr["cve_ent"], upc)
    pkg_dir = packages_root() / package_id
    out_zip = pkg_dir / f"{AMIGO_KEY}.zip"
    if out_zip.is_file() and not force:
        return {
            "ok": True,
            "status": "already_packaged",
            "message": f"Paquete ya existe: {package_id}",
            "package_id": package_id,
            "package_dir": str(pkg_dir),
            "ran_at": _utc_now_iso(),
        }

    try:
        features, stats = merge_rsu_zip_to_features(path, cve_ent=terr["cve_ent"])
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "status": "merge_failed",
            "message": str(exc)[:800],
            "ran_at": _utc_now_iso(),
        }

    if not features:
        return {
            "ok": False,
            "status": "empty_after_filter",
            "message": (
                f"Sin features para cve_ent={terr['cve_ent']} tras merge/filtro. "
                f"Capas: {stats.get('layers')}"
            ),
            "stats": stats,
            "ran_at": _utc_now_iso(),
        }

    pkg_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rsu_pkg_") as tmp:
        tmp_path = Path(tmp)
        gj = tmp_path / "merged.geojson"
        gj.write_text(
            json.dumps(
                {"type": "FeatureCollection", "features": features},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        shp_dir = tmp_path / "shp"
        try:
            _geojson_to_shp(gj, shp_dir, stem=AMIGO_KEY)
            _zip_shp_sidecars(shp_dir / f"{AMIGO_KEY}.shp", out_zip)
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
        "source_id": get_source_id(),
        "cve_ent": terr["cve_ent"],
        "slug": terr["slug"],
        "edition": edition,
        "upc": upc,
        "created_at": _utc_now_iso(),
        "items": [
            {
                "amigo_key": AMIGO_KEY,
                "file": f"{AMIGO_KEY}.zip",
                "label": "Residuos sólidos urbanos",
            }
        ],
        "notes": (
            "Merge de 4 SHP RSU + campo tipo (valores Visor) + filtro cve_ent. "
            "Apply → reconcile Martin tiles.c_residuo_solido."
        ),
        "merge_stats": stats,
    }
    (pkg_dir / "manifest.json").write_text(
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
        "source_zip": str(path),
        "merge_stats": stats,
    }
    profile["last_package"] = last_pkg
    save_profile(profile)

    return {
        "ok": True,
        "status": "packaged",
        "message": (
            f"Paquete RSU listo: {package_id}/{AMIGO_KEY}.zip "
            f"({len(features)} pts, cve_ent={terr['cve_ent']})"
        ),
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "manifest": manifest,
        "last_package": last_pkg,
        "stats": stats,
        "ran_at": _utc_now_iso(),
    }
