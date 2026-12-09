"""Diccionario amigo_key → destino AMIGO (espaciales auto-actualizables)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# Lista blanca oficial: stem del ZIP = amigo_key = geo.<tabla>.
# Cualquier otro ZIP en drop/ se ignora (fuera de soporte automático).
SPATIAL_TARGETS: Dict[str, Dict[str, str]] = {
    # Servicios / económicos
    "c_denue": {
        "target_table": "c_denue",
        "kind": "spatial_shp",
        "label": "DENUE (unidades económicas)",
        "group": "Servicios e instalaciones",
    },
    "c_inv": {
        "target_table": "c_inv",
        "kind": "spatial_shp",
        "label": "Manzanas INV",
        "group": "Análisis",
    },
    "c_clues": {
        "target_table": "c_clues",
        "kind": "spatial_shp",
        "label": "Establecimientos de salud",
        "group": "Servicios e instalaciones",
    },
    "c_agua_sanea": {
        "target_table": "c_agua_sanea",
        "kind": "spatial_shp",
        "label": "Servicios de Agua y Saneamiento",
        "group": "Servicios e instalaciones",
    },
    "c_residuo_solido": {
        "target_table": "c_residuo_solido",
        "kind": "spatial_shp",
        "label": "Residuos sólidos urbanos",
        "group": "Servicios e instalaciones",
    },
    # Marco geoestadístico
    "c_loc_punto": {
        "target_table": "c_loc_punto",
        "kind": "spatial_shp",
        "label": "Localidades",
        "group": "Marco geoestadístico",
    },
    "c_l": {
        "target_table": "c_l",
        "kind": "spatial_shp",
        "label": "Localidades con amanzanamiento",
        "group": "Marco geoestadístico",
    },
    "c_col_ase": {
        "target_table": "c_col_ase",
        "kind": "spatial_shp",
        "label": "Colonias",
        "group": "Marco geoestadístico",
    },
    "c_a": {
        "target_table": "c_a",
        "kind": "spatial_shp",
        "label": "AGEBS Urbanas",
        "group": "Marco geoestadístico",
    },
    "c_ar": {
        "target_table": "c_ar",
        "kind": "spatial_shp",
        "label": "AGEBS Rurales",
        "group": "Marco geoestadístico",
    },
    "c_m": {
        "target_table": "c_m",
        "kind": "spatial_shp",
        "label": "Manzanas",
        "group": "Marco geoestadístico",
    },
    "c_e": {
        "target_table": "c_e",
        "kind": "spatial_shp",
        "label": "Vialidades (Calles)",
        "group": "Marco geoestadístico",
    },
    # Infraestructura
    "c_rnc": {
        "target_table": "c_rnc",
        "kind": "spatial_shp",
        "label": "Red Nacional de Caminos",
        "group": "Infraestructura",
    },
}


def list_spatial_targets() -> List[Dict[str, Any]]:
    """Lista blanca para API/Studio (ZIP = amigo_key.zip)."""
    out: List[Dict[str, Any]] = []
    for key, meta in SPATIAL_TARGETS.items():
        out.append(
            {
                "amigo_key": key,
                "file": f"{key}.zip",
                "target_table": meta["target_table"],
                "kind": meta.get("kind") or "spatial_shp",
                "label": meta.get("label") or key,
                "group": meta.get("group") or "",
            }
        )
    out.sort(key=lambda r: (str(r.get("group") or ""), str(r.get("label") or "")))
    return out


def resolve_spatial_target(amigo_key: str) -> Optional[Dict[str, str]]:
    key = (amigo_key or "").strip().lower()
    row = SPATIAL_TARGETS.get(key)
    if not row:
        return None
    return dict(row)


def pick_item(
    manifest: Optional[Dict[str, Any]],
    *,
    amigo_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Elige un ítem del manifest (espacial soportado)."""
    items = (manifest or {}).get("items") if isinstance(manifest, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError("MANIFEST_SIN_ITEMS")
    wanted = (amigo_key or "").strip().lower()
    chosen = None
    if wanted:
        for it in items:
            if not isinstance(it, dict):
                continue
            if str(it.get("amigo_key") or "").strip().lower() == wanted:
                chosen = it
                break
        if not chosen:
            raise ValueError(f"AMIGO_KEY_NOT_IN_MANIFEST:{wanted}")
    else:
        for it in items:
            if not isinstance(it, dict):
                continue
            key = str(it.get("amigo_key") or "").strip().lower()
            if key in SPATIAL_TARGETS:
                chosen = it
                break
        if not chosen:
            raise ValueError("NO_SPATIAL_ITEM_IN_MANIFEST")
    key = str(chosen.get("amigo_key") or "").strip().lower()
    if key not in SPATIAL_TARGETS:
        raise ValueError(f"AMIGO_KEY_UNSUPPORTED:{key}")
    file_name = str(chosen.get("file") or "").strip()
    if not file_name:
        raise ValueError(f"MANIFEST_ITEM_SIN_FILE:{key}")
    return chosen


def temporality_from_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """Metadatos SVTI desde el ítem del manifest."""
    edition = str(item.get("edition_label") or item.get("edition") or "").strip()
    period = str(
        item.get("reference_period_label")
        or item.get("reference_period")
        or item.get("periodo")
        or ""
    ).strip()
    out: Dict[str, Any] = {}
    if edition:
        out["edition_label"] = edition
    if period:
        out["reference_period_label"] = period
    pub = item.get("publication_date") or item.get("fecha_publicacion")
    if pub not in (None, ""):
        out["publication_date"] = str(pub).strip()
    url = item.get("source_url") or item.get("url")
    if url:
        out["source_url"] = str(url).strip()
    notes = item.get("temporal_notes") or item.get("notes")
    if notes:
        out["temporal_notes"] = str(notes).strip()
    return out
