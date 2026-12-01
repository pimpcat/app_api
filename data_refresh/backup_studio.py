"""Backup Studio: ZIP con dumps de las bases GroSIG 2.0 + configuración (+ MBTiles opcional).

Componentes (release 2.0):
  core         AMIGO-00-CORE (marco nacional, sistema)
  impl         base de la instancia (p. ej. AMIGO-12-GRO)
  cartography  GroSIG_Cartography
  legacy_atlas base atlas congelada (solo si LEGACY_ATLAS_DATABASE_URL está configurada)
  config       catálogos, paquetes, tema (imágenes/perfiles), íconos, YAML de Martin sanitizados
  cartography_files  plantillas activas, borradores/versiones y logos del Cartography Studio
  mbtiles      mapa base local (grande)

Dumps en formato custom (pg_restore), nombrados como en el instalador (databases/amigo_00_core.backup).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import unquote, urlparse

from config import database_name_from_url, get_settings

logger = logging.getLogger(__name__)

BACKUP_ROOT = Path(os.getenv("BACKUP_STUDIO_DIR", "/data/backups"))
KEEP_BACKUPS = int(os.getenv("BACKUP_STUDIO_KEEP", "5") or 5)
# id tipico: 20260807_142142_495d271b
_SAFE_BACKUP_ID = re.compile(r"^[0-9]{8}_[0-9]{6}_[a-f0-9]{8}$")

CONFIG_DIRS = [
    Path("/config/visor"),
    Path("/config/theme"),
    Path("/config/geography"),
    Path("/config/inv"),
    Path("/config/explorer"),
    Path("/config/indicators"),
    Path("/config/packages"),
    Path("/config/martin"),
]
VISOR_ICONS_DIR = Path(os.getenv("VISOR_ICONS_MAP_DIR", "/data/visor_icons_map"))
MARTIN_YAMLS = [
    Path(os.getenv("MARTIN_THEMATIC_YAML_PATH") or os.getenv("MARTIN_YAML_PATH") or "/config/martin-thematic.yaml"),
    Path(os.getenv("MARTIN_BASEMAP_YAML_PATH") or "/config/martin-basemap.yaml"),
    Path("/config/martin.yaml"),
]
MBTILES_CANDIDATES = [
    Path(os.getenv("MBTILES_PATH", "/tiles/vector/mexico.mbtiles")),
    Path("/tiles/vector/mexico.mbtiles"),
]

DB_COMPONENTS = ("core", "impl", "cartography", "legacy_atlas")
ALL_COMPONENTS = DB_COMPONENTS + ("config", "cartography_files", "mbtiles")
# Respaldos creados antes de 2.0 (include_atlas apuntaba a la base de la instancia).
_LEGACY_OPTION_MAP = {
    "include_atlas": "impl",
    "include_cartography": "cartography",
    "include_config": "config",
    "include_mbtiles": "mbtiles",
}
_STORED_SUFFIXES = {".backup", ".mbtiles", ".png", ".jpg", ".jpeg", ".webp", ".zip", ".gz"}


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{stamp}_{secrets.token_hex(4)}"


def _assert_safe_backup_id(backup_id: str) -> str:
    bid = str(backup_id or "").strip()
    if not _SAFE_BACKUP_ID.match(bid):
        raise ValueError("BACKUP_ID_INVALID")
    return bid


def _job_dir(backup_id: str) -> Path:
    bid = _assert_safe_backup_id(backup_id)
    root = BACKUP_ROOT.resolve()
    path = (root / bid).resolve()
    if path.parent != root:
        raise ValueError("BACKUP_ID_INVALID")
    return path


def _status_path(backup_id: str) -> Path:
    return _job_dir(backup_id) / "status.json"


def _write_status(backup_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    d = _job_dir(backup_id)
    d.mkdir(parents=True, exist_ok=True)
    data = dict(data)
    data["id"] = backup_id
    data["updated_at"] = _iso_now()
    _status_path(backup_id).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return data


def _read_status(backup_id: str) -> Optional[Dict[str, Any]]:
    try:
        p = _status_path(backup_id)
    except ValueError:
        return None
    if not p.is_file():
        return None
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return None


def _update(backup_id: str, **fields: Any) -> Dict[str, Any]:
    return _write_status(backup_id, {**(_read_status(backup_id) or {}), **fields})


# ---------------------------------------------------------------- bases ---

def _parse_db_url(url: str) -> Dict[str, str]:
    u = urlparse(url)
    return {
        "host": u.hostname or "db_mapas",
        "port": str(u.port or 5432),
        "user": unquote(u.username or "postgres"),
        "password": unquote(u.password or ""),
        "dbname": unquote((u.path or "/").lstrip("/")),
    }


def dump_file_name(dbname: str) -> str:
    """AMIGO-00-CORE → amigo_00_core.backup (misma convención que el instalador)."""
    slug = re.sub(r"[^a-z0-9]+", "_", dbname.lower()).strip("_") or "database"
    return f"{slug}.backup"


def _database_sources() -> Dict[str, Dict[str, str]]:
    """{componente: {url, name, label}} de las bases configuradas en este servidor."""
    from amigo.settings import get_amigo_settings

    settings = get_settings()
    amigo = get_amigo_settings()
    impl_url = (amigo.get("impl_database_url") or settings.get("database_url") or "").strip()
    out: Dict[str, Dict[str, str]] = {}
    for key, url, label in (
        ("core", amigo.get("core_database_url"), "Base nacional"),
        ("impl", impl_url, "Base de la instancia"),
        ("cartography", settings.get("cartography_database_url"), "Base de cartografía"),
        ("legacy_atlas", settings.get("legacy_atlas_database_url"), "Base legacy atlas (congelada)"),
    ):
        url = (url or "").strip()
        if not url:
            continue
        name = database_name_from_url(url)
        if not name:
            continue
        out[key] = {"url": url, "name": name, "label": label}
    if "legacy_atlas" in out and out["legacy_atlas"]["name"] in {
        v["name"] for k, v in out.items() if k != "legacy_atlas"
    }:
        del out["legacy_atlas"]
    return out


def _pg_env(db: Dict[str, str]) -> Dict[str, str]:
    env = os.environ.copy()
    if db.get("password"):
        env["PGPASSWORD"] = db["password"]
    env["PGCONNECT_TIMEOUT"] = "10"
    return env


def _run_pg_dump(db: Dict[str, str], out_file: Path) -> None:
    out_file.parent.mkdir(parents=True, exist_ok=True)
    args = [
        "pg_dump",
        "-h", db["host"],
        "-p", db["port"],
        "-U", db["user"],
        "-d", db["dbname"],
        "-F", "c",
        "-f", str(out_file),
    ]
    proc = subprocess.run(args, env=_pg_env(db), capture_output=True, text=True, timeout=3 * 3600)
    if proc.returncode != 0:
        raise RuntimeError(
            f"pg_dump {db['dbname']} falló: {(proc.stderr or proc.stdout or '')[:400]}"
        )


def _database_size(url: str) -> Optional[int]:
    try:
        import psycopg

        with psycopg.connect(url, connect_timeout=3) as conn, conn.cursor() as cur:
            cur.execute("SELECT pg_database_size(current_database())")
            row = cur.fetchone()
            return int(row[0]) if row else None
    except Exception:
        return None


def _pg_dump_version() -> Optional[str]:
    if not shutil.which("pg_dump"):
        return None
    try:
        proc = subprocess.run(["pg_dump", "--version"], capture_output=True, text=True, timeout=10)
        return (proc.stdout or "").strip() or None
    except Exception:
        return None


# --------------------------------------------------------------- archivos ---

def _sanitize_yaml(src: Path, dest: Path) -> None:
    text = src.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"(postgres(?:ql)?://[^:/@\s]+:)([^@\s]+)(@)", r"\1***\3", text, flags=re.I)
    text = re.sub(r"(?im)^(\s*password\s*:\s*).+$", r"\1***", text)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")


def _copy_tree(src: Path, dest: Path) -> int:
    if not src.is_dir():
        return 0
    shutil.copytree(
        src,
        dest,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.bak", "*.bak.*", "*.tmp"),
    )
    return sum(1 for p in dest.rglob("*") if p.is_file())


def _cartography_paths() -> Dict[str, Path]:
    try:
        from cartography_engine.config import get_cartography_settings

        cs = get_cartography_settings()
        paths = {
            "templates": Path(cs["templates_dir"]),
            "products": Path(cs["product_store_dir"]),
            "assets": Path(cs["assets_dir"]),
            "instance_overrides.json": Path(cs["instance_overrides_file"]),
            "datasources_managed.json": Path(cs["managed_datasources_file"]),
        }
        if cs.get("branding_file"):
            paths["branding_file.json"] = Path(cs["branding_file"])
        return paths
    except Exception:
        return {}


def _copy_path(src: Path, dest: Path) -> int:
    if src.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        return 1
    return _copy_tree(src, dest)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _zip_add(zf: zipfile.ZipFile, path: Path, arcname: str) -> None:
    method = zipfile.ZIP_STORED if path.suffix.lower() in _STORED_SUFFIXES else zipfile.ZIP_DEFLATED
    zf.write(path, arcname=arcname, compress_type=method)


# ------------------------------------------------------------ listado/API ---

def _normalize_components(opts: Dict[str, Any]) -> List[str]:
    comps = opts.get("components")
    if isinstance(comps, list):
        return [c for c in comps if c in ALL_COMPONENTS]
    return [comp for key, comp in _LEGACY_OPTION_MAP.items() if opts.get(key)]


def prune_old_backups(keep: int = KEEP_BACKUPS) -> List[str]:
    if not BACKUP_ROOT.is_dir():
        return []
    dirs = sorted(
        [p for p in BACKUP_ROOT.iterdir() if p.is_dir() and _SAFE_BACKUP_ID.match(p.name)],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    dropped: List[str] = []
    for p in dirs[keep:]:
        st = _read_status(p.name) or {}
        if st.get("status") in ("queued", "running"):
            continue
        shutil.rmtree(p, ignore_errors=True)
        dropped.append(p.name)
    return dropped


def list_backups(limit: int = 20) -> List[Dict[str, Any]]:
    if not BACKUP_ROOT.is_dir():
        return []
    items: List[Dict[str, Any]] = []
    for p in sorted(BACKUP_ROOT.iterdir(), key=lambda x: x.name, reverse=True):
        if not p.is_dir() or not _SAFE_BACKUP_ID.match(p.name):
            continue
        st = _read_status(p.name)
        if st:
            st.setdefault("components", _normalize_components(st.get("options") or {}))
            items.append(st)
        if len(items) >= limit:
            break
    return items


def get_backup(backup_id: str) -> Optional[Dict[str, Any]]:
    try:
        return _read_status(backup_id)
    except ValueError:
        return None


def delete_backup(backup_id: str) -> Dict[str, Any]:
    """Elimina un respaldo del disco (ZIP + carpeta del job)."""
    bid = _assert_safe_backup_id(backup_id)
    st = _read_status(bid)
    if not st:
        raise FileNotFoundError("BACKUP_NOT_FOUND")
    if str(st.get("status") or "") in ("queued", "running"):
        raise ValueError("BACKUP_IN_PROGRESS")
    path = _job_dir(bid)
    if not path.is_dir():
        raise FileNotFoundError("BACKUP_NOT_FOUND")
    shutil.rmtree(path)
    logger.info("Backup eliminado: %s", bid)
    return {"ok": True, "id": bid, "deleted": True}


def download_path(backup_id: str) -> Optional[Path]:
    try:
        st = _read_status(backup_id)
    except ValueError:
        return None
    if not st or st.get("status") != "ready":
        return None
    zip_name = st.get("zip_name") or "backup.zip"
    p = _job_dir(backup_id) / zip_name
    return p if p.is_file() else None


def _any_running() -> bool:
    return any(b.get("status") in ("queued", "running") for b in list_backups(limit=KEEP_BACKUPS + 5))


def enqueue_backup(
    *,
    components: Optional[List[str]] = None,
    include_atlas: bool = False,
    include_cartography: bool = False,
    include_config: bool = False,
    include_mbtiles: bool = False,
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    if components is None:
        components = _normalize_components(
            {
                "include_atlas": include_atlas,
                "include_cartography": include_cartography,
                "include_config": include_config,
                "include_mbtiles": include_mbtiles,
            }
        )
    unknown = [c for c in components if c not in ALL_COMPONENTS]
    if unknown:
        raise ValueError(f"BACKUP_UNKNOWN_COMPONENT:{','.join(unknown)}")
    comps = [c for c in ALL_COMPONENTS if c in components]
    if not comps:
        raise ValueError("BACKUP_EMPTY_SELECTION")
    sources = _database_sources()
    missing = [c for c in comps if c in DB_COMPONENTS and c not in sources]
    if missing:
        raise ValueError(f"BACKUP_DB_NOT_CONFIGURED:{','.join(missing)}")
    if _any_running():
        raise ValueError("BACKUP_ALREADY_RUNNING")

    bid = _new_id()
    return _write_status(
        bid,
        {
            "status": "queued",
            "created_at": _iso_now(),
            "user_id": user_id,
            "components": comps,
            "options": {"components": comps},
            "progress": 0,
            "label": "En cola",
            "error": None,
            "warnings": [],
            "zip_name": None,
            "size_bytes": None,
        },
    )


# ----------------------------------------------------------------- job ---

def _readme(backup_id: str, manifest: Dict[str, Any]) -> str:
    lines = [
        "GroSIG — Studio Respaldo",
        f"id: {backup_id}",
        f"creado: {manifest['created_at']}",
        "",
        "Contenido:",
    ]
    for db in manifest["databases"]:
        lines.append(f"  databases/{db['file']}  ← {db['name']} ({db['component']})")
    for key in ("config", "cartography_files", "mbtiles"):
        if key in manifest["components"]:
            lines.append(f"  {key}/")
    lines += [
        "",
        "No incluye .env, contraseñas ni data_postgres. Los YAML de Martin van sin contraseñas.",
        "",
        "Verificar integridad:  databases/SHA256SUMS.txt",
        "",
        "Restaurar una base (desde el host, con el stack arriba):",
        "  docker cp databases/<archivo>.backup db_atlas:/tmp/r.backup",
        '  docker exec db_atlas dropdb -U postgres --if-exists --force "<NOMBRE>"',
        '  docker exec db_atlas createdb -U postgres "<NOMBRE>"',
        '  docker exec db_atlas pg_restore -U postgres -d "<NOMBRE>" --no-owner --no-acl /tmp/r.backup',
        "  (luego: GroSIG Deployment Manager → 'Solo restaurar bases' regenera roles/permisos de Martin,",
        "   o copie los .backup a la carpeta databases/ del release con los nombres del manifest)",
    ]
    return "\n".join(lines) + "\n"


def run_backup_job(backup_id: str) -> Dict[str, Any]:
    st = _read_status(backup_id)
    if not st:
        raise ValueError("BACKUP_NOT_FOUND")
    comps = st.get("components") or _normalize_components(st.get("options") or {})
    job = _job_dir(backup_id)
    work = job / "work"
    work.mkdir(parents=True, exist_ok=True)
    warnings: List[str] = []
    manifest: Dict[str, Any] = {
        "product": "GroSIG",
        "created_at": _iso_now(),
        "backup_id": backup_id,
        "components": comps,
        "pg_dump": _pg_dump_version(),
        "databases": [],
        "files": {},
    }
    steps = len(comps) + 1
    done = 0

    def progress(label: str) -> None:
        _update(backup_id, status="running", progress=5 + int(85 * done / steps), label=label)

    try:
        progress("Iniciando")
        sources = _database_sources() if any(c in DB_COMPONENTS for c in comps) else {}
        db_dir = work / "databases"

        for comp in DB_COMPONENTS:
            if comp not in comps:
                continue
            src = sources.get(comp)
            if not src:
                raise RuntimeError(f"Base '{comp}' no configurada en el servidor")
            progress(f"pg_dump {src['name']}")
            out = db_dir / dump_file_name(src["name"])
            _run_pg_dump(_parse_db_url(src["url"]), out)
            manifest["databases"].append(
                {
                    "component": comp,
                    "name": src["name"],
                    "file": out.name,
                    "bytes": out.stat().st_size,
                    "sha256": _sha256(out),
                }
            )
            done += 1

        if manifest["databases"]:
            (db_dir / "SHA256SUMS.txt").write_text(
                "".join(f"{d['sha256']}  {d['file']}\n" for d in manifest["databases"]),
                encoding="utf-8",
            )

        if "config" in comps:
            progress("Copiando configuración")
            cfg = work / "config"
            counts: Dict[str, int] = {}
            for src in CONFIG_DIRS:
                n = _copy_tree(src, cfg / src.name)
                if n:
                    counts[src.name] = n
            n = _copy_tree(VISOR_ICONS_DIR, cfg / "visor_icons_map")
            if n:
                counts["visor_icons_map"] = n
            for y in MARTIN_YAMLS:
                if y.is_file():
                    _sanitize_yaml(y, cfg / "martin_yaml" / y.name)
                    counts[f"martin_yaml/{y.name}"] = 1
            if not counts:
                warnings.append("config: no se encontró ninguna carpeta de configuración montada")
            manifest["files"]["config"] = counts
            done += 1

        if "cartography_files" in comps:
            progress("Copiando plantillas y productos de cartografía")
            paths = _cartography_paths()
            counts = {}
            for name, src in paths.items():
                n = _copy_path(src, work / "cartography_files" / name)
                if n:
                    counts[name] = n
            if not counts:
                warnings.append("cartography_files: rutas del Cartography Engine no disponibles")
            manifest["files"]["cartography_files"] = counts
            done += 1

        if "mbtiles" in comps:
            progress("Copiando MBTiles (puede tardar)")
            mb = next((p for p in MBTILES_CANDIDATES if p.is_file()), None)
            if mb:
                dest = work / "mbtiles" / mb.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(mb, dest)
                manifest["files"]["mbtiles"] = {mb.name: 1}
            else:
                warnings.append("mbtiles: no se encontró mexico.mbtiles en las rutas montadas")
            done += 1

        progress("Creando ZIP")
        manifest["warnings"] = warnings
        zip_name = f"grosig_backup_{backup_id}.zip"
        zip_path = job / zip_name
        part = job / (zip_name + ".part")
        with zipfile.ZipFile(part, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
            zf.writestr("README.txt", _readme(backup_id, manifest))
            zf.writestr("MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            for p in sorted(work.rglob("*")):
                if p.is_file():
                    _zip_add(zf, p, p.relative_to(work).as_posix())
        part.replace(zip_path)

        size = zip_path.stat().st_size
        shutil.rmtree(work, ignore_errors=True)
        prune_old_backups(KEEP_BACKUPS)
        return _update(
            backup_id,
            status="ready",
            progress=100,
            label="Listo para descargar" + (" (con avisos)" if warnings else ""),
            zip_name=zip_name,
            size_bytes=size,
            databases=[{k: d[k] for k in ("component", "name", "file", "bytes")} for d in manifest["databases"]],
            warnings=warnings,
            error=None,
        )
    except Exception as exc:
        logger.exception("Backup %s falló", backup_id)
        shutil.rmtree(work, ignore_errors=True)
        for leftover in job.glob("*.zip.part"):
            leftover.unlink(missing_ok=True)
        return _update(
            backup_id,
            status="failed",
            progress=100,
            label="Error",
            error=str(exc)[:800],
            warnings=warnings,
        )


# ---------------------------------------------------------------- meta ---

def meta() -> Dict[str, Any]:
    sources = _database_sources()
    mb = next((p for p in MBTILES_CANDIDATES if p.is_file()), None)
    carto_paths = _cartography_paths()
    components: List[Dict[str, Any]] = []
    for comp in DB_COMPONENTS:
        src = sources.get(comp)
        if not src:
            continue
        components.append(
            {
                "id": comp,
                "group": "databases",
                "label": f"{src['label']}: {src['name']}",
                "available": True,
                "default": comp != "legacy_atlas",
                "size_bytes": _database_size(src["url"]),
            }
        )
    components += [
        {
            "id": "config",
            "group": "files",
            "label": "Configuración (catálogos, paquetes, tema, íconos, Martin sin contraseñas)",
            "available": True,
            "default": True,
        },
        {
            "id": "cartography_files",
            "group": "files",
            "label": "Cartografía: plantillas, borradores/versiones y logos",
            "available": any(p.exists() for p in carto_paths.values()),
            "default": any(p.exists() for p in carto_paths.values()),
        },
        {
            "id": "mbtiles",
            "group": "files",
            "label": "Mapa base local (MBTiles, puede ser muy grande)",
            "available": mb is not None,
            "default": False,
            "size_bytes": mb.stat().st_size if mb else None,
        },
    ]
    free = None
    try:
        BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(BACKUP_ROOT).free
    except OSError:
        pass
    return {
        "ok": True,
        "backup_dir": str(BACKUP_ROOT),
        "keep": KEEP_BACKUPS,
        "pg_dump_available": shutil.which("pg_dump") is not None,
        "pg_dump_version": _pg_dump_version(),
        "disk_free_bytes": free,
        "components": components,
        "running": _any_running(),
        # Compatibilidad con clientes anteriores.
        "defaults": {
            "include_atlas": "impl" in sources,
            "include_cartography": "cartography" in sources,
            "include_config": True,
            "include_mbtiles": False,
        },
        "cartography_configured": "cartography" in sources,
        "mbtiles_available": mb is not None,
        "mbtiles_path": str(mb) if mb else None,
    }
