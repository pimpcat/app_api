"""
Template Schema v1 (P0) — congelación del contrato JSON ya soportado por el Engine.

No inventa campos nuevos: documenta y valida lo que parse_layers / layouts / generate
ya consumen. Errores = rompe carga segura; warnings = claves desconocidas / extras.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from cartography_engine.layers import ALLOWED_ATTR_FILTER_COLUMNS, ALLOWED_LAYER_TABLES
from cartography_engine.layouts import PAPER_SIZES, PRESETS
from cartography_engine.product_registry import (
    NON_OFFICIAL_TEMPLATE_IDS,
    OFFICIAL_PRODUCTS,
    template_belongs_to_official,
)

SCHEMA_VERSION = "1.0"

# Top-level keys reconocidos en templates oficiales (extras → warning).
KNOWN_TEMPLATE_KEYS = frozenset(
    {
        "id",
        "product",
        "profile",
        "title",
        "footer",
        "description",
        "layout",
        "layers",
        "multipage",
        "detail_scale",
        "max_map_pages",
        "tile_overlap",
        "index_paper",
        "detail_label_sizes",
        "label_placement",
        "pad_ratio",
        "cover_title",
        "cover_subtitle",
        "page_footer",
        "page_title",
        "demo_scale",
        "router",
        "custom",
        "cloned_from",
    }
)

KNOWN_LAYOUT_KEYS = frozenset(
    {
        "preset",
        "paper",
        "orientation",
        "legend",
        "north",
        "scale_bar",
        "strip",
        "panel",
        "inset",
        "show_brand_header",
        "show_outer_frame",
        "margins",
        "map",
        "brand_height",
        "title_height",
        "footer_height",
        "chrome_gap",
        "margin",
        "width",
        "height",
        "unit",
        "size",
    }
)

KNOWN_LAYER_KEYS = frozenset(
    {
        "id",
        "label",
        "table",
        "geometry",
        "geom_kind",
        "geom_column",
        "filter",
        "filter_cve_mun",
        "filter_cve_loc",
        "filter_exclude",
        "clip_to_localidad",
        "clip_to_municipio",
        "clip_to",
        "limit",
        "simplify",
        "optional",
        "draw",
        "visible",
        "paint",
        "legend",
        "labels",
        "symbol",
        "exclude",
        "show_outside",
    }
)

KNOWN_LABEL_KEYS = frozenset(
    {
        "enabled",
        "field",
        "prefix_field",
        "prefix",
        "suffix_field",
        "suffix",
        "format",
        "color",
        "bold",
        "italic",
        "oblique",
        "font_style",
        "size",
        "limit",
        "exclude",
        "exclude_values",
        "style",
        "anchor",
        "along",
        "follow_line",
        "case",
        "text_case",
        "underline",
        "template",
        "rules",
        "rules_only",
    }
)

KNOWN_SYMBOL_KEYS = frozenset(
    {
        "type",
        "fill",
        "fill_color",
        "fill_opacity",
        "stroke",
        "stroke_color",
        "stroke_width",
        "width",
        "color",
        "dash",
        "hatch",
        "decoration",
        "line_decoration",
        "size",
        "marker",
    }
)

KNOWN_LABEL_FORMATS = frozenset(
    {"", "paren", "name_code", "nom_cve", "paren_suffix", "tipo_nom", "tiponom", "tipo+nom", "tipo_nomvial", "newline", "stack", "clave_nl", "clave_nombre", "nl"}
)
KNOWN_LABEL_STYLES = frozenset({"", "ageb_oval", "oval", "along", "follow", "line"})
KNOWN_SYMBOL_TYPES = frozenset(
    {
        "polygon",
        "multipolygon",
        "fill",
        "line",
        "linestring",
        "multilinestring",
        "point",
        "multipoint",
        "auto",
        "none",
        "hidden",
        "invisible",
    }
)


@dataclass
class SchemaIssue:
    level: str  # error | warning
    path: str
    message: str


@dataclass
class TemplateSchemaReport:
    template_id: str
    schema_version: str = SCHEMA_VERSION
    ok: bool = True
    issues: list[SchemaIssue] = field(default_factory=list)
    product_key: Optional[str] = None
    layer_count: int = 0

    def add(self, level: str, path: str, message: str) -> None:
        self.issues.append(SchemaIssue(level=level, path=path, message=message))
        if level == "error":
            self.ok = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "template_id": self.template_id,
            "schema_version": self.schema_version,
            "ok": self.ok,
            "product_key": self.product_key,
            "layer_count": self.layer_count,
            "errors": [i.message for i in self.issues if i.level == "error"],
            "warnings": [i.message for i in self.issues if i.level == "warning"],
            "issues": [
                {"level": i.level, "path": i.path, "message": i.message} for i in self.issues
            ],
        }


def _unknown_keys(obj: dict[str, Any], known: frozenset[str], path: str, report: TemplateSchemaReport) -> None:
    for key in obj.keys():
        if str(key) not in known:
            report.add("warning", f"{path}.{key}", f"Clave no documentada en Schema v{SCHEMA_VERSION}: {key}")


# Rangos alineados a layouts.parse_layout_spec / _clamp_float (P7a).
_LAYOUT_HEIGHT_RANGES: tuple[tuple[str, float, float], ...] = (
    ("brand_height", 0.0, 80.0),
    ("title_height", 0.0, 56.0),
    ("footer_height", 0.0, 48.0),
)
_STRIP_RATIO_LO = 0.08
_STRIP_RATIO_HI = 0.35


def _validate_layout_geometry(layout: dict[str, Any], report: TemplateSchemaReport) -> None:
    """Valida strip.ratio, compose de columnas (P7c) y alturas de marca."""
    strip = layout.get("strip")
    if strip is not None:
        if not isinstance(strip, dict):
            report.add("error", "$.layout.strip", "strip debe ser objeto")
        else:
            if "ratio" in strip and strip.get("ratio") is not None:
                try:
                    ratio = float(strip["ratio"])
                except (TypeError, ValueError):
                    report.add("error", "$.layout.strip.ratio", "ratio debe ser número")
                else:
                    if ratio < _STRIP_RATIO_LO or ratio > _STRIP_RATIO_HI:
                        report.add(
                            "error",
                            "$.layout.strip.ratio",
                            f"ratio fuera de rango {_STRIP_RATIO_LO}–{_STRIP_RATIO_HI}: {ratio}",
                        )
            _validate_strip_compose(strip, report)
            _validate_strip_symbology(strip, report)

    panel = layout.get("panel")
    if panel is not None:
        if not isinstance(panel, dict):
            report.add("error", "$.layout.panel", "panel debe ser objeto")
        else:
            _validate_panel_compose(panel, report)

    for key, lo, hi in _LAYOUT_HEIGHT_RANGES:
        if key not in layout or layout.get(key) is None:
            continue
        try:
            val = float(layout[key])
        except (TypeError, ValueError):
            report.add("error", f"$.layout.{key}", f"{key} debe ser número")
            continue
        if val < lo or val > hi:
            report.add(
                "error",
                f"$.layout.{key}",
                f"{key} fuera de rango {lo:g}–{hi:g}: {val}",
            )


_STRIP_COMPOSE_FLOATS: tuple[tuple[str, float, float], ...] = (
    ("logo_max_frac", 0.10, 0.45),
    ("logo_height_frac", 0.70, 1.0),
    ("gap_tabs", 0.0, 4.0),
)
_STRIP_COLUMN_KEYS = ("limites", "claves", "servicios", "indice", "advertencia")


def _validate_strip_compose(strip: dict[str, Any], report: TemplateSchemaReport) -> None:
    for key, lo, hi in _STRIP_COMPOSE_FLOATS:
        if key not in strip or strip.get(key) is None:
            continue
        try:
            val = float(strip[key])
        except (TypeError, ValueError):
            report.add("error", f"$.layout.strip.{key}", f"{key} debe ser número")
            continue
        if val < lo or val > hi:
            report.add(
                "error",
                f"$.layout.strip.{key}",
                f"{key} fuera de rango {lo:g}–{hi:g}: {val}",
            )

    cols = strip.get("columns")
    if cols is None:
        return
    if not isinstance(cols, dict):
        report.add("error", "$.layout.strip.columns", "columns debe ser objeto")
        return
    for key in cols.keys():
        if str(key) not in _STRIP_COLUMN_KEYS:
            report.add(
                "warning",
                f"$.layout.strip.columns.{key}",
                f"columna de tira no documentada: {key}",
            )
    for key in _STRIP_COLUMN_KEYS:
        if key not in cols or cols.get(key) is None:
            continue
        try:
            val = float(cols[key])
        except (TypeError, ValueError):
            report.add(
                "error",
                f"$.layout.strip.columns.{key}",
                f"{key} debe ser número",
            )
            continue
        if val <= 0 or val > 1.0:
            report.add(
                "error",
                f"$.layout.strip.columns.{key}",
                f"{key} debe estar en (0, 1]: {val}",
            )


def _validate_strip_symbology(strip: dict[str, Any], report: TemplateSchemaReport) -> None:
    raw = strip.get("simbologia")
    if raw is None:
        return
    base = "$.layout.strip.simbologia"
    if not isinstance(raw, dict):
        report.add("error", base, "simbologia debe ser objeto {title, rows}")
        return
    rows = raw.get("rows")
    if not isinstance(rows, list):
        report.add("error", f"{base}.rows", "rows debe ser lista")
        return
    from cartography_engine.pdf.strip_symbology import STRIP_MAX_ROWS, sanitize_strip_limits

    if len(rows) > STRIP_MAX_ROWS:
        report.add("warning", f"{base}.rows", f"máximo {STRIP_MAX_ROWS} filas; el resto se ignora")
    clean = sanitize_strip_limits(raw) or {"rows": []}
    dropped = min(STRIP_MAX_ROWS, len(rows)) - len(clean["rows"])
    if dropped > 0:
        report.add(
            "warning",
            base,
            f"{dropped} fila(s) con muestra inválida se ignoran (tipo line|cross|triangle, color #RRGGBB)",
        )


_PANEL_FLOAT_RANGES: tuple[tuple[str, float, float], ...] = (
    ("gap_max", 0.0, 120.0),
    ("bottom_lift_min", 0.0, 200.0),
    ("bottom_lift_pad_mult", 0.0, 10.0),
    ("index_h_frac", 0.05, 0.40),
    ("index_h_ratio_w", 0.40, 1.20),
    ("index_h_max", 40.0, 600.0),
    ("index_h_min", 20.0, 400.0),
    ("type_scale", 0.70, 1.40),
    ("warn_floor_pad", 0.0, 80.0),
)
_PANEL_BLOCK_KEYS = (
    "simbologia",
    "claves",
    "identificacion",
    "indice",
    "referencia",
)


def _validate_panel_symbology(panel: dict[str, Any], report: TemplateSchemaReport) -> None:
    raw = panel.get("simbologia")
    if raw is None:
        return
    base = "$.layout.panel.simbologia"
    if not isinstance(raw, list):
        report.add("error", base, "simbologia debe ser lista de secciones")
        return
    from cartography_engine.pdf.panel_symbology import (
        MAX_ROWS,
        MAX_SECTIONS,
        sanitize_panel_symbology,
    )

    if len(raw) > MAX_SECTIONS:
        report.add("warning", base, f"máximo {MAX_SECTIONS} secciones; el resto se ignora")
    clean = sanitize_panel_symbology(raw) or []
    for i, sec in enumerate(raw[:MAX_SECTIONS]):
        if not isinstance(sec, dict):
            report.add("warning", f"{base}[{i}]", "sección inválida (se ignora)")
            continue
        rows = sec.get("rows") if isinstance(sec.get("rows"), list) else []
        if len(rows) > MAX_ROWS:
            report.add("warning", f"{base}[{i}].rows", f"máximo {MAX_ROWS} filas por sección")
    kept_rows = sum(len(s["rows"]) for s in clean)
    raw_rows = sum(
        min(MAX_ROWS, len(s.get("rows") or []))
        for s in raw[:MAX_SECTIONS]
        if isinstance(s, dict) and isinstance(s.get("rows"), list)
    )
    if kept_rows < raw_rows:
        report.add(
            "warning",
            base,
            f"{raw_rows - kept_rows} fila(s) con muestra inválida se ignoran (tipo, color #RRGGBB o grosor)",
        )


def _validate_panel_compose(panel: dict[str, Any], report: TemplateSchemaReport) -> None:
    for key, lo, hi in _PANEL_FLOAT_RANGES:
        if key not in panel or panel.get(key) is None:
            continue
        try:
            val = float(panel[key])
        except (TypeError, ValueError):
            report.add("error", f"$.layout.panel.{key}", f"{key} debe ser número")
            continue
        if val < lo or val > hi:
            report.add(
                "error",
                f"$.layout.panel.{key}",
                f"{key} fuera de rango {lo:g}–{hi:g}: {val}",
            )
    _validate_panel_symbology(panel, report)
    blocks = panel.get("blocks")
    if blocks is None:
        return
    if not isinstance(blocks, dict):
        report.add("error", "$.layout.panel.blocks", "blocks debe ser objeto")
        return
    for key in blocks.keys():
        if str(key) not in _PANEL_BLOCK_KEYS:
            report.add(
                "warning",
                f"$.layout.panel.blocks.{key}",
                f"bloque de panel no documentado: {key}",
            )


def _validate_layout_inset(layout: dict[str, Any], report: TemplateSchemaReport) -> None:
    raw = layout.get("inset")
    if raw is None:
        return
    base = "$.layout.inset"
    if not isinstance(raw, dict):
        report.add("error", base, "inset debe ser objeto")
        return
    if "enabled" in raw and not isinstance(raw.get("enabled"), bool):
        report.add("error", f"{base}.enabled", "enabled debe ser true/false")
    for key in ("min_magnification", "max_magnification"):
        if key not in raw:
            continue
        try:
            val = float(raw[key])
        except (TypeError, ValueError):
            report.add("error", f"{base}.{key}", f"{key} debe ser número")
            continue
        if val < 1.2 or val > 12.0:
            report.add("warning", f"{base}.{key}", f"{key} fuera de 1.2–12 (se ajusta)")
    for key in raw.keys():
        if key not in ("enabled", "min_magnification", "max_magnification"):
            report.add("warning", f"{base}.{key}", f"clave no documentada: {key}")


def _validate_label_placement(data: dict[str, Any], report: TemplateSchemaReport) -> None:
    raw = data.get("label_placement")
    if raw is None:
        return
    base = "$.label_placement"
    if not isinstance(raw, dict):
        report.add("error", base, "label_placement debe ser objeto")
        return
    from cartography_engine.label_placement_v2 import LABEL_ENGINES

    engine = str(raw.get("engine") or "").strip().lower()
    if engine not in LABEL_ENGINES:
        report.add(
            "warning",
            f"{base}.engine",
            f"motor de etiquetas desconocido: {raw.get('engine')!r} (se usa v1)",
        )
    for key in raw.keys():
        if key != "engine":
            report.add("warning", f"{base}.{key}", f"clave no documentada: {key}")


def validate_template_v1(
    data: dict[str, Any],
    *,
    template_id: Optional[str] = None,
    strict_official: bool = False,
) -> TemplateSchemaReport:
    """
    Valida un dict de plantilla contra el contrato v1.

    strict_official=True: exige product oficial y tablas en allow-list (para freeze CI).
    """
    tid = str(template_id or data.get("id") or "").strip() or "(sin-id)"
    report = TemplateSchemaReport(template_id=tid)
    if not isinstance(data, dict):
        report.add("error", "$", "La plantilla debe ser un objeto JSON")
        return report

    _unknown_keys(data, KNOWN_TEMPLATE_KEYS, "$", report)
    _validate_label_placement(data, report)

    product = str(data.get("product") or tid).strip()
    report.product_key = product
    official = template_belongs_to_official(tid) or (
        product if product in OFFICIAL_PRODUCTS else None
    )
    if tid in NON_OFFICIAL_TEMPLATE_IDS:
        official = None
    if official:
        report.product_key = official
    elif strict_official and tid not in NON_OFFICIAL_TEMPLATE_IDS:
        report.add(
            "error",
            "$.product",
            f"Plantilla {tid} no está en el Product Registry oficial (P0)",
        )

    layout = data.get("layout")
    if layout is None:
        report.add("warning", "$.layout", "Sin bloque layout (se usarán defaults del engine)")
    elif not isinstance(layout, dict):
        report.add("error", "$.layout", "layout debe ser objeto")
    else:
        _unknown_keys(layout, KNOWN_LAYOUT_KEYS, "$.layout", report)
        preset = layout.get("preset")
        if preset is not None and str(preset) not in PRESETS:
            report.add("error", "$.layout.preset", f"preset desconocido: {preset}")
        paper = layout.get("paper")
        if paper is not None and str(paper) not in PAPER_SIZES:
            report.add("error", "$.layout.paper", f"paper desconocido: {paper}")
        if str(paper or "").strip().lower() == "custom":
            if layout.get("width") is None and not (
                isinstance(layout.get("size"), dict) and layout["size"].get("width") is not None
            ):
                report.add("error", "$.layout.width", "paper=custom requiere width")
            if layout.get("height") is None and not (
                isinstance(layout.get("size"), dict) and layout["size"].get("height") is not None
            ):
                report.add("error", "$.layout.height", "paper=custom requiere height")
            unit = str(
                layout.get("unit")
                or (layout.get("size") or {}).get("unit")
                or "cm"
            ).lower()
            if unit not in ("cm", "mm", "in", "pt", "px"):
                report.add("error", "$.layout.unit", f"unit inválida: {unit}")
        orient = layout.get("orientation")
        if orient is not None and str(orient) not in ("portrait", "landscape"):
            report.add("error", "$.layout.orientation", f"orientation inválida: {orient}")
        _validate_layout_geometry(layout, report)
        _validate_layout_inset(layout, report)

    layers = data.get("layers")
    if layers is None:
        report.add("error", "$.layers", "Falta layers (array)")
        return report
    if not isinstance(layers, list):
        report.add("error", "$.layers", "layers debe ser array")
        return report

    report.layer_count = len(layers)
    if not layers and tid not in NON_OFFICIAL_TEMPLATE_IDS:
        report.add("warning", "$.layers", "layers vacío")

    for idx, layer in enumerate(layers):
        path = f"$.layers[{idx}]"
        if not isinstance(layer, dict):
            report.add("error", path, "cada capa debe ser objeto")
            continue
        _unknown_keys(layer, KNOWN_LAYER_KEYS, path, report)
        lid = str(layer.get("id") or f"layer_{idx}").strip()
        table = str(layer.get("table") or "").strip()
        if not table:
            report.add("error", f"{path}.table", f"Capa {lid}: falta table")
        else:
            from cartography_engine.data_source_registry import is_table_allowed

            if not is_table_allowed(table):
                report.add(
                    "error", f"{path}.table", f"Capa {lid}: tabla no permitida: {table}"
                )

        filt = layer.get("filter")
        if filt is not None and not isinstance(filt, dict):
            report.add("error", f"{path}.filter", "filter debe ser objeto")
        elif isinstance(filt, dict):
            for col in filt.keys():
                c = str(col).strip().lower()
                if c in ("cve_mun", "cve_loc"):
                    continue
                if c not in ALLOWED_ATTR_FILTER_COLUMNS:
                    report.add(
                        "warning",
                        f"{path}.filter.{col}",
                        f"Columna de filtro no está en ALLOWED_ATTR_FILTER_COLUMNS: {col}",
                    )

        labels = layer.get("labels")
        if labels is not None:
            if not isinstance(labels, dict):
                report.add("error", f"{path}.labels", "labels debe ser objeto")
            else:
                _unknown_keys(labels, KNOWN_LABEL_KEYS, f"{path}.labels", report)
                fmt = str(labels.get("format") or "").strip().lower()
                if fmt and fmt not in KNOWN_LABEL_FORMATS:
                    report.add("warning", f"{path}.labels.format", f"format no documentado: {fmt}")
                style = str(labels.get("style") or "").strip().lower()
                if style and style not in KNOWN_LABEL_STYLES:
                    report.add("warning", f"{path}.labels.style", f"style no documentado: {style}")
                rules = labels.get("rules")
                if rules is not None and not isinstance(rules, list):
                    report.add("error", f"{path}.labels.rules", "rules debe ser lista")
                elif isinstance(rules, list):
                    for ri, rule in enumerate(rules):
                        rp = f"{path}.labels.rules[{ri}]"
                        if not isinstance(rule, dict) or not str(rule.get("field") or "").strip():
                            report.add("error", rp, "cada regla requiere field")
                            continue
                        op = str(rule.get("op") or "eq").strip().lower()
                        if op not in ("eq", "ne", "contains"):
                            report.add("warning", rp, f"op no soportado: {op} (se usa eq)")

        symbol = layer.get("symbol")
        if symbol is not None:
            if not isinstance(symbol, dict):
                report.add("error", f"{path}.symbol", "symbol debe ser objeto")
            else:
                _unknown_keys(symbol, KNOWN_SYMBOL_KEYS, f"{path}.symbol", report)
                st = str(symbol.get("type") or "").strip().lower()
                if st and st not in KNOWN_SYMBOL_TYPES:
                    report.add("warning", f"{path}.symbol.type", f"type no documentado: {st}")

    return report


def validate_all_templates_on_disk(*, strict_official: bool = True) -> list[TemplateSchemaReport]:
    from cartography_engine.templates_loader import list_template_ids, load_template

    reports: list[TemplateSchemaReport] = []
    for tid in list_template_ids():
        # Sin validate=True: evita doble pase y claves _schema_* en el informe
        data = load_template(tid, validate=False)
        strict = strict_official and tid not in NON_OFFICIAL_TEMPLATE_IDS
        reports.append(validate_template_v1(data, template_id=tid, strict_official=strict))
    return reports
