"""Guía de carga de capas tras sembrar kit GRO (Visor Studio + Data Refresh)."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Optional, Sequence

from amigo.package_templates import DOMAIN_WRITERS
from amigo.package_writer import packages_root
from data_refresh.names import BLOCKED_REFRESH_TARGETS
from visor_seed import MARCO_TABLES, infer_origin, table_name_of

logger = logging.getLogger("amigo.kit_upload_guide")

GUIDE_FILENAME = "guia_carga_capas_kit_gro.xlsx"

GEOM_LABELS: dict[str, str] = {
    "point": "Punto",
    "line": "Línea",
    "polygon": "Polígono",
}

SHEET_ROWS = (
    ("grupo", "Grupo"),
    ("capa", "Capa (nombre en visor)"),
    ("layer_id", "ID capa"),
    ("geometria", "Geometría del shape"),
    ("tabla", "Nombre de tabla (Visor Studio)"),
    ("primera_carga", "Primera carga"),
    ("actualizaciones", "Actualizaciones"),
    ("notas", "Notas"),
)


def guide_path_for_package(connection_key: str) -> Path:
    return packages_root() / connection_key / GUIDE_FILENAME


def _visor_catalog_path(connection_key: str) -> Path:
    rel_path, _ = DOMAIN_WRITERS["visor"]
    return packages_root() / connection_key / rel_path


def load_instance_visor_catalog(connection_key: str) -> dict[str, Any]:
    path = _visor_catalog_path(connection_key)
    if not path.is_file():
        raise FileNotFoundError(f"Catálogo visor no encontrado: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Catálogo visor inválido")
    return data


def _geometry_label(raw: Any) -> str:
    key = str(raw or "").strip().lower()
    return GEOM_LABELS.get(key, key.capitalize() if key else "—")


def _shapefile_hint(geometry: str) -> str:
    g = str(geometry or "").strip().lower()
    if g == "point":
        return "Shapefile de puntos (.shp)"
    if g == "line":
        return "Shapefile de líneas (.shp)"
    if g == "polygon":
        return "Shapefile de polígonos (.shp)"
    return "Shapefile (.shp) o ZIP"


def _first_load_note(*, origin: str, table: str) -> str:
    if origin == "marco" or table in MARCO_TABLES:
        return "No aplica — marco territorial (CORE)"
    return "Visor Studio (+) → subir SHP/ZIP"


def _refresh_note(table: str) -> str:
    if not table:
        return "—"
    if table in BLOCKED_REFRESH_TARGETS or table in MARCO_TABLES:
        return "No — tabla protegida / marco CORE"
    return "Data Refresh → Capas espaciales (cuando la tabla exista)"


def _layer_notes(
    layer_id: str,
    entry: dict[str, Any],
    *,
    table: str,
    table_use_count: dict[str, int],
) -> str:
    notes: list[str] = []
    data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
    filt = data.get("filter")
    if table and table_use_count.get(table, 0) > 1:
        if filt:
            notes.append(
                "Comparte tabla con otras capas; el visor aplica filtro del catálogo"
            )
        else:
            notes.append("Varias capas usan la misma tabla física")
    if filt and table_use_count.get(table, 0) <= 1:
        notes.append("Capa con filtro en catálogo")
    gid_table = str(data.get("gid_table") or "").strip()
    if gid_table and gid_table != table:
        notes.append(f"Tabla auxiliar gid: {gid_table}")
    origin = infer_origin(layer_id, entry)
    if origin == "seed":
        notes.append("Kit base GRO")
    if not notes:
        return ""
    return " · ".join(notes)


def collect_visor_upload_guide_rows(
    catalog: dict[str, Any],
    *,
    cve_ent: str,
    instancia_clave: str,
) -> list[dict[str, str]]:
    """Filas ordenadas por grupos del catálogo visor."""
    layers: dict[str, Any] = catalog.get("layers") if isinstance(catalog.get("layers"), dict) else {}
    groups: Sequence[dict[str, Any]] = catalog.get("groups") or []

    table_use_count: dict[str, int] = {}
    for entry in layers.values():
        if not isinstance(entry, dict):
            continue
        tbl = table_name_of(entry)
        if tbl:
            table_use_count[tbl] = table_use_count.get(tbl, 0) + 1

    rows: list[dict[str, str]] = []
    seen: set[str] = set()

    def append_row(layer_id: str, group_label: str) -> None:
        lid = str(layer_id or "").strip()
        if not lid or lid in seen:
            return
        entry = layers.get(lid)
        if not isinstance(entry, dict):
            return
        seen.add(lid)
        table = table_name_of(entry)
        geometry = str(entry.get("geometry") or "").strip().lower()
        origin = infer_origin(lid, entry)
        geom_label = _geometry_label(geometry)
        rows.append(
            {
                "grupo": group_label or "—",
                "capa": str(entry.get("label") or lid),
                "layer_id": lid,
                "geometria": f"{geom_label} — {_shapefile_hint(geometry)}",
                "tabla": table or "—",
                "primera_carga": _first_load_note(origin=origin, table=table),
                "actualizaciones": _refresh_note(table),
                "notas": _layer_notes(
                    lid, entry, table=table, table_use_count=table_use_count
                ),
            }
        )

    for group in groups:
        if not isinstance(group, dict):
            continue
        g_label = str(group.get("label") or group.get("id") or "")
        for layer_id in group.get("layers") or []:
            append_row(str(layer_id), g_label)

    for layer_id in sorted(layers.keys()):
        append_row(str(layer_id), "Sin grupo")

    if not rows:
        raise ValueError("SIN_CAPAS: el catálogo visor no tiene capas definidas")

    _ = cve_ent, instancia_clave  # reservado para futuras notas por entidad
    return rows


def build_visor_upload_guide_xlsx(
    ident: dict[str, str],
    *,
    catalog: Optional[dict[str, Any]] = None,
) -> tuple[str, bytes]:
    """Genera Excel con lista de capas y nombres de tabla para carga."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise ValueError("XLSX_NO_DISPONIBLE: openpyxl no está instalado") from exc

    connection_key = ident["connection_key"]
    cve_ent = str(ident["cve_ent"]).zfill(2)[-2:]
    clave = str(
        ident.get("instancia_clave") or ident.get("clave") or connection_key
    ).strip()

    if catalog is None:
        catalog = load_instance_visor_catalog(connection_key)

    rows = collect_visor_upload_guide_rows(
        catalog, cve_ent=cve_ent, instancia_clave=clave
    )

    unique_tables = sorted({r["tabla"] for r in rows if r["tabla"] and r["tabla"] != "—"})
    denue_tables = [t for t in unique_tables if "denue" in t]

    wb = Workbook()
    ws = wb.active
    ws.title = "Capas kit base"

    header_fill = PatternFill("solid", fgColor="1F4E79")
    header_font = Font(color="FFFFFF", bold=True)
    headers = [label for _, label in SHEET_ROWS]
    for col_i, title in enumerate(headers, start=1):
        cell = ws.cell(1, col_i, title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    keys = [key for key, _ in SHEET_ROWS]
    for row_i, row in enumerate(rows, start=2):
        for col_i, key in enumerate(keys, start=1):
            cell = ws.cell(row_i, col_i, row.get(key) or "")
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    widths = (22, 28, 18, 26, 22, 28, 32, 40)
    for col_i, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col_i)].width = width
    ws.freeze_panes = "A2"

    instr = wb.create_sheet("Instrucciones")
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"Guía de carga — Kit base GRO · instancia {clave} (entidad {cve_ent})",
        f"Generado: {generated}",
        "",
        "Qué es este documento",
        "Lista las capas declaradas en el catálogo del visor tras sembrar el kit base.",
        "No incluye geometrías: solo nombres, tipo de shape y tabla PostGIS esperada.",
        "",
        "Pasos recomendados (primera vez)",
        "1. Visor geográfico → Visor Studio (+).",
        "2. Suba su shapefile (.shp) o ZIP con el mismo tipo de geometría indicado.",
        f"3. En «Nombre de tabla», escriba exactamente la columna «Nombre de tabla (Visor Studio)».",
        "4. Use reproyección / sistema de coordenadas acordes a su proyecto (consulte a SIG si aplica).",
        "5. Repita por cada tabla distinta de la hoja «Capas kit base».",
        "6. Cuando la tabla exista en la base de datos, podrá actualizarla en",
        "   Actualización de datos → Capas espaciales (Data Refresh).",
        "",
        "Resumen",
        f"  · Capas en catálogo: {len(rows)}",
        f"  · Tablas distintas a cargar: {len(unique_tables)}",
        "",
    ]
    if denue_tables:
        lines.extend(
            [
                "Nota DENUE",
                "Varias capas DENUE comparten una sola tabla (p. ej. c_denue).",
                "Suba un shapefile completo a esa tabla; el visor separa capas con filtros del catálogo.",
                "No cree una tabla por cada capa DENUE.",
                "",
            ]
        )
    lines.extend(
        [
            "Marco territorial",
            "Las filas marcadas como marco CORE (c_ent, c_mun, etc.) no requieren carga manual.",
            "",
            "Soporte",
            "Si una capa no aparece en el mapa tras cargar, verifique que el nombre de tabla coincida",
            "y que el tipo de geometría del shape sea el indicado.",
        ]
    )
    for i, line in enumerate(lines, start=1):
        instr.cell(i, 1, line)
    instr.column_dimensions["A"].width = 96

    out = BytesIO()
    wb.save(out)
    download_name = f"guia_carga_capas_{clave.lower()}_{cve_ent}.xlsx"
    return download_name, out.getvalue()


def persist_visor_upload_guide(
    ident: dict[str, str],
    *,
    catalog: Optional[dict[str, Any]] = None,
) -> Optional[Path]:
    """Guarda la guía en el paquete P4 de la instancia."""
    try:
        _, blob = build_visor_upload_guide_xlsx(ident, catalog=catalog)
    except Exception as exc:
        logger.warning("No se pudo generar guía de carga: %s", exc)
        return None
    dest = guide_path_for_package(ident["connection_key"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(blob)
    return dest


def upload_guide_status(ident: dict[str, str]) -> dict[str, Any]:
    path = guide_path_for_package(ident["connection_key"])
    visor_path = _visor_catalog_path(ident["connection_key"])
    visor_has_layers = False
    if visor_path.is_file():
        try:
            data = json.loads(visor_path.read_text(encoding="utf-8"))
            visor_has_layers = bool(data.get("layers"))
        except Exception:
            visor_has_layers = False
    return {
        "available": path.is_file(),
        "filename": GUIDE_FILENAME,
        "generated_at": (
            datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
            if path.is_file()
            else None
        ),
        "can_generate": visor_has_layers,
    }
