# Cartography Engine — Custom Product Builder (P6)

**Estado:** P6 completo  
**Engine:** ≥ 1.12.61  
**Schema:** 1.0

## Qué hace

Clona un producto oficial a un **custom** aislado:

- Vive en `store/custom/{custom_id}/` (`draft.json`, `active.json`, `factory.json`, `versions/`).
- **Nunca** escribe en `templates/*.json` ni en el Product Registry oficial.
- El Visor / `POST /generate` con plantillas oficiales no cambia.
- Preview/generate custom usa `template_override` + `cloned_from.template_id` para despacho.

## API (admin)

| Método | Ruta | Acción |
|--------|------|--------|
| GET | `/api/cartography/custom` | Listar customs |
| POST | `/api/cartography/custom/from-product/{product_key}` | Clonar |
| GET | `/api/cartography/custom/{custom_id}` | Draft/meta |
| PUT | `/api/cartography/custom/{custom_id}/draft` | Guardar draft |
| POST | `/api/cartography/custom/{custom_id}/preview` | Preview PDF |
| POST | `/api/cartography/custom/{custom_id}/publish` | Publicar active **custom** |
| POST | `/api/cartography/custom/{custom_id}/restore-factory` | Restaurar clone origen |
| DELETE | `/api/cartography/custom/{custom_id}` | Borrar custom |

`custom_id` debe empezar por `custom_`.

## Studio

Pestaña **Custom** en Cartography Studio: clonar desde oficial, editar capas, preview, publicar custom, restaurar fábrica, eliminar.

## Qué no hace P6

- No añade customs al catálogo del Visor automáticamente.
- No sustituye el flujo draft→publish de productos oficiales (pestaña Productos).
