"""DENUE: ZIP estatal SHP → paquete bandeja c_denue.zip."""

from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from inegi_watcher.context import get_source_id
from inegi_watcher.denue_fetch import latest_denue_zip_paths
from inegi_watcher.download import staging_root
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources import package_prefix
from inegi_watcher.territory import require_territory

_SHP_SIDECARS = (
    ".shp",
    ".shx",
    ".dbf",
    ".prj",
    ".cpg",
    ".sbn",
    ".sbx",
    ".shp.xml",
    ".qix",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def packages_root() -> Path:
    return staging_root() / "packages"


def _find_denue_stem(zf: zipfile.ZipFile) -> Optional[str]:
    """Primer stem .shp que contenga 'denue' (preferido) o el único .shp."""
    stems: List[str] = []
    for name in zf.namelist():
        base = name.replace("\\", "/").split("/")[-1]
        low = base.lower()
        if low.endswith(".shp"):
            stems.append(low[:-4])
    if not stems:
        return None
    for s in stems:
        if "denue" in s:
            return s
    return stems[0]


def _members_for_stem(zf: zipfile.ZipFile, stem: str) -> List[str]:
    stem_l = stem.lower()
    out: List[str] = []
    for name in zf.namelist():
        base = name.replace("\\", "/").split("/")[-1]
        low = base.lower()
        for ext in _SHP_SIDECARS:
            if low == f"{stem_l}{ext}":
                out.append(name)
                break
        else:
            if low.startswith(stem_l + ".") and low.endswith(".xml"):
                out.append(name)
    return out


def _safe_package_id(edition: Optional[str], cve_ent: str, upc: str) -> str:
    ed = re.sub(r"[^0-9]", "", str(edition or ""))[:6] or "000000"
    upc_s = re.sub(r"[^a-zA-Z0-9]", "", str(upc or ""))[-8:] or "upc"
    prefix = package_prefix(get_source_id())
    return f"{prefix}-{ed}-{cve_ent}-{upc_s}"


def _package_single_zip(path: Path, out_zip: Path) -> Optional[Dict[str, Any]]:
    """c_denue.* desde un ZIP SHP. Devuelve el error (sin ran_at) o None si salió bien."""
    try:
        with zipfile.ZipFile(path, "r") as src:
            stem = _find_denue_stem(src)
            if not stem:
                return {"ok": False, "status": "no_shp", "message": "El ZIP DENUE no contiene .shp"}
            members = _members_for_stem(src, stem)
            if not members:
                return {
                    "ok": False,
                    "status": "no_sidecars",
                    "message": f"Sin sidecars SHP para stem {stem}",
                }
            with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as dst:
                for member in members:
                    base = member.replace("\\", "/").split("/")[-1]
                    # Renombrar a c_denue.* para Data Refresh / ogr
                    ext = ""
                    low = base.lower()
                    for candidate in _SHP_SIDECARS:
                        if low.endswith(candidate):
                            ext = candidate
                            break
                    if not ext and "." in base:
                        ext = "." + base.split(".", 1)[-1]
                    arc = f"c_denue{ext}"
                    dst.writestr(arc, src.read(member))
    except zipfile.BadZipFile as exc:
        return {"ok": False, "status": "bad_zip", "message": f"ZIP inválido: {exc}"}
    return None


def _merge_parts_to_zip(part_paths: List[Path], out_zip: Path) -> Dict[str, Any]:
    """Une varias partes SHP de DENUE (misma capa) con ogr2ogr y escribe c_denue.*."""
    import shutil
    import subprocess
    import tempfile

    if not shutil.which("ogr2ogr"):
        return {
            "ok": False,
            "status": "no_ogr2ogr",
            "message": "La publicación viene en partes y no hay ogr2ogr para unirlas.",
        }
    with tempfile.TemporaryDirectory(prefix="denue_merge_") as tmp:
        tmpd = Path(tmp)
        merged = tmpd / "merged"
        merged.mkdir()
        out_shp = merged / "c_denue.shp"
        for i, zp in enumerate(part_paths):
            ext = tmpd / f"p{i}"
            ext.mkdir()
            try:
                with zipfile.ZipFile(zp) as zf:
                    stem = _find_denue_stem(zf)
                    if not stem:
                        return {
                            "ok": False,
                            "status": "no_shp",
                            "message": f"Sin .shp en {zp.name}",
                        }
                    members = _members_for_stem(zf, stem)
                    if not members:
                        return {
                            "ok": False,
                            "status": "no_sidecars",
                            "message": f"Sin sidecars en {zp.name}",
                        }
                    zf.extractall(ext, members=members)
            except zipfile.BadZipFile as exc:
                return {
                    "ok": False,
                    "status": "bad_zip",
                    "message": f"ZIP inválido {zp.name}: {exc}",
                }
            shps = sorted(ext.rglob("*.shp"))
            if not shps:
                return {"ok": False, "status": "no_shp", "message": f"Sin .shp en {zp.name}"}
            if i == 0:
                cmd = ["ogr2ogr", "-f", "ESRI Shapefile", str(out_shp), str(shps[0])]
            else:
                cmd = [
                    "ogr2ogr",
                    "-f",
                    "ESRI Shapefile",
                    "-update",
                    "-append",
                    "-nln",
                    "c_denue",
                    str(out_shp),
                    str(shps[0]),
                ]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                return {
                    "ok": False,
                    "status": "merge_failed",
                    "message": (proc.stderr or proc.stdout or "ogr2ogr falló")[-400:],
                }
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as dst:
            for f in sorted(merged.iterdir()):
                if f.is_file():
                    dst.write(f, f.name)
    return {"ok": True, "status": "merged", "parts": len(part_paths)}


def package_denue_c_denue(
    *,
    force: bool = False,
    zip_path: Optional[str] = None,
    zip_paths: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Empaqueta el SHP DENUE estatal como:
      staging/packages/denue-…/manifest.json + c_denue.zip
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

    if zip_paths:
        paths = [Path(p) for p in zip_paths]
    elif zip_path:
        paths = [Path(zip_path)]
    else:
        paths = latest_denue_zip_paths(profile)
    paths = [p for p in paths if p.is_file()]
    if not paths:
        return {
            "ok": False,
            "status": "zip_not_found",
            "message": (
                "No hay ZIP DENUE en staging. Descargue (Descarga masiva) "
                "o suba el SHP estatal."
            ),
            "ran_at": _utc_now_iso(),
        }

    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    upc = str(ld.get("upc") or latest.get("upc") or "denue").strip()
    edition = str(
        ld.get("edition") or latest.get("edition") or latest.get("corte") or ""
    ).strip() or None

    package_id = _safe_package_id(edition, terr["cve_ent"], upc)
    pkg_dir = packages_root() / package_id
    out_zip = pkg_dir / "c_denue.zip"
    if out_zip.is_file() and not force:
        return {
            "ok": True,
            "status": "already_packaged",
            "message": f"Paquete ya existe: {package_id}",
            "package_id": package_id,
            "package_dir": str(pkg_dir),
            "ran_at": _utc_now_iso(),
        }

    pkg_dir.mkdir(parents=True, exist_ok=True)
    if len(paths) > 1:
        merged = _merge_parts_to_zip(paths, out_zip)
        if not merged.get("ok"):
            return {**merged, "ran_at": _utc_now_iso()}
    else:
        err = _package_single_zip(paths[0], out_zip)
        if err:
            return {**err, "ran_at": _utc_now_iso()}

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
                "amigo_key": "c_denue",
                "file": "c_denue.zip",
                "label": "DENUE (unidades económicas)",
            }
        ],
        "notes": (
            "Tras apply: reconcile Martin regenera tiles.c_denue + denue_* filtered; "
            "municipio_conteos actualiza n_denue."
            + (
                f" Publicación en {len(paths)} partes unidas con ogr2ogr."
                if len(paths) > 1
                else ""
            )
        ),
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
        "amigo_keys": ["c_denue"],
        "finished_at": _utc_now_iso(),
        "source_zip": str(paths[0]),
        "source_zips": [str(p) for p in paths],
        "parts_count": len(paths),
    }
    profile["last_package"] = last_pkg
    save_profile(profile)

    return {
        "ok": True,
        "status": "packaged",
        "message": f"Paquete DENUE listo: {package_id}/c_denue.zip",
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "manifest": manifest,
        "last_package": last_pkg,
        "ran_at": _utc_now_iso(),
    }
