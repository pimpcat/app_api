"""Nacimientos / defunciones — port de nacimientos_vista.php / defunciones_vista.php."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from column_resolver import resolve_column
from ranking import build_top_bottom_response
from tab_municipal import load_tab_municipal_rows
from tables import SCHEMA, T_TAB_MUNICIPAL, T_TAB_NACIONAL, qualified
from utils import quote_ident
from vistas_nacional import ent_key_to_int


def _row_opt(row: Dict[str, Any], keys: Sequence[str]) -> Optional[float]:
    for k in keys:
        if k not in row or row[k] is None or row[k] == "":
            continue
        try:
            return float(row[k])
        except (TypeError, ValueError):
            continue
    return None


def _build_nac_def(
    conn,
    cve_selected: str,
    nom_sel_norm: str,
    *,
    kind: str,
    ranking_size: int = 5,
) -> Dict[str, Any]:
    if kind == "nac":
        nat_key = "naci"
        mun_col = "por_naci_mun"
        por_ent_alias = "por_naci_ent"
        nat_col_cands = (
            "naci",
            "NACI",
            "naci_24",
            "NACI_24",
            "naci24",
            "NACI24",
        )
        por_ent_col_cands = (
            "por_naci_ent",
            "POR_NACI_ENT",
            "por_naci24",
            "POR_NACI24",
            "por_naci_24",
            "POR_NACI_24",
        )
        mun_col_cands = (
            "por_naci_mun",
            "POR_NACI_MUN",
            "porc_naci_2024_redo",
            "PORC_NACI_2024_REDO",
            "por_naci_2024_redo",
            "POR_NACI_2024_REDO",
            "por_naci_2024",
            "POR_NACI_2024",
        )
    else:
        nat_key = "defu"
        mun_col = "por_def_mun"
        por_ent_alias = "por_def_ent"
        nat_col_cands = ("defu", "DEFU", "def_u", "DEF_U")
        por_ent_col_cands = (
            "por_def_ent",
            "POR_DEF_ENT",
            "defu_por",
            "DEFU_POR",
            "por_def_24",
            "POR_DEF_24",
            "por_def24",
            "POR_DEF24",
            "por_defu_24",
            "POR_DEFU_24",
            "por_def_2024",
            "POR_DEF_2024",
        )
        mun_col_cands = (
            "por_def_mun",
            "POR_DEF_MUN",
            "por_def_2024_redo",
            "POR_DEF_2024_REDO",
            "porc_def_2024_redo",
            "PORC_DEF_2024_REDO",
            "por_def_2024",
            "POR_DEF_2024",
        )

    col_ent = resolve_column(conn, SCHEMA, T_TAB_NACIONAL, ("ent", "ENT", "cve_ent", "CVE_ENT"))
    col_nom = resolve_column(
        conn, SCHEMA, T_TAB_NACIONAL, ("nom_ent", "NOM_ENT", "nomgeo", "NOMGEO")
    )
    col_nat = resolve_column(conn, SCHEMA, T_TAB_NACIONAL, nat_col_cands)
    col_por_ent = resolve_column(conn, SCHEMA, T_TAB_NACIONAL, por_ent_col_cands)
    col_est = resolve_column(conn, SCHEMA, T_TAB_NACIONAL, ("estatal", "ESTATAL"))
    col_mun_por = resolve_column(conn, SCHEMA, T_TAB_MUNICIPAL, mun_col_cands)

    missing = []
    if not col_ent:
        missing.append("ent")
    if not col_nom:
        missing.append("nom_ent")
    if not col_nat:
        missing.append(nat_key)
    if not col_por_ent:
        missing.append(por_ent_alias)
    if not col_mun_por:
        missing.append(mun_col)
    if missing:
        raise ValueError("No se encontraron columnas: " + ", ".join(missing))

    est_sql = (
        f", TRIM(t.{quote_ident(col_est)}::text) AS estatal"
        if col_est
        else ", ''::text AS estatal"
    )
    sql_nat = f"""
      SELECT TRIM(t.{quote_ident(col_ent)}::text) AS ent,
             TRIM(t.{quote_ident(col_nom)}::text) AS nom_ent,
             t.{quote_ident(col_nat)} AS {nat_key},
             t.{quote_ident(col_por_ent)} AS {por_ent_alias}
             {est_sql}
        FROM {qualified(T_TAB_NACIONAL)} t
    """
    with conn.cursor() as cur:
        cur.execute(sql_nat)
        nat_rows = cur.fetchall()
    rows = load_tab_municipal_rows(conn, [(mun_col, mun_col_cands, "")])

    states: List[Dict[str, Any]] = []
    por_guerrero = None
    for r in nat_rows:
        ek = ent_key_to_int(r.get("ent"))
        if ek < 1:
            continue
        nm = (r.get("nom_ent") or "").strip()
        if not nm:
            continue
        metric = _row_opt(r, (nat_key,))
        if metric is None:
            continue
        est_raw = (r.get("estatal") or "").strip().lower()
        estatal_si = est_raw == "si" if col_est else ek == 12
        states.append(
            {
                "ent": str(ek).zfill(2),
                "nom_ent": nm,
                nat_key: metric,
                "estatal_si": estatal_si,
            }
        )
        if estatal_si and por_guerrero is None:
            por_guerrero = _row_opt(r, (por_ent_alias,))

    states.sort(key=lambda s: (-(s.get(nat_key) or 0), s.get("nom_ent", "")))
    if not states:
        raise ValueError("No hay filas válidas (ent 01–32) en atlas.tab_nacional.")
    if not rows:
        raise ValueError("No hay filas en atlas.tab_municipal con cve_mun de 3 dígitos.")

    def fmt(r: Dict[str, Any], h: bool) -> Dict[str, Any]:
        return {
            "cve_mun": r["cve_mun"],
            "nom_mun": r["nom_mun"],
            mun_col: r.get(mun_col),
            "highlight": h,
        }

    out = build_top_bottom_response(
        rows, mun_col, cve_selected, nom_sel_norm, fmt, ranking_size=ranking_size
    )
    out["states"] = states
    out["por_entidad_guerrero"] = por_guerrero
    return out


def build_nacimientos_response(
    conn, cve_selected: str, nom_sel_norm: str, *, ranking_size: int = 5
) -> Dict[str, Any]:
    return _build_nac_def(
        conn, cve_selected, nom_sel_norm, kind="nac", ranking_size=ranking_size
    )


def build_defunciones_response(
    conn, cve_selected: str, nom_sel_norm: str, *, ranking_size: int = 5
) -> Dict[str, Any]:
    return _build_nac_def(
        conn, cve_selected, nom_sel_norm, kind="def", ranking_size=ranking_size
    )
