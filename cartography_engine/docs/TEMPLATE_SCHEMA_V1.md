# Cartography Engine — Template Schema v1 (congelado P0) + Registry runtime (P1)

**Estado:** Schema v1 (P0) · … · Strip geometry (P7a) · Strip UX (P7b) · Strip compose (P7c)  
**Versión schema:** `1.0`  
**Código:** `template_schema_v1.py` · `product_registry.py` · `product_store.py` · `engine_contracts.py` · `data_source_registry.py` · `custom_products.py` · `layouts/strip_compose.py` · Studio UI  
**Engine:** ≥ 1.12.75  

Este documento **no introduce campos nuevos**. Congela el contrato JSON que el Engine ya interpreta vía `templates_loader` → `parse_layers_from_template` → `layouts` → `generate_map`.

> Studio (P2–P3) editará este contrato; no lo reinventará.

---

## 1. Productos oficiales (registry)

| product_key | Plantillas | Ámbito | Params requeridos |
|-------------|------------|--------|-------------------|
| `plano_localidad` | `plano_localidad`, `_urbana`, `_rural` | localidad | `cve_mun`, `cve_loc` |
| `grosig_croquis_municipal` | misma id | municipio | `cve_mun` |
| `condensado_estatal` | misma id | entidad | — (`cve_ent` opcional) |
| `croquis_municipal` | `croquis_municipal`, `croquis_map_focus` | municipio | `cve_mun` |
| `atlas_municipal` | misma id | lista municipios | `cve_mun_list` **o** `scope=state` |

`demo_blank` es **no oficial** (smoke / demo).

**P1 runtime:** `resolve_product_key` · `ensure_product_dispatchable` · `validate_product_params` en `generate_map`. El despacho `if product == …` se mantiene.

---

## 2. Raíz del template

| Campo | Tipo | Notas |
|-------|------|--------|
| `id` | string | Si falta, el loader usa el nombre de archivo |
| `product` | string | Despacho en `generate_map` |
| `profile` | string | p.ej. `PLU` / `PLR` |
| `title` / `footer` | string | Placeholders `{cve_mun}`, `{nomgeo}`, … |
| `layout` | object | Ver §3 |
| `layers` | array | Ver §4 |
| `multipage`, `detail_scale`, `max_map_pages`, `tile_overlap`, `pad_ratio` | number/bool | Plano localidad (cartas de detalle: escala 1:N, máx. 40 cartas, traslape 0–0.3) |
| `index_paper` | string | Papel de la hoja índice del paquete: `plotter_90x120` (default), `plotter_90x70`, `plotter_90x60`, `dcarta_42x28` |
| `detail_label_sizes` | object | `{ manzana, ageb, vialidad }` en pt (1–24) para las cartas; default 4.8 / 9.6 / 2.7 |
| `cover_*`, `page_*` | string | Atlas |
| `description`, `demo_scale` | — | Documentación / demo |

Claves fuera de esta lista → **warning** en validador v1 (no bloquean generate hoy).

---

## 3. Layout

| Campo | Valores conocidos |
|-------|-------------------|
| `preset` | `default`, `compact`, `map_focus`, `grosig_localidad`, `grosig_marginalia`, `grosig_croquis_90x70`, `grosig_condensado` |
| `paper` | `letter`, `a4`, `plotter_90x60`, `plotter_90x70`, `plotter_90x120`, `dcarta_42x28`, **`custom`** |
| `orientation` | `portrait` \| `landscape` |
| `width` / `height` / `unit` | Solo con `paper=custom`. Unidades: `cm`, `mm`, `in`, `pt`, `px` (96 dpi) |
| `legend` | `{ enabled, width?, position? }` |
| `north` / `scale_bar` | `{ enabled }` |
| `strip` | `{ enabled, ratio?, columns?, logo_max_frac?, logo_height_frac?, gap_tabs? }` — tira inferior |
| `strip.columns` | Pesos relativos `limites` / `claves` / `servicios` / `indice` / `advertencia` (se normalizan; default 0.17/0.12/0.18/0.26/0.27) |
| `strip.logo_max_frac` | 0.10–0.45 (default 0.28) |
| `strip.logo_height_frac` | 0.70–1.0 (default 0.96) |
| `panel` | Composición panel lateral croquis/condensado: `gap_max`, `type_scale`, `blocks`, `index_h_*`, `bottom_lift_*` |
| `legend.width` | Ancho del panel derecho (pt) en croquis/condensado |
| `show_brand_header` / `show_outer_frame` | bool |
| `brand_height` / `title_height` / `footer_height` | pt; rangos 0–80 / 0–56 / 0–48 (alineados a `parse_layout_spec`) |

---

## 4. Layer

| Campo | Notas |
|-------|--------|
| `id`, `label`, `table` | `table` ∈ `ALLOWED_LAYER_TABLES` |
| `geometry` / `geom_kind` | polygon \| line \| point \| auto |
| `geom_column` | default `the_geom` |
| `filter` | `cve_mun` / `cve_loc` + attrs en allow-list |
| `clip_to_localidad` / `clip_to_municipio` / `clip_to` | |
| `limit`, `simplify` | |
| `optional`, `draw` / `visible` / `paint` | |
| `legend` | bool (ítem de leyenda) |
| `show_outside` | bool (default `false`). También dibuja/etiqueta lo que cae en el extent visible **fuera** del territorio foco (municipios vecinos en croquis/atlas; fuera del polígono de localidad en plano). Copia sin leyenda, id `out_<id>`, debajo de la capa. Ignorado en capas `ctx_*` y si ya existe gemela `ctx_<id>`. No aplica a condensado estatal |
| `labels` | §5 |
| `symbol` | §6 |

---

## 5. Labels

`enabled`, `field`, `prefix_field`, `suffix_field`, `format` (`paren` \| `tipo_nom` \| `newline`), `color`, `bold`, `italic`, `underline`, `size`, `limit`, `exclude`, `style` (`ageb_oval` \| `along`), `anchor`, `along`, `case` (`title`).

Constructor de texto (aditivo, opcional):

- `template`: texto con tokens `{campo}` (p. ej. `"{tipo} {nombre}"`, `"Río {nombre}"`). Campos vacíos se omiten.
- `rules`: lista `{ "field", "op": "eq"|"contains"|"ne", "value", "template" }`. Gana la primera que coincida (sin distinguir mayúsculas); si ninguna, se usa `template`.
- `rules_only`: `true` = solo se etiquetan entidades que cumplan alguna regla.

```json
"labels": {
  "enabled": true, "field": "nombre", "italic": true,
  "rules": [{ "field": "tipo", "op": "contains", "value": "Rio", "template": "{tipo} {nombre}" }],
  "rules_only": true
}
```

---

## 6. Symbol

| type | Campos |
|------|--------|
| `polygon` | fill / fill_opacity / stroke / width / hatch / dash |
| `line` | stroke / width / dash / decoration (`cross`, `rail`, `double`, `double_dash`) |
| `point` | fill / stroke / size / marker (`plane`, `triangle`) |
| `none` | capa solo etiquetas |

Aliases aceptados: `fill_color`, `stroke_color`, `stroke_width`, `color`.

---

## 7. Qué queda fuera del Schema v1 (a propósito)

- Estructura de paneles PDF (`croquis_panel`, `condensado_panel`) y leyendas fijas de tira (LÍMITES/SIP) — hardcode de producto; anchos de columnas de tira sí son P7c  
- Despacho `if product == …` — **resuelto por registry en P1**; el if/elif permanece como tabla de despacho  
- QGIS XML import — legacy / OUT del road Studio  
- Draft / Publish store — P2  

### P1 — Loader + generate

- `load_template(..., validate=True)` (default) aplica Schema v1: **errores** → `TEMPLATE_SCHEMA_INVALID`; **warnings** → log (o fail si `CARTOGRAPHY_SCHEMA_STRICT=1`).
- `health` expone `registry_phase`, `official_products[].required_params` / `enabled`.
- API pública `/generate` **sin cambio de contrato** de request/response.

### P2 — Draft / Preview / Publish

Store filesystem (`cartography_engine/store/products/{template_id}/`):

| Endpoint | Efecto |
|----------|--------|
| `GET /api/cartography/products` | Catálogo + has_draft / active_version |
| `GET …/products/{key}/draft` | Draft o clone de active (no escribe) |
| `PUT …/products/{key}/draft` | Guarda draft (valida Schema v1) |
| `POST …/products/{key}/preview` | PDF/SVG con draft/override; **no** toca active |
| `POST …/products/{key}/publish` | Draft → `templates/*.json` + versión |
| `GET …/products/{key}/versions` | Historial |
| `POST …/products/{key}/restore/{n}` | Nueva versión activa (o `as_draft`) |

Active de producción = JSON en `templates/` hasta publish explícito.

**Restaurar canónico:** `POST …/restore-factory` → vuelve al JSON en `factory_templates/` (siembra automática la 1ª vez). Por defecto solo draft.

### P3 — Studio MVP (UI)

Retoma Cartography Studio (antes solo branding):

- Pestaña **Productos**: capas, símbolos, etiquetas, papel, **tira inferior** (`strip.enabled` + `ratio`), alturas de marca, preview PDF, publish / restore  
- Pestaña **Custom** (P6): clonar oficial → draft/preview/publish aislado (`store/custom/`)  
- Pestaña **Branding PDF**: textos / logos / fechas (sin cambio de contrato)  
- Shell v2: `?view=cartography` carga el mismo panel  

UI: `cartographyProductEditor.js` · `cartographyCustomBuilder.js` · APIs asociadas.

### P4 — Contracts + metrics

Ver `docs/ENGINE_CONTRACTS_P4.md`. Health expone `contracts_version` y resumen de `metrics`.

### P5 — Data sources + overrides

Ver `docs/DATA_SOURCE_REGISTRY_P5.md`. Allow-list dual + overrides por `cve_ent`.

### P6 — Custom Builder

Ver `docs/CUSTOM_BUILDER_P6.md`. Clones aislados; no tocan `templates/*.json` ni el Visor oficial.

### P7a — Geometría de tira / alturas (Studio)

- Schema valida `strip.ratio` y `brand_height` / `title_height` / `footer_height` (mismos rangos que el layout engine).  
- UI Productos: slider de ratio (8–35 %) en productos con `layout.strip`; alturas pt en productos sin tira.  
- Contenido de marca (textos/logos) sigue en **Branding PDF** (global).  
- Visor solo cambia tras **Publicar**. Columnas internas de `pdf/strip.py` siguen hardcode (P7c).

### P7b — UX de cierre (Studio)

- Ayuda Branding vs geometría en Layout y en Branding PDF.  
- Aviso al desactivar tira; mini preview de proporción mapa/tira.  
- Capability `studio_strip_ux` · Engine ≥ 1.12.68.

### P8 — Panel lateral croquis / condensado

- `layouts/panel_compose.py` + `draw_croquis_panel` / `draw_condensado_panel` (`compose=`).  
- JSON opcional `layout.panel` (gap, type_scale, bloques on/off, índice, lift).  
- Ancho del panel = `layout.legend.width` (ya existente).  
- Studio: bloque **Panel lateral** en productos croquis/condensado.  
- Sin claves = PDF canónico. Capability `side_panel_compose` · Engine ≥ 1.12.70 · fase **P8**.

### P9 — Datos cartográficos (Studio)

- Pestaña **Datos** (gated por capability `cartography_data_ops`).  
- API `GET/POST /api/cartography/data-ops/*` — rematerializa desde AMIGO `geo` (CORE/IMPL) y **sube SHP/ZIP** para capas GDB.  
- **Independiente de Data Refresh Studio** del portal.  
- Flag `CARTOGRAPHY_DATA_OPS_ENABLED` (default on). Engine ≥ 1.12.73 · fase **P9** (AMIGO geo + P9b upload).

### P10 — Cambios antes de publicar (Engine ≥ 1.12.75)

- `GET /api/cartography/products/{key}/diff?left=active&right=draft[&template_id=]` — lados: `draft`, `active`, `factory`, `vN`. Solo lectura.
- `POST …/diff` `{ template, left, template_id }` — compara contra la plantilla del editor (incluye lo no guardado).
- Respuesta: `sections` (Metadatos, Layout, Cartas de detalle, Otros) con `label/before/after/kind` y `layers` (`added`, `removed`, `moved`, `changed` por `id`).
- Studio: **Ver cambios** (Preview) y **Comparar** por versión (qué cambiaría al restaurar). Capability `product_diff`.

### P11 — Checklist de salud (Studio → pestaña Salud)

- `POST /api/cartography/checklist/run` `{ include_preview?, params_by_template? }` · `GET /api/cartography/checklist/last`.
- Por plantilla oficial: válida, carga para el Visor, **Visor alineado** (huella del active = versión `active_version`), draft pendiente; preview real opcional con territorio de prueba (`PREVIEW_DEFAULT_PARAMS`).
- Bajo demanda; no publica ni sincroniza. Último resultado en `product_store_dir/_checklist_last.json`. Capability `studio_checklist`.

### P12 — Perfiles de branding

- `GET/POST /api/cartography/admin/branding/profiles` (`{ name, overwrite? }`), `POST …/profiles/{slug}/apply`, `DELETE …/profiles/{slug}`.
- Perfiles en `branding_profiles/` junto a `branding.json`. Aplicar respalda antes el vigente en `respaldo-automatico`. Los logos no se copian (deben existir en `assets/logos/`). Capability `branding_profiles`.

### P13 — Simbología del panel lateral (Engine ≥ 1.12.78)

- Paso 1: la simbología de fábrica de croquis / condensado vive en `pdf/panel_symbology.py` (`DEFAULT_PANEL_SYMBOLOGY`); salida idéntica a la histórica.
- Paso 2: `layout.panel.simbologia` (opcional) la sustituye. Sin la clave = fábrica.

```json
"panel": {
  "simbologia": [
    { "title": "Vías de comunicación",
      "rows": [
        { "label": "Carretera", "layer": "carreteras_doble",
          "swatch": { "kind": "line", "color": "#212121", "width": 2.2, "dash": [8, 6] } },
        { "label": "Oculta", "visible": false, "swatch": { "kind": "point" } }
      ] }
  ]
}
```

- `swatch.kind`: `line` (color, width, dash?) · `mixed_double` / `double_road` / `estatal_cross` (color) · `poly` (fill, stroke, hatch) · `point` · `plane` (size). Colores `#RRGGBB`.
- `layer` anota la capa representada. `swatch_w` / `swatch_w_min` opcionales (20–80 pt).
- Paso 3 (Engine ≥ 1.12.79): filas **ligadas** (`link` ausente o `true`, con `layer`) toman de la capa del mapa el color de línea, relleno, contorno y trama (`point`: relleno). Grosor, guiones y tamaño de muestra siguen siendo del panel. `"link": false` usa los valores propios de la fila. Si la capa no está en el mapa, la fila conserva sus valores. Aplica también a la simbología de fábrica. Capability `panel_symbology_link`.
- Paso 4 (Engine ≥ 1.12.80): revisión de incongruencias, solo lectura (`POST /api/cartography/admin/panel-symbology/check` con `{template}`; también en el checklist de salud como `panel_symbology`). **Aviso** (`warn`): capa inexistente, fila `link:false` con color distinto a su capa, o capa `ctx_X` de vecinos con color distinto a `X` cuando `X` está en el panel. **Observación** (`info`): fila sin capa, capa oculta, forma distinta (punto/línea/polígono, decoración, guiones) o capa dibujada sin fila. No aplica si el bloque SIMBOLOGÍA está oculto. Capability `panel_symbology_check`.
- Filas inválidas se ignoran y el esquema lo reporta como aviso; `simbologia` que no sea lista es error. Máx. 12 secciones × 40 filas.
- `GET /api/cartography/admin/panel-symbology/defaults?kind=croquis|condensado`. Capability `panel_symbology_edit`.

### P14 — Simbología de la tira inferior (planos de localidad)

- Paso 1 (Engine ≥ 1.12.81): la columna **LÍMITES** de `pdf/strip.py` vive como datos en `pdf/strip_symbology.py` (`DEFAULT_STRIP_LIMITS`: `title` + `rows` `{label, layer, swatch{kind: line|cross|triangle, color, dash?}}`); salida idéntica a la histórica. `layer` anota la capa del plano: `colindantes`, `localidad`, `pe`, `ageb`, `manzanas`, `cd` (Estatal y Municipal sin capa en los planos). La columna SERVICIOS sigue en código (íconos del catálogo SIP).
- Paso 2 (Engine ≥ 1.12.82): `layout.strip.simbologia` (opcional) sustituye la columna. Sin la clave = fábrica.

```json
"strip": {
  "simbologia": {
    "title": "LÍMITES",
    "rows": [
      { "label": "MANZANA", "layer": "manzanas", "swatch": { "kind": "line", "color": "#757575" } },
      { "label": "AGEB URBANO", "layer": "ageb", "swatch": { "kind": "line", "color": "#C62828", "dash": [7, 2.2, 1.5, 2.2] } },
      { "label": "OCULTA", "visible": false, "swatch": { "kind": "cross", "color": "#CC0000" } }
    ]
  }
}
```

- `swatch.kind`: `line` (color, dash?) · `cross` (color) · `triangle` (color). Colores `#RRGGBB`; `dash` solo en `line` (hasta 6 valores 0.1–60). Grosor y tamaño de muestra los fija la tira. Título vacío = «LÍMITES». Máx. 12 filas; filas inválidas se ignoran (aviso del esquema); `simbologia` que no sea objeto es error.
- `GET /api/cartography/admin/strip-symbology/defaults`. Studio: **Layout · papel → Tira inferior → Simbología de la tira (LÍMITES)**. Capability `strip_symbology_edit`.
- Paso 3 (Engine ≥ 1.12.83): filas **ligadas** (`link` ausente o `true`, con `layer`) toman el color de trazo de su capa (puntos: contorno, o relleno si el contorno es blanco). Guiones, tipo de muestra y tamaño siguen siendo de la tira. `"link": false` usa el color propio; si la capa no está en el plano, la fila conserva su color. Aplica también a la de fábrica: en los tres planos solo cambian Polígono envolvente (#757575 → #616161) y Caserío disperso (→ #424242). Capability `strip_symbology_link`.
- Paso 4 (Engine ≥ 1.12.84): revisión de incongruencias, solo lectura (`strip_symbology_check.py`). El mismo `POST /api/cartography/admin/panel-symbology/check` despacha: panel si el producto es croquis / condensado, si no tira (`target: "panel" | "strip"`). En Salud aparece como `strip_symbology` («Simbología de la tira coherente con el mapa»). **Aviso**: capa inexistente; fila `link:false` con color distinto a su capa. **Observación**: fila sin capa (Estatal y Municipal de fábrica), capa oculta, forma distinta (punto / línea / polígono con relleno, cruces, guiones). No se reportan capas sin fila: LÍMITES solo representa límites. Tira desactivada = no se revisa. Capability `strip_symbology_check`.

### P15 — Motor de etiquetas v2 (opt-in por plantilla)

- Pasos 1–2 (Engine ≥ 1.12.85): `"label_placement": { "engine": "v2" }` (raíz de la plantilla). Sin la clave, o con `"v1"`, el PDF sale igual que antes. Hoy solo `plano_localidad_rural` lo trae de fábrica.
- Aplica a las etiquetas a lo largo del trazo (vialidades `ejes` y `sil_*`) en `label_placement_v2.py`; el resto de etiquetas sigue con `label_collision.py`.
- Paso 1: ancho medido con la fuente real y huella girada; SIL y vialidades comparten el espacio ocupado; si no hay hueco, la etiqueta **se omite** (v1 forzaba las vialidades).
- Paso 2: con la línea del tramo (`_line`) los candidatos van sobre el trazo; solo se coloca si el texto cabe en un tramo casi recto (ángulo local legible). Nombres reales antes que `NINGUNO`; calles más largas primero; en calles largas se repite cada ~6 cm (máx. 3).
- Cascada de vialidades antes de omitir: nombre + clave al tamaño de plantilla → nombre + clave a 3.8 pt → solo nombre (sin `(cvevial)`) → solo nombre a 3.8 pt. `NINGUNO (…)` nunca se reduce a «NINGUNO». Tolerancia de tramo recto ≈ 0.85 × tamaño de letra.
- Valor desconocido en `engine` = aviso del esquema (se usa v1); `label_placement` que no sea objeto es error. El SVG sigue con v1. Capability `label_placement_v2`.
- Paso 3 (Engine ≥ 1.12.86): recuadro de ampliación de la localidad (`pdf/locality_inset.py`), `layout.inset = { "enabled": true, "min_magnification": 1.8, "max_magnification": 4.0 }` (defaults). Hoy solo en `plano_localidad_rural`.
  - Se busca el hueco libre más grande del marco (rejilla sobre capas dibujadas + anclas de etiquetas, con una celda de aire) y solo se dibuja si la localidad se ve ≥ `min_magnification` veces más grande; la ampliación se limita a `max_magnification`.
  - Recuadro: mismas capas y etiquetas (motor de la plantilla) a la escala ampliada, banda «AMPLIACIÓN DE LA LOCALIDAD · ESCALA 1:N», y rectángulo de referencia en el mapa principal.
  - Mapa principal: sin nombres de calle ni números de manzana dentro de la zona ampliada; el recuadro es obstáculo para las demás etiquetas.
  - Esquema: `inset` no objeto o `enabled` no booleano = error; ampliaciones fuera de 1.2–12 = aviso (se ajustan). El SVG no dibuja recuadro. Capability `locality_inset`.
  - Zona ampliada = núcleo de calles (`street_core`: cuantiles 3–97 % de puntos sobre los ejes, recortado a la localidad); sin calles, el polígono de la localidad.
  - Ocupación del marco: polígonos sin relleno (colindantes, PE…) cuentan solo por su contorno; capas con `draw: false` no cuentan.
- Studio (Engine ≥ 1.12.86): bloque «Etiquetas y ampliación (plano localidad)» en metadatos de planos con tira: casillas «Motor de etiquetas mejorado» (`label_placement.engine`) y «Recuadro de ampliación de la localidad» (`layout.inset.enabled`). Desmarcar quita la clave (o deja `enabled: false` si el objeto trae más ajustes) → salida histórica.
- Diagnóstico (Engine ≥ 1.12.87): `render_diagnostics.py` junta por render los conteos del motor v2 (`calles`/`sil`: colocadas de total, por `mapa` y `recuadro`) y el resultado del recuadro (ampliación y escala, o motivo: `sin_hueco` / `ampliacion_baja`). Solo el endpoint de preview lo activa y lo devuelve en el encabezado `X-GroSIG-Render-Report` (JSON); el Studio lo muestra junto a «Preview descargado». Los mensajes de log quedan en INFO.
- Plano rural: la etiqueta de colindantes con la misma clave que el AGEB propio se omite (evitaba un óvalo duplicado en una esquina).

---

## 8. Cómo validar (sin PostGIS)

```bat
docker exec fastapi_backend python -m cartography_engine.scripts.verify_cartography --schema-only
```

O pytest:

```bat
docker exec fastapi_backend python -m pytest cartography_engine/tests/test_template_schema_v1.py cartography_engine/tests/test_layout_strip_p7a.py cartography_engine/tests/test_strip_compose_p7c.py cartography_engine/tests/test_panel_compose_p8.py -q
```

## 9. Smoke PDF oficial (con PostGIS)

```bat
docker exec -e CARTOGRAPHY_ENGINE_ENABLED=true -e CARTOGRAPHY_INTEGRATION=true fastapi_backend python -m cartography_engine.scripts.verify_cartography --official --out-dir /tmp/carto_smoke
```

Fixtures: ver `product_registry.SMOKE_FIXTURES`.

**Notas ops (fixes smoke):**
- Capas bare `c_mun` / `c_ent` → `AMIGO-00-CORE.geo` (no `atlas.*`).
- Otras bare (`c_loc_punto`, …) → BD operativa IMPL (`geo`).
- Capas `mgn.*` / `marco.*` → `GroSIG_Cartography`.
- Literales `LIKE 'U%'` en SQL con params van como `%%` (psycopg3).
