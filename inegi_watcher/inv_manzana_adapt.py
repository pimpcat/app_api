"""INV: ZIP de manzanas → paquete bandeja c_inv.zip."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from inegi_watcher.context import get_source_id
from inegi_watcher.download import staging_root
from inegi_watcher.inv_manzana_fetch import latest_inv_zip_path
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


def _shp_stems(zf: zipfile.ZipFile) -> List[str]:
    stems: List[str] = []
    for name in zf.namelist():
        base = name.replace("\\", "/").split("/")[-1]
        low = base.lower()
        if low.endswith(".shp"):
            stems.append(low[:-4])
    return stems


def _pick_stem(stems: List[str]) -> Optional[str]:
    """El shape de manzanas. Si el ZIP trajera frentes, no lo toma."""
    if not stems:
        return None
    manzanas = [
        s
        for s in stems
        if "frente" not in s and ("mza" in s or "manzana" in s)
    ]
    if manzanas:
        return manzanas[0]
    plain = [s for s in stems if "frente" not in s and "scince" not in s]
    return plain[0] if len(plain) == 1 else None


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
    return out


def package_inv_manzanas(
    *,
    force: bool = False,
    zip_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Empaqueta el SHP de manzanas como staging/packages/inv-mza-…/c_inv.zip."""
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

    path: Optional[Path] = Path(zip_path) if zip_path else latest_inv_zip_path(profile)
    if not path or not path.is_file():
        return {
            "ok": False,
            "status": "zip_not_found",
            "message": "No hay ZIP de manzanas INV en staging. Descargue el shape primero.",
            "ran_at": _utc_now_iso(),
        }

    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    edition = str(ld.get("edition") or "").strip() or None
    upc = str(ld.get("upc") or "inv_mza").strip()
    prefix = package_prefix(get_source_id())
    package_id = f"{prefix}-{edition or '0000'}-{terr['cve_ent']}"
    pkg_dir = packages_root() / package_id
    out_zip = pkg_dir / "c_inv.zip"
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
    stem_used = ""
    try:
        with zipfile.ZipFile(path, "r") as src:
            stem = _pick_stem(_shp_stems(src))
            if not stem:
                return {
                    "ok": False,
                    "status": "no_shp",
                    "message": "El ZIP de INV no contiene el shape de manzanas.",
                    "ran_at": _utc_now_iso(),
                }
            members = _members_for_stem(src, stem)
            if not members:
                return {
                    "ok": False,
                    "status": "no_sidecars",
                    "message": f"Sin sidecars SHP para {stem}",
                    "ran_at": _utc_now_iso(),
                }
            stem_used = stem
            with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as dst:
                for member in members:
                    base = member.replace("\\", "/").split("/")[-1]
                    low = base.lower()
                    ext = ""
                    for candidate in _SHP_SIDECARS:
                        if low.endswith(candidate):
                            ext = candidate
                            break
                    if not ext and "." in base:
                        ext = "." + base.split(".", 1)[-1]
                    dst.writestr(f"c_inv{ext}", src.read(member))
    except zipfile.BadZipFile as exc:
        return {
            "ok": False,
            "status": "bad_zip",
            "message": f"ZIP inválido: {exc}",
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
                "amigo_key": "c_inv",
                "file": "c_inv.zip",
                "label": "Manzanas INV",
                "target_table": "c_inv",
            }
        ],
        "notes": (
            "Shape de manzanas de la pestaña INV. El apply reemplaza geo.c_inv "
            "y deja una versión en Data Refresh para rollback. "
            f"Stem de origen: {stem_used}."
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
        "amigo_keys": ["c_inv"],
        "finished_at": _utc_now_iso(),
        "source_zip": str(path),
    }
    profile["last_package"] = last_pkg
    save_profile(profile)
    return {
        "ok": True,
        "status": "packaged",
        "message": f"Paquete INV listo: {package_id}/c_inv.zip",
        "package_id": package_id,
        "package_dir": str(pkg_dir),
        "manifest": manifest,
        "last_package": last_pkg,
        "ran_at": _utc_now_iso(),
    }
