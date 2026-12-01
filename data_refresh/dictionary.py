"""Diccionario de datos de una capa espacial destino (Data Refresh, solo lectura)."""

from __future__ import annotations

from datetime import date
from io import BytesIO
from typing import Any, Dict, Iterable, List, Optional, Tuple

from data_refresh.names import assert_table_name
from database import get_geo_db
from tables import GEO_SCHEMA

FILL_HEADER = "1F4E79"
FILL_USED = "FEF3C7"
FILL_AUTO = "E2E8F0"

SHP_MAX_FIELD_NAME = 10
AUTO_COLUMNS = {"gid": "Lo genera la importación (FID); no es necesario en el SHP."}
KEY_CANDIDATES = ("gid", "cve_mun", "cvegeo", "id")
_SAMPLE_ROWS = 200
_SAMPLE_MAX_CHARS = 60


def _add(usage: Dict[str, List[str]], column: Any, use: str) -> None:
    col = str(column or "").strip().lower()
    if not col:
        return
    bucket = usage.setdefault(col, [])
    if use not in bucket:
        bucket.append(use)


def _field_column(item: Any) -> Optional[str]:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        return item.get("column") or item.get("field") or item.get("columna") or item.get("name")
    return None


def catalog_usage_for_table(
    table: str, layers: Iterable[Tuple[str, Dict[str, Any]]]
) -> Tuple[List[Dict[str, str]], Dict[str, List[str]]]:
    """Capas del visor que leen ``table`` y, por columna, para qué las usan."""
    target = table.lower()
    found: List[Dict[str, str]] = []
    usage: Dict[str, List[str]] = {}
    for layer_id, entry in layers:
        if not isinstance(entry, dict):
            continue
        data = entry.get("data") or {}
        if str(data.get("table") or "").strip().lower() != target:
            continue
        label = str(entry.get("label") or layer_id)
        found.append({"id": str(layer_id), "label": label})
        tag = f" [{label}]"

        if data.get("mun_filter") is not False:
            _add(usage, "cve_mun", "Filtro municipal" + tag)
        filt = data.get("filter") or {}
        if isinstance(filt, dict) and filt.get("field"):
            _add(usage, filt["field"], "Filtro de catálogo" + tag)

        style = entry.get("style") or {}
        if isinstance(style, dict) and style.get("field"):
            _add(usage, style["field"], "Estilo por atributo" + tag)

        search = entry.get("search") or {}
        if isinstance(search, dict) and search.get("enabled"):
            _add(usage, search.get("id_column"), "Buscador (id)" + tag)
            _add(usage, search.get("name_column"), "Buscador (texto)" + tag)
            for col in search.get("search_columns") or []:
                _add(usage, col, "Buscador (texto)" + tag)

        labels = entry.get("labels") or {}
        if isinstance(labels, dict) and labels:
            try:
                from visor_catalog_validate import collect_label_field_columns

                for col in collect_label_field_columns(labels):
                    _add(usage, col, "Etiquetas" + tag)
            except Exception:
                _add(usage, labels.get("field"), "Etiquetas" + tag)

        identify = entry.get("identify") or {}
        if isinstance(identify, dict):
            for item in identify.get("fields") or []:
                _add(usage, _field_column(item), "Identificar (popup)" + tag)

        hover = entry.get("hover") or {}
        if isinstance(hover, dict):
            for item in hover.get("fields") or []:
                _add(usage, _field_column(item), "Hover" + tag)

        spatial = entry.get("spatial_analysis") or {}
        if isinstance(spatial, dict):
            for sec in spatial.get("sections") or []:
                if isinstance(sec, dict):
                    for item in sec.get("campos") or []:
                        _add(usage, _field_column(item), "Análisis espacial" + tag)
            for item in spatial.get("detail_columns") or []:
                _add(usage, _field_column(item), "Análisis espacial (detalle)" + tag)

        for col in data.get("export_columns") or []:
            _add(usage, col, "Exportación" + tag)

        if target == "c_denue":
            _add(usage, "codigo_act", "Filtro DENUE por actividad" + tag)
    return found, usage


def shp_type_hint(data_type: str, char_len: Optional[int], num_prec: Optional[int], num_scale: Optional[int]) -> str:
    """Tipo DBF equivalente que debería traer el campo en el SHP."""
    t = (data_type or "").lower()
    if t in ("character varying", "character", "text"):
        return f"Texto (C, ancho {char_len})" if char_len else "Texto (C)"
    if t in ("smallint", "integer", "bigint"):
        return "Número entero (N)"
    if t == "numeric":
        if num_prec and num_scale:
            return f"Número decimal (N {num_prec},{num_scale})"
        if num_prec and num_scale == 0:
            return f"Número entero (N {num_prec})"
        return "Número decimal (N)"
    if t in ("double precision", "real"):
        return "Número decimal (N/F)"
    if t == "date":
        return "Fecha (D)"
    if t == "boolean":
        return "Lógico (L)"
    if t.startswith("timestamp"):
        return "Fecha (D) o Texto (C)"
    return "Texto (C)"


def column_warnings(name: str, data_type: str, sample: Any) -> List[str]:
    out: List[str] = []
    if len(name) > SHP_MAX_FIELD_NAME and name not in AUTO_COLUMNS:
        out.append(
            f"Nombre de {len(name)} caracteres: un SHP solo admite {SHP_MAX_FIELD_NAME}, "
            "así que llegará recortado y el visor no lo encontrará."
        )
    t = (data_type or "").lower()
    if t in ("character varying", "character", "text"):
        s = str(sample or "")
        if len(s) > 1 and s.isdigit() and s.startswith("0"):
            out.append("Texto con ceros a la izquierda: en el SHP debe ser Texto, no número.")
    return out


def _sample_text(value: Any) -> str:
    if value is None:
        return ""
    s = value.isoformat() if isinstance(value, date) else str(value)
    s = s.replace("\r", " ").replace("\n", " ")
    return s if len(s) <= _SAMPLE_MAX_CHARS else s[: _SAMPLE_MAX_CHARS - 1] + "…"


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _target_info(table: str) -> Dict[str, Any]:
    from data_refresh.service import list_targets

    for t in list_targets():
        if t["table"] == table:
            return t
    raise ValueError(f"TARGET_NOT_FOUND:{table}")


def _read_columns(table: str) -> List[Dict[str, Any]]:
    with get_geo_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name, data_type, udt_name, is_nullable,
                       character_maximum_length, numeric_precision, numeric_scale
                  FROM information_schema.columns
                 WHERE table_schema = %s AND table_name = %s
                 ORDER BY ordinal_position
                """,
                (GEO_SCHEMA, table),
            )
            return list(cur.fetchall())


def _read_samples(table: str, columns: List[str]) -> Dict[str, Any]:
    if not columns:
        return {}
    cols_sql = ", ".join(_quote_ident(c) for c in columns)
    samples: Dict[str, Any] = {}
    try:
        with get_geo_db() as conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL statement_timeout = '15s'")
                cur.execute(
                    f"SELECT {cols_sql} FROM {_quote_ident(GEO_SCHEMA)}.{_quote_ident(table)} LIMIT {_SAMPLE_ROWS}"
                )
                rows = cur.fetchall()
            conn.commit()
    except Exception:
        return {}
    for col in columns:
        for row in rows:
            val = row.get(col)
            if val is not None and str(val).strip() != "":
                samples[col] = val
                break
    return samples


def _martin_view_columns(table: str) -> Dict[str, List[str]]:
    """Columna → vistas de publicación (Martin) que la leen, vía pg_depend."""
    try:
        from amigo.martin.publication_view_builder import PUBLICATION_SCHEMA

        with get_geo_db() as conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL statement_timeout = '15s'")
                cur.execute(
                    """
                    SELECT DISTINCT v.relname AS view_name, a.attname AS column_name
                      FROM pg_depend d
                      JOIN pg_rewrite r ON r.oid = d.objid
                      JOIN pg_class v ON v.oid = r.ev_class
                      JOIN pg_namespace vn ON vn.oid = v.relnamespace
                      JOIN pg_class t ON t.oid = d.refobjid
                      JOIN pg_namespace tn ON tn.oid = t.relnamespace
                      JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = d.refobjsubid
                     WHERE d.classid = 'pg_rewrite'::regclass
                       AND d.refclassid = 'pg_class'::regclass
                       AND d.refobjsubid > 0
                       AND v.oid <> t.oid
                       AND tn.nspname = %s AND t.relname = %s
                       AND vn.nspname = %s
                     ORDER BY 1, 2
                    """,
                    (GEO_SCHEMA, table, PUBLICATION_SCHEMA),
                )
                rows = cur.fetchall()
            conn.commit()
    except Exception:
        return {}
    out: Dict[str, List[str]] = {}
    for r in rows:
        bucket = out.setdefault(str(r["column_name"]).lower(), [])
        view = str(r["view_name"])
        if view not in bucket:
            bucket.append(view)
    return out


def build_target_dictionary(table: str) -> Dict[str, Any]:
    name = assert_table_name(table)
    info = _target_info(name)

    raw_cols = _read_columns(name)
    attr_cols = [
        r for r in raw_cols
        if r["udt_name"] not in ("geometry", "geography")
        and (r["column_name"] or "").lower() not in ("the_geom", "geom", "wkb_geometry")
    ]
    samples = _read_samples(name, [r["column_name"] for r in attr_cols])

    try:
        from visor_catalog_loader import load_visor_catalog_raw

        layers_raw = (load_visor_catalog_raw().get("layers") or {}).items()
    except Exception:
        layers_raw = []
    layers, usage = catalog_usage_for_table(name, layers_raw)
    martin = _martin_view_columns(name)

    col_names = {str(r["column_name"]).lower() for r in attr_cols}
    key = next((k for k in KEY_CANDIDATES if k in col_names), None)

    columns: List[Dict[str, Any]] = []
    for r in attr_cols:
        col = str(r["column_name"])
        low = col.lower()
        sample = samples.get(col)
        columns.append(
            {
                "name": col,
                "type": r["data_type"],
                "udt": r["udt_name"],
                "length": r.get("character_maximum_length"),
                "precision": r.get("numeric_precision"),
                "scale": r.get("numeric_scale"),
                "nullable": r.get("is_nullable") == "YES",
                "shp_type": shp_type_hint(
                    r["data_type"],
                    r.get("character_maximum_length"),
                    r.get("numeric_precision"),
                    r.get("numeric_scale"),
                ),
                "sample": _sample_text(sample),
                "uses": usage.get(low, []),
                "martin_views": martin.get(low, []),
                "is_key": low == key,
                "auto": AUTO_COLUMNS.get(low),
                "warnings": column_warnings(low, r["data_type"], sample),
            }
        )

    unknown_uses = sorted(c for c in usage if c not in col_names and c != "the_geom")
    return {
        "ok": True,
        "table": name,
        "schema": GEO_SCHEMA,
        "geometry": info.get("geometry"),
        "srid": info.get("srid"),
        "feature_count": info.get("feature_count"),
        "feature_count_estimated": True,
        "key": key,
        "layers": layers,
        "columns": columns,
        "catalog_columns_missing": unknown_uses,
        "martin_views": sorted({v for views in martin.values() for v in views}),
    }


def build_target_dictionary_xlsx(table: str) -> Tuple[str, bytes]:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise ValueError("XLSX_NO_DISPONIBLE: openpyxl no está instalado") from exc

    d = build_target_dictionary(table)

    wb = Workbook()
    ws = wb.active
    ws.title = "Diccionario"
    header_fill = PatternFill("solid", fgColor=FILL_HEADER)
    header_font = Font(color="FFFFFF", bold=True, size=10)
    used_fill = PatternFill("solid", fgColor=FILL_USED)
    auto_fill = PatternFill("solid", fgColor=FILL_AUTO)
    wrap = Alignment(wrap_text=True, vertical="top")

    headers = [
        "#",
        "Campo",
        "Tipo PostgreSQL",
        "Longitud / precisión",
        "Admite vacío",
        "Tipo sugerido en SHP (DBF)",
        "Ejemplo",
        "Uso en el visor",
        "En vista Martin (tiles)",
        "Notas",
    ]
    for ci, h in enumerate(headers, start=1):
        c = ws.cell(row=1, column=ci, value=h)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(vertical="center", wrap_text=True)

    for ri, col in enumerate(d["columns"], start=2):
        if col["length"]:
            size = str(col["length"])
        elif col["precision"]:
            size = f"{col['precision']},{col['scale'] or 0}"
        else:
            size = ""
        notes: List[str] = []
        if col["is_key"]:
            notes.append("Llave de comparación del informe de diferencias.")
        if col["auto"]:
            notes.append(col["auto"])
        notes.extend(col["warnings"])
        values = [
            ri - 1,
            col["name"],
            col["type"],
            size,
            "Sí" if col["nullable"] else "No",
            col["shp_type"],
            col["sample"],
            "\n".join(col["uses"]),
            "\n".join(col.get("martin_views") or []),
            "\n".join(notes),
        ]
        for ci, v in enumerate(values, start=1):
            cell = ws.cell(row=ri, column=ci, value=v)
            cell.alignment = wrap
            if col["auto"]:
                cell.fill = auto_fill
            elif col["uses"] or col.get("martin_views"):
                cell.fill = used_fill

    widths = [5, 24, 20, 12, 10, 26, 30, 44, 24, 50]
    for ci, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(ci)].width = w
    ws.freeze_panes = "C2"

    info = wb.create_sheet("Capa")
    info.column_dimensions["A"].width = 30
    info.column_dimensions["B"].width = 80
    meta_rows = [
        ("Tabla", f"{d['schema']}.{d['table']}"),
        ("Geometría", d.get("geometry") or ""),
        ("SRID", d.get("srid") or ""),
        ("Registros (estimado)", d.get("feature_count") or 0),
        ("Llave de comparación", d.get("key") or "(sin llave común: solo conteos y columnas)"),
        ("Capas del visor que la usan", ", ".join(f"{l['label']} ({l['id']})" for l in d["layers"]) or "(ninguna)"),
        ("Vistas Martin que la leen", ", ".join(d.get("martin_views") or []) or "(ninguna)"),
        ("Generado", date.today().isoformat()),
    ]
    if d["catalog_columns_missing"]:
        meta_rows.append(
            (
                "Campos del catálogo que no existen en la tabla",
                ", ".join(d["catalog_columns_missing"]),
            )
        )
    for ri, (k, v) in enumerate(meta_rows, start=1):
        info.cell(row=ri, column=1, value=k).font = Font(bold=True)
        info.cell(row=ri, column=2, value=v).alignment = wrap

    start = len(meta_rows) + 2
    info.cell(row=start, column=1, value="Cómo usar este diccionario").font = Font(bold=True, size=11)
    guide = [
        "Los nombres se comparan en minúsculas: «CVE_MUN» en el SHP equivale a «cve_mun».",
        "Campos faltantes en el SHP se pierden al aplicar (el swap reemplaza la tabla completa).",
        "Los campos resaltados en amarillo los usa el visor: si cambian de nombre, la capa deja de filtrar, buscar o etiquetar.",
        "«En vista Martin» son los campos que viajan en las teselas (mapa, estilo, etiquetas, hover); "
        "el buscador, la exportación y el análisis consultan la tabla directamente.",
        "El tipo del SHP pasa a ser el de la tabla: claves con ceros a la izquierda deben venir como Texto.",
        f"Un SHP solo admite nombres de hasta {SHP_MAX_FIELD_NAME} caracteres.",
        "La geometría debe ser del mismo tipo que la capa e incluir su archivo .prj (se reproyecta al cargar).",
    ]
    for i, line in enumerate(guide, start=start + 1):
        info.cell(row=i, column=1, value="•")
        info.cell(row=i, column=2, value=line).alignment = wrap

    buf = BytesIO()
    wb.save(buf)
    return f"diccionario_{d['table']}.xlsx", buf.getvalue()
