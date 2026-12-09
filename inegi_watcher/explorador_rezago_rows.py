"""CSV nacional CONEVAL IRS 2020 → grado de rezago de la entidad activa."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple

GRADES = ("Muy bajo", "Bajo", "Medio", "Alto", "Muy alto")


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


def _fold(raw: str) -> str:
    text = unicodedata.normalize("NFKD", raw or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text).strip().lower()


def _norm_grade(raw: str) -> Optional[str]:
    folded = _fold(raw)
    if not folded:
        return None
    for grade in GRADES:
        if _fold(grade) == folded:
            return grade
    aliases = {
        "muybajo": "Muy bajo",
        "muy alto": "Muy alto",
        "muyalto": "Muy alto",
    }
    return aliases.get(folded.replace(" ", ""))


def municipal_rezago_rows(
    headers: Sequence[Any],
    rows: Sequence[Sequence[Any]],
    *,
    cve_ent: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Deja ``grado_rezago_social`` (columna ``grs``) solo de la entidad pedida.

    ``clave_municipio`` se normaliza a 5 dígitos: los 2 de la izquierda son
    la entidad y los 3 de la derecha el municipio.
    """
    wanted = _code(cve_ent, 2)
    if len(wanted) != 2 or wanted == "00":
        raise ValueError("CVE_ENT_REQUIRED")
    idx = _header_index(headers)
    mun_i = idx.get("clave_municipio")
    grs_i = idx.get("grs") or idx.get("grado_rezago_social")
    if mun_i is None or grs_i is None:
        raise ValueError(
            "REZAGO_COLUMNS_MISSING: se requieren clave_municipio y grs"
        )
    nom_i = idx.get("municipio")

    staged: Dict[str, Dict[str, Any]] = {}
    stats = {
        "input_rows": 0,
        "kept": 0,
        "dropped_other_entity": 0,
        "dropped_entidad": 0,
        "dropped_incomplete": 0,
        "year": 2020,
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
        grade = _norm_grade(_cell(row, grs_i))
        if grade is None:
            stats["dropped_incomplete"] += 1
            continue
        staged[cve_mun] = {
            "cve_mun": cve_mun,
            "nom_mun": _cell(row, nom_i),
            "grado_rezago_social": grade,
        }

    kept = [staged[k] for k in sorted(staged)]
    stats["kept"] = len(kept)
    return kept, stats
