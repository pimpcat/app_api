# Cartography Engine — Data Source Registry + Managed sources (P5+)

**Estado:** activo  
**Registry:** `1.1`  
**Engine:** ≥ 1.12.63  
**Código:** `data_source_registry.py` · `managed_datasources.py` · `instance_overrides.py`

## Allow-list efectivo

1. **Builtins (código)** — `layers.ALLOWED_LAYER_TABLES`  
2. **Managed (archivo)** — `store/datasources_managed.json` → tablas nuevas registradas en Studio  
3. **Soft-delete builtins** — `disabled_builtins` (p.ej. desactivar carreteras sin borrar código)  
4. **Overrides por instancia** — `disabled_sources` / `table_aliases` por `cve_ent`

Hard-gate de seguridad: nombre seguro + schema registrable (`aux`, `marco`, `mgn`, `info50k`, `public`, `custom`).  
No se acepta SQL arbitrario ni tablas fuera de esos schemas.

## Flujo típico (shape nueva)

1. Cargar shape/tabla a PostGIS cartography → p.ej. `aux.ayuntamientos`  
2. Studio → **Fuentes** → Registrar `aux.ayuntamientos` (opcional: verificar en BD)  
3. **Productos / Custom** → en la capa, elegir esa tabla en el selector  
4. Draft → preview → publish  

Para dejar de usar una builtin (p.ej. carreteras): **Desactivar** en Fuentes (soft). Se puede reactivar.

## API (admin)

```text
GET    /api/cartography/datasources/discover  # combos schema+tabla desde PostGIS
POST   /api/cartography/datasources          # registrar / restaurar builtin
PUT    /api/cartography/datasources/{id}     # enabled / label
DELETE /api/cartography/datasources/{id}     # borrar managed | soft-off builtin

GET/PUT/DELETE /api/cartography/instance-overrides[/{cve_ent}]
```

Archivos:

- `store/datasources_managed.json` (o `CARTOGRAPHY_MANAGED_DATASOURCES_FILE`)
- `store/instance_overrides.json`

## Studio

1. **Carpeta** (esquema) + **Capa** (tabla) — combos desde BD cartography  
2. Nombre amigable y tipo de dibujo se sugieren solos; identificador interno automático  
3. Botón **Usar esta capa** → queda en el catálogo de Productos / Custom  
4. Catálogo con nombres legibles; «Dejar de usar» / «Quitar»  
5. Overrides por entidad van en *Opciones avanzadas*

