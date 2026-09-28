# Cartography Engine — Data Ops (P9 / P9b)

**Estado:** P9b + FDW AMIGO  
**Engine:** ≥ 1.12.73  
**Alcance:** solo BD `GroSIG_Cartography` · **independiente** de Data Refresh Studio

## Qué es

Pestaña **Datos** en Cartography Studio + API admin para:

1. Ver estado de la BD cartográfica y `aux.layer_catalog`
2. Rematerializar capas `source_kind=atlas` desde **AMIGO** schema `geo` (FDW)
3. **Subir SHP/ZIP** y reemplazar (o crear) capas GDB del catálogo

No toca jobs del portal ni la BD `atlas` deprecada.

## Fuentes de «Actualizar»

| Rol | BD (desde `.env`) | Tablas (`atlas_table` / geo) |
|-----|-------------------|------------------------------|
| CORE | `AMIGO_CORE_DATABASE_URL` | `c_ent`, `c_mun` |
| IMPL | `GEO_DATABASE_URL` / `AMIGO_IMPL_DATABASE_URL` | resto (`hcorrientes`, `c_l`, …) |

El API crea/actualiza servers `amigo_core_srv` / `amigo_impl_srv` y schemas
`geo_fdw_core` / `geo_fdw_impl` al refrescar (sin hardcodear estado).

Multi-entidad (futuro): cambiar `CARTOGRAPHY_DATABASE_URL` + IMPL en `.env`; el mapeo
`atlas_table` → destino carto no cambia.

## Flag

| Variable | Default | Efecto |
|----------|---------|--------|
| `CARTOGRAPHY_DATA_OPS_ENABLED` | on (si engine on) | Si `false`, no hay capability ni pestaña |

Health capability: `cartography_data_ops`.

## API

| Método | Ruta | Rol |
|--------|------|-----|
| GET | `/api/cartography/data-ops/status` | Snapshot (admin JWT) |
| POST | `/api/cartography/data-ops/refresh` | Body `{ "schema_name", "table" }` |
| POST | `/api/cartography/data-ops/upload` | Multipart SHP/ZIP |

## UI

`cartography-studio.html` → tab Datos · `js/cartographyDatosPanel.js`
