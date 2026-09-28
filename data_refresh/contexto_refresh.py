"""Data Refresh tabular para geo.c_contexto (Geography Context)."""

from __future__ import annotations

import re
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple

from data_refresh.indicator_refresh import _decode_tabular
from amigo.instance_geo import get_geo_db_for_ent
from geography_context.services import invalidate_texto_cache, resolve_contexto_ent
from tables import GEO_SCHEMA, T_CONTEXTO

CONTEXTO_FIELDS = (
    "ubicacion",
    "superficie",
    "relieve",
    "clima",
    "hidrografia",
    "uso_suelo",
)
CVE_RE = re.compile(r"^\d{3}$")

FILL_HEADER = "1F4E79"
FILL_LOCK = "E2E8F0"
FILL_EDIT = "FEF3C7"


def ensure_contexto_table(cve_ent: Optional[str] = None) -> None:
    with get_geo_db_for_ent(cve_ent) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {GEO_SCHEMA}.{T_CONTEXTO} (
                  ent         CHAR(2) NOT NULL,
                  cve_mun     CHAR(3) NOT NULL,
                  ubicacion   TEXT,
                  superficie  TEXT,
                  relieve     TEXT,
                  clima       TEXT,
                  hidrografia TEXT,
                  uso_suelo   TEXT,
                  PRIMARY KEY (ent, cve_mun)
                )
                """
            )
        conn.commit()


def _norm_cve_mun(raw: Any) -> str:
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if not digits:
        return ""
    return digits[-3:].zfill(3)


def _load_existing_contexto_rows(cve_ent: str) -> Dict[str, Dict[str, Any]]:
    ensure_contexto_table(cve_ent)
    ent = str(cve_ent).zfill(2)[-2:]
    out: Dict[str, Dict[str, Any]] = {}
    try:
        with get_geo_db_for_ent(cve_ent) as conn:
            with conn.cursor() as cur:
                cols = ", ".join(CONTEXTO_FIELDS)
                cur.execute(
                    f"""
                    SELECT TRIM(cve_mun::text) AS cve_mun, {cols}
                      FROM {GEO_SCHEMA}.{T_CONTEXTO}
                     WHERE TRIM(ent::text) = %s
                    """,
                    (ent,),
                )
                for row in cur.fetchall() or []:
                    cve = _norm_cve_mun(row.get("cve_mun"))
                    if cve:
                        out[cve] = dict(row)
    except Exception:
        pass
    return out


def build_contexto_mold_xlsx(cve_ent: Optional[str] = None) -> tuple[str, bytes]:
    """
    Molde Excel: marco municipal CORE + campos geo.c_contexto (estilo moldes GRO).
    Hoja «Datos» = la que se sube en Contexto geo.
    """
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise ValueError("XLSX_NO_DISPONIBLE: openpyxl no está instalado") from exc

    from amigo.core_repository import CoreRepository

    ent = resolve_contexto_ent(cve_ent)
    core = CoreRepository()
    entity = core.get_entity(ent) or {}
    nom_ent = str(entity.get("nomgeo") or "").strip() or ent
    muns = core.list_municipalities(ent)
    if not muns:
        raise ValueError(
            f"SIN_MUNICIPIOS: no hay municipios en CORE (geo.c_mun) para entidad {ent}"
        )

    inst_slug = ent
    try:
        from amigo.login_instancias import resolve_login_instance

        inst = resolve_login_instance(ent)
        inst_slug = str(inst.get("instancia_clave") or inst_slug).lower()
    except Exception:
        pass

    existing = _load_existing_contexto_rows(ent)
    headers = ["cve_ent", "nom_ent", "cve_mun", "nom_mun", *CONTEXTO_FIELDS]

    wb = Workbook()
    ws = wb.active
    ws.title = "Datos"

    header_fill = PatternFill("solid", fgColor=FILL_HEADER)
    header_font = Font(color="FFFFFF", bold=True, size=10)
    lock_fill = PatternFill("solid", fgColor=FILL_LOCK)
    edit_fill = PatternFill("solid", fgColor=FILL_EDIT)

    for col_i, h in enumerate(headers, start=1):
        cell = ws.cell(1, col_i, h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", wrap_text=True, vertical="center")
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 28

    row_i = 2
    for mun in muns:
        cve_mun = _norm_cve_mun(mun.get("cve_mun"))
        nom_mun = str(mun.get("nomgeo") or "").strip()
        prev = existing.get(cve_mun) or {}

        ws.cell(row_i, 1, ent).fill = lock_fill
        ws.cell(row_i, 2, nom_ent).fill = lock_fill
        cve_cell = ws.cell(row_i, 3, cve_mun)
        cve_cell.fill = lock_fill
        cve_cell.number_format = "@"
        ws.cell(row_i, 4, nom_mun).fill = lock_fill

        for fi, field in enumerate(CONTEXTO_FIELDS, start=5):
            val = prev.get(field)
            if val is not None and str(val).strip():
                cell = ws.cell(row_i, fi, str(val).strip())
            else:
                cell = ws.cell(row_i, fi, "")
            cell.fill = edit_fill
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        row_i += 1

    widths = [10, 22, 10, 34] + [22] * len(CONTEXTO_FIELDS)
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    instr = wb.create_sheet("Instrucciones")
    lines = [
        f"Molde contexto geográfico — {nom_ent} ({ent})",
        "",
        "1. Use la hoja «Datos» (es la que importa al subir).",
        "2. No modifique cve_ent, nom_ent, cve_mun ni nom_mun (marco INEGI desde CORE).",
        "3. Rellene las columnas de texto narrativo por municipio.",
        "4. Si ya hay datos en geo.c_contexto, vienen precargados (puede editarlos).",
        "5. Guarde este .xlsx y súbalo en Data Refresh → Contexto geo.",
        "",
        "Columnas editables:",
    ]
    for field in CONTEXTO_FIELDS:
        lines.append(f"  - {field}")
    for i, line in enumerate(lines, start=1):
        instr.cell(i, 1, line)
    instr.column_dimensions["A"].width = 92

    buf = BytesIO()
    wb.save(buf)
    filename = f"molde_contexto_geo_{ent}_{inst_slug}.xlsx"
    return filename, buf.getvalue()


def contexto_meta(cve_ent: Optional[str] = None) -> Dict[str, Any]:
    ent = resolve_contexto_ent(cve_ent)
    ensure_contexto_table(cve_ent or ent)
    count = 0
    mun_count = 0
    try:
        from amigo.core_repository import CoreRepository

        mun_count = len(CoreRepository().list_municipalities(ent))
    except Exception:
        pass
    with get_geo_db_for_ent(cve_ent or ent) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT COUNT(*) AS n
                  FROM {GEO_SCHEMA}.{T_CONTEXTO}
                 WHERE TRIM(ent::text) = %s
                """,
                (ent,),
            )
            row = cur.fetchone() or {}
            count = int(row.get("n") or 0)
    return {
        "ok": True,
        "table": T_CONTEXTO,
        "schema": GEO_SCHEMA,
        "cve_ent": ent,
        "row_count": count,
        "municipio_count": mun_count,
        "fields": list(CONTEXTO_FIELDS),
        "xlsx_headers": ["cve_ent", "nom_ent", "cve_mun", "nom_mun", *CONTEXTO_FIELDS],
    }


def _norm_header_map(headers: List[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for h in headers:
        key = re.sub(r"[^a-z0-9_]+", "_", (h or "").strip().lower()).strip("_")
        if key and key not in out:
            out[key] = h
    return out


def _find_col(header_map: Dict[str, str], aliases: Tuple[str, ...]) -> Optional[str]:
    for alias in aliases:
        k = alias.lower()
        if k in header_map:
            return header_map[k]
    return None


def apply_contexto_upload(
    *,
    content: bytes,
    filename: str,
    cve_ent: Optional[str] = None,
    user: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    from data_refresh.session_ent import assert_refresh_write_scope

    home = assert_refresh_write_scope(user=user, cve_ent=cve_ent)
    ent = home["resolved_ent"]
    ensure_contexto_table(cve_ent or ent)
    headers, rows = _decode_tabular(content, filename)
    if not headers:
        raise ValueError("ARCHIVO_VACIO: sin encabezados")
    header_map = _norm_header_map(headers)
    cve_col = _find_col(header_map, ("cve_mun", "cve", "municipio"))
    if not cve_col:
        raise ValueError("XLSX_FALTA_CVE_MUN: se requiere columna cve_mun")

    field_cols: Dict[str, str] = {}
    for field in CONTEXTO_FIELDS:
        col = _find_col(header_map, (field,))
        if col:
            field_cols[field] = col

    if not field_cols:
        raise ValueError(
            "XLSX_SIN_CAMPOS: incluya al menos una columna de contexto "
            f"({', '.join(CONTEXTO_FIELDS)})"
        )

    upserted = 0
    skipped = 0
    with get_geo_db_for_ent(cve_ent or ent) as conn:
        with conn.cursor() as cur:
            for row in rows:
                cve = _norm_cve_mun(row.get(cve_col))
                if not CVE_RE.match(cve):
                    skipped += 1
                    continue
                values = {
                    f: (row.get(field_cols[f]) or "").strip() or None for f in field_cols
                }
                cols = ["ent", "cve_mun", *field_cols.keys()]
                placeholders = ", ".join(["%s"] * len(cols))
                updates = ", ".join(f"{f} = EXCLUDED.{f}" for f in field_cols.keys())
                sql = f"""
                  INSERT INTO {GEO_SCHEMA}.{T_CONTEXTO} ({", ".join(cols)})
                  VALUES ({placeholders})
                  ON CONFLICT (ent, cve_mun) DO UPDATE SET {updates}
                """
                cur.execute(sql, [ent, cve, *[values[f] for f in field_cols.keys()]])
                upserted += 1
        conn.commit()

    invalidate_texto_cache()
    return {
        "ok": True,
        "cve_ent": ent,
        "request_ent": home["request_ent"],
        "resolved_ent": home["resolved_ent"],
        "connection_key": home["connection_key"],
        "instance_db": home["instance_db"],
        "table": T_CONTEXTO,
        "upserted": upserted,
        "skipped": skipped,
        "fields_written": list(field_cols.keys()),
        "filename": filename or "upload",
    }
