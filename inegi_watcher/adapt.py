"""Fase 3: inventariar SHP + empaquetar capas visor → contrato bandeja.

No aplica a PostGIS: deja un paquete local listo para amigo_inbox / Data Refresh.
"""

from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from inegi_watcher.download import artifact_dir, staging_root
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.shp_map import resolve_shp_stem, visor_layers
from inegi_watcher.territory import require_territory


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def packages_root() -> Path:
    return staging_root() / "packages"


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


def _shp_stems_in_zip(zip_path: Path) -> List[str]:
    stems: List[str] = []
    seen = set()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for name in zf.namelist():
            if name.endswith("/") or "\\" in name.replace("/", ""):
                # normalizar separadores
                pass
            low = name.replace("\\", "/").split("/")[-1].lower()
            if not low.endswith(".shp"):
                continue
            stem = low[:-4]
            if stem and stem not in seen:
                seen.add(stem)
                stems.append(stem)
    return sorted(stems)


def find_staging_zip(
    *,
    upc: Optional[str] = None,
    profile: Optional[Dict[str, Any]] = None,
) -> Optional[Path]:
    """
    Localiza el ZIP estatal en staging.
    Orden: path de last_download → artifact_dir canónico → búsqueda bajo staging/{upc}/.
    """
    profile = profile or load_profile()
    terr = require_territory(profile)
    cve_ent = terr["cve_ent"]
    slug = terr["slug"]
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    chosen = (upc or "").strip() or None
    if not chosen:
        chosen = str(ld.get("upc") or "").strip() or None
        latest = (profile.get("last_run") or {}).get("latest") if isinstance(profile.get("last_run"), dict) else None
        if not chosen and isinstance(latest, dict) and latest.get("upc"):
            chosen = str(latest["upc"])

    candidates: List[Path] = []
    path_hint = ld.get("path")
    if path_hint:
        candidates.append(Path(str(path_hint)))
    if chosen:
        candidates.append(artifact_dir(chosen, cve_ent, slug) / f"{cve_ent}_{slug}.zip")
        # Búsqueda laxa: cualquier *.zip bajo staging/{upc}/
        upc_dir = staging_root() / "".join(ch for ch in str(chosen) if ch.isalnum())
        if upc_dir.is_dir():
            candidates.extend(sorted(upc_dir.rglob("*.zip")))

    seen = set()
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        key = str(resolved)
        if key in seen:
            continue
        seen.add(key)
        if resolved.is_file() and resolved.suffix.lower() == ".zip":
            return resolved
    return None


def staging_zip_diag(
    *,
    upc: Optional[str] = None,
    profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Diagnóstico cuando no se encuentra el ZIP (mensaje claro al operador)."""
    profile = profile or load_profile()
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    chosen = (upc or "").strip() or str(ld.get("upc") or "").strip() or None
    path_hint = ld.get("path")
    hint_exists = bool(path_hint and Path(str(path_hint)).is_file())
    root = staging_root()
    return {
        "staging_root": str(root),
        "staging_root_exists": root.is_dir(),
        "upc": chosen,
        "last_download_path": path_hint,
        "last_download_path_exists": hint_exists,
        "last_download_status": ld.get("status"),
        "hint": (
            "El perfil recuerda una descarga, pero el archivo no está en disco "
            "(suele pasar tras recrear el contenedor sin volumen persistente). "
            "Vuelva a «Descargar ZIP staging». "
            "Desde ahora el staging vive en ./data/inegi_watcher (volumen Docker)."
            if (path_hint and not hint_exists)
            else "No hay ZIP en staging; ejecute la descarga primero."
        ),
    }


def inventory_state_zip(
    *,
    upc: Optional[str] = None,
    zip_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Clasifica SHP del ZIP: visor / deferred_core / deferred / unknown."""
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

    path: Optional[Path] = Path(zip_path) if zip_path else None
    if path and not path.is_file():
        return {
            "ok": False,
            "status": "zip_not_found",
            "message": f"No existe el ZIP: {path}",
            "ran_at": _utc_now_iso(),
        }
    if not path:
        path = find_staging_zip(upc=upc, profile=profile)
    if not path or not path.is_file():
        diag = staging_zip_diag(upc=upc, profile=profile)
        return {
            "ok": False,
            "status": "zip_not_found",
            "message": diag.get("hint")
            or "No hay ZIP en staging. Descargue primero.",
            "diag": diag,
            "staging_root": str(staging_root()),
            "ran_at": _utc_now_iso(),
        }

    cve_ent = terr["cve_ent"]
    stems = _shp_stems_in_zip(path)
    classified: List[Dict[str, Any]] = []
    for stem in stems:
        meta = resolve_shp_stem(stem, cve_ent)
        if meta:
            classified.append(
                {
                    "stem": stem,
                    "suffix": meta.get("suffix"),
                    "amigo_key": meta.get("amigo_key"),
                    "target": meta.get("target"),
                    "inegi_name": meta.get("inegi_name"),
                    "include_in_bandeja": bool(meta.get("include_in_bandeja")),
                }
            )
        else:
            classified.append(
                {
                    "stem": stem,
                    "suffix": None,
                    "amigo_key": None,
                    "target": "unknown",
                    "inegi_name": None,
                    "include_in_bandeja": False,
                }
            )

    visor = [c for c in classified if c.get("target") == "visor"]
    deferred = [c for c in classified if c.get("target") not in ("visor",)]
    expected = {r["amigo_key"] for r in visor_layers(cve_ent)}
    found_keys = {c["amigo_key"] for c in visor if c.get("amigo_key")}
    missing = sorted(expected - found_keys)

    inventory = {
        "upc": upc
        or (profile.get("last_download") or {}).get("upc")
        or ((profile.get("last_run") or {}).get("latest") or {}).get("upc"),
        "cve_ent": cve_ent,
        "slug": terr["slug"],
        "zip_path": str(path),
        "zip_bytes": path.stat().st_size,
        "stems_total": len(stems),
        "visor_count": len(visor),
        "deferred_count": len(deferred),
        "missing_visor_amigo_keys": missing,
        "visor_layers": visor,
        "deferred_layers": deferred,
        "inventoried_at": _utc_now_iso(),
    }

    out_dir = path.parent
    inv_path = out_dir / "inventory.json"
    inv_path.write_text(
        json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    inventory["inventory_path"] = str(inv_path)

    return {
        "ok": True,
        "status": "inventoried",
        "message": (
            f"{len(visor)} capa(s) visor; {len(deferred)} diferidas/desconocidas; "
            f"faltan amigo_key: {', '.join(missing) or 'ninguna'}."
        ),
        "inventory": inventory,
        "ran_at": _utc_now_iso(),
    }


def _members_for_stem(zf: zipfile.ZipFile, stem: str) -> List[str]:
    """Rutas dentro del ZIP cuyos basename empiezan por stem + extensión SHP."""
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
            # .shp.xml ya cubierto; otros .xml del stem
            if low.startswith(stem_l + ".") and low.endswith(".xml"):
                out.append(name)
    return out


def _safe_package_id(edition: Optional[str], cve_ent: str, upc: str) -> str:
    from inegi_watcher.context import get_source_id
    from inegi_watcher.sources import package_prefix

    ed = re.sub(r"[^0-9]", "", str(edition or ""))[:4] or "0000"
    upc_s = re.sub(r"[^0-9]", "", str(upc or ""))[-8:] or "upc"
    prefix = package_prefix(get_source_id())
    return f"{prefix}-{ed}-{cve_ent}-{upc_s}"


def package_visor_for_bandeja(
    *,
    upc: Optional[str] = None,
    zip_path: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """
    Extrae capas visor del ZIP estatal y arma paquete local:
      staging/packages/<package_id>/{manifest.json, c_a.zip, c_ar.zip, …}

    No sube a Supabase ni hace apply. Destino futuro: amigo_inbox.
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

    inv_result = inventory_state_zip(upc=upc, zip_path=zip_path)
    if not inv_result.get("ok"):
        return inv_result
    inventory = inv_result["inventory"]
    src = Path(inventory["zip_path"])
    cve_ent = inventory["cve_ent"]
    chosen_upc = str(inventory.get("upc") or "")
    edition = None
    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    latest = (profile.get("last_run") or {}).get("latest") if isinstance(profile.get("last_run"), dict) else {}
    if isinstance(ld, dict) and ld.get("edition"):
        edition = ld.get("edition")
    elif isinstance(latest, dict):
        edition = latest.get("edition")

    package_id = _safe_package_id(edition, cve_ent, chosen_upc)
    out_dir = packages_root() / package_id
    if out_dir.is_dir() and not force:
        return {
            "ok": True,
            "status": "package_already_present",
            "message": (
                f"Paquete ya existe en {out_dir}. Use force=true para regenerar."
            ),
            "package_id": package_id,
            "package_dir": str(out_dir),
            "inventory": inventory,
            "ran_at": _utc_now_iso(),
        }

    if out_dir.is_dir() and force:
        import shutil

        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    visor = list(inventory.get("visor_layers") or [])
    if not visor:
        return {
            "ok": False,
            "status": "no_visor_layers",
            "message": "El inventario no tiene capas visor para empaquetar.",
            "inventory": inventory,
            "ran_at": _utc_now_iso(),
        }

    items: List[Dict[str, Any]] = []
    built: List[Dict[str, Any]] = []
    with zipfile.ZipFile(src, "r") as zf:
        for layer in visor:
            amigo_key = layer.get("amigo_key")
            stem = layer.get("stem")
            if not amigo_key or not stem:
                continue
            members = _members_for_stem(zf, str(stem))
            if not any(m.lower().endswith(".shp") for m in members):
                return {
                    "ok": False,
                    "status": "shp_incomplete",
                    "message": f"Falta .shp para stem={stem} ({amigo_key}).",
                    "ran_at": _utc_now_iso(),
                }
            layer_zip = out_dir / f"{amigo_key}.zip"
            with zipfile.ZipFile(layer_zip, "w", compression=zipfile.ZIP_DEFLATED) as out_zf:
                stem_l = str(stem).lower()
                for member in members:
                    base = member.replace("\\", "/").split("/")[-1]
                    # Renombrar stem INEGI → amigo_key (c_a.shp, …)
                    ext = base.lower()[len(stem_l) :]  # incluye el punto
                    arcname = f"{amigo_key}{ext}"
                    data = zf.read(member)
                    out_zf.writestr(arcname, data)
            file_name = f"{amigo_key}.zip"
            items.append(
                {
                    "amigo_key": amigo_key,
                    "file": file_name,
                    "edition_label": f"Marco {edition}" if edition else "Marco geoestadístico",
                    "reference_period": str(edition) if edition else None,
                    "source_stem": stem,
                    "inegi_name": layer.get("inegi_name"),
                }
            )
            built.append(
                {
                    "amigo_key": amigo_key,
                    "file": file_name,
                    "bytes": layer_zip.stat().st_size,
                    "path": str(layer_zip),
                }
            )

    from inegi_watcher.context import get_source_id

    day = datetime.now(timezone.utc).date().isoformat()
    sid = get_source_id()
    manifest = {
        "package_id": package_id,
        "created_at": day,
        "publisher": "inegi_watcher",
        "notes": (
            f"Paquete {sid} → capas visor (local). "
            "Entregar con POST /api/admin/inegi-watcher/deliver (prepare+apply+bootstrap)."
        ),
        "source": {
            "upc": chosen_upc,
            "cve_ent": cve_ent,
            "slug": inventory.get("slug"),
            "edition": edition,
            "state_zip": str(src),
            "source_id": sid,
            "source_key": profile.get("source_key") or sid,
        },
        "items": items,
        "cleanup_hint": (
            "Tras apply exitoso en bandeja/Data Refresh, borrar staging del UPC "
            "(DELETE /api/admin/inegi-watcher/staging) y opcionalmente este paquete."
        ),
    }
    man_path = out_dir / "manifest.json"
    man_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    summary = {
        "package_id": package_id,
        "package_dir": str(out_dir),
        "manifest_path": str(man_path),
        "upc": chosen_upc,
        "cve_ent": cve_ent,
        "edition": edition,
        "items_count": len(items),
        "layers": built,
        "created_at": _utc_now_iso(),
    }
    profile["last_package"] = summary
    save_profile(profile)

    return {
        "ok": True,
        "status": "packaged",
        "message": (
            f"Paquete {package_id}: {len(items)} capa(s) visor en {out_dir}. "
            "Listo para Aplicar a AMIGO (completo)."
        ),
        "package": summary,
        "manifest": manifest,
        "inventory": inventory,
        "ran_at": _utc_now_iso(),
    }
