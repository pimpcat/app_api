"""Escritura a indicadores.valor (AMIGO-NN) desde filas de staging Refresh."""

from __future__ import annotations

import logging
from typing import Any, Optional, Sequence

from amigo.connection_manager import get_connection_manager
from amigo.mold_maps import mold_spec_for_template, resolve_metric_clave
from amigo.session_instance import ent_from_connection_key, get_instance_key
from amigo.territory_resolver import TerritoryResolver

logger = logging.getLogger("amigo.value_writer")


def _norm_ent(cve_ent: str) -> str:
    raw = (cve_ent or "").strip()
    if not raw:
        return ""
    digits = "".join(ch for ch in raw if ch.isdigit())
    return digits.zfill(2)[-2:] if digits else ""


def _lookup_periodo(cur, metrica_clave: str) -> str:
    cur.execute(
        """
        SELECT TRIM(COALESCE(periodo::text, '')) AS p
          FROM indicadores.valor
         WHERE TRIM(metrica_clave::text) = %s
           AND TRIM(COALESCE(periodo::text, '')) <> ''
         LIMIT 1
        """,
        (metrica_clave,),
    )
    row = cur.fetchone() or {}
    return (row.get("p") or "").strip()


def _upsert_one(
    cur,
    *,
    metrica_clave: str,
    nivel: str,
    cve_ent: str,
    cve_mun: Optional[str],
    periodo: str,
    valor: Any,
    carga_id: Optional[int] = None,
) -> str:
    """UPDATE o INSERT. Devuelve 'updated'|'inserted'."""
    mun = (cve_mun or "").strip() or None
    if mun:
        mun = mun.zfill(3)[-3:]
    per = (periodo or "").strip()
    if not per:
        per = _lookup_periodo(cur, metrica_clave)
    val_txt = None if valor is None else str(valor)

    if mun:
        cur.execute(
            """
            UPDATE indicadores.valor
               SET valor = %s,
                   carga_id = COALESCE(%s, carga_id)
             WHERE TRIM(metrica_clave::text) = %s
               AND TRIM(nivel::text) = %s
               AND TRIM(cve_ent::text) = %s
               AND TRIM(cve_mun::text) = %s
               AND TRIM(COALESCE(periodo::text, '')) = %s
            """,
            (val_txt, carga_id, metrica_clave, nivel, cve_ent, mun, per),
        )
    else:
        cur.execute(
            """
            UPDATE indicadores.valor
               SET valor = %s,
                   carga_id = COALESCE(%s, carga_id)
             WHERE TRIM(metrica_clave::text) = %s
               AND TRIM(nivel::text) = %s
               AND TRIM(cve_ent::text) = %s
               AND (cve_mun IS NULL OR TRIM(cve_mun::text) = '')
               AND TRIM(COALESCE(periodo::text, '')) = %s
            """,
            (val_txt, carga_id, metrica_clave, nivel, cve_ent, per),
        )

    if cur.rowcount and cur.rowcount > 0:
        return "updated"

    cur.execute(
        """
        INSERT INTO indicadores.valor
            (metrica_clave, nivel, cve_ent, cve_mun, periodo, valor, carga_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (metrica_clave, nivel, cve_ent, mun, per or None, val_txt, carga_id),
    )
    return "inserted"


def _build_metric_map(
    spec: dict[str, Any], metric_columns: Sequence[str]
) -> list[tuple[str, str, str]]:
    metric_map: list[tuple[str, str, str]] = []
    for col in metric_columns:
        resolved = resolve_metric_clave(col, spec)
        if not resolved:
            continue
        metric_map.append((col, resolved[0], resolved[1]))
    return metric_map


def _build_metric_map_from_mapped(
    spec: dict[str, Any], mapped_metrics: Sequence[dict[str, Any]]
) -> list[tuple[str, str, str]]:
    """
    Usa key/column/aliases del template para resolver metrica_clave,
    pero lee el valor desde resolved_column (nombre real en staging).
    """
    metric_map: list[tuple[str, str, str]] = []
    seen_stg: set[str] = set()
    for m in mapped_metrics:
        staging_col = str(m.get("resolved_column") or m.get("column") or "").strip()
        if not staging_col or staging_col in seen_stg:
            continue
        candidates: list[str] = []
        for c in (
            m.get("key"),
            m.get("column"),
            staging_col,
            *(m.get("aliases") or []),
        ):
            s = str(c or "").strip()
            if s and s not in candidates:
                candidates.append(s)
        hit = None
        for cand in candidates:
            hit = resolve_metric_clave(cand, spec)
            if hit:
                break
        if not hit:
            continue
        seen_stg.add(staging_col)
        metric_map.append((staging_col, hit[0], hit[1]))
    return metric_map


def _connection_for_home(
    cve_ent: Optional[str], connection_key: Optional[str]
) -> tuple[str, str]:
    """Instancia destino vía TerritoryContext. Nunca AMIGO_DEFAULT_ENT."""
    ck = str(connection_key or "").strip()
    if not ck:
        try:
            ck = (get_instance_key() or "").strip()
        except Exception:
            ck = ""

    ent = _norm_ent(cve_ent or "") or ent_from_connection_key(ck)
    if not ent:
        raise LookupError(
            "REFRESH_HOME_ABORT: falta cve_ent; el writer no usa default_ent"
        )

    resolver = TerritoryResolver()
    ctx = resolver.resolve_strict(ent)
    resolved_ent = _norm_ent(ctx.cve_ent)
    resolved_ck = str(ctx.connection_key or "").strip()
    if resolved_ent != ent:
        raise LookupError(
            f"REFRESH_HOME_ABORT: request_ent={ent} != resolved_ent={resolved_ent or '?'}"
        )
    if not resolved_ck:
        raise LookupError(f"REFRESH_HOME_ABORT: sin connection_key para entidad {ent}")
    if ck and _norm_ck_writer(ck) != _norm_ck_writer(resolved_ck):
        raise LookupError(
            f"REFRESH_HOME_ABORT: connection_key={ck} != resuelto={resolved_ck}"
        )
    return resolved_ent, resolved_ck


def _norm_ck_writer(ck: str) -> str:
    return (ck or "").strip().upper().replace("_", "-")


def write_valor_from_staging_rows(
    *,
    template_id: str,
    staging_rows: Sequence[dict[str, Any]],
    metric_columns: Sequence[str] | None = None,
    mapped_metrics: Sequence[dict[str, Any]] | None = None,
    cve_ent: Optional[str] = None,
    connection_key: Optional[str] = None,
    carga_id: Optional[int] = None,
    periodo_override: Optional[str] = None,
) -> dict[str, Any]:
    """
    Molde municipal: cve_mun / nom_mun + métricas.

    - cve_mun 3 dígitos → MUNICIPIO
    - nom_mun Nacional → NACIONAL (cve_ent=00)
    - nom_mun Estatal → ENTIDAD (entidad del nodo)
    """
    spec = mold_spec_for_template(template_id)
    if not spec:
        return {
            "ok": False,
            "skipped": True,
            "reason": f"template_sin_mapa_amigo:{template_id}",
        }

    ent, ck = _connection_for_home(cve_ent, connection_key)
    if mapped_metrics:
        metric_map = _build_metric_map_from_mapped(spec, mapped_metrics)
    else:
        metric_map = _build_metric_map(spec, metric_columns or [])
    if not metric_map:
        return {
            "ok": False,
            "skipped": True,
            "reason": "sin_metricas_mapeadas",
            "columns": list(metric_columns or []),
            "mapped_keys": [
                (m.get("key"), m.get("resolved_column")) for m in (mapped_metrics or [])
            ],
        }

    updated = inserted = skipped = 0
    samples: list[dict[str, Any]] = []

    mgr = get_connection_manager()
    with mgr.instance_connection(ck) as conn:
        with conn.cursor() as cur:
            for row in staging_rows:
                nom = (row.get("nom_mun") or "").strip()
                nom_l = nom.lower()
                cve_raw = (row.get("cve_mun") or "").strip()

                if nom_l == "nacional":
                    nivel, te, tm = "NACIONAL", "00", None
                elif nom_l == "estatal":
                    nivel, te, tm = "ENTIDAD", ent, None
                else:
                    digits = "".join(ch for ch in cve_raw if ch.isdigit())
                    if len(digits) < 1:
                        skipped += 1
                        continue
                    mun = digits.zfill(3)[-3:]
                    if not mun.isdigit():
                        skipped += 1
                        continue
                    nivel, te, tm = "MUNICIPIO", ent, mun

                for col, mclave, periodo in metric_map:
                    val = row.get(col)
                    if val is None or val == "":
                        skipped += 1
                        continue
                    # Periodo fijo del mold_map gana; override solo si el mapa dejó vacío.
                    per = (periodo or periodo_override or "").strip()
                    action = _upsert_one(
                        cur,
                        metrica_clave=mclave,
                        nivel=nivel,
                        cve_ent=te,
                        cve_mun=tm,
                        periodo=per,
                        valor=val,
                        carga_id=carga_id,
                    )
                    if action == "updated":
                        updated += 1
                    else:
                        inserted += 1
                    if len(samples) < 5:
                        samples.append(
                            {
                                "metrica_clave": mclave,
                                "nivel": nivel,
                                "cve_ent": te,
                                "cve_mun": tm,
                                "periodo": per,
                                "valor": val,
                                "action": action,
                            }
                        )
        conn.commit()

    return {
        "ok": True,
        "skipped": False,
        "template_id": template_id,
        "scope": "municipal",
        "core_clave": spec.get("core_clave"),
        "cve_ent": ent,
        "connection_key": ck,
        "metrics": [m[1] for m in metric_map],
        "periodo_override": (periodo_override or "").strip() or None,
        "rows_in": len(staging_rows),
        "upserts_updated": updated,
        "upserts_inserted": inserted,
        "cells_skipped": skipped,
        "samples": samples,
    }


def write_valor_from_nacional_staging_rows(
    *,
    template_id: str,
    staging_rows: Sequence[dict[str, Any]],
    metric_columns: Sequence[str] | None = None,
    mapped_metrics: Sequence[dict[str, Any]] | None = None,
    cve_ent: Optional[str] = None,
    connection_key: Optional[str] = None,
    carga_id: Optional[int] = None,
    periodo_override: Optional[str] = None,
) -> dict[str, Any]:
    """
    Molde nacional: ent / nom_ent + métricas (barras 32 entidades).

    - ent 01–32 → ENTIDAD (cve_ent = ent)
    - nom_ent Nacional → NACIONAL
    - nom_ent Estatal → ENTIDAD del nodo home
    """
    spec = mold_spec_for_template(template_id)
    if not spec:
        return {
            "ok": False,
            "skipped": True,
            "reason": f"template_sin_mapa_amigo:{template_id}",
        }

    home_ent, ck = _connection_for_home(cve_ent, connection_key)
    if mapped_metrics:
        metric_map = _build_metric_map_from_mapped(spec, mapped_metrics)
    else:
        metric_map = _build_metric_map(spec, metric_columns or [])
    if not metric_map:
        return {
            "ok": False,
            "skipped": True,
            "reason": "sin_metricas_mapeadas",
            "columns": list(metric_columns or []),
            "mapped_keys": [
                (m.get("key"), m.get("resolved_column")) for m in (mapped_metrics or [])
            ],
        }

    updated = inserted = skipped = 0
    samples: list[dict[str, Any]] = []

    mgr = get_connection_manager()
    with mgr.instance_connection(ck) as conn:
        with conn.cursor() as cur:
            for row in staging_rows:
                nom = (row.get("nom_ent") or "").strip()
                nom_l = nom.lower()
                ent_raw = (row.get("ent") or "").strip()
                ent_digits = "".join(ch for ch in ent_raw if ch.isdigit())

                if nom_l in ("nacional", "estados unidos mexicanos"):
                    nivel, te = "NACIONAL", "00"
                elif ent_digits and int(ent_digits) == 0:
                    nivel, te = "NACIONAL", "00"
                elif nom_l == "estatal":
                    nivel, te = "ENTIDAD", home_ent
                else:
                    if not ent_digits:
                        skipped += 1
                        continue
                    te = ent_digits.zfill(2)[-2:]
                    try:
                        ei = int(te)
                    except ValueError:
                        skipped += 1
                        continue
                    if ei < 1 or ei > 32:
                        skipped += 1
                        continue
                    nivel = "ENTIDAD"

                for col, mclave, periodo in metric_map:
                    val = row.get(col)
                    if val is None or val == "":
                        skipped += 1
                        continue
                    # Periodo fijo del mold_map gana; override solo si el mapa dejó vacío.
                    per = (periodo or periodo_override or "").strip()
                    action = _upsert_one(
                        cur,
                        metrica_clave=mclave,
                        nivel=nivel,
                        cve_ent=te,
                        cve_mun=None,
                        periodo=per,
                        valor=val,
                        carga_id=carga_id,
                    )
                    if action == "updated":
                        updated += 1
                    else:
                        inserted += 1
                    if len(samples) < 5:
                        samples.append(
                            {
                                "metrica_clave": mclave,
                                "nivel": nivel,
                                "cve_ent": te,
                                "cve_mun": None,
                                "periodo": per,
                                "valor": val,
                                "action": action,
                            }
                        )
        conn.commit()

    return {
        "ok": True,
        "skipped": False,
        "template_id": template_id,
        "scope": "nacional",
        "core_clave": spec.get("core_clave"),
        "cve_ent": home_ent,
        "connection_key": ck,
        "metrics": [m[1] for m in metric_map],
        "rows_in": len(staging_rows),
        "upserts_updated": updated,
        "upserts_inserted": inserted,
        "cells_skipped": skipped,
        "samples": samples,
    }


def fetch_staging_rows(staging_table: str) -> list[dict[str, Any]]:
    """Lee staging Indicator Refresh desde BD atlas."""
    from database import get_db
    from data_refresh.indicator_refresh import _qident
    from data_refresh.names import STAGING_SCHEMA

    stg = _qident(staging_table)
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(f'SELECT * FROM "{STAGING_SCHEMA}"."{stg}"')
            rows = cur.fetchall() or []
    return [dict(r) for r in rows]
