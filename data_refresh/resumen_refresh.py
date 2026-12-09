"""Data Refresh: explorador.municipio_resumen (panel Inicio KPIs).

Campos que NO viven en indicadores.valor:
  sup_km2, region, grado_marginacion, grado_rezago_social

En Guerrero vinieron de tab_* histórico. En instancias nuevas se cargan
con este molde (misma idea que 03_CONTEXTO del kit Nodo).
"""

from __future__ import annotations

import re
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple

from data_refresh.indicator_refresh import _decode_tabular
from amigo.instance_geo import get_geo_db_for_ent
from data_refresh.session_ent import assert_refresh_write_scope, refresh_cve_ent

RESUMEN_FIELDS = (
    "sup_km2",
    "region",
    "grado_marginacion",
    "grado_rezago_social",
)
CVE_RE = re.compile(r"^\d{3}$")
FILL_HEADER = "1F4E79"
FILL_LOCK = "E2E8F0"
FILL_EDIT = "FEF3C7"
GRADES = ("Muy bajo", "Bajo", "Medio", "Alto", "Muy alto")


def ensure_resumen_table(cve_ent: Optional[str] = None) -> None:
    """Crea/amplía explorador.municipio_resumen en la BD de la instancia."""
    with get_geo_db_for_ent(cve_ent) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE SCHEMA IF NOT EXISTS explorador;
                CREATE TABLE IF NOT EXISTS explorador.municipio_resumen (
                  cve_ent CHAR(2) NOT NULL,
                  cve_mun CHAR(3) NOT NULL,
                  PRIMARY KEY (cve_ent, cve_mun)
                );
                """
            )
            alters = [
                "ALTER TABLE explorador.municipio_resumen ADD COLUMN IF NOT EXISTS sup_km2 DOUBLE PRECISION",
                "ALTER TABLE explorador.municipio_resumen ADD COLUMN IF NOT EXISTS region TEXT",
                "ALTER TABLE explorador.municipio_resumen ADD COLUMN IF NOT EXISTS grado_marginacion TEXT",
                "ALTER TABLE explorador.municipio_resumen ADD COLUMN IF NOT EXISTS grado_rezago_social TEXT",
                "ALTER TABLE explorador.municipio_resumen ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ",
            ]
            for sql in alters:
                try:
                    cur.execute(sql)
                except Exception:
                    pass
        conn.commit()


def _norm_cve_mun(raw: Any) -> str:
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if not digits:
        return ""
    return digits[-3:].zfill(3)


def _norm_header_map(headers: List[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for h in headers:
        key = re.sub(r"[^a-z0-9_]+", "", str(h or "").strip().lower().replace(" ", "_"))
        if key and key not in out:
            out[key] = h
    return out


def _find_col(header_map: Dict[str, str], aliases: Tuple[str, ...]) -> Optional[str]:
    for a in aliases:
        if a in header_map:
            return header_map[a]
    return None


def _load_existing(cve_ent: str) -> Dict[str, Dict[str, Any]]:
    ensure_resumen_table(cve_ent)
    ent = str(cve_ent).zfill(2)[-2:]
    out: Dict[str, Dict[str, Any]] = {}
    try:
        with get_geo_db_for_ent(cve_ent) as conn:
            with conn.cursor() as cur:
                cols = ", ".join(RESUMEN_FIELDS)
                cur.execute(
                    f"""
                    SELECT TRIM(cve_mun::text) AS cve_mun, {cols}
                      FROM explorador.municipio_resumen
                     WHERE TRIM(cve_ent::text) = %s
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


def resumen_meta(cve_ent: Optional[str] = None) -> Dict[str, Any]:
    from amigo.core_repository import CoreRepository

    ent = refresh_cve_ent(None, cve_ent=cve_ent)
    ensure_resumen_table(ent)
    existing = _load_existing(ent)
    muns = CoreRepository().list_municipalities(ent)
    filled = 0
    for m in muns:
        cve = _norm_cve_mun(m.get("cve_mun"))
        row = existing.get(cve) or {}
        if any(row.get(f) not in (None, "") for f in RESUMEN_FIELDS):
            filled += 1
    return {
        "ok": True,
        "cve_ent": ent,
        "table": "explorador.municipio_resumen",
        "fields": list(RESUMEN_FIELDS),
        "municipios": len(muns),
        "filas_con_dato": filled,
        "kpi_slots": [
            "panel.sup_km2",
            "panel.densidad",
            "panel.region",
            "panel.grad_marg",
            "panel.grad_rezsoc",
            "kpi4",
        ],
    }


def build_resumen_mold_xlsx(cve_ent: Optional[str] = None) -> tuple[str, bytes]:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.worksheet.datavalidation import DataValidation
    except ImportError as exc:
        raise ValueError("XLSX_NO_DISPONIBLE: openpyxl no está instalado") from exc

    from amigo.core_repository import CoreRepository

    ent = refresh_cve_ent(None, cve_ent=cve_ent)
    core = CoreRepository()
    entity = core.get_entity(ent) or {}
    nom_ent = str(entity.get("nomgeo") or "").strip() or ent
    muns = core.list_municipalities(ent)
    if not muns:
        raise ValueError(
            f"SIN_MUNICIPIOS: no hay municipios en CORE para entidad {ent}"
        )

    existing = _load_existing(ent)
    headers = ["cve_ent", "nom_ent", "cve_mun", "nom_mun", *RESUMEN_FIELDS]

    wb = Workbook()
    ws = wb.active
    ws.title = "Datos"
    hdr_fill = PatternFill("solid", fgColor=FILL_HEADER)
    lock_fill = PatternFill("solid", fgColor=FILL_LOCK)
    edit_fill = PatternFill("solid", fgColor=FILL_EDIT)
    font_w = Font(color="FFFFFF", bold=True, size=10)

    for i, h in enumerate(headers, 1):
        cell = ws.cell(1, i, h)
        cell.fill = hdr_fill
        cell.font = font_w
        cell.alignment = Alignment(horizontal="center", wrap_text=True)

    for r_i, mun in enumerate(muns, start=2):
        cve_mun = _norm_cve_mun(mun.get("cve_mun"))
        nom_mun = (mun.get("nomgeo") or "").strip()
        prev = existing.get(cve_mun) or {}
        locked = [ent, nom_ent, cve_mun, nom_mun]
        for c_i, v in enumerate(locked, 1):
            cell = ws.cell(r_i, c_i, v)
            cell.fill = lock_fill
        for c_i, field in enumerate(RESUMEN_FIELDS, 5):
            val = prev.get(field)
            cell = ws.cell(r_i, c_i, "" if val is None else val)
            cell.fill = edit_fill

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for i, w in enumerate([10, 18, 10, 28, 12, 18, 20, 22], 1):
        from openpyxl.utils import get_column_letter

        ws.column_dimensions[get_column_letter(i)].width = w

    dv = DataValidation(
        type="list",
        formula1='"' + ",".join(GRADES) + '"',
        allow_blank=True,
    )
    dv.error = "Use un grado de la lista"
    dv.errorTitle = "Grado"
    ws.add_data_validation(dv)
    last = 1 + len(muns)
    dv.add(f"G2:H{last}")

    # Hoja ayuda
    help_ws = wb.create_sheet("Ayuda")
    help_ws["A1"] = "Panel Inicio — municipio_resumen"
    help_ws["A2"] = (
        "Rellene sup_km2, region, grado_marginacion y grado_rezago_social. "
        "Densidad del Inicio = pob_tot / sup_km2 (pob_tot viene de indicadores). "
        "Localidades y unidades económicas DENUE: use «Recalcular municipio_conteos» "
        "tras cargar c_loc_punto / c_denue."
    )
    help_ws.column_dimensions["A"].width = 100

    buf = BytesIO()
    wb.save(buf)
    return f"molde_municipio_resumen_{ent}.xlsx", buf.getvalue()


def _parse_sup(raw: Any) -> Optional[float]:
    if raw is None or str(raw).strip() == "":
        return None
    txt = str(raw).strip().replace(",", "")
    try:
        return float(txt)
    except (TypeError, ValueError):
        return None


def apply_resumen_upload(
    *,
    content: bytes,
    filename: str,
    user: Optional[Dict[str, Any]] = None,
    cve_ent: Optional[str] = None,
) -> Dict[str, Any]:
    home = assert_refresh_write_scope(user=user, cve_ent=cve_ent)
    ent = home["resolved_ent"]
    ensure_resumen_table(ent)

    headers, rows = _decode_tabular(content, filename)
    if not headers:
        raise ValueError("ARCHIVO_VACIO: sin encabezados")
    header_map = _norm_header_map(headers)
    cve_col = _find_col(header_map, ("cve_mun", "cve", "municipio"))
    if not cve_col:
        raise ValueError("XLSX_FALTA_CVE_MUN: se requiere columna cve_mun")

    field_cols: Dict[str, str] = {}
    aliases = {
        "sup_km2": ("sup_km2", "supkm2", "superficie_km2", "superficie"),
        "region": ("region", "región", "region_socioeconomica"),
        "grado_marginacion": (
            "grado_marginacion",
            "grad_marg",
            "grado_marg",
            "marginacion",
            "gm_2020",
            "gm2020",
            "gm",
        ),
        "grado_rezago_social": (
            "grado_rezago_social",
            "grad_rezsoc",
            "grado_rezsoc",
            "rezago_social",
            "rezago",
            "grs",
        ),
    }
    for field, als in aliases.items():
        col = _find_col(header_map, als)
        if col:
            field_cols[field] = col

    if not field_cols:
        raise ValueError(
            "XLSX_SIN_CAMPOS: incluya al menos una de "
            f"{', '.join(RESUMEN_FIELDS)}"
        )

    upserted = 0
    skipped = 0
    with get_geo_db_for_ent(ent) as conn:
        with conn.cursor() as cur:
            for row in rows:
                cve = _norm_cve_mun(row.get(cve_col))
                if not CVE_RE.match(cve):
                    skipped += 1
                    continue
                values: Dict[str, Any] = {}
                for f, col in field_cols.items():
                    raw = row.get(col)
                    if f == "sup_km2":
                        values[f] = _parse_sup(raw)
                    else:
                        txt = (str(raw).strip() if raw is not None else "") or None
                        values[f] = txt
                cols = ["cve_ent", "cve_mun", *field_cols.keys(), "updated_at"]
                placeholders = ", ".join(["%s"] * (len(cols) - 1) + ["NOW()"])
                updates = ", ".join(
                    f"{f} = EXCLUDED.{f}" for f in field_cols.keys()
                )
                updates += ", updated_at = NOW()"
                sql = f"""
                  INSERT INTO explorador.municipio_resumen ({", ".join(cols)})
                  VALUES ({placeholders})
                  ON CONFLICT (cve_ent, cve_mun) DO UPDATE SET {updates}
                """
                cur.execute(
                    sql,
                    [ent, cve, *[values[f] for f in field_cols.keys()]],
                )
                upserted += 1
        conn.commit()

    try:
        from amigo.explorador_slice import invalidate_explorador_amigo_caches

        invalidate_explorador_amigo_caches(ent)
    except Exception:
        pass

    return {
        "ok": True,
        "cve_ent": ent,
        "request_ent": home["request_ent"],
        "resolved_ent": home["resolved_ent"],
        "connection_key": home["connection_key"],
        "instance_db": home["instance_db"],
        "table": "municipio_resumen",
        "upserted": upserted,
        "skipped": skipped,
        "fields_written": list(field_cols.keys()),
        "filename": filename or "upload",
        "kpi_slots": [
            "panel.sup_km2",
            "panel.densidad",
            "panel.region",
            "panel.grad_marg",
            "panel.grad_rezsoc",
            "kpi4",
        ],
    }
