"""Origen de capas del visor: marco CORE, semilla de instancia (kit) o Studio.

- marco: c_ent / c_mun (CORE). No se editan ni despublican ni se DROP desde Studio.
- seed: kit de la entidad (DENUE, RNC, CLUES, …). Se edita y despublica; no DROP.
- studio: publicadas con el asistente. CRUD completo, incluido DROP.
"""

from __future__ import annotations

from typing import Any, Dict, FrozenSet, Optional

from visor_table_drop import PROTECTED_TABLES

# Marco territorial (teselas CORE). No forman el kit editable de instancia.
MARCO_TABLES: FrozenSet[str] = frozenset(
    {
        "c_ent",
        "v_c_ent_alias",
        "c_mun",
        "v_c_mun_alias",
    }
)

KIT_BADGE = "Kit Guerrero"
MARCO_BADGE = "Marco nacional"
STUDIO_BADGE = "Studio"

VALID_ORIGINS = frozenset({"marco", "seed", "studio"})


def table_name_of(entry: Optional[Dict[str, Any]]) -> str:
    if not isinstance(entry, dict):
        return ""
    data = entry.get("data") or {}
    if not isinstance(data, dict):
        return ""
    return str(data.get("table") or "").strip().lower()


def explicit_origin(entry: Optional[Dict[str, Any]]) -> str:
    if not isinstance(entry, dict):
        return ""
    o = str(entry.get("origin") or "").strip().lower()
    return o if o in VALID_ORIGINS else ""


def infer_origin(
    layer_id: str,
    entry: Optional[Dict[str, Any]],
    *,
    studio_created_ids: Optional[set[str]] = None,
) -> str:
    """Resuelve origen: campo `origin` > tabla marco > alta Studio > semilla."""
    got = explicit_origin(entry)
    if got:
        return got
    table = table_name_of(entry)
    if table in MARCO_TABLES:
        return "marco"
    lid = (layer_id or "").strip().lower()
    if studio_created_ids and lid in studio_created_ids:
        return "studio"
    return "seed"


def is_marco_layer(layer_id: str, entry: Optional[Dict[str, Any]], **kwargs: Any) -> bool:
    return infer_origin(layer_id, entry, **kwargs) == "marco"


def is_seed_layer(layer_id: str, entry: Optional[Dict[str, Any]], **kwargs: Any) -> bool:
    return infer_origin(layer_id, entry, **kwargs) == "seed"


def can_edit_in_studio(layer_id: str, entry: Optional[Dict[str, Any]], **kwargs: Any) -> bool:
    return infer_origin(layer_id, entry, **kwargs) in ("seed", "studio")


def can_drop_table(layer_id: str, entry: Optional[Dict[str, Any]], table: str = "", **kwargs: Any) -> bool:
    """DROP solo capas Studio cuya tabla no está protegida."""
    origin = infer_origin(layer_id, entry, **kwargs)
    if origin != "studio":
        return False
    name = (table or table_name_of(entry)).strip().lower()
    if not name:
        return False
    if name in PROTECTED_TABLES or name in MARCO_TABLES:
        return False
    return True


def origin_payload(origin: str) -> Dict[str, Any]:
    o = origin if origin in VALID_ORIGINS else "seed"
    if o == "seed":
        return {
            "origin": o,
            "seed": True,
            "can_drop": False,
            "badge": KIT_BADGE,
        }
    if o == "marco":
        return {
            "origin": o,
            "seed": False,
            "can_drop": False,
            "badge": MARCO_BADGE,
        }
    return {
        "origin": o,
        "seed": False,
        "can_drop": True,
        "badge": STUDIO_BADGE,
    }
