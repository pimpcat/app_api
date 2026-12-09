"""CSV nacional CONEVAL → municipios de la entidad activa, año más reciente."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

_YEAR = re.compile(r"(?:19|20)\d{2}")


def _header_index(headers: Sequence[Any]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for i, raw in enumerate(headers):
        key = re.sub(r"[^a-z0-9_]+", "", str(raw or "").strip().lower())
        if key and key not in out:
            out[key] = i
    return out


def _cell(row: Sequence[Any], idx: Optional[int]) -> str:
    if idx is None or idx >= len(row) or row[idx] is None:
        return ""
    return str(row[idx]).strip()


def _code(raw: str, width: int) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if not digits:
        return ""
    if len(digits) > width:
        digits = digits[-width:]
    return digits.zfill(width)


def _year(raw: str) -> Optional[int]:
    hit = _YEAR.search(raw or "")
    if not hit:
        return None
    return int(hit.group(0))


def _count(raw: str) -> Optional[int]:
    text = (raw or "").strip()
    if not text:
        return None
    folded = text.lower().replace(" ", "")
    if folded in {"*", "n/d", "nd", "na", "null", "none", "-"}:
        return None
    text = text.replace(",", "").replace(" ", "")
    try:
        num = float(text)
    except ValueError:
        return None
    if num != num:
        return None
    return int(round(num))


def municipal_pobreza_rows(
    headers: Sequence[Any],
    rows: Sequence[Sequence[Any]],
    *,
    cve_ent: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Deja ``pob_pobre`` del año más reciente, solo de la entidad pedida.

    ``clave_municipio`` se normaliza a 5 dígitos: los 2 de la izquierda son
    la entidad y los 3 de la derecha el municipio.
    """
    wanted = _code(cve_ent, 2)
    if len(wanted) != 2 or wanted == "00":
        raise ValueError("CVE_ENT_REQUIRED")
    idx = _header_index(headers)
    mun_i = idx.get("clave_municipio")
    pob_i = idx.get("pobreza_poblacion")
    if mun_i is None or pob_i is None:
        raise ValueError(
            "POBREZA_COLUMNS_MISSING: se requieren clave_municipio y pobreza_poblacion"
        )
    nom_i = idx.get("municipio")
    per_i = idx.get("periodo")

    staged: List[Dict[str, Any]] = []
    stats = {
        "input_rows": 0,
        "kept": 0,
        "dropped_other_entity": 0,
        "dropped_other_year": 0,
        "dropped_entidad": 0,
        "dropped_incomplete": 0,
        "year": None,
    }
    for row in rows:
        if row is None:
            continue
        stats["input_rows"] += 1
        mun5 = _code(_cell(row, mun_i), 5)
        if len(mun5) != 5:
            stats["dropped_incomplete"] += 1
            continue
        ent = mun5[:2]
        cve_mun = mun5[2:]
        if ent != wanted:
            stats["dropped_other_entity"] += 1
            continue
        if cve_mun == "000":
            stats["dropped_entidad"] += 1
            continue
        year = _year(_cell(row, per_i)) if per_i is not None else None
        pob = _count(_cell(row, pob_i))
        if pob is None:
            stats["dropped_incomplete"] += 1
            continue
        staged.append(
            {
                "cve_mun": cve_mun,
                "nom_mun": _cell(row, nom_i),
                "pob_pobre": pob,
                "year": year,
            }
        )

    years = [r["year"] for r in staged if r["year"] is not None]
    latest = max(years) if years else None
    stats["year"] = latest
    by_mun: Dict[str, Dict[str, Any]] = {}
    for row in staged:
        if latest is not None and row["year"] != latest:
            stats["dropped_other_year"] += 1
            continue
        by_mun[row["cve_mun"]] = {
            "cve_mun": row["cve_mun"],
            "nom_mun": row["nom_mun"],
            "pob_pobre": row["pob_pobre"],
        }
    kept = [by_mun[k] for k in sorted(by_mun)]
    stats["kept"] = len(kept)
    return kept, stats
