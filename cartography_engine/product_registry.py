"""
Product Registry (P0+P1) — catálogo cerrado de productos oficiales.

P1: resolución de product_key, enabled, validación de params requeridos.
El despacho en generate_map() sigue por product_key (sin reescritura total).
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from cartography_engine.models import CartographyError

# product_key → metadatos (alineado a services.generate_map)
OFFICIAL_PRODUCTS: dict[str, dict[str, Any]] = {
    "plano_localidad": {
        "name": "Plano de localidad (urbana / rural)",
        "template_ids": (
            "plano_localidad",
            "plano_localidad_urbana",
            "plano_localidad_rural",
        ),
        "primary_template_id": "plano_localidad",
        "territory_scope": "localidad",
        "required_params": ("cve_mun", "cve_loc"),
        "optional_params": ("cve_ent",),
        "enabled": True,
    },
    "grosig_croquis_municipal": {
        "name": "Croquis municipal GroSIG (plotter)",
        "template_ids": ("grosig_croquis_municipal",),
        "primary_template_id": "grosig_croquis_municipal",
        "territory_scope": "municipio",
        "required_params": ("cve_mun",),
        "optional_params": ("cve_ent",),
        "enabled": True,
    },
    "condensado_estatal": {
        "name": "Condensado / croquis estatal",
        "template_ids": ("condensado_estatal",),
        "primary_template_id": "condensado_estatal",
        "territory_scope": "entidad",
        "required_params": (),
        "optional_params": ("cve_ent",),
        "enabled": True,
    },
    "croquis_municipal": {
        "name": "Croquis municipal Atlas (carta)",
        "template_ids": ("croquis_municipal", "croquis_map_focus"),
        "primary_template_id": "croquis_municipal",
        "territory_scope": "municipio",
        "required_params": ("cve_mun",),
        "optional_params": (),
        "enabled": True,
    },
    "atlas_municipal": {
        "name": "Atlas municipal (multipágina)",
        "template_ids": ("atlas_municipal",),
        "primary_template_id": "atlas_municipal",
        "territory_scope": "municipio_list",
        "required_params": ("cve_mun_list",),
        "optional_params": ("cover",),
        "enabled": True,
    },
}

# Plantillas de prueba / no oficiales (no se editan en Studio MVP)
NON_OFFICIAL_TEMPLATE_IDS = frozenset({"demo_blank"})
NON_OFFICIAL_PRODUCT_KEYS = frozenset({"demo_blank"})

# Territorios fijos para smoke PDF (P0). Ajustar si la BD de lab cambia.
SMOKE_FIXTURES: tuple[dict[str, Any], ...] = (
    {
        "product": "plano_localidad",
        "template_id": "plano_localidad",
        "params": {"cve_ent": "12", "cve_mun": "029", "cve_loc": "0001"},
        "label": "PLU Chilpancingo 029-0001",
    },
    {
        "product": "grosig_croquis_municipal",
        "template_id": "grosig_croquis_municipal",
        "params": {"cve_mun": "003"},
        "label": "Croquis GroSIG mun 003",
    },
    {
        "product": "condensado_estatal",
        "template_id": "condensado_estatal",
        "params": {},
        "label": "Condensado estatal",
    },
    {
        "product": "croquis_municipal",
        "template_id": "croquis_municipal",
        "params": {"cve_mun": "001"},
        "label": "Croquis Atlas mun 001",
    },
    {
        "product": "atlas_municipal",
        "template_id": "atlas_municipal",
        "params": {"cve_mun_list": ["001"], "cover": True},
        "label": "Atlas 1 municipio (001)",
    },
)


def list_official_product_keys() -> list[str]:
    return sorted(OFFICIAL_PRODUCTS.keys())


def product_meta(product_key: str) -> Optional[dict[str, Any]]:
    return OFFICIAL_PRODUCTS.get(str(product_key or "").strip())


def template_belongs_to_official(template_id: str) -> Optional[str]:
    """Devuelve product_key si la plantilla es oficial; None si no."""
    tid = str(template_id or "").strip()
    for key, meta in OFFICIAL_PRODUCTS.items():
        if tid in meta["template_ids"] or tid == meta["primary_template_id"]:
            return key
    return None


def resolve_product_key(
    template_id: str,
    template: Optional[Mapping[str, Any]] = None,
) -> str:
    """
    Identidad de producto para despacho.
    Prioridad: registry por template_id → campo product del JSON → template_id.
    """
    tid = str(template_id or "").strip()
    by_tpl = template_belongs_to_official(tid)
    if by_tpl:
        return by_tpl
    if template:
        raw = str(template.get("product") or template.get("id") or tid).strip()
        if raw in OFFICIAL_PRODUCTS or raw in NON_OFFICIAL_PRODUCT_KEYS:
            return raw
        # Alias: plantilla urbana/rural ya cubierta arriba; product plano_localidad
        if raw:
            return raw
    if tid in NON_OFFICIAL_TEMPLATE_IDS:
        return "demo_blank"
    return tid


def ensure_product_dispatchable(product_key: str) -> dict[str, Any]:
    """Valida que el producto exista y esté enabled (oficiales). demo_blank permitido."""
    key = str(product_key or "").strip()
    if key in NON_OFFICIAL_PRODUCT_KEYS or key == "demo_blank":
        return {"product_key": "demo_blank", "name": "Demo blank", "enabled": True}
    meta = product_meta(key)
    if not meta:
        raise CartographyError(
            "UNSUPPORTED_PRODUCT",
            f"Producto no soportado: {key}",
            status_code=400,
        )
    if meta.get("enabled") is False:
        raise CartographyError(
            "PRODUCT_DISABLED",
            f"Producto deshabilitado: {key}",
            status_code=403,
        )
    return meta


def _param_present(params: Mapping[str, Any], name: str) -> bool:
    if name not in params:
        return False
    val = params.get(name)
    if val is None:
        return False
    if isinstance(val, str) and not val.strip():
        return False
    if isinstance(val, (list, tuple)) and len(val) == 0:
        return False
    return True


def validate_product_params(product_key: str, params: Optional[Mapping[str, Any]]) -> None:
    """Exige required_params del registry (P1). Reglas alineadas a generate_map existente."""
    key = str(product_key or "").strip()
    if key in NON_OFFICIAL_PRODUCT_KEYS or key == "demo_blank":
        return
    meta = product_meta(key)
    if not meta:
        return
    p = params or {}

    # Atlas: cve_mun_list O scope=state|all|estado (mismo contrato que _resolve_atlas)
    if key == "atlas_municipal":
        if _param_present(p, "cve_mun_list"):
            return
        scope = str(p.get("scope") or "").strip().lower()
        if scope in ("state", "all", "estado"):
            return
        raise CartographyError(
            "MISSING_ATLAS_SCOPE",
            'Indique params.cve_mun_list o params.scope="state"',
        )

    req = tuple(meta.get("required_params") or ())
    if not req:
        return
    missing = [name for name in req if not _param_present(p, name)]
    if not missing:
        return
    # Códigos estables ya usados en generate_map (compat UI)
    if set(missing) >= {"cve_mun", "cve_loc"}:
        raise CartographyError(
            "MISSING_CVE_LOC",
            "params.cve_mun y params.cve_loc son obligatorios para plano_localidad",
        )
    if missing == ["cve_mun"] or (len(missing) == 1 and missing[0] == "cve_mun"):
        raise CartographyError("MISSING_CVE_MUN", "params.cve_mun es obligatorio")
    if "cve_loc" in missing:
        raise CartographyError("MISSING_CVE_LOC", "params.cve_loc es obligatorio")
    raise CartographyError(
        "MISSING_PARAMS",
        f"Faltan parámetros obligatorios para {key}: {', '.join(missing)}",
    )


def registry_public_payload() -> dict[str, Any]:
    """Fragmento seguro para health / Studio (sin secretos)."""
    return {
        "schema_version": "1.0",
        "registry_phase": "P9",
        "products": [
            {
                "product_key": key,
                "name": meta["name"],
                "template_ids": list(meta["template_ids"]),
                "primary_template_id": meta["primary_template_id"],
                "territory_scope": meta["territory_scope"],
                "required_params": list(meta.get("required_params") or ()),
                "optional_params": list(meta.get("optional_params") or ()),
                "enabled": bool(meta.get("enabled", True)),
            }
            for key, meta in sorted(OFFICIAL_PRODUCTS.items())
        ],
    }
