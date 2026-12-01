"""API admin: catálogo de análisis espacial (INV / ITER / DENUE / CLUES)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

import visor_analysis_admin as svc
from auth.deps import require_admin_user
from http_errors import http_500, http_error

router = APIRouter(prefix="/api/visor/admin/analysis", tags=["visor-analysis-admin"])

_MESSAGES = {
    "ANALYSIS_SOURCE_NOT_FOUND": "Fuente de análisis no encontrada",
    "TABLE_NOT_FOUND": "La tabla no existe en la base de la instancia",
    "SECTIONS_EMPTY": "Debe haber al menos una sección con campos",
    "SECTIONS_TOO_MANY": "Demasiadas secciones",
    "SECTION_TITLE_EMPTY": "Una sección no tiene título",
    "SECTION_EMPTY": "Una sección no tiene campos",
    "COLUMN_NOT_FOUND": "La columna no existe en la tabla",
    "COLUMN_NOT_NUMERIC": "La columna no es numérica ni convertible a número",
    "COLUMN_DUPLICATED": "La columna está repetida",
    "COLUMN_RESERVED": "Nombre de columna reservado por el motor",
    "AGGREGATION_INVALID": "Agregación inválida (use suma o promedio)",
    "FAMILY_INVALID": "Familia inválida (denue o clues)",
    "LAYER_NOT_FOUND": "Capa no encontrada en el catálogo",
    "LAYER_NOT_IN_FAMILY": "Solo se activan aquí capas DENUE o CLUES",
    "NO_BACKUPS": "No hay versiones anteriores guardadas",
    "ELEMENT_INVALID": "Elemento inválido",
    "ELEMENT_LABEL_EMPTY": "El elemento necesita un nombre",
    "ELEMENT_NOT_FOUND": "Elemento no encontrado",
    "ELEMENT_ID_INVALID": "Identificador de elemento inválido",
    "ELEMENTS_TOO_MANY": "Se alcanzó el máximo de elementos",
    "FILTER_INVALID": "Filtro inválido",
    "FILTER_EMPTY": "Agregue al menos un grupo con reglas",
    "FILTER_TOO_MANY_GROUPS": "Demasiados grupos de reglas",
    "FILTER_GROUP_EMPTY": "Grupo sin reglas",
    "FILTER_TOO_MANY_RULES": "Demasiadas reglas en el grupo",
    "RULE_INVALID": "Regla inválida",
    "RULE_OP_INVALID": "Operador inválido",
    "RULE_VALUES_EMPTY": "La regla no tiene valores",
    "RULE_TOO_MANY_VALUES": "Demasiados valores en la regla",
    "RULE_BETWEEN_TWO_VALUES": "«Entre» necesita dos valores",
    "RULE_ONE_VALUE": "La comparación necesita un solo valor",
    "RULE_VALUE_NOT_NUMERIC": "El valor no es numérico",
}


def _bad_request(exc: ValueError):
    code = str(exc)
    base, _, arg = code.partition(":")
    msg = _MESSAGES.get(base, code)
    if arg:
        msg = f"{msg}: {arg}"
    return http_error(400, msg, error=base)


class CensalBody(BaseModel):
    sections: List[Dict[str, Any]]
    ui: Optional[Dict[str, Any]] = None


class SharedBody(BaseModel):
    detail_columns: List[Dict[str, Any]] = []
    conteo_campos: List[Dict[str, Any]] = []
    breakdown: Optional[Dict[str, Any]] = None


class EnabledBody(BaseModel):
    enabled: bool


class ElementBody(BaseModel):
    id: Optional[str] = None
    etiqueta: str = ""
    descripcion: str = ""
    familia: str = "denue"
    enabled: bool = True
    filter: Dict[str, Any] = {}


@router.get("/elements")
def analysis_elements(_user: Dict[str, Any] = Depends(require_admin_user)):
    return {"ok": True, "elements": svc.list_elements()}


@router.post("/elements/preview")
def analysis_element_preview(body: ElementBody, _user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return svc.preview_element(body.model_dump())
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise http_500(error="ANALYSIS_PREVIEW_FAILED", log_exc=exc) from exc


@router.post("/elements")
def analysis_element_create(body: ElementBody, _user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return svc.save_element(None, body.model_dump())
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise http_500(error="ANALYSIS_SAVE_FAILED", log_exc=exc) from exc


@router.put("/elements/{element_id}")
def analysis_element_update(
    element_id: str, body: ElementBody, _user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        return svc.save_element(element_id, body.model_dump())
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise http_500(error="ANALYSIS_SAVE_FAILED", log_exc=exc) from exc


@router.delete("/elements/{element_id}")
def analysis_element_delete(element_id: str, _user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return svc.delete_element(element_id)
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise http_500(error="ANALYSIS_SAVE_FAILED", log_exc=exc) from exc


@router.get("/values/{family}/{column}")
def analysis_values(
    family: str,
    column: str,
    q: str = "",
    label_column: str = "",
    limit: int = 50,
    _user: Dict[str, Any] = Depends(require_admin_user),
):
    try:
        return svc.search_values(family, column, q=q, label_column=label_column, limit=limit)
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise http_500(error="ANALYSIS_VALUES_FAILED", log_exc=exc) from exc


@router.get("")
def analysis_state(_user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return svc.admin_state()
    except Exception as exc:
        raise http_500(error="ANALYSIS_STATE_FAILED", log_exc=exc) from exc


@router.get("/columns/{source}")
def analysis_columns(source: str, _user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return {"ok": True, **svc.columns_for_source(source)}
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.put("/censales/{layer_id}")
def analysis_save_censal(
    layer_id: str, body: CensalBody, _user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        return svc.save_censal(layer_id, body.sections, body.ui or {})
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise http_500(error="ANALYSIS_SAVE_FAILED", log_exc=exc) from exc


@router.put("/shared/{family}")
def analysis_save_shared(
    family: str, body: SharedBody, _user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        return svc.save_shared(family, body.model_dump())
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise http_500(error="ANALYSIS_SAVE_FAILED", log_exc=exc) from exc


@router.put("/layers/{layer_id}/enabled")
def analysis_layer_enabled(
    layer_id: str, body: EnabledBody, _user: Dict[str, Any] = Depends(require_admin_user)
):
    try:
        return svc.set_layer_enabled(layer_id, body.enabled)
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise http_500(error="ANALYSIS_SAVE_FAILED", log_exc=exc) from exc


@router.post("/restore-previous")
def analysis_restore_previous(_user: Dict[str, Any] = Depends(require_admin_user)):
    try:
        return svc.restore_previous()
    except ValueError as exc:
        raise _bad_request(exc) from exc
    except Exception as exc:
        raise http_500(error="ANALYSIS_RESTORE_FAILED", log_exc=exc) from exc
