"""Kit XLSX de captura para una instancia AMIGO-NN (Nodo Studio).

Contrato CORE + marco municipal. Celdas de valor vacías.
No copia cifras de Guerrero. No incluye geometrías (eso no cabe en Excel).
"""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from typing import Any

from amigo.catalog_repository import CatalogRepository
from amigo.core_indicator_writer import list_core_indicators
from amigo.core_repository import CoreRepository
from amigo.nodo_provision import ProvisionError, list_instancias

FILL_HEADER = "1F4E79"
FILL_LOCK = "E2E8F0"
FILL_EDIT = "FEF3C7"
FILL_ENT = "DBEAFE"


def _norm_ent(cve_ent: str) -> str:
    return (cve_ent or "").strip().zfill(2)[-2:]


def _instancia(cve_ent: str) -> dict[str, Any]:
    ent = _norm_ent(cve_ent)
    for row in list_instancias():
        if str(row.get("cve_ent") or "").zfill(2)[-2:] == ent:
            return row
    raise ProvisionError("NOT_FOUND", f"No hay instancia registrada para {ent}")


def _metric_grid() -> list[dict[str, Any]]:
    repo = CatalogRepository()
    out: list[dict[str, Any]] = []
    for ind in list_core_indicators():
        if ind.get("activo") is False:
            continue
        clave = str(ind.get("clave") or "")
        for m in repo.get_indicator_metrics(clave):
            niveles = [str(n).upper() for n in (m.get("niveles") or [])]
            for nivel in niveles:
                if nivel not in ("ENTIDAD", "MUNICIPIO"):
                    continue
                out.append(
                    {
                        "indicador_clave": clave,
                        "indicador_nombre": ind.get("nombre") or clave,
                        "tema": ind.get("tema") or "",
                        "metrica_clave": m.get("metrica_clave") or "",
                        "metrica_nombre": m.get("metrica_nombre") or "",
                        "nivel": nivel,
                    }
                )
    return out


def _style_header(ws, ncols: int) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill

    fill = PatternFill("solid", fgColor=FILL_HEADER)
    font = Font(color="FFFFFF", bold=True, size=10)
    for col in range(1, ncols + 1):
        cell = ws.cell(1, col)
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", wrap_text=True, vertical="center")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.row_dimensions[1].height = 28


def _widths(ws, widths: list[int]) -> None:
    from openpyxl.utils import get_column_letter

    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def build_instance_kit_xlsx(cve_ent: str) -> tuple[str, bytes]:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.comments import Comment
        from openpyxl.worksheet.datavalidation import DataValidation
    except ImportError as exc:
        raise ProvisionError("XLSX_UNAVAILABLE", "openpyxl no está instalado en el API") from exc

    inst = _instancia(cve_ent)
    ent = _norm_ent(str(inst.get("cve_ent") or cve_ent))
    core = CoreRepository()
    entity = core.get_entity(ent)
    nom_ent = (entity or {}).get("nomgeo") or inst.get("nombre") or ent
    clave = str(inst.get("clave") or "")
    muns = core.list_municipalities(ent)
    grid = _metric_grid()
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    wb = Workbook()

    # --- 00 LEEME ---
    ws0 = wb.active
    ws0.title = "00_LEEME"
    ws0["A1"] = f"Kit de captura AMIGO — {nom_ent} ({ent} {clave})"
    ws0["A1"].font = Font(bold=True, size=14, color="1F4E79")
    lines = [
        "",
        "Para qué sirve",
        "Este libro se envía a la coordinación estatal para que llene VALORES de indicadores",
        "y atributos de CONTEXTO municipal. El marco (nombres y claves INEGI) ya viene de CORE.",
        "",
        "Qué NO va aquí",
        "— Geometrías (shp/geojson), capas Visor, DENUE, RNC, teselas Martin.",
        "— Indicadores nacionales (los llena el nodo, no el estado).",
        "— No copie cifras de Guerrero: 001 en Morelos no es 001 en Gro.",
        "",
        "Cómo llenar",
        "1) No cambie columnas grises (cve_ent, cve_mun, claves).",
        "2) Celdas amarillas: periodo y valor (número o texto según la métrica).",
        "3) Hoja VALORES: una fila = una métrica × un territorio.",
        "4) Hoja CONTEXTO: una fila = un municipio (superficie, región, rezago, etc.).",
        "5) Devuelva este mismo archivo. La carga la hará Data Refresh / Nodo (siguiente corte).",
        "",
        f"Generado: {stamp} UTC  |  instancia: {inst.get('database_name')}  |  estado: {inst.get('estado')}",
        f"Municipios en marco CORE: {len(muns)}  |  filas de contrato (ENTIDAD+MUNICIPIO): {len(grid)}",
    ]
    for i, line in enumerate(lines, start=2):
        ws0.cell(i, 1, line)
    ws0.column_dimensions["A"].width = 110

    lock = PatternFill("solid", fgColor=FILL_LOCK)
    edit = PatternFill("solid", fgColor=FILL_EDIT)
    ent_fill = PatternFill("solid", fgColor=FILL_ENT)

    # --- 01 MARCO ---
    ws1 = wb.create_sheet("01_MARCO")
    h1 = ["cve_ent", "nom_ent", "cve_mun", "nom_mun", "cvegeo", "no_modificar"]
    for i, h in enumerate(h1, 1):
        ws1.cell(1, i, h)
    _style_header(ws1, len(h1))
    for r_i, mun in enumerate(muns, start=2):
        cve_mun = str(mun.get("cve_mun") or "").zfill(3)[-3:]
        nom_mun = mun.get("nomgeo") or ""
        vals = [ent, nom_ent, cve_mun, nom_mun, f"{ent}{cve_mun}", "clave INEGI — no editar"]
        for c_i, v in enumerate(vals, 1):
            cell = ws1.cell(r_i, c_i, v)
            cell.fill = lock
    _widths(ws1, [10, 22, 10, 36, 12, 28])

    # --- 02 VALORES ---
    ws2 = wb.create_sheet("02_VALORES")
    h2 = [
        "cve_ent",
        "nom_ent",
        "cve_mun",
        "nom_mun",
        "nivel",
        "indicador_clave",
        "indicador_nombre",
        "tema",
        "metrica_clave",
        "metrica_nombre",
        "periodo",
        "valor",
        "fuente",
        "notas",
    ]
    for i, h in enumerate(h2, 1):
        ws2.cell(1, i, h)
    _style_header(ws2, len(h2))
    comment_periodo = Comment("Ej. 2020, 2020-2024, anual. Obligatorio con valor.", "AMIGO")
    row = 2
    for spec in grid:
        if spec["nivel"] == "ENTIDAD":
            territories = [("", nom_ent)]
        else:
            territories = [
                (str(m.get("cve_mun") or "").zfill(3)[-3:], m.get("nomgeo") or "")
                for m in muns
            ]
        for cve_mun, nom_mun in territories:
            locked_vals = [
                ent,
                nom_ent,
                cve_mun,
                nom_mun,
                spec["nivel"],
                spec["indicador_clave"],
                spec["indicador_nombre"],
                spec["tema"],
                spec["metrica_clave"],
                spec["metrica_nombre"],
            ]
            for c_i, v in enumerate(locked_vals, 1):
                cell = ws2.cell(row, c_i, v)
                cell.fill = ent_fill if spec["nivel"] == "ENTIDAD" else lock
            for c_i in (11, 12, 13, 14):
                cell = ws2.cell(row, c_i, "")
                cell.fill = edit
            ws2.cell(row, 11).comment = comment_periodo
            row += 1
    _widths(ws2, [10, 18, 10, 28, 12, 22, 28, 16, 18, 28, 12, 14, 22, 30])

    # --- 03 CONTEXTO ---
    ws3 = wb.create_sheet("03_CONTEXTO")
    h3 = [
        "cve_ent",
        "nom_ent",
        "cve_mun",
        "nom_mun",
        "sup_km2",
        "region",
        "grado_marginacion",
        "grado_rezago_social",
        "n_localidades",
        "n_denue",
        "notas",
    ]
    for i, h in enumerate(h3, 1):
        ws3.cell(1, i, h)
    _style_header(ws3, len(h3))
    for r_i, mun in enumerate(muns, start=2):
        cve_mun = str(mun.get("cve_mun") or "").zfill(3)[-3:]
        nom_mun = mun.get("nomgeo") or ""
        for c_i, v in enumerate([ent, nom_ent, cve_mun, nom_mun], 1):
            cell = ws3.cell(r_i, c_i, v)
            cell.fill = lock
        for c_i in range(5, 12):
            cell = ws3.cell(r_i, c_i, "")
            cell.fill = edit
    _widths(ws3, [10, 18, 10, 28, 12, 18, 20, 22, 14, 12, 30])
    dv = DataValidation(
        type="list",
        formula1='"Muy bajo,Bajo,Medio,Alto,Muy alto"',
        allow_blank=True,
    )
    dv.error = "Use un grado de la lista"
    dv.errorTitle = "Grado"
    ws3.add_data_validation(dv)
    last = 1 + len(muns)
    dv.add(f"G2:H{last}")

    # --- 04 CATALOGO (referencia) ---
    ws4 = wb.create_sheet("04_CONTRATO")
    h4 = ["indicador_clave", "indicador_nombre", "tema", "metrica_clave", "metrica_nombre", "nivel"]
    for i, h in enumerate(h4, 1):
        ws4.cell(1, i, h)
    _style_header(ws4, len(h4))
    for r_i, spec in enumerate(grid, start=2):
        for c_i, key in enumerate(
            (
                "indicador_clave",
                "indicador_nombre",
                "tema",
                "metrica_clave",
                "metrica_nombre",
                "nivel",
            ),
            1,
        ):
            cell = ws4.cell(r_i, c_i, spec[key])
            cell.fill = lock
    _widths(ws4, [22, 32, 18, 20, 32, 12])

    buf = BytesIO()
    wb.save(buf)
    slug = clave.lower() or ent
    filename = f"AMIGO_kit_captura_{ent}_{slug}.xlsx"
    return filename, buf.getvalue()
