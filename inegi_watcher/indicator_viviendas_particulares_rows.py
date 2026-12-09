"""Totales municipales de viviendas a partir del ITER. Sin red ni PostGIS."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from inegi_watcher.iter_localidad_rows import (
    _first_index,
    _unique_names,
    cell_text,
    code_text,
    fold_label,
)

_TOT_MUN = frozenset({"total del municipio", "total de municipio"})
_TOT_ENT = frozenset({"total de la entidad"})
_ENT = frozenset({"entidad", "ent", "cve_ent", "cveent", "cve_entidad"})
_MUN = frozenset({"mun", "cve_mun", "cvemun"})
_LOC = frozenset({"loc", "cve_loc", "cveloc"})
_GEO = frozenset({"cvegeo", "cve_geo"})
_NOM_LOC = frozenset({"nom_loc", "nomloc"})
_NOM_MUN = frozenset({"nom_mun", "nommun", "nom_municipio"})
_HAB = ("vivpar_hab",)
_TOT = ("tvivpar", "tvivparhab", "totvivpar")


def _at(row: Sequence[Any], idx: Optional[int]) -> Any:
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def _count(value: Any) -> Optional[int]:
    text = cell_text(value)
    if text is None:
        return None
    folded = fold_label(text)
    if folded in {"*", "n/d", "nd", "na", ""}:
        return None
    cleaned = text.replace(",", "").replace(" ", "")
    if cleaned.endswith(".0") and cleaned[:-2].isdigit():
        cleaned = cleaned[:-2]
    if cleaned.isdigit():
        return int(cleaned)
    return None


def municipal_vivienda_rows(
    headers: Sequence[Any],
    data_rows: Iterable[Sequence[Any]],
    *,
    cve_ent: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """Municipios de la entidad: LOC 0000, sin total de la entidad ni localidades.

    ``vivpar_hab`` sale de VIVPAR_HAB.
    ``tvivpar`` sale de TVIVPAR (si no está, de TVIVPARHAB).
    """
    cve = code_text(cve_ent, 2)
    if len(cve) != 2 or not cve.isdigit():
        raise ValueError(f"ITER_CVE_ENT:{cve_ent!r}")

    names = _unique_names(headers)
    idx_ent = _first_index(names, _ENT)
    idx_mun = _first_index(names, _MUN)
    idx_loc = _first_index(names, _LOC)
    idx_geo = _first_index(names, _GEO)
    idx_nom_loc = _first_index(names, _NOM_LOC)
    idx_nom_mun = _first_index(names, _NOM_MUN)
    idx_hab = _first_index(names, _HAB)
    idx_tot = _first_index(names, _TOT)
    if idx_mun is None or idx_hab is None or idx_tot is None:
        raise ValueError(
            "VIVIENDAS_COLUMNS_MISSING: hacen falta MUN, VIVPAR_HAB y TVIVPAR"
        )

    stats = {
        "input_rows": 0,
        "kept": 0,
        "dropped_other_entity": 0,
        "dropped_entidad": 0,
        "dropped_localidad": 0,
        "dropped_incomplete": 0,
    }
    by_mun: Dict[str, Dict[str, Any]] = {}
    for row in data_rows:
        stats["input_rows"] += 1
        values = list(row)
        ent = code_text(_at(values, idx_ent), 2)
        mun = code_text(_at(values, idx_mun), 3)
        loc = code_text(_at(values, idx_loc), 4)
        geo = code_text(_at(values, idx_geo), 9)
        if len(geo) >= 9 and geo.isdigit():
            ent = ent or geo[:2]
            mun = mun or geo[2:5]
            loc = loc or geo[5:9]
        nom_loc = fold_label(_at(values, idx_nom_loc))
        if ent and ent != cve:
            stats["dropped_other_entity"] += 1
            continue
        if nom_loc in _TOT_ENT or mun == "000":
            stats["dropped_entidad"] += 1
            continue
        if not mun or len(mun) != 3:
            stats["dropped_incomplete"] += 1
            continue
        is_total = loc == "0000" or (not loc and nom_loc in _TOT_MUN)
        if not is_total:
            stats["dropped_localidad"] += 1
            continue
        nom_mun = cell_text(_at(values, idx_nom_mun)) or ""
        if fold_label(nom_mun) in _TOT_MUN or fold_label(nom_mun) in _TOT_ENT:
            nom_mun = ""
        by_mun[mun] = {
            "cve_mun": mun,
            "nom_mun": nom_mun,
            "vivpar_hab": _count(_at(values, idx_hab)),
            "tvivpar": _count(_at(values, idx_tot)),
        }
        stats["kept"] += 1

    rows = [by_mun[k] for k in sorted(by_mun)]
    stats["kept"] = len(rows)
    return rows, stats
