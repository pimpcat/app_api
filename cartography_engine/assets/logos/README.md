# Logos institucionales

Los archivos listados en `../branding.json` → clave `logos` deben vivir aquí.

Config actual del plugin:

| Archivo | Institución |
|---------|-------------|
| `seplader.png` | SEPLADER |
| `cesieg.png` | CESIEG Guerrero |

Para cambiar logos o la línea de marca, edita `assets/branding.json` (o apunta
`CARTOGRAPHY_BRANDING_FILE` a otro JSON). No hardcodees nombres en el código.

Preferible: PNG con fondo transparente. Versiones con fondo negro se ven como
bloque oscuro sobre la tira/franja clara del PDF.

## Tratamiento al generar PDF (`logo_processing.py`, Engine ≥ 1.12.76)

El archivo original **no se modifica**. Al dibujar:

| Producto | Logo | Tratamiento |
|----------|------|-------------|
| Tira de localidad | principal | negro casi puro → transparente + recorte |
| Croquis / condensado | principal | negro, blanco casi puros y alfa bajo → transparente + recorte |
| Encabezado de hojas / portada | todos los «en uso» | ninguno (archivo tal cual) |

* **Logo principal**: `primary_logo` en `branding.json` (Studio → «Principal»);
  si no hay, el que tenga «cesieg» en el nombre o el primero en uso.
* **`logo_bg_mode`**: `umbral` (default, comportamiento histórico: en toda la
  imagen) o `bordes` (solo el fondo conectado al borde; no abre huecos en letras
  negras ni zonas blancas internas).
* La caché del tratamiento se invalida por fecha/tamaño del archivo: un logo
  sobrescrito se usa en el siguiente PDF sin reiniciar.
* Studio → Logo(s): semáforo por logo y «Revisar» con vista previa original /
  tira / croquis en ambos modos.
