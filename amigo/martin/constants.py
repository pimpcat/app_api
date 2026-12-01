"""Constantes allow-list Martin (paridad con martinLayerStyle.js + CORE)."""

from __future__ import annotations

# IDs Martin publicados en AMIGO-00-CORE (source-layer = clave del bloque tables).
CORE_MARTIN_SOURCE_IDS: frozenset[str] = frozenset(
    {
        "amigo_c_ent",
        "amigo_c_mun",
        "c_ent",
        "c_mun",
        "v_c_ent_disp",
        "v_c_mun_disp",
    }
)

# Tablas físicas del marco — solo CORE, nunca GRO.
CORE_PHYSICAL_TABLES: frozenset[str] = frozenset({"c_ent", "c_mun"})

# Espejo de htdocs/atlas_gro/js/martinLayerStyle.js → MARTIN_TABLES
MARTIN_TABLES_BY_KEY: dict[str, str] = {
    "entidad": "amigo_c_ent",
    "entidadDisp": "v_c_ent_disp",
    "municipios": "amigo_c_mun",
    "municipiosDisp": "v_c_mun_disp",
    "amigoEntidad": "amigo_c_ent",
    "amigoMunicipios": "amigo_c_mun",
    "locsAtlas": "c_l",
    "locsPunto": "c_loc_punto",
    "colonias": "c_col_ase",
    "agebUrbanas": "c_a",
    "agebRurales": "c_ar",
    "manzanas": "c_m",
    "vialidades": "c_e",
    "rnc": "c_rnc",
    "saneamientoAgua": "c_agua_sanea",
    "residuoSolido": "c_residuo_solido",
    "clues": "c_clues",
    "denue": "c_denue",
    "clima": "clima",
    "hcorrientes": "hcorrientes",
    "hcuerpos": "hcuerpos",
    "curnivel": "curnivel",
}

# Capas lógicas Geography Context → tabla PostGIS (visor/catalog).
GEOGRAPHY_LAYER_TO_TABLE: dict[str, str] = {
    "curvas_nivel": "curnivel",
    "clima": "clima",
    "hidro_corrientes": "hcorrientes",
    "hidro_cuerpos": "hcuerpos",
    "uso_suelo": "usosuelo",
}

# Tablas narrativas / no-MVT en Fase A
EXCLUDE_TABLES: frozenset[str] = frozenset({"c_contexto"})

# Vistas derivadas INV (fuente geo.c_inv; no existen como geo.<mismo_nombre>).
INV_TILE_RESOURCES: frozenset[str] = frozenset({"c_inv_point", "c_inv_polygon"})

def _mvt_string_props(*names: str) -> dict[str, str]:
    """Tipos Martin para columnas MVT (filtros cliente + identify)."""
    out: dict[str, str] = {}
    for name in names:
        out[name] = "int8" if name == "gid" else "string"
    return out


# Propiedades MVT en teselas GRO. Sin `cve_mun`/`cvegeo` el filtro munFilter del visor oculta todo.
# DENUE/RNC ya tenían bloque en GRO_TABLE_OVERRIDES; el resto del marco geoestadístico no.
GRO_TABLE_MVT_PROPERTIES: dict[str, dict[str, str]] = {
    "c_loc_punto": _mvt_string_props(
        "gid",
        "cve_mun",
        "cve_ent",
        "cvegeo",
        "cve_loc",
        "nomgeo",
        "nom_loc",
        "ambito",
    ),
    "c_col_ase": _mvt_string_props("gid", "cve_mun", "cve_ent", "cvegeo", "nom_asen"),
    "c_l": _mvt_string_props("gid", "cve_mun", "cve_ent", "cvegeo", "nomgeo"),
    "c_a": _mvt_string_props("gid", "cve_mun", "cve_ent", "cvegeo", "nomgeo"),
    "c_ar": _mvt_string_props("gid", "cve_mun", "cve_ent", "cvegeo", "nomgeo"),
    "c_m": _mvt_string_props("gid", "cve_mun", "cve_ent", "cvegeo", "nomgeo"),
    "c_e": _mvt_string_props(
        "gid",
        "cve_mun",
        "cve_ent",
        "cvegeo",
        "nomvial",
        "nomvial1",
        "tipo",
        "orden",
        "ambito",
        "carretera",
        "longitud",
        "velocidad",
        "condicion",
    ),
    "c_agua_sanea": _mvt_string_props("gid", "cve_mun", "cve_ent", "cve_geo", "tipo", "nom_tipo"),
    "c_clues": _mvt_string_props("gid", "cve_mun", "clues", "nom_insti", "nom_comer", "nom_insadm"),
    "c_residuo_solido": _mvt_string_props("gid", "cve_mun", "cve_geo", "tipo", "nom_tipo"),
    "usosuelo": _mvt_string_props(
        "gid", "cve_mun", "descripcio", "descrip_1", "descrip_2", "area", "perimetro"
    ),
    "hcorrientes": _mvt_string_props("gid", "cve_mun", "nombre", "condicion", "tipo", "longitud"),
    "hcuerpos": _mvt_string_props("gid", "cve_mun", "nombre", "condicion", "tipo", "area"),
    "curnivel": _mvt_string_props("gid", "cve_mun", "elev", "tipo"),
    "clima": _mvt_string_props("gid", "cve_mun", "cvegeo", "desc_mapa"),
    "c_regiones": _mvt_string_props("gid", "cvegeo", "nomgeo", "region"),
    "c_regiones8": _mvt_string_props("gid", "cvegeo", "nomgeo", "region"),
    "c_rnc_loc": _mvt_string_props(
        "gid", "id_loc", "tipo", "nombre", "cvegeo", "cve_ent", "cve_mun", "cve_loc"
    ),
    "c_sip_esp_rec": _mvt_string_props("gid", "cve_mun", "cvegeo", "nomgeo"),
}


def gro_table_mvt_properties(table: str) -> dict[str, str] | None:
    props = GRO_TABLE_MVT_PROPERTIES.get(table)
    return dict(props) if props else None


# Overrides densos (paridad martin.yaml histórico)
GRO_TABLE_OVERRIDES: dict[str, dict] = {
    "c_inv_point": {
        "minzoom": 14,
        "maxzoom": 18,
        "clip_geom": True,
        "buffer": 32,
        "max_feature_count": 2000,
        "properties": _mvt_string_props(
            "gid",
            "cvegeo",
            "cve_ent",
            "cve_mun",
            "ambito",
            "cve_mza",
            "pobtot",
            "pobfem",
            "pobmas",
            "pob0_14",
            "p15a29a",
            "p30a59a",
            "p_60ymas",
            "p_cd_t",
            "graproes",
            "graproes_f",
            "graproes_m",
            "vivtot",
            "vivpar",
            "tvipahab",
            "vivnohab",
        ),
    },
    "c_inv_polygon": {
        "minzoom": 14,
        "maxzoom": 18,
        "clip_geom": True,
        "buffer": 48,
        "max_feature_count": 1500,
        "properties": _mvt_string_props(
            "gid",
            "cvegeo",
            "cve_ent",
            "cve_mun",
            "ambito",
            "cve_mza",
            "alumpub_c",
            "recucall_c",
        ),
    },
    "c_rnc": {
        "minzoom": 7,
        "maxzoom": 18,
        "clip_geom": True,
        "buffer": 32,
        # 3000 + filtro tipo_vial en MapLibre = red "mocha": el tile se llena de Calle
        # y el tier (Carretera/…) casi no alcanza cupo. 15k alivia en zoom municipal.
        "max_feature_count": 15000,
        "properties": {
            "gid": "int8",
            "tipo_vial": "string",
            "nombre": "string",
            "velocidad": "string",
            "cve_mun": "string",
            "cve_ent": "string",
            "cvegeo": "string",
        },
    },
    "c_denue": {
        "minzoom": 8,
        "maxzoom": 18,
        "clip_geom": True,
        "buffer": 48,
        "max_feature_count": 2000,
    },
}

CORE_TABLE_OVERRIDES: dict[str, dict] = {
    "c_ent": {
        "minzoom": 0,
        "maxzoom": 14,
        "clip_geom": True,
        "buffer": 64,
        "properties": {
            "gid": "int4",
            "cvegeo": "string",
            "cve_ent": "string",
            "nomgeo": "string",
        },
    },
    "c_mun": {
        "minzoom": 3,
        "maxzoom": 16,
        "clip_geom": True,
        "buffer": 64,
        "max_feature_count": 4000,
        "properties": {
            "gid": "int4",
            "cvegeo": "string",
            "cve_ent": "string",
            "cve_mun": "string",
            "nomgeo": "string",
        },
    },
    "amigo_c_ent": {
        "minzoom": 0,
        "maxzoom": 14,
        "clip_geom": True,
        "buffer": 64,
        "properties": {
            "gid": "int4",
            "cvegeo": "string",
            "cve_ent": "string",
            "nomgeo": "string",
        },
    },
    "amigo_c_mun": {
        "minzoom": 3,
        "maxzoom": 16,
        "clip_geom": True,
        "buffer": 64,
        "max_feature_count": 4000,
        "properties": {
            "gid": "int4",
            "cvegeo": "string",
            "cve_ent": "string",
            "cve_mun": "string",
            "nomgeo": "string",
        },
    },
}

# Alias CORE: source_id → tabla física
CORE_SOURCE_PHYSICAL: dict[str, str] = {
    "amigo_c_ent": "c_ent",
    "amigo_c_mun": "c_mun",
    "c_ent": "c_ent",
    "c_mun": "c_mun",
    "v_c_ent_disp": "v_c_ent_disp",
    "v_c_mun_disp": "v_c_mun_disp",
}
