"""Plantillas de catálogos vacíos para paquete P4 por instancia AMIGO-NN."""

from __future__ import annotations

from typing import Any


def empty_visor_catalog(instancia_clave: str, cve_ent: str) -> dict[str, Any]:
    return {
        "version": 1,
        "description": (
            f"Catálogo del visor — instancia {instancia_clave} (cve_ent {cve_ent}). "
            "Vacío al provisionar; agregue capas desde Visor Studio (+) o Data Refresh."
        ),
        "package_meta": {
            "empty": True,
            "instancia_clave": instancia_clave,
            "cve_ent": cve_ent,
        },
        "search": {"limit_per_source": 5},
        "search_extras": [],
        "groups": [],
        "layers": {},
    }


def empty_visor_analysis_catalog(instancia_clave: str, cve_ent: str) -> dict[str, Any]:
    return {
        "version": 1,
        "description": f"Análisis espacial — {instancia_clave} ({cve_ent}); sin capas aún.",
        "layers": {},
    }


def empty_geography_catalog(instancia_clave: str, cve_ent: str) -> dict[str, Any]:
    ent = str(cve_ent).zfill(2)[-2:]
    return {
        "version": 1,
        "description": (
            f"Geography Context — {instancia_clave}. "
            "Pestañas listas; cargue textos en geo.c_contexto (Data Refresh → Contexto)."
        ),
        "package_meta": {"empty": True, "instancia_clave": instancia_clave, "cve_ent": ent},
        "menu": {
            "id": "geo_datos_geo",
            "label": "Datos Geográficos",
            "subtitle": f"{instancia_clave} · contexto municipal",
            "section_id": "geo",
            "section_label": "Geografía",
        },
        "layout": {"macro_map": True, "detail_map_lock": True},
        "defaults": {
            "key_column": "cve_mun",
            "ent_column": "ent",
            "ent_value": ent,
        },
        "tabs": [
            {
                "id": "ubicacion",
                "label": "Ubicación",
                "enabled": True,
                "order": 10,
                "text": {
                    "table": "c_contexto",
                    "field": "ubicacion",
                    "key_column": "cve_mun",
                },
                "layers": [],
                "show_legend": False,
            },
            {
                "id": "superficie",
                "label": "Superficie",
                "enabled": True,
                "order": 20,
                "text": {
                    "table": "c_contexto",
                    "field": "superficie",
                    "key_column": "cve_mun",
                },
                "layers": [],
                "show_legend": False,
            },
            {
                "id": "relieve",
                "label": "Relieve",
                "enabled": True,
                "order": 30,
                "text": {
                    "table": "c_contexto",
                    "field": "relieve",
                    "key_column": "cve_mun",
                },
                "layers": [],
                "show_legend": True,
            },
            {
                "id": "clima",
                "label": "Clima",
                "enabled": True,
                "order": 40,
                "text": {
                    "table": "c_contexto",
                    "field": "clima",
                    "key_column": "cve_mun",
                },
                "layers": [],
                "show_legend": True,
            },
            {
                "id": "hidrografia",
                "label": "Hidrografía",
                "enabled": True,
                "order": 50,
                "text": {
                    "table": "c_contexto",
                    "field": "hidrografia",
                    "key_column": "cve_mun",
                },
                "layers": [],
                "show_legend": True,
            },
            {
                "id": "uso_suelo",
                "label": "Uso de Suelo",
                "enabled": True,
                "order": 60,
                "text": {
                    "table": "c_contexto",
                    "field": "uso_suelo",
                    "key_column": "cve_mun",
                },
                "layers": [],
                "show_legend": True,
            },
        ],
    }


def empty_indicators_catalog(instancia_clave: str, cve_ent: str) -> dict[str, Any]:
    return {
        "version": 1,
        "schema_version": "2026.1",
        "description": (
            f"Indicadores dashboard — {instancia_clave} ({cve_ent}). "
            "Sin indicadores publicados; use Indicators Studio o Kit XLSX."
        ),
        "package_meta": {"empty": True, "instancia_clave": instancia_clave, "cve_ent": cve_ent},
        "groups": [],
        "data_sources": {},
        "indicators": [],
    }


def empty_inv_catalog(instancia_clave: str, cve_ent: str) -> dict[str, Any]:
    return {
        "version": 1,
        "description": f"Inventario de viviendas — {instancia_clave}; sin indicadores INV aún.",
        "menu": {
            "id": "geo_inv_viv",
            "label": "Inventario de Viviendas",
            "subtitle": f"{instancia_clave} · sin datos",
            "enabled": False,
        },
        "groups": [],
        "indicators": [],
    }


def empty_explorer_catalog(instancia_clave: str, cve_ent: str) -> dict[str, Any]:
    return {
        "version": 1,
        "description": f"Estilos Explorador Municipal — {instancia_clave} ({cve_ent}).",
        "estado": {"line_color": "#0f172a", "line_width": 2.4},
        "municipios": {"line_color": "#475569", "line_width": 1.25},
        "municipio_seleccionado": {
            "fill_color": "#008b8b",
            "fill_opacity": 0.42,
        },
    }


DOMAIN_WRITERS = {
    "visor": ("visor/catalog.json", empty_visor_catalog),
    "visor_analysis": ("visor/analysis_catalog.json", empty_visor_analysis_catalog),
    "geography": ("geography/catalog.json", empty_geography_catalog),
    "indicators": ("indicators/catalog.json", empty_indicators_catalog),
    "inv": ("inv/catalog.json", empty_inv_catalog),
    "explorer": ("explorer/catalog.json", empty_explorer_catalog),
}
