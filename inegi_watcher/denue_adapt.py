"""DENUE: ZIP estatal SHP → paquete bandeja c_denue.zip."""

from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from inegi_watcher.context import get_source_id
from inegi_watcher.denue_fetch import latest_denue_zip_path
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


def package_denue_c_denue(
    *,
    force: bool = False,
    zip_path: Optional[str] = None,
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

    path: Optional[Path] = Path(zip_path) if zip_path else latest_denue_zip_path(profile)
    if not path or not path.is_file():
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
    try:
        with zipfile.ZipFile(path, "r") as src:
            stem = _find_denue_stem(src)
            if not stem:
                return {
                    "ok": False,
                    "status": "no_shp",
                    "message": "El ZIP DENUE no contiene .shp",
                    "ran_at": _utc_now_iso(),
                }
            members = _members_for_stem(src, stem)
            if not members:
                return {
                    "ok": False,
                    "status": "no_sidecars",
                    "message": f"Sin sidecars SHP para stem {stem}",
                    "ran_at": _utc_now_iso(),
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
                "amigo_key": "c_denue",
                "file": "c_denue.zip",
                "label": "DENUE (unidades económicas)",
            }
        ],
        "notes": (
            "Tras apply: reconcile Martin regenera tiles.c_denue + denue_* filtered; "
            "municipio_conteos actualiza n_denue."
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
        "source_zip": str(path),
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
