# Cartography Engine — Contracts + Metrics (P4)

**Estado:** formalizado  
**Contracts:** `1.0`  
**Engine:** ≥ 1.12.59  
**Código:** `engine_contracts.py` · `render_metrics.py`

## Qué es P4

Formaliza lo que el engine **ya hace**, sin cambiar píxeles del PDF:

| Contrato | Contenido |
|----------|-----------|
| Symbol | types, keys, aliases (`fill`→`fill_color`), defaults |
| Label | keys, formats, styles, motor de colisión |
| Layout | papers, presets, keys de `LayoutSpec` |
| Metrics | fases `layers` / `labels` / `render` / `total` (ms) |

## API

```text
GET /api/cartography/contracts   (admin)
GET /api/cartography/metrics     (admin)
GET /api/cartography/health      → contracts_version, metrics resumen
```

## Schema cleanup

Claves ya usadas en plantillas oficiales pasan a known (warnings ↓):

- layout: `brand_height`, `title_height`, `footer_height`, …
- layer: `filter_exclude`
- template: `router`

## Paridad visual

No se tocaron `renderers`, `label_collision` heuristics ni `text_format` algorithms.
