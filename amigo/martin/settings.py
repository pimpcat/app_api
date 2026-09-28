"""Resuelve URLs y modo de catálogo Martin desde env."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote, unquote, urlparse, urlunparse


def catalog_mode() -> str:
    raw = (os.getenv("MARTIN_CATALOG_MODE") or "manifest").strip().lower()
    return "discovery" if raw == "discovery" else "manifest"


def is_manifest_mode() -> bool:
    return catalog_mode() == "manifest"


def martin_db_user() -> str:
    return (os.getenv("MARTIN_DB_USER") or "grosig_martin").strip() or "grosig_martin"


def martin_db_password() -> str:
    pwd = (os.getenv("MARTIN_DB_PASSWORD") or "").strip()
    if pwd:
        return pwd
    return (os.getenv("DB_PASSWORD") or "").strip()


def apply_grants_on_boot() -> bool:
    raw = (os.getenv("MARTIN_APPLY_GRANTS_ON_BOOT") or "true").strip().lower()
    return raw not in ("0", "false", "no", "off")


def publication_schema() -> str:
    return (os.getenv("MARTIN_PUBLICATION_SCHEMA") or "tiles").strip() or "tiles"


def publication_mode() -> str:
    """tiles = views tiles.* + Martin auto_publish; legacy_yaml = manifest tables explícito."""
    raw = (os.getenv("MARTIN_PUBLICATION_MODE") or "tiles").strip().lower()
    if raw in ("legacy", "yaml", "manifest_tables", "legacy_yaml"):
        return "legacy_yaml"
    return "tiles"


def uses_tiles_hot_reload() -> bool:
    """True: PostgresReloader (reload_interval) descubre views tiles.* sin restart."""
    return publication_mode() == "tiles"


def martin_reload_interval() -> str:
    return (os.getenv("MARTIN_RELOAD_INTERVAL") or "10s").strip() or "10s"


def visor_catalog_source() -> str:
    raw = (os.getenv("VISOR_CATALOG_SOURCE") or "api").strip().lower()
    return "static" if raw == "static" else "api"


def _repo_root() -> Path:
    stack = Path("/stack")
    if stack.is_dir():
        return stack
    return Path(__file__).resolve().parents[3]


def mbtiles_container_path() -> str:
    return (os.getenv("MARTIN_MBTILES_MEXICO") or "/tiles/vector/mexico.mbtiles").strip()


def mbtiles_host_path() -> Path | None:
    """Ruta del MBTiles si el archivo existe (host, /stack o montaje del contenedor)."""
    host_candidates = [
        Path(os.getenv("MARTIN_MBTILES_HOST") or ""),
        _repo_root() / "vector tiles" / "mexico.mbtiles",
        Path("/stack/vector tiles/mexico.mbtiles"),
        Path(mbtiles_container_path()),
    ]
    for candidate in host_candidates:
        if str(candidate).strip() and candidate.is_file():
            return candidate
    return None


def mbtiles_available() -> bool:
    return mbtiles_host_path() is not None


def yaml_output_path() -> str:
    """Ruta del YAML temático (PostGIS) que lee martin_thematic."""
    for key in (
        "MARTIN_THEMATIC_YAML_PATH",
        "MARTIN_YAML_PATH",
        "MARTIN_YAML_OUTPUT",
        "MARTIN_CONFIG_PATH",
    ):
        val = (os.getenv(key) or "").strip()
        if val:
            return val
    return "/martin-thematic.yaml"


def yaml_basemap_output_path() -> str:
    """Ruta del YAML estático de martin_basemap (lectura; reconcile no lo escribe)."""
    for key in ("MARTIN_BASEMAP_YAML_PATH", "MARTIN_BASEMAP_YAML_OUTPUT"):
        val = (os.getenv(key) or "").strip()
        if val:
            return val
    return "/martin-basemap.yaml"


def table_properties_path() -> str:
    return (os.getenv("MARTIN_TABLE_PROPERTIES_PATH") or "").strip() or _default_table_props_path()


def _default_table_props_path() -> str:
    root = os.getenv("AMIGO_CATALOG_PACKAGE_ROOT") or "/config/packages"
    # config/martin vive junto a packages en repo; en Docker montar ./config/martin
    candidate = os.path.join(os.path.dirname(root.rstrip("/\\")), "martin", "table_properties.json")
    if os.path.isabs(candidate):
        return candidate
    here = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    return os.path.join(here, "config", "martin", "table_properties.json")


def _explicit_martin_url(kind: str) -> str:
    if kind == "core":
        return (os.getenv("AMIGO_CORE_MARTIN_DATABASE_URL") or "").strip()
    return (os.getenv("AMIGO_IMPL_MARTIN_DATABASE_URL") or "").strip()


def _base_url(kind: str) -> str:
    if kind == "core":
        return (os.getenv("AMIGO_CORE_DATABASE_URL") or "").strip()
    return (os.getenv("AMIGO_IMPL_DATABASE_URL") or os.getenv("GEO_DATABASE_URL") or "").strip()


def pg_connect_kwargs(url: str) -> dict:
    """Parámetros psycopg desde URL (password vía unquote, sin re-encode)."""
    parsed = urlparse(url.strip())
    return {
        "host": parsed.hostname or "db_mapas",
        "port": parsed.port or 5432,
        "dbname": unquote((parsed.path or "").lstrip("/") or "postgres"),
        "user": unquote(parsed.username or "postgres"),
        "password": unquote(parsed.password or ""),
    }


def admin_connect_kwargs(kind: str) -> dict:
    """Conexión superusuario para GRANTs — usa DB_USER/DB_PASSWORD del env (evita * en URL)."""
    base = _base_url(kind)
    if not base:
        raise ValueError(f"MISSING_DATABASE_URL_{kind.upper()}")
    kwargs = pg_connect_kwargs(base)
    db_user = (os.getenv("DB_USER") or "").strip()
    db_password = (os.getenv("DB_PASSWORD") or "").strip()
    if db_user:
        kwargs["user"] = db_user
    if db_password:
        kwargs["password"] = db_password
    return kwargs


def martin_connect_kwargs(kind: str) -> dict:
    """Conexión grosig_martin (host/db desde URL admin, credenciales MARTIN_*)."""
    kwargs = admin_connect_kwargs(kind)
    pwd = martin_db_password()
    if not pwd:
        raise ValueError("MARTIN_DB_PASSWORD_REQUIRED")
    kwargs["user"] = martin_db_user()
    kwargs["password"] = pwd
    return kwargs


def normalize_pg_url(url: str) -> str:
    """Re-encode user/password (p. ej. * en la contraseña) para clientes PostgreSQL."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("postgresql", "postgres"):
        return url.strip()
    user = quote(parsed.username or "", safe="")
    password = quote(parsed.password or "", safe="")
    host = parsed.hostname or "localhost"
    port = parsed.port or 5432
    db = (parsed.path or "").lstrip("/") or "postgres"
    netloc = f"{user}:{password}@{host}:{port}"
    return urlunparse((parsed.scheme, netloc, f"/{db}", "", "", ""))


def build_martin_database_url(kind: str) -> str:
    """URL de conexión Martin (usuario grosig_martin) para CORE o GRO."""
    kwargs = martin_connect_kwargs(kind)
    netloc = (
        f"{quote(kwargs['user'], safe='')}:{quote(kwargs['password'], safe='')}"
        f"@{kwargs['host']}:{kwargs['port']}"
    )
    return urlunparse(("postgresql", netloc, f"/{kwargs['dbname']}", "", "", ""))


def admin_database_url(kind: str) -> str:
    """DSN admin/runtime (FastAPI) para GRANTs."""
    return _base_url(kind)


def martin_yaml_env_placeholders() -> dict[str, str]:
    """Placeholders ${VAR} para martin.yaml (Martin expande env)."""
    return {
        "impl": "${AMIGO_IMPL_MARTIN_DATABASE_URL}",
        "core": "${AMIGO_CORE_MARTIN_DATABASE_URL}",
    }
