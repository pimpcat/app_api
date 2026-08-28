"""Nombres de tablas PostGIS (renombres 2026).

SCHEMA / qualified → BD atlas (tab_*, admin).
GEO_SCHEMA / qualified_geo → AMIGO-NN.geo (capas Visor / Geography / INV).
"""

from config import get_settings

# Esquema tabular legacy (ATLAS_SCHEMA). No confundir con DB_NAME ni con GEO_SCHEMA.
SCHEMA = get_settings()["schema"]
GEO_SCHEMA = get_settings()["geo_schema"]

# Marco municipal y contexto
T_MUN = "c_mun"
T_CONTEXTO = "c_contexto"
T_MUN_CONTEOS = "municipio_conteos"
T_DENUE = "c_denue"

# Capas cartográficas (antes 12*)
T_LOC_PUNTO = "c_loc_punto"
T_COL_ASE = "c_col_ase"
T_RNC = "c_rnc"
T_RNC_ROUTING = "c_rnc_routing"
T_RNC_LOC = "c_rnc_loc"
T_RNC_VERTICES = "c_rnc_vertices_pgr"
T_AGUA_SANEA = "c_agua_sanea"
T_A = "c_a"
T_AR = "c_ar"
T_E = "c_e"
T_L = "c_l"
T_M = "c_m"
T_ENT = "c_ent"
T_RESIDUO = "c_residuo_solido"
T_CLUES = "c_clues"
T_HCORRIENTES = "hcorrientes"
T_HCUERPOS = "hcuerpos"
T_CURNIVEL = "curnivel"

# Tablas de indicadores (sin cambio de nombre) — viven en BD atlas
T_TAB_MUNICIPAL = "tab_municipal"
T_TAB_NACIONAL = "tab_nacional"
T_C_INV = "c_inv"
T_ITER = "iter"
T_USO_SUELO = "usosuelo"


def qualified(table: str) -> str:
    """Identificador atlas.tabla (tab_* / legacy)."""
    safe = table.replace('"', '""')
    return f'{SCHEMA}."{safe}"'


def qualified_geo(table: str) -> str:
    """Identificador geo.tabla en AMIGO-NN (capas espaciales)."""
    safe = table.replace('"', '""')
    return f'{GEO_SCHEMA}."{safe}"'
