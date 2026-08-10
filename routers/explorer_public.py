"""API pública del catálogo Explorer (Explorador Municipal)."""

from fastapi import APIRouter, HTTPException

from config_json_errors import ConfigJsonSyntaxError
from explorer_catalog_loader import public_explorer_payload

router = APIRouter(tags=["explorer"])


@router.get("/explorer/catalog")
@router.get("/api/explorer/catalog")
def explorer_catalog_public():
    try:
        return public_explorer_payload()
    except FileNotFoundError as exc:
        raise HTTPException(
            404,
            detail={
                "ok": False,
                "error": "EXPLORER_CATALOG_MISSING",
                "message": str(exc),
            },
        ) from exc
    except ConfigJsonSyntaxError as exc:
        raise HTTPException(
            503,
            detail={
                "ok": False,
                "error": "CONFIG_JSON_SYNTAX",
                "message": str(exc),
            },
        ) from exc
    except Exception as exc:
        raise HTTPException(
            500, detail={"ok": False, "message": str(exc)}
        ) from exc
