"""
API Atlas Municipal de Guerrero — FastAPI.

GroSIG — API backend
Copyright (c) 2025–2026 Víctor Alfonso Jorge Navarro
Autoría: Víctor Alfonso Jorge Navarro — para INEGI Coordinación Estatal Guerrero.
Ver /NOTICE y /LICENSE en la raíz del stack.

Monta todos los endpoints REST del Atlas (app_api/routers/api.py).
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import logging

from config import get_settings
from routers.api import router as api_router

logger = logging.getLogger(__name__)

settings = get_settings()
_docs_enabled = bool(settings.get("enable_api_docs"))
_cors_mode = (settings.get("cors_mode") or "allowlist").strip().lower()

app = FastAPI(
    title="Atlas Gro API",
    description="Backend del Atlas Municipal (PostgreSQL/PostGIS)",
    version="2.0.0",
    docs_url="/docs" if _docs_enabled else None,
    redoc_url="/redoc" if _docs_enabled else None,
    openapi_url="/openapi.json" if _docs_enabled else None,
)

if _cors_mode == "open":
    # Laboratorio / capacitación / túneles Cloudflare con hostname aleatorio.
    # No usar en Internet público: refleja orígenes http(s) arbitrarios.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],
        allow_origin_regex=r"^https?://[^/]+$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    logger.warning(
        "CORS_MODE=open (lab): orígenes http(s) permisivos. "
        "En producción use CORS_MODE=allowlist y CORS_ORIGINS explícitos."
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings["cors_origins"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    logger.info(
        "CORS_MODE=allowlist (%s origen/es): %s",
        len(settings["cors_origins"]),
        ", ".join(settings["cors_origins"][:8])
        + ("…" if len(settings["cors_origins"]) > 8 else ""),
    )

if not _docs_enabled:
    logger.info("OpenAPI/Swagger deshabilitado (ENABLE_API_DOCS=false).")

from amigo.instance_session_middleware import InstanceSessionMiddleware

app.add_middleware(InstanceSessionMiddleware)

try:
    from amigo.telemetry_http_middleware import TelemetryHttpMiddleware

    app.add_middleware(TelemetryHttpMiddleware)
except Exception as exc:
    logger.warning("TelemetryHttpMiddleware no disponible: %s", exc)

app.include_router(api_router)

try:
    from ruteo.router import router as ruteo_router

    app.include_router(ruteo_router)
except Exception as exc:
    logger.warning("Módulo ruteo no disponible (portal sigue operativo): %s", exc)

if settings.get("cartography_engine_enabled"):
    try:
        from cartography_engine.router import router as cartography_router

        app.include_router(cartography_router)
        logger.info("GroSIG Cartography Engine habilitado (CARTOGRAPHY_ENGINE_ENABLED=true).")
    except Exception as exc:
        logger.warning(
            "Cartography Engine no disponible (Atlas sigue operativo): %s",
            exc,
        )
else:
    logger.info("GroSIG Cartography Engine deshabilitado (CARTOGRAPHY_ENGINE_ENABLED=false).")

if settings.get("geography_context_enabled"):
    try:
        from geography_context.router import router as geography_context_router

        app.include_router(geography_context_router)
        logger.info(
            "GroSIG Geography Context habilitado (GEOGRAPHY_CONTEXT_ENABLED=true)."
        )
    except Exception as exc:
        logger.warning(
            "Geography Context no disponible (Atlas sigue operativo): %s",
            exc,
        )
else:
    logger.info(
        "GroSIG Geography Context deshabilitado (GEOGRAPHY_CONTEXT_ENABLED=false)."
    )

if settings.get("inv_engine_enabled"):
    try:
        from inv_engine.router import router as inv_engine_router

        app.include_router(inv_engine_router)
        logger.info("GroSIG INV Engine habilitado (INV_ENGINE_ENABLED=true).")
    except Exception as exc:
        logger.warning(
            "INV Engine no disponible (Atlas sigue operativo): %s",
            exc,
        )
else:
    logger.info("GroSIG INV Engine deshabilitado (INV_ENGINE_ENABLED=false).")

# Auth admin: siempre montar (login-instancias no debe depender de data-refresh).
try:
    from routers.admin_auth import router as admin_auth_router
    from routers.admin_users import router as admin_users_router
    from routers.admin_package import router as admin_package_router

    app.include_router(admin_auth_router)
    app.include_router(admin_users_router)
    app.include_router(admin_package_router)
    logger.info("Admin auth montado (/api/admin/login, /api/admin/login-instancias).")
except Exception as exc:
    logger.error("Admin auth NO disponible (Studios sin login): %s", exc)

try:
    from routers.admin_analytics import router as admin_analytics_router
    from routers.visor_admin import router as visor_admin_router
    from routers.visor_analysis_admin import router as visor_analysis_admin_router
    from routers.visor_basemaps import router as visor_basemaps_router
    from routers.indicators_admin import router as indicators_admin_router
    from routers.theme_admin import router as theme_admin_router
    from routers.theme_public import router as theme_public_router
    from routers.explorer_admin import router as explorer_admin_router
    from routers.explorer_public import router as explorer_public_router
    from routers.admin_backups import router as admin_backups_router

    app.include_router(admin_analytics_router)
    app.include_router(visor_admin_router)
    app.include_router(visor_analysis_admin_router)
    app.include_router(visor_basemaps_router)
    app.include_router(indicators_admin_router)
    app.include_router(theme_admin_router)
    app.include_router(theme_public_router)
    app.include_router(explorer_admin_router)
    app.include_router(explorer_public_router)
    app.include_router(admin_backups_router)
except Exception as exc:
    logger.warning("Módulos admin visor/indicadores/tema/backups no disponibles: %s", exc)

try:
    from data_refresh.router import router as data_refresh_router

    app.include_router(data_refresh_router)
except Exception as exc:
    logger.warning("Data Refresh no disponible: %s", exc)

try:
    from vigencia.flags import vigencia_enabled

    if vigencia_enabled():
        from vigencia.router import router as vigencia_router

        app.include_router(vigencia_router)
        logger.info("SVTI vigencia habilitado (/api/vigencia/*, /api/admin/vigencia/*).")
    else:
        logger.info(
            "SVTI vigencia apagado (VIGENCIA_ENABLED=false). "
            "No se montan rutas /api/vigencia/*."
        )
except Exception as exc:
    logger.warning("Módulo vigencia (SVTI) no disponible: %s", exc)

try:
    from amigo_inbox.router import router as amigo_inbox_router

    app.include_router(amigo_inbox_router)
    logger.info("Bandeja AMIGO habilitada (/api/admin/amigo-inbox/*).")
    try:
        from amigo_inbox.worker import start_inbox_worker

        start_inbox_worker()
    except Exception as worker_exc:
        logger.warning("Worker bandeja AMIGO no iniciado: %s", worker_exc)
except Exception as exc:
    logger.warning("Módulo amigo_inbox no disponible: %s", exc)

try:
    from inegi_watcher.router import router as inegi_watcher_router

    app.include_router(inegi_watcher_router)
    logger.info(
        "Vigilancia INEGI habilitada (/api/inegi-watcher/health, /api/admin/inegi-watcher/*)."
    )
    try:
        from inegi_watcher.worker import start_inegi_watcher_scheduler

        start_inegi_watcher_scheduler()
    except Exception as sched_exc:
        logger.warning("Scheduler Vigilancia INEGI no iniciado: %s", sched_exc)
except Exception as exc:
    logger.warning("Módulo inegi_watcher no disponible: %s", exc)

try:
    from amigo.router import router as amigo_router
    from amigo.nodo_router import router as amigo_nodo_router
    from amigo.telemetry_router import router as telemetry_router
    from routers.grosig_studio_ui import router as grosig_studio_ui_router

    app.include_router(amigo_router)
    app.include_router(amigo_nodo_router)
    app.include_router(telemetry_router)
    app.include_router(grosig_studio_ui_router)
    logger.info(
        "AMIGO Etapa 1 habilitado (/api/amigo/*, /api/amigo/nodo/*, "
        "/api/entidades, /api/telemetry/*)."
    )
    try:
        from amigo.telemetry_aggregate import start_aggregate_scheduler

        start_aggregate_scheduler()
    except Exception as agg_exc:
        logger.warning("Scheduler resumen_diario no iniciado: %s", agg_exc)
except Exception as exc:
    logger.warning("Módulo AMIGO no disponible (Atlas legacy sigue operativo): %s", exc)


@app.get("/")
def read_root():
    return {"status": "FastAPI corriendo", "ok": True}
