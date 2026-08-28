"""Configuración del API Atlas (variables de entorno / .env del stack)."""

import os
from functools import lru_cache
from urllib.parse import urlparse

from dotenv import load_dotenv

load_dotenv()


def env_flag(name: str, default: bool = False) -> bool:
    """Lee un flag booleano de entorno (1/true/yes/on). Fuente única Fase 2."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def default_cors_origins() -> list[str]:
    """Orígenes del portal vía Nginx (PORT_NGINX en .env, p. ej. 850)."""
    origins = [
        "http://localhost",
        "http://127.0.0.1",
        "http://localhost:80",
        "http://127.0.0.1:80",
    ]
    port = os.getenv("PORT_NGINX", "850").strip()
    if port and port not in ("80", "443"):
        origins.append(f"http://localhost:{port}")
        origins.append(f"http://127.0.0.1:{port}")
    return origins


def database_name_from_url(db_url: str) -> str:
    """Nombre de la base PostgreSQL en la URL (sin credenciales)."""
    if not db_url:
        return ""
    path = urlparse(db_url).path or ""
    return path.lstrip("/").split("/")[0] or ""


@lru_cache
def get_settings():
    # P3b: DATABASE_URL operativa = AMIGO impl (GRO). Atlas freeze → LEGACY_ATLAS_DATABASE_URL.
    impl_url = (os.getenv("AMIGO_IMPL_DATABASE_URL") or "").strip()
    db_url = (os.getenv("DATABASE_URL") or "").strip()
    if not db_url:
        db_url = impl_url
    db_name = os.getenv("DB_NAME", "").strip()
    if not db_url:
        user = os.getenv("DB_USER", "postgres")
        password = os.getenv("DB_PASSWORD", "")
        host = os.getenv("DB_HOST", "db_mapas")
        port = os.getenv("DB_PORT", "5432")
        name = (
            (os.getenv("AMIGO_IMPL_DB_NAME") or "").strip()
            or db_name
            or "AMIGO-12-GRO"
        )
        db_url = f"postgresql://{user}:{password}@{host}:{port}/{name}"
    elif not db_name:
        db_name = database_name_from_url(db_url)

    legacy_atlas = (os.getenv("LEGACY_ATLAS_DATABASE_URL") or "").strip()
    if not legacy_atlas:
        # Solo si DB_NAME explícito atlas y DATABASE_URL aún apunta a atlas en lab viejo
        user = os.getenv("DB_USER", "postgres")
        password = os.getenv("DB_PASSWORD", "")
        host = os.getenv("DB_HOST", "db_mapas")
        port = os.getenv("DB_PORT", "5432")
        legacy_atlas = f"postgresql://{user}:{password}@{host}:{port}/atlas"

    carto_url = os.getenv("CARTOGRAPHY_DATABASE_URL", "").strip()
    carto_name = os.getenv("CARTOGRAPHY_DB_NAME", "GroSIG_Cartography").strip() or (
        "GroSIG_Cartography"
    )
    if not carto_url:
        user = os.getenv("DB_USER", "postgres")
        password = os.getenv("DB_PASSWORD", "")
        host = os.getenv("DB_HOST", "db_mapas")
        port = os.getenv("DB_PORT", "5432")
        carto_url = f"postgresql://{user}:{password}@{host}:{port}/{carto_name}"

    # Capas PostGIS temáticas. Default = misma URL operativa (GRO).
    geo_url = (os.getenv("GEO_DATABASE_URL") or "").strip()
    if not geo_url:
        geo_url = impl_url or db_url
    if not geo_url:
        user = os.getenv("DB_USER", "postgres")
        password = os.getenv("DB_PASSWORD", "")
        host = os.getenv("DB_HOST", "db_mapas")
        port = os.getenv("DB_PORT", "5432")
        impl = (os.getenv("AMIGO_IMPL_DB_NAME") or "AMIGO-12-GRO").strip() or "AMIGO-12-GRO"
        geo_url = f"postgresql://{user}:{password}@{host}:{port}/{impl}"
    geo_schema = (os.getenv("GEO_SCHEMA") or "geo").strip() or "geo"

    return {
        "database_url": db_url,
        "database_name": db_name or database_name_from_url(db_url),
        "schema": os.getenv("ATLAS_SCHEMA", "atlas").strip() or "atlas",
        "legacy_atlas_database_url": legacy_atlas,
        "geo_database_url": geo_url,
        "geo_schema": geo_schema,
        "cartography_database_url": carto_url,
        "cartography_database_name": carto_name
        or database_name_from_url(carto_url)
        or "GroSIG_Cartography",
        "jwt_secret": os.getenv("JWT_SECRET", "").strip(),
        "jwt_expire_hours": int(os.getenv("JWT_EXPIRE_HOURS", "8") or "8"),
        "cors_mode": _parse_cors_mode(),
        "cors_origins": _parse_cors_origins(),
        "visor_shp_max_upload_mb": _env_positive_int("VISOR_SHP_MAX_UPLOAD_MB", 80),
        "indicators_upload_max_mb": _env_positive_int("INDICATORS_UPLOAD_MAX_MB", 20),
        "enable_api_docs": env_flag("ENABLE_API_DOCS", False),
        "cartography_engine_enabled": env_flag("CARTOGRAPHY_ENGINE_ENABLED", False),
        "geography_context_enabled": env_flag("GEOGRAPHY_CONTEXT_ENABLED", True),
        "inv_engine_enabled": env_flag("INV_ENGINE_ENABLED", True),
    }


def clear_settings_cache() -> None:
    """Invalida cache de get_settings (tests / reload de env)."""
    get_settings.cache_clear()


def clear_all_settings_caches() -> None:
    """Limpia caches de settings del API y motores opcionales."""
    clear_settings_cache()
    try:
        from cartography_engine.config import get_cartography_settings

        get_cartography_settings.cache_clear()
    except Exception:
        pass
    try:
        from geography_context.config import clear_geography_settings_cache

        clear_geography_settings_cache()
    except Exception:
        pass
    try:
        from inv_engine.config import clear_inv_settings_cache

        clear_inv_settings_cache()
    except Exception:
        pass
    try:
        from amigo.settings import clear_amigo_settings_cache
        from amigo.connection_manager import reset_connection_manager

        clear_amigo_settings_cache()
        reset_connection_manager()
    except Exception:
        pass


def _env_positive_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        return default


def _parse_cors_mode() -> str:
    """
    allowlist (default, prod/oficial) | open (lab / túneles aleatorios / capacitación).

    open usa allow_origin_regex permisivo; no usar en Internet público.
    """
    raw = (os.getenv("CORS_MODE") or "allowlist").strip().lower()
    if raw in ("open", "lab", "dev", "*"):
        return "open"
    return "allowlist"


def _parse_cors_origins() -> list[str]:
    """
    Lista de orígenes para CORS_MODE=allowlist.

    Rechaza ``*`` (incompatible con credentials). Si CORS_ORIGINS vacío,
    usa defaults desde PORT_NGINX (localhost / 127.0.0.1).
    """
    raw = os.getenv("CORS_ORIGINS", "").strip()
    if raw:
        items = [o.strip() for o in raw.split(",") if o.strip()]
    else:
        items = default_cors_origins()

    seen: set[str] = set()
    out: list[str] = []
    rejected_star = False
    for origin in items:
        if origin == "*":
            rejected_star = True
            continue
        if origin not in seen:
            seen.add(origin)
            out.append(origin)

    if rejected_star:
        # Evitar allow_origins=['*'] + credentials (inválido / peligroso).
        import logging

        logging.getLogger(__name__).warning(
            "CORS_ORIGINS contenía '*': ignorado en modo allowlist. "
            "Use CORS_MODE=open solo en laboratorio, o liste orígenes explícitos."
        )

    if not out:
        out = default_cors_origins()
    return out
