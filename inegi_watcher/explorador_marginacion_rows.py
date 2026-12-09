"""Base municipal CONAPO → grado de marginación de la entidad activa."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple

GRADES = ("Muy bajo", "Bajo", "Medio", "Alto", "Muy alto")
_GM = re.compile(r"^gm_?((?:19|20)\d{2})$", re.I)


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
    if not folded or folded in {"—", "-", "n/d", "nd", "na", "null", "none"}:
        return None
    for grade in GRADES:
        if _fold(grade) == folded:
            return grade
    return None


def _gm_column(idx: Dict[str, int], *, year: Optional[int]) -> Optional[int]:
    if year is not None:
        for key in (f"gm_{year}", f"gm{year}"):
            if key in idx:
                return idx[key]
    # Cualquier GM_YYYY; si hay varios, el de mayor año.
    best: Optional[Tuple[int, int]] = None
    for key, col in idx.items():
        hit = _GM.match(key)
        if not hit:
            continue
        y = int(hit.group(1))
        if best is None or y > best[0]:
            best = (y, col)
    if best is not None:
        return best[1]
    for alias in ("grado_marginacion", "grad_marg", "gm"):
        if alias in idx:
            return idx[alias]
    return None


def municipal_marginacion_rows(
    headers: Sequence[Any],
    rows: Sequence[Sequence[Any]],
    *,
    cve_ent: str,
    year: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Deja ``grado_marginacion`` (columna ``GM_YYYY``) solo de la entidad pedida.

    ``CVE_MUN`` se normaliza a 5 dígitos: los 2 de la izquierda son la entidad
    y los 3 de la derecha el municipio.
    """
    wanted = _code(cve_ent, 2)
    if len(wanted) != 2 or wanted == "00":
        raise ValueError("CVE_ENT_REQUIRED")
    idx = _header_index(headers)
    mun_i = idx.get("cve_mun") or idx.get("cvemun")
    gm_i = _gm_column(idx, year=year)
    if mun_i is None or gm_i is None:
        raise ValueError(
            "MARGINACION_COLUMNS_MISSING: se requieren CVE_MUN y GM_YYYY"
        )
    nom_i = idx.get("nom_mun") or idx.get("nommun") or idx.get("municipio")
    ent_i = idx.get("cve_ent") or idx.get("cveent")

    staged: Dict[str, Dict[str, Any]] = {}
    stats = {
        "input_rows": 0,
        "kept": 0,
        "dropped_other_entity": 0,
        "dropped_nacional": 0,
        "dropped_entidad": 0,
        "dropped_incomplete": 0,
        "year": year,
    }
    for row in rows:
        if row is None:
            continue
        stats["input_rows"] += 1
        nom_probe = _fold(_cell(row, nom_i) if nom_i is not None else "")
        ent_raw = _cell(row, ent_i) if ent_i is not None else ""
        if nom_probe == "nacional" or _fold(ent_raw) == "nacional":
            stats["dropped_nacional"] += 1
            continue
        mun5 = _code(_cell(row, mun_i), 5)
        if len(mun5) != 5:
            # A veces solo viene CVE_ENT + CVE_MUN de 3 dígitos.
            ent2 = _code(ent_raw, 2)
            mun3 = _code(_cell(row, mun_i), 3)
            if len(ent2) == 2 and len(mun3) == 3:
                mun5 = ent2 + mun3
            else:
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
        grade = _norm_grade(_cell(row, gm_i))
        if grade is None:
            stats["dropped_incomplete"] += 1
            continue
        staged[cve_mun] = {
            "cve_mun": cve_mun,
            "nom_mun": _cell(row, nom_i),
            "grado_marginacion": grade,
        }

    kept = [staged[k] for k in sorted(staged)]
    stats["kept"] = len(kept)
    return kept, stats
