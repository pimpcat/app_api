"""Telemetría de uso — escritura en AMIGO-00-CORE.telemetria (nunca DSN de Studio)."""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from amigo.connection_manager import get_connection_manager

logger = logging.getLogger("amigo.telemetry")

ALLOWED_TIPOS_USO = frozenset(
    {
        "SESION_INICIADA",
        "ENTIDAD_SELECCIONADA",
        "MUNICIPIO_SELECCIONADO",
        "INDICADOR_ABIERTO",
        "VISOR_ABIERTO",
        "CAPA_ACTIVADA",
        "EXPORTACION",
    }
)

ALLOWED_TIPOS_TECNICA = frozenset(
    {
        "API_REQUEST",
        "ERROR_APLICACION",
    }
)

# Todos los tipos que el servicio puede escribir (backend).
ALLOWED_TIPOS = ALLOWED_TIPOS_USO | ALLOWED_TIPOS_TECNICA

# Solo estos se aceptan por POST /api/telemetry/events (portal).
ALLOWED_TIPOS_PUBLIC = ALLOWED_TIPOS_USO

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _pad_ent(raw: Optional[str]) -> Optional[str]:
    digits = re.sub(r"\D", "", str(raw or ""))
    if not digits:
        return None
    return digits.zfill(2)[-2:]


def _pad_mun(raw: Optional[str]) -> Optional[str]:
    digits = re.sub(r"\D", "", str(raw or ""))
    if not digits:
        return None
    return digits.zfill(3)[-3:]


def _clip(s: Optional[str], n: int) -> Optional[str]:
    if s is None:
        return None
    t = str(s).strip()
    if not t:
        return None
    return t[:n]


def ensure_session(
    sesion_id: Optional[str] = None,
    *,
    cve_ent: Optional[str] = None,
    cve_mun: Optional[str] = None,
    origen: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> Optional[str]:
    """Crea o toca sesión anónima. Devuelve UUID o None si CORE no está disponible."""
    sid = (sesion_id or "").strip()
    if not sid or not _UUID_RE.match(sid):
        sid = str(uuid.uuid4())
    ent = _pad_ent(cve_ent)
    mun = _pad_mun(cve_mun)
    origen_s = _clip(origen, 40) or "portal"
    ua = _clip(user_agent, 120)
    try:
        mgr = get_connection_manager()
        with mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO telemetria.sesion (
                        sesion_id, cve_ent, cve_mun, origen, user_agent_resumido
                    ) VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (sesion_id) DO UPDATE SET
                        ultima_actividad = NOW(),
                        cve_ent = COALESCE(EXCLUDED.cve_ent, telemetria.sesion.cve_ent),
                        cve_mun = COALESCE(EXCLUDED.cve_mun, telemetria.sesion.cve_mun)
                    """,
                    (sid, ent, mun, origen_s, ua),
                )
            conn.commit()
        return sid
    except Exception as exc:
        logger.warning("telemetry ensure_session: %s", exc)
        return None


def track_event(
    tipo_evento: str,
    *,
    sesion_id: Optional[str] = None,
    cve_ent: Optional[str] = None,
    cve_mun: Optional[str] = None,
    recurso_tipo: Optional[str] = None,
    recurso_clave: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
    duracion_ms: Optional[int] = None,
    status_code: Optional[int] = None,
    origen: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> bool:
    """Inserta un evento. Nunca lanza al caller; False si falló."""
    tipo = (tipo_evento or "").strip().upper()
    if tipo not in ALLOWED_TIPOS:
        logger.debug("telemetry tipo rechazado: %s", tipo)
        return False
    ent = _pad_ent(cve_ent)
    mun = _pad_mun(cve_mun)
    rtipo = _clip(recurso_tipo, 30)
    rclave = _clip(recurso_clave, 120)
    meta = metadata if isinstance(metadata, dict) else None
    try:
        sid = ensure_session(
            sesion_id,
            cve_ent=ent,
            cve_mun=mun,
            origen=origen,
            user_agent=user_agent,
        )
        mgr = get_connection_manager()
        with mgr.core_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO telemetria.evento (
                        tipo_evento, sesion_id, cve_ent, cve_mun,
                        recurso_tipo, recurso_clave, metadata,
                        duracion_ms, status_code
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s
                    )
                    """,
                    (
                        tipo,
                        sid,
                        ent,
                        mun,
                        rtipo,
                        rclave,
                        json.dumps(meta, ensure_ascii=False) if meta is not None else None,
                        duracion_ms,
                        status_code,
                    ),
                )
            conn.commit()
        return True
    except Exception as exc:
        logger.warning("telemetry track_event(%s): %s", tipo, exc)
        return False


def analytics_summary(
    *,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    cve_ent: Optional[str] = None,
    top_n: int = 10,
) -> dict[str, Any]:
    """Agregados para SuperAdmin (consulta sobre eventos crudos).

    Sin date_from ni date_to → histórico completo.
    """
    ent = _pad_ent(cve_ent)
    top_n = max(1, min(50, int(top_n or 10)))

    where: list[str] = ["TRUE"]
    params: list[Any] = []
    d_from = date_from
    d_to = date_to
    if d_from and d_to and d_from > d_to:
        d_from, d_to = d_to, d_from
    if d_from:
        ts_from = datetime.combine(d_from, datetime.min.time(), tzinfo=timezone.utc)
        where.append("e.fecha >= %s")
        params.append(ts_from)
    if d_to:
        ts_to = datetime.combine(d_to + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
        where.append("e.fecha < %s")
        params.append(ts_to)
    if ent:
        where.append("e.cve_ent = %s")
        params.append(ent)
    wh = " AND ".join(where)

    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT e.tipo_evento, COUNT(*)::bigint AS n
                  FROM telemetria.evento e
                 WHERE {wh}
                 GROUP BY e.tipo_evento
                """,
                params,
            )
            by_tipo = {str(r["tipo_evento"]): int(r["n"]) for r in (cur.fetchall() or [])}

            cur.execute(
                f"""
                SELECT COUNT(DISTINCT e.sesion_id)::bigint AS n
                  FROM telemetria.evento e
                 WHERE {wh} AND e.sesion_id IS NOT NULL
                """,
                params,
            )
            sessions_row = cur.fetchone() or {}
            sessions = int(sessions_row.get("n") or 0)

            def _top(tipo: str) -> list[dict[str, Any]]:
                cur.execute(
                    f"""
                    SELECT e.recurso_clave AS clave, COUNT(*)::bigint AS n
                      FROM telemetria.evento e
                     WHERE {wh}
                       AND e.tipo_evento = %s
                       AND e.recurso_clave IS NOT NULL
                       AND e.recurso_clave <> ''
                     GROUP BY e.recurso_clave
                     ORDER BY n DESC, clave
                     LIMIT %s
                    """,
                    [*params, tipo, top_n],
                )
                return [
                    {"clave": str(r["clave"]), "n": int(r["n"])}
                    for r in (cur.fetchall() or [])
                ]

            top_indicadores = _enrich_top(_top("INDICADOR_ABIERTO"), "INDICADOR")
            top_capas = _enrich_top(_top("CAPA_ACTIVADA"), "CAPA")

            cur.execute(
                f"""
                SELECT COALESCE(e.metadata->>'formato', 'desconocido') AS formato,
                       COUNT(*)::bigint AS n
                  FROM telemetria.evento e
                 WHERE {wh} AND e.tipo_evento = 'EXPORTACION'
                 GROUP BY 1
                 ORDER BY n DESC
                """,
                params,
            )
            exports_by_format = [
                {"formato": str(r["formato"]), "n": int(r["n"])}
                for r in (cur.fetchall() or [])
            ]

            period_from = d_from.isoformat() if d_from else None
            period_to = d_to.isoformat() if d_to else None
            if not d_from or not d_to:
                cur.execute(
                    f"""
                    SELECT MIN(e.fecha::date) AS dmin, MAX(e.fecha::date) AS dmax
                      FROM telemetria.evento e
                     WHERE {wh}
                    """,
                    params,
                )
                span = cur.fetchone() or {}
                if not period_from and span.get("dmin"):
                    period_from = span["dmin"].isoformat()
                if not period_to and span.get("dmax"):
                    period_to = span["dmax"].isoformat()

    return {
        "period": {
            "from": period_from,
            "to": period_to,
            "filtered": bool(d_from or d_to),
            "historico": not bool(d_from or d_to),
        },
        "scope": {"cve_ent": ent} if ent else {"type": "NACIONAL"},
        "metrics": {
            "sessions": sessions,
            "indicator_opens": by_tipo.get("INDICADOR_ABIERTO", 0),
            "viewer_opens": by_tipo.get("VISOR_ABIERTO", 0),
            "layer_activations": by_tipo.get("CAPA_ACTIVADA", 0),
            "exports": by_tipo.get("EXPORTACION", 0),
            "entity_selections": by_tipo.get("ENTIDAD_SELECCIONADA", 0),
            "municipio_selections": by_tipo.get("MUNICIPIO_SELECCIONADO", 0),
            "api_requests": by_tipo.get("API_REQUEST", 0),
            "app_errors": by_tipo.get("ERROR_APLICACION", 0),
        },
        "top_indicadores": top_indicadores,
        "top_capas": top_capas,
        "exports_by_format": exports_by_format,
        "by_tipo": by_tipo,
    }


def _indicator_labels() -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        from indicators_catalog_loader import indicators_catalog_payload

        for ind in indicators_catalog_payload().get("indicators") or []:
            if not isinstance(ind, dict):
                continue
            iid = str(ind.get("id") or "").strip()
            if not iid:
                continue
            label = str(ind.get("label") or "").strip()
            out[iid] = label or iid
    except Exception as exc:
        logger.debug("indicator labels: %s", exc)
    return out


def _layer_labels() -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        from visor_catalog_loader import load_visor_catalog_raw

        layers = load_visor_catalog_raw().get("layers") or {}
        if isinstance(layers, dict):
            for lid, entry in layers.items():
                key = str(lid or "").strip()
                if not key:
                    continue
                if isinstance(entry, dict):
                    label = str(entry.get("label") or "").strip()
                else:
                    label = ""
                out[key] = label or key
    except Exception as exc:
        logger.debug("layer labels: %s", exc)
    return out


def _enrich_top(rows: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    labels = _indicator_labels() if kind == "INDICADOR" else _layer_labels()
    enriched: list[dict[str, Any]] = []
    for r in rows:
        clave = str(r.get("clave") or "")
        enriched.append(
            {
                "clave": clave,
                "nombre": labels.get(clave) or clave,
                "n": int(r.get("n") or 0),
            }
        )
    return enriched


def list_events_detail(
    *,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    cve_ent: Optional[str] = None,
    limit: int = 20000,
) -> tuple[Optional[date], Optional[date], Optional[str], list[dict[str, Any]]]:
    """Filas de evento para export XLSX (límite de seguridad). Sin fechas = histórico."""
    ent = _pad_ent(cve_ent)
    lim = max(1, min(50000, int(limit or 20000)))
    d_from = date_from
    d_to = date_to
    if d_from and d_to and d_from > d_to:
        d_from, d_to = d_to, d_from

    where: list[str] = ["TRUE"]
    params: list[Any] = []
    if d_from:
        where.append("e.fecha >= %s")
        params.append(
            datetime.combine(d_from, datetime.min.time(), tzinfo=timezone.utc)
        )
    if d_to:
        where.append("e.fecha < %s")
        params.append(
            datetime.combine(d_to + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
        )
    if ent:
        where.append("e.cve_ent = %s")
        params.append(ent)
    wh = " AND ".join(where)
    params.append(lim)

    ind_labels = _indicator_labels()
    layer_labels = _layer_labels()

    mgr = get_connection_manager()
    with mgr.core_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT e.evento_id, e.fecha, e.tipo_evento, e.sesion_id,
                       e.cve_ent, e.cve_mun, e.recurso_tipo, e.recurso_clave,
                       e.metadata, e.duracion_ms, e.status_code
                  FROM telemetria.evento e
                 WHERE {wh}
                 ORDER BY e.fecha DESC, e.evento_id DESC
                 LIMIT %s
                """,
                params,
            )
            rows = []
            for r in cur.fetchall() or []:
                clave = str(r.get("recurso_clave") or "")
                rtipo = str(r.get("recurso_tipo") or "").upper()
                if rtipo == "INDICADOR":
                    nombre = ind_labels.get(clave) or clave
                elif rtipo == "CAPA":
                    nombre = layer_labels.get(clave) or clave
                else:
                    nombre = clave
                meta = r.get("metadata")
                if isinstance(meta, dict):
                    meta_s = json.dumps(meta, ensure_ascii=False)
                elif meta is None:
                    meta_s = ""
                else:
                    meta_s = str(meta)
                fecha = r.get("fecha")
                rows.append(
                    {
                        "evento_id": r.get("evento_id"),
                        "fecha": fecha.isoformat() if hasattr(fecha, "isoformat") else str(fecha or ""),
                        "tipo_evento": r.get("tipo_evento"),
                        "sesion_id": str(r.get("sesion_id") or ""),
                        "cve_ent": r.get("cve_ent") or "",
                        "cve_mun": r.get("cve_mun") or "",
                        "recurso_tipo": r.get("recurso_tipo") or "",
                        "recurso_clave": clave,
                        "recurso_nombre": nombre,
                        "metadata": meta_s,
                        "duracion_ms": r.get("duracion_ms"),
                        "status_code": r.get("status_code"),
                    }
                )
    return d_from, d_to, ent, rows


def build_telemetry_xlsx(
    *,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    cve_ent: Optional[str] = None,
) -> tuple[str, bytes]:
    """Libro XLSX formateado: Resumen + Eventos + Tops (encabezados en español)."""
    from io import BytesIO

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    summary = analytics_summary(
        date_from=date_from, date_to=date_to, cve_ent=cve_ent, top_n=50
    )
    d_from, d_to, ent, events = list_events_detail(
        date_from=date_from, date_to=date_to, cve_ent=cve_ent
    )
    period = summary.get("period") or {}
    historico = bool(period.get("historico"))

    fill_header = PatternFill("solid", fgColor="1F4E79")
    fill_alt = PatternFill("solid", fgColor="F1F5F9")
    fill_title = PatternFill("solid", fgColor="0F766E")
    font_header = Font(color="FFFFFF", bold=True, size=11)
    font_title = Font(color="FFFFFF", bold=True, size=13)
    font_bold = Font(bold=True, size=10)
    thin = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )
    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)

    def _style_header_row(ws, row: int, ncols: int) -> None:
        for col in range(1, ncols + 1):
            cell = ws.cell(row, col)
            cell.fill = fill_header
            cell.font = font_header
            cell.alignment = align_center
            cell.border = thin
        ws.row_dimensions[row].height = 26
        ws.freeze_panes = ws.cell(row + 1, 1).coordinate

    def _style_body(ws, start_row: int, end_row: int, ncols: int) -> None:
        for r in range(start_row, end_row + 1):
            ws.row_dimensions[r].height = 18
            for c in range(1, ncols + 1):
                cell = ws.cell(r, c)
                cell.border = thin
                cell.alignment = align_left
                if r % 2 == 0:
                    cell.fill = fill_alt

    def _widths(ws, widths: list[float]) -> None:
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w

    metric_labels = {
        "sessions": "Sesiones",
        "indicator_opens": "Aperturas de indicadores",
        "viewer_opens": "Aperturas del Visor",
        "layer_activations": "Activaciones de capas",
        "exports": "Exportaciones",
        "entity_selections": "Selecciones de entidad",
        "municipio_selections": "Selecciones de municipio",
    }

    wb = Workbook()
    ws = wb.active
    ws.title = "Resumen"
    ws.merge_cells("A1:B1")
    title = ws["A1"]
    title.value = "AMIGO — Telemetría de uso (CORE)"
    title.fill = fill_title
    title.font = font_title
    title.alignment = align_center
    ws.row_dimensions[1].height = 32

    ws.append(["Campo", "Valor"])
    _style_header_row(ws, 2, 2)
    period_label = (
        "Histórico completo"
        if historico
        else f"{period.get('from') or '—'} → {period.get('to') or '—'}"
    )
    rows_resumen = [
        ("Periodo", period_label),
        ("Ámbito", f"Entidad {ent}" if ent else "Nacional (todas)"),
        ("Filtro de fechas activo", "Sí" if (d_from or d_to) else "No"),
    ]
    for k, v in (summary.get("metrics") or {}).items():
        rows_resumen.append((metric_labels.get(k, k), v))
    for label, val in rows_resumen:
        ws.append([label, val])
    _style_body(ws, 3, 2 + len(rows_resumen), 2)
    for r in range(3, 3 + len(rows_resumen)):
        ws.cell(r, 1).font = font_bold
    _widths(ws, [36, 42])

    # Eventos
    ws2 = wb.create_sheet("Eventos")
    event_headers = [
        ("evento_id", "ID evento"),
        ("fecha", "Fecha"),
        ("tipo_evento", "Tipo de evento"),
        ("sesion_id", "ID sesión"),
        ("cve_ent", "Entidad"),
        ("cve_mun", "Municipio"),
        ("recurso_tipo", "Tipo de recurso"),
        ("recurso_clave", "Clave recurso"),
        ("recurso_nombre", "Nombre recurso"),
        ("metadata", "Metadata"),
        ("duracion_ms", "Duración (ms)"),
        ("status_code", "Código HTTP"),
    ]
    ws2.append([h[1] for h in event_headers])
    _style_header_row(ws2, 1, len(event_headers))
    for ev in events:
        ws2.append([ev.get(h[0]) for h in event_headers])
    if events:
        _style_body(ws2, 2, 1 + len(events), len(event_headers))
    _widths(ws2, [12, 24, 22, 38, 10, 12, 16, 28, 36, 28, 14, 12])
    if events:
        ws2.auto_filter.ref = ws2.dimensions

    # Tops
    for sheet_name, key, title_es in (
        ("Top indicadores", "top_indicadores", "Top indicadores"),
        ("Top capas", "top_capas", "Top capas"),
    ):
        wsx = wb.create_sheet(sheet_name[:31])
        wsx.append(["Nombre", "Clave", "Cantidad"])
        _style_header_row(wsx, 1, 3)
        data_rows = summary.get(key) or []
        for r in data_rows:
            wsx.append([r.get("nombre"), r.get("clave"), r.get("n")])
        if data_rows:
            _style_body(wsx, 2, 1 + len(data_rows), 3)
        _widths(wsx, [40, 32, 12])

    ws5 = wb.create_sheet("Exportaciones")
    ws5.append(["Formato", "Cantidad"])
    _style_header_row(ws5, 1, 2)
    exp_rows = summary.get("exports_by_format") or []
    for r in exp_rows:
        ws5.append([r.get("formato"), r.get("n")])
    if exp_rows:
        _style_body(ws5, 2, 1 + len(exp_rows), 2)
    _widths(ws5, [18, 12])

    buf = BytesIO()
    wb.save(buf)
    scope = ent or "nacional"
    if historico:
        fname = f"amigo_telemetria_{scope}_historico.xlsx"
    else:
        a = (d_from or date.today()).isoformat()
        b = (d_to or date.today()).isoformat()
        fname = f"amigo_telemetria_{scope}_{a}_{b}.xlsx"
    return fname, buf.getvalue()
