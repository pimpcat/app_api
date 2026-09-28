# Buscador geográfico del Visor (geocoder offline)

Documento técnico del buscador del **Visor geográfico**: arquitectura, pipeline, conexiones por instancia AMIGO, contrato del catálogo y puntos de falla conocidos.

> Ámbito: solo el mapa del **Visor** (`includeMapUi: true`). No se monta en Explorador municipal, Datos geográficos ni Inventario de viviendas (el `#mapFrame` es compartido; el control se desmonta al salir del visor).

---

## 1. Resumen

Geocoder **local / offline** (sin Mapbox/Google): el usuario escribe en un control MapLibre Geocoder; el frontend llama a FastAPI; FastAPI consulta **PostGIS `geo.*`** de la instancia AMIGO resuelta por `cve_ent` (TerritoryResolver). Las fuentes indexadas se declaran en el **catálogo del visor** (`search` por capa + `search_extras`).

| Pieza | Rol | Ubicación |
|-------|-----|-----------|
| UI control | Input + sugerencias | `assets/maplibre-gl-geocoder.js` + CSS |
| Montaje / ciclo de vida | Solo en Visor; no en home | `htdocs/atlas_gro/js/visorGeocoder.js`, `app.js` |
| Cliente HTTP | `GET /api/buscar`, geometría | `htdocs/atlas_gro/js/geocoderApi.js` |
| Territorio en fetch | `cve_ent` query + header | `htdocs/atlas_gro/js/atlasConfig.js` |
| API REST | Endpoints públicos | `app_api/routers/api.py` |
| Motor SQL | Multifuentes, omit-on-error | `app_api/geocoder.py` |
| Índice desde catálogo | `search` / `search_extras` | `app_api/visor_search_loader.py` |
| Instancia BD | ContextVar + DSN | `amigo/instance_session_middleware.py`, `amigo/instance_geo.py`, `database.connect_geo` |
| Catálogo | Global o paquete `amigo_NN_*` | `config/visor/catalog.json`, `config/packages/*/visor/catalog.json` |
| Highlight al elegir | GeoJSON sobre el mapa | `visorGeocoderHighlight.js`, `GET /api/buscar/geometria` |

**No usa** vistas `tiles.*` ni Martin: el buscador lee tablas/vistas en **`geo.<tabla>`** de la BD de la instancia.

---

## 2. Diagrama de pipeline

```
┌─────────────────────────────────────────────────────────────────────────┐
│ Visor geográfico (MapLibre #mapFrame)                                   │
│  MaplibreGeocoder (top-left)                                            │
│    forwardGeocode(q)                                                    │
│      → cve_mun = municipio activo (o null si estatal)                   │
│      → cve_ent = getApiCveEnt() || getActiveCveEnt()                    │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ GET /api/buscar?q=&cve_mun=&cve_ent=
                                │ (+ X-GroSIG-Cve-Ent vía territory fetch)
                                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Nginx :PORT_NGINX → FastAPI (api_backend)                               │
│  InstanceSessionMiddleware                                              │
│    path público → TerritoryResolver(cve_ent) → instance_key             │
│    ContextVar amigo_instance_key                                        │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │
                                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ routers/api.py :: buscar()                                              │
│  norm cve_mun / cve_ent                                                 │
│  instance_scope(key) → geocoder.buscar_lugares_detailed()               │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │
                                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ geocoder.py                                                             │
│  1. connection_key_for_ent(ent) || get_instance_key()                   │
│  2. search_index_from_catalog()  ← catalog.json del paquete/instancia   │
│  3. filtrar fuentes por scope (municipio / estatal / both)              │
│  4. por cada fuente (secuencial):                                       │
│       get_geo_db() → AMIGO-NN.geo                                       │
│       with_name_column_fallbacks (nom_loc ↔ nomgeo)                     │
│       build_search_sql_for_entry → ILIKE + mun_where [+ ent_where]      │
│       ST_PointOnSurface / envelope → lng,lat                            │
│       error → omitted[] (no tumba el resto)                             │
│  5. interleave por tabla (máx. ~30)                                     │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ JSON { ok, rows, sources, omitted, … }
                                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ geocoderRowsToFeatureCollection → sugerencias                           │
│ Al elegir resultado:                                                    │
│   pin (punto)  o  GET /api/buscar/geometria → highlight polígono        │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Dónde vive en el stack (conexiones)

### 3.1 Frontend → API

1. `amigoDeployment.js` fija la entidad activa y llama `setApiCveEnt(ent)`.
2. `atlasConfig.js` instala un `fetch` wrapper: en rutas públicas añade `?cve_ent=` y header `X-GroSIG-Cve-Ent`.
3. `geocoderApi.js` también añade `cve_ent` explícito en la URL de `/api/buscar` y `/api/buscar/geometria`.
4. Nginx (`nginx/default.conf`) proxy `/api/` → `api_backend:80`.

### 3.2 API → instancia PostgreSQL

| Mecanismo | Función |
|-----------|---------|
| `InstanceSessionMiddleware` | En rutas no-admin, resuelve `cve_ent` (query o header) → `connection_key` vía `TerritoryResolver` y lo pone en `ContextVar`. |
| `connection_key_for_ent` | Mismo resolver; si hay JWT admin y coincide la entidad, reutiliza la sesión. |
| `get_geo_db()` / `connect_geo()` | Si hay `instance_key`, DSN de `ConnectionManager` para esa AMIGO-NN; si no, cae a `GEO_DATABASE_URL` / `AMIGO_IMPL` (típicamente Guerrero). |
| `search_path` | `geo,public` en la conexión geo. |
| Catálogo | `catalog_session.resolve_catalog_path("visor")` → `config/packages/<package>/visor/catalog.json` si existe; si no, `config/visor/catalog.json`. |

**Importante:** el filtro territorial “de verdad” es la **BD de la instancia**. El SQL de `cve_ent` solo se aplica si hay `cve_ent` en la petición **y** no se pudo resolver `instance_key` (`apply_ent_sql = bool(ent) and not instance_key`).

### 3.3 Qué no conecta

- **Martin / MVT / `tiles.*`**: el mapa pinta teselas; el buscador no las usa.
- **AMIGO-00-CORE**: marco nacional (`c_ent`/`c_mun` de CORE) no es el DSN del buscador; las tablas de búsqueda viven en `AMIGO-NN.geo`.
- **Explorador municipal**: selectores de entidad/municipio del sidebar; el input MapLibre Geocoder **no** debe aparecer ahí (teardown + CSS `.atlas-map--home-lock`).

---

## 4. Endpoints

Base: mismo origen que el portal (`http://localhost:850/api/...`).

### 4.1 Búsqueda

```
GET /api/buscar?q={texto}&cve_mun={3 dígitos}&cve_ent={2 dígitos}&timings=1
```

| Parámetro | Obligatorio | Descripción |
|-----------|-------------|-------------|
| `q` | Sí (2–120) | Texto `ILIKE %q%` sobre columnas de búsqueda |
| `cve_mun` | No | Municipio activo (3 dígitos). Activa filtro municipal y scope `municipio`/`both` |
| `cve_ent` | Recomendado | Entidad → instancia AMIGO |
| `timings` | No | `1`/`true` → incluye detalle por fuente (también `GROSIG_SEARCH_TIMINGS=1`) |

Respuesta (éxito):

```json
{
  "ok": true,
  "query": "cuerna",
  "cve_mun": "007",
  "cve_ent": "17",
  "count": 3,
  "rows": [
    {
      "nombre_busqueda": "Cuernavaca",
      "tipo": "Localidad",
      "tabla_origen": "c_loc_punto",
      "id_origen": "170070001",
      "geom_tipo": "point",
      "lng": -99.23,
      "lat": 18.92
    }
  ],
  "sources": 6,
  "instance_key": "amigo_17_mor",
  "performance": {
    "resolver_ms": 0.4,
    "catalog_ms": 1.2,
    "search_ms": 820.5,
    "merge_ms": 0.3,
    "total_ms": 822.8
  },
  "timings": [
    {
      "layer_id": "locsatlas",
      "table": "c_loc_punto",
      "status": "ok",
      "elapsed_ms": 28.1,
      "count": 2,
      "name_column": "nom_loc",
      "fallback": false
    }
  ],
  "omitted": [
    {
      "layer_id": "colonias",
      "table": "c_col_ase",
      "error": "relation \"geo.c_col_ase\" does not exist..."
    }
  ]
}
```

- `sources`: cuántas entradas del índice entraron en scope.
- `performance`: siempre presente — totales del pipeline (resolver, catálogo, SQL, merge).
  Incluye `concurrency` (workers; default 4). Las fuentes se consultan en paralelo;
  **mismos** SQL, límites e interleave (no se pierden resultados).
  Secuencial: `GROSIG_SEARCH_CONCURRENCY=1`.
- `timings`: solo con `?timings=1` o env `GROSIG_SEARCH_TIMINGS=1` — milisegundos y conteo por fuente.
- `omitted`: fuentes omitidas; **no** anulan el resto. Campos útiles:
  - `code`: `relation_missing` | `query_error` (analizable)
  - `repair`: texto de reparación (cargar tabla / índices / catálogo)
  - Si la tabla aparece después en la instancia, la siguiente búsqueda la consulta de nuevo (no se borra del catálogo).
- `instance_key`: confirmación de a qué paquete/BD se apuntó.
- Log INFO: una línea por búsqueda con `total_ms`, `search_ms` y top 3 fuentes más lentas.

**Índices `gin_trgm`:** el predicado de búsqueda es ``columna ILIKE '%q%'`` (sin `TRIM` ni cast) para que PostgreSQL pueda usar GIN `gin_trgm_ops`. Si se envuelve la columna en funciones, el índice no se usa y DENUE vuelve a costar segundos.

Diagnóstico admin (Studio → Gestionar catálogo → **Buscador**):

```
GET /api/visor/admin/search/health
```

Códigos por fuente: `ok` | `relation_missing` | `trgm_index_missing`. Los índices `gin_trgm` se sugieren en el panel Índices del wizard cuando `search.enabled` (cualquier capa con buscador, p. ej. DENUE).

### 4.2 Geometría al seleccionar

```
GET /api/buscar/geometria?tabla=c_l&cvegeo=170070001&cve_ent=17
```

Devuelve un GeoJSON Feature WGS84 (`ST_AsGeoJSON(ST_Transform(ST_MakeValid(the_geom), 4326))`) para resaltar polígonos (colonias, localidades amanzanadas, municipios). El id se toma de `search.id_column` del catálogo (normalmente `cvegeo`).

### 4.3 Config de fuentes (UI)

```
GET /api/visor/search?cve_ent=…
```

y el bloque `search` embebido en `GET /api/visor/catalog`. Sirve para placeholder/hints (`buildSearchPlaceholderHint`).

Rate limit: `enforce_public_api_rate_limit` en ambos endpoints de búsqueda.

---

## 5. Contrato del catálogo (`search`)

### 5.1 Por capa

En `layers.<id>.search`:

```json
"search": {
  "enabled": true,
  "tipo": "Localidad",
  "name_column": "nom_loc",
  "id_column": "cvegeo",
  "search_columns": ["nom_loc", "cvegeo"],
  "geom_mode": "point",
  "scope": "both"
}
```

| Campo | Significado |
|-------|-------------|
| `enabled` | Si falta o es false, la capa no entra al índice |
| `name_column` | Texto mostrado en sugerencias (`nombre_busqueda`) |
| `search_columns` | Columnas `ILIKE` (siempre incluye `name_column`) |
| `id_column` | Clave para highlight / geometría. En localidades/colonias/AGEB: **`cvegeo`**, no `cve_mun` |
| `geom_mode` | `point` → pin con `ST_PointOnSurface`; `centroid`/`polygon` → centro del envelope (barato) |
| `scope` | `municipio` \| `estatal` \| `both` |
| `mun_filter` | Si true (default según `data.mun_filter`), aplica `mun_where_sql` cuando hay `cve_mun` |
| `highlight` | Si false, no se pide geometría al seleccionar |

La tabla sale de `data.table` (schema fijo `geo` vía `qualified_geo`).

### 5.2 Extras (p. ej. municipios a nivel estatal)

```json
"search_extras": [
  {
    "id": "mun",
    "enabled": true,
    "table": "c_mun",
    "tipo": "Municipio",
    "name_column": "nomgeo",
    "id_column": "cve_mun",
    "geom_mode": "polygon",
    "scope": "estatal",
    "mun_filter": false
  }
]
```

Con municipio activo (`scoped=true`), las fuentes `scope: estatal` **no** se consultan.

### 5.3 Configuración en Visor Studio

Paso **Etiquetas y búsqueda** del wizard (`visorCatalogAdmin.js`):

- Checkbox «Incluir en buscador del visor»
- Tipo, campo nombre, **campo identificador** (`cvegeo` por defecto)
- Columnas adicionales de búsqueda

Al Guardar, el bloque `search` se persiste en el catálogo de la instancia y se invalida la caché del índice (`clear_search_catalog_cache`).

---

## 6. Construcción SQL (detalle)

Por fuente, `build_search_sql_for_entry(..., as_subquery=False)` genera un `SELECT` ejecutable:

1. **Match:** `TRIM(col)::text ILIKE %(query)s` (OR entre `search_columns`).
2. **Municipio** (si scoped + mun_filter): `mun_where_sql` — normaliza `cve_mun` a 3 dígitos y/o extrae dígitos 3–5 de `cvegeo`.
3. **Entidad** (solo si `filter_ent` / sin instance_key): `ent_where_sql` — `cve_ent` normalizado a 2 dígitos.
4. Filtros opcionales: `codigo_act` (DENUE), `attribute_filter`.
5. `the_geom IS NOT NULL` + `LIMIT` por fuente (`search.limit_per_source`, default 5, máx. 20).

### Coordenadas (pin de sugerencia)

| `geom_mode` | Expresión |
|-------------|-----------|
| `point` | `ST_PointOnSurface(the_geom)` → WGS84 (tolera **Point y MultiPoint**; SHP INEGI en Morelos) |
| `centroid` / `polygon` | `ST_Centroid(ST_Envelope(the_geom))` → WGS84 |

### Alias de nombre

`with_name_column_fallbacks` + `field_candidates` (`nom_loc` ↔ `nomgeo`): si la columna del catálogo no existe en `geo.*`, se reintenta con el alias (mismo patrón que la publicación de teselas).

### Filas inválidas

`_row_to_payload` descarta filas sin nombre o con `lng`/`lat` fuera de rango. El cliente solo pinta features con coordenadas finitas.

### Mezcla de resultados

`_interleave_search_results`: round-robin por `tabla_origen` para que no monopolice una sola capa las primeras sugerencias (tope ~30).

---

## 7. Ciclo de vida del control en el mapa

El `#mapFrame` es **único** y se reparenta entre Inicio / Geo / Visor / INV.

| Evento | Comportamiento |
|--------|----------------|
| Entrar a Visor (`attachMapViewerPlugins({ includeMapUi: true })`) | `attachVisorGeocoder` |
| Inventario / plugins sin UI de mapa | `teardownVisorGeocoder` |
| Volver a Explorador (`goToHomeView`) | `teardownMapViewerPlugins` → teardown geocoder |
| CSS | `.atlas-map--home-lock` / `.atlas-map--geo-lock` ocultan `.maplibregl-ctrl-geocoder` |

Protecciones anti-regresión:

- Flag `_active` + `_attachEpoch`: un `tryAttach` diferido **no** remonta el control tras teardown.
- Si el contenedor del mapa tiene `home-lock` / `geo-lock`, no se monta (o se desmonta).

Archivos: `visorGeocoder.js`, `app.js`, `css/main.css`.

---

## 8. Modo municipal vs estatal (visor)

| Modo | `cve_mun` | Comportamiento |
|------|-----------|----------------|
| Municipal (default) | Obligatorio en UI | Sin municipio → sugerencias vacías; SQL filtra municipio |
| Estatal (`visorStateWide`) | No se envía | Incluye fuentes `estatal`/`both` (p. ej. municipios) |

Placeholder: nombre del municipio o de la entidad (`getEntidadNombre()`).

---

## 9. Diagnóstico rápido

1. Network → `GET /api/buscar?...`
2. Verificar `cve_ent`, `cve_mun`, `instance_key`.
3. Si `count: 0` y hay `omitted`:
   - `relation "geo.…" does not exist` → capa no cargada en esa instancia (normal en kits nuevos).
   - `Argument to ST_X() must have type POINT` → geometría no-Point (mitigado con `ST_PointOnSurface`).
   - columna inexistente → revisar `name_column` / alias o Guardar de nuevo la capa.
4. Confirmar que el control solo aparece en Visor, no en Inicio.

Ejemplo de prueba:

```text
GET /api/buscar?q=cuerna&cve_mun=007&cve_ent=17
GET /api/buscar?q=chilpan&cve_mun=029&cve_ent=12
```

Tras cambios en Python del buscador:

```powershell
docker compose up -d --force-recreate api_backend
```

Tras cambios JS/CSS: **Ctrl+F5**.

---

## 10. Archivos de referencia

| Área | Ruta |
|------|------|
| Motor | `app_api/geocoder.py` |
| Índice / SQL | `app_api/visor_search_loader.py` |
| Filtros mun/ent | `app_api/utils.py` (`mun_where_sql`, `ent_where_sql`) |
| Alias columnas | `app_api/amigo/martin/attribute_contract.py` (`field_candidates`) |
| Router | `app_api/routers/api.py` (`/buscar`, `/buscar/geometria`, `/visor/search`) |
| Middleware instancia | `app_api/amigo/instance_session_middleware.py` |
| Resolver territorio | `app_api/amigo/instance_geo.py`, `amigo/territory_resolver.py` |
| UI | `htdocs/atlas_gro/js/visorGeocoder.js` |
| HTTP | `htdocs/atlas_gro/js/geocoderApi.js` |
| Highlight | `htdocs/atlas_gro/js/visorGeocoderHighlight.js` |
| Montaje app | `htdocs/atlas_gro/js/app.js` (`attachMapViewerPlugins`) |
| Wizard search | `htdocs/atlas_gro/js/visorCatalogAdmin.js` |
| Catálogo GRO | `config/visor/catalog.json` |
| Catálogo instancia | `config/packages/amigo_17_mor/visor/catalog.json` (ejemplo) |
| Tests | `app_api/tests/test_visor_search.py` |

---

## 11. Decisiones de diseño (estado actual)

1. **Data-driven:** fuentes solo desde catálogo; no hay lista hardcodeada de tablas en el geocoder.
2. **Resiliencia:** una fuente rota no cancela la búsqueda; se reporta en `omitted`.
3. **Instancia primero:** TerritoryResolver + BD AMIGO-NN; `cve_mun` solo no basta (el mismo `007` existe en 32 estados).
4. **Identificador de fila = `cvegeo`** en capas de elementos (localidades, colonias, AGEB); `cve_mun` solo para la capa municipio.
5. **Buscador ≠ teselas:** atributos de hover/identify en MVT son otro pipeline (`tiles.*` / attribute contract); el buscador siempre va a `geo.*`.
6. **UI acotada al Visor:** el mapa compartido no debe mostrar el input en Explorador municipal.
