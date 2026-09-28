"""P10 — Diff legible entre dos plantillas (draft / active / versión).

Solo lectura: no toca draft ni active. Agrupa por secciones del Studio y compara
capas por ``id`` (añadidas, quitadas, reordenadas, modificadas).
"""

from __future__ import annotations

import json
from typing import Any

_MAX_SHOW = 180

_MULTIPAGE_KEYS = frozenset(
    {"multipage", "detail_scale", "max_map_pages", "tile_overlap", "index_paper", "detail_label_sizes"}
)
_META_KEYS = frozenset({"title", "footer", "description", "page_title", "page_footer", "cover_title", "cover_subtitle"})
_IGNORED_ROOT = frozenset({"id", "layers", "_schema_version", "_schema_ok", "_schema_warnings", "_product_key"})

_LABELS: dict[str, str] = {
    "title": "Título",
    "footer": "Pie",
    "description": "Descripción",
    "page_title": "Título de hoja",
    "page_footer": "Pie de hoja",
    "cover_title": "Título de portada",
    "cover_subtitle": "Subtítulo de portada",
    "layout.preset": "Preset",
    "layout.paper": "Papel",
    "layout.orientation": "Orientación",
    "layout.width": "Ancho",
    "layout.height": "Alto",
    "layout.unit": "Unidad",
    "layout.margin": "Margen",
    "layout.legend.enabled": "Leyenda",
    "layout.legend.width": "Ancho de leyenda",
    "layout.north.enabled": "Norte",
    "layout.scale_bar.enabled": "Barra de escala",
    "layout.show_brand_header": "Cabecera de marca",
    "layout.show_outer_frame": "Marco exterior",
    "layout.strip.enabled": "Tira informativa",
    "layout.strip.ratio": "Altura de tira",
    "layout.brand_height": "Alto de cabecera",
    "layout.title_height": "Alto de título",
    "layout.footer_height": "Alto de pie",
    "multipage": "Multipágina por defecto",
    "detail_scale": "Escala de cartas (1:N)",
    "max_map_pages": "Máximo de cartas",
    "tile_overlap": "Traslape entre cartas",
    "index_paper": "Papel de hoja índice",
    "detail_label_sizes.manzana": "Letra manzana (cartas)",
    "detail_label_sizes.ageb": "Letra AGEB (cartas)",
    "detail_label_sizes.vialidad": "Letra vialidad (cartas)",
    "pad_ratio": "Margen alrededor del territorio",
    "label_placement.engine": "Motor de etiquetas",
    "layout.inset.enabled": "Recuadro de ampliación",
    "layout.inset.min_magnification": "Ampliación mínima del recuadro",
    "layout.inset.max_magnification": "Ampliación máxima del recuadro",
}

_LAYER_LABELS: dict[str, str] = {
    "label": "Nombre en leyenda",
    "table": "Fuente de datos",
    "geometry": "Dibujo",
    "legend": "En leyenda",
    "optional": "Opcional",
    "draw": "Dibujar",
    "visible": "Visible",
    "show_outside": "Mostrar fuera del territorio",
    "limit": "Límite de elementos",
    "simplify": "Simplificación",
    "symbol.fill": "Relleno",
    "symbol.fill_opacity": "Opacidad de relleno",
    "symbol.opacity": "Opacidad",
    "symbol.stroke": "Trazo",
    "symbol.stroke_width": "Ancho de trazo",
    "symbol.width": "Ancho",
    "symbol.dash": "Patrón de guiones",
    "symbol.size": "Tamaño de símbolo",
    "labels.enabled": "Etiquetas activas",
    "labels.field": "Campo de etiqueta",
    "labels.size": "Tamaño de etiqueta",
    "labels.color": "Color de etiqueta",
    "labels.limit": "Límite de etiquetas",
    "labels.bold": "Negrita",
    "labels.italic": "Cursiva",
    "labels.underline": "Subrayado",
    "labels.template": "Plantilla de etiqueta",
    "labels.rules": "Reglas de etiqueta",
    "labels.rules_only": "Solo lo que cumpla una regla",
}


def _show(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "sí" if value else "no"
    if isinstance(value, (int, float, str)):
        text = str(value)
    else:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return text if len(text) <= _MAX_SHOW else text[: _MAX_SHOW - 1] + "…"


def _flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    """Dicts → rutas con punto; listas y escalares son hojas."""
    out: dict[str, Any] = {}
    if isinstance(obj, dict) and obj:
        for key, val in obj.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(val, dict) and val:
                out.update(_flatten(val, path))
            else:
                out[path] = val
    elif prefix:
        out[prefix] = obj
    return out


def _compare_flat(
    before: dict[str, Any], after: dict[str, Any], labels: dict[str, str]
) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    for path in sorted(set(before) | set(after)):
        b = before.get(path)
        a = after.get(path)
        if path in before and path in after and b == a:
            continue
        if path not in before:
            kind = "added"
        elif path not in after:
            kind = "removed"
        else:
            kind = "changed"
        changes.append(
            {
                "path": path,
                "label": labels.get(path, path),
                "kind": kind,
                "before": _show(b) if path in before else "—",
                "after": _show(a) if path in after else "—",
            }
        )
    return changes


def _layer_key(layer: Any, idx: int) -> str:
    if isinstance(layer, dict):
        lid = str(layer.get("id") or "").strip()
        if lid:
            return lid
    return f"#{idx}"


def _layer_name(layer: Any, key: str) -> str:
    if isinstance(layer, dict):
        return str(layer.get("label") or key)
    return key


def _diff_layers(old_layers: Any, new_layers: Any) -> dict[str, list[dict[str, Any]]]:
    old_list = old_layers if isinstance(old_layers, list) else []
    new_list = new_layers if isinstance(new_layers, list) else []
    old_map = {_layer_key(L, i): (i, L) for i, L in enumerate(old_list)}
    new_map = {_layer_key(L, i): (i, L) for i, L in enumerate(new_list)}

    added = [
        {"id": k, "label": _layer_name(L, k), "index": i + 1}
        for k, (i, L) in new_map.items()
        if k not in old_map
    ]
    removed = [
        {"id": k, "label": _layer_name(L, k), "index": i + 1}
        for k, (i, L) in old_map.items()
        if k not in new_map
    ]

    common_old = [k for k in old_map if k in new_map]
    common_new = sorted(common_old, key=lambda k: new_map[k][0])
    moved = []
    for pos_old, key in enumerate(common_old):
        pos_new = common_new.index(key)
        if pos_old != pos_new:
            moved.append(
                {
                    "id": key,
                    "label": _layer_name(new_map[key][1], key),
                    "from": old_map[key][0] + 1,
                    "to": new_map[key][0] + 1,
                }
            )

    changed = []
    for key in common_new:
        old_layer = old_map[key][1] if isinstance(old_map[key][1], dict) else {}
        new_layer = new_map[key][1] if isinstance(new_map[key][1], dict) else {}
        old_flat = _flatten({k: v for k, v in old_layer.items() if k != "id"})
        new_flat = _flatten({k: v for k, v in new_layer.items() if k != "id"})
        items = _compare_flat(old_flat, new_flat, _LAYER_LABELS)
        if items:
            changed.append({"id": key, "label": _layer_name(new_layer, key), "changes": items})

    return {"added": added, "removed": removed, "moved": moved, "changed": changed}


def diff_templates(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Diff legible ``before`` → ``after`` (p. ej. active → draft)."""
    b = before if isinstance(before, dict) else {}
    a = after if isinstance(after, dict) else {}

    buckets: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
        "meta": ({}, {}),
        "layout": ({}, {}),
        "multipage": ({}, {}),
        "other": ({}, {}),
    }

    def _bucket(key: str) -> str:
        if key in _META_KEYS:
            return "meta"
        if key == "layout":
            return "layout"
        if key in _MULTIPAGE_KEYS:
            return "multipage"
        return "other"

    for side, src in ((0, b), (1, a)):
        for key, val in src.items():
            if key in _IGNORED_ROOT:
                continue
            target = buckets[_bucket(key)][side]
            if isinstance(val, dict) and val:
                target.update(_flatten(val, key))
            else:
                target[key] = val

    titles = {
        "meta": "Metadatos",
        "layout": "Layout · papel",
        "multipage": "Cartas de detalle",
        "other": "Otros",
    }
    sections = []
    for key in ("meta", "layout", "multipage", "other"):
        items = _compare_flat(buckets[key][0], buckets[key][1], _LABELS)
        if items:
            sections.append({"key": key, "title": titles[key], "changes": items})

    layers = _diff_layers(b.get("layers"), a.get("layers"))
    total = sum(len(s["changes"]) for s in sections) + sum(
        len(layers[k]) for k in ("added", "removed", "moved")
    ) + sum(len(c["changes"]) for c in layers["changed"])
    return {
        "ok": True,
        "total": total,
        "identical": total == 0,
        "sections": sections,
        "layers": layers,
    }
