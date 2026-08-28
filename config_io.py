"""I/O unificado de JSON de configuración (catálogos GroSIG) — Fase 0 + Fase 1.

Contrato de escritura:
  - Backup rolling ``{name}.bak``
  - Backup con marca ``{name}.bak.{UTC stamp}``
  - Escritura via ``.tmp`` + ``os.replace``
  - Prune de stamped backups (keep = CONFIG_JSON_BAK_KEEP, default 10)

Contrato de lectura (Fase 1):
  - ``load_json`` / ``resolve_config_path`` / ``catalog_candidate_paths``
  - ``JsonFileCache`` (path + mtime)
  - ``list_backups`` / ``prune_stamped_backups``

Usado por writers/loaders de Visor, Theme, Geography, INV, Explorer, Indicators, branding.
"""

from __future__ import annotations

import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from config_json_errors import dump_json_object, load_json_object, verify_json_roundtrip

_STAMP_RE = re.compile(r"\.bak\.(\d{8}T\d{6}Z)$")


def bak_keep_count(default: int = 10) -> int:
    raw = os.getenv("CONFIG_JSON_BAK_KEEP", "").strip()
    if not raw:
        return default
    try:
        n = int(raw)
    except ValueError:
        return default
    return max(1, min(50, n))


def load_json(path: Union[str, Path]) -> Dict[str, Any]:
    """Carga un objeto JSON desde disco (errores tipados ConfigJsonSyntaxError)."""
    return load_json_object(Path(path))


def catalog_candidate_paths(
    env_name: str,
    domain: str,
    *,
    filename: str = "catalog.json",
    module_file: Union[str, Path],
    levels_to_repo: int = 1,
) -> List[Path]:
    """
    Orden típico de búsqueda de catálogos:

      1. ``$ENV``
      2. ``<repo>/config/<domain>/<filename>``
      3. ``/config/<domain>/<filename>`` (Docker)
      4. ``<app_api>/config/<domain>/<filename>``

    ``levels_to_repo``: 1 si el módulo vive en ``app_api/``; 2 si vive en
    ``app_api/<paquete>/`` (p. ej. INV).
    """
    module_dir = Path(module_file).resolve().parent
    repo = module_dir
    for _ in range(max(1, levels_to_repo)):
        repo = repo.parent
    app_api = module_dir
    for _ in range(max(0, levels_to_repo - 1)):
        app_api = app_api.parent

    rel = Path("config") / domain / filename
    paths: List[Path] = []
    env = os.getenv(env_name, "").strip()
    if env:
        paths.append(Path(env))
    paths.extend(
        [
            repo / rel,
            Path("/config") / domain / filename,
            app_api / rel,
        ]
    )
    out: List[Path] = []
    seen: set[str] = set()
    for p in paths:
        key = str(p)
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def resolve_config_path(
    candidates: List[Path],
    *,
    label: str = "config",
) -> Path:
    """Devuelve el primer path existente; si ninguno, FileNotFoundError con lista."""
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    tried = ", ".join(str(p) for p in candidates)
    raise FileNotFoundError(
        f"No se encontró {label}. Rutas probadas: {tried}"
    )


def list_stamped_backups(path: Path) -> List[Path]:
    """Backups ``name.bak.YYYYMMDDTHHMMSSZ`` junto al archivo canónico."""
    parent = path.parent
    prefix = f"{path.name}.bak."
    out: List[Path] = []
    try:
        for p in parent.iterdir():
            if not p.is_file():
                continue
            name = p.name
            if not name.startswith(prefix):
                continue
            if _STAMP_RE.search(name):
                out.append(p)
    except OSError:
        return []
    out.sort(key=lambda x: x.name)
    return out


def list_backups(path: Union[str, Path]) -> Dict[str, Any]:
    """Lista backup rolling + stamps para un archivo canónico."""
    target = Path(path)
    rolling = target.with_name(f"{target.name}.bak")
    stamped = list_stamped_backups(target)
    return {
        "path": str(target),
        "rolling": str(rolling) if rolling.is_file() else None,
        "stamped": [str(p) for p in stamped],
        "stamped_count": len(stamped),
    }


def prune_stamped_backups(path: Path, *, keep: Optional[int] = None) -> List[Path]:
    """Elimina stamped backups más antiguos; conserva los ``keep`` más recientes."""
    limit = bak_keep_count() if keep is None else max(1, min(50, int(keep)))
    stamped = list_stamped_backups(path)
    if len(stamped) <= limit:
        return []
    removed: List[Path] = []
    for old in stamped[: len(stamped) - limit]:
        try:
            old.unlink()
            removed.append(old)
        except OSError:
            continue
    return removed


def write_config_backups(path: Path) -> Optional[Path]:
    """
    Copia el archivo actual a ``.bak.{stamp}`` y ``.bak`` rolling.
    Devuelve la ruta del stamp (o None si no había archivo).
    """
    if not path.is_file():
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stamped = path.with_name(f"{path.name}.bak.{stamp}")
    rolling = path.with_name(f"{path.name}.bak")
    shutil.copy2(path, stamped)
    shutil.copy2(path, rolling)
    return stamped


def save_json_atomic(
    path: Union[str, Path],
    data: Dict[str, Any],
    *,
    keep_backups: Optional[int] = None,
    verify: bool = True,
) -> Dict[str, Any]:
    """
    Persiste un objeto JSON de forma atómica.

    Returns:
        { ok, path, backup, rolling_backup, pruned }
    """
    if not isinstance(data, dict):
        raise ValueError("save_json_atomic: data debe ser un objeto JSON")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if verify:
        verify_json_roundtrip(data)

    stamped = write_config_backups(target)
    text = dump_json_object(data)
    tmp = target.with_suffix(target.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)

    pruned = prune_stamped_backups(target, keep=keep_backups)
    rolling = target.with_name(f"{target.name}.bak")
    return {
        "ok": True,
        "path": str(target),
        "backup": str(stamped) if stamped else None,
        "rolling_backup": str(rolling) if rolling.is_file() else None,
        "pruned": [str(p) for p in pruned],
    }


class JsonFileCache:
    """Cache en memoria invalidada por path + mtime (seguro con varios workers vía mtime)."""

    def __init__(
        self,
        resolve_path: Callable[[], Path],
        *,
        transform: Optional[Callable[[Dict[str, Any], Path], Dict[str, Any]]] = None,
        use_ns: bool = False,
    ) -> None:
        self._resolve_path = resolve_path
        self._transform = transform
        self._use_ns = use_ns
        self._data: Optional[Dict[str, Any]] = None
        self._mtime: Optional[float] = None
        self._path: Optional[Path] = None

    def invalidate(self) -> None:
        self._data = None
        self._mtime = None
        self._path = None

    def load(self) -> Dict[str, Any]:
        path = self._resolve_path()
        try:
            st = path.stat()
            mtime = float(st.st_mtime_ns if self._use_ns else st.st_mtime)
        except OSError:
            mtime = None
        if (
            self._data is not None
            and self._path == path
            and self._mtime == mtime
        ):
            return self._data
        raw = load_json(path)
        data = self._transform(raw, path) if self._transform else raw
        self._data = data
        self._mtime = mtime
        self._path = path
        return data
