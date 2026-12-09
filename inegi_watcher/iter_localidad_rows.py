"""Filtra el ITER a localidades y normaliza claves. Sin red ni PostGIS."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_IDENT = re.compile(r"^[a-z][a-z0-9_]{0,62}$")

# Etiquetas de fila agregada en NOM_LOC (la captura del censo 2020).
TOTAL_NOM_LOC = frozenset(
    {
        "total de la entidad",
        "total del municipio",
        "total de municipio",
    }
)

_ENT_HEADERS = frozenset(
    {"entidad", "ent", "cve_ent", "cveent", "cve_entidad"}
)
_MUN_HEADERS = frozenset({"mun", "cve_mun", "cvemun"})
_LOC_HEADERS = frozenset({"loc", "cve_loc", "cveloc"})
_GEO_HEADERS = frozenset({"cvegeo", "cve_geo"})
_NOM_LOC_HEADERS = frozenset({"nom_loc", "nomloc"})


def workbook_kind(names: Sequence[str]) -> str:
    """wrapper = ZIP que contiene un .xlsx; ooxml = el .xlsx mismo (aunque el nombre diga .zip)."""
    low = [str(n or "").replace("\\", "/").lower() for n in names]
    if any(n.endswith(".xlsx") and "diccionario" not in n and not n.endswith("/") for n in low):
        return "wrapper"
    if any(n == "xl/workbook.xml" or n.startswith("xl/") for n in low):
        return "ooxml"
    return "other"


def fold_label(value: Any) -> str:
    raw = unicodedata.normalize("NFKD", "" if value is None else str(value))
    ascii_only = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_only).strip().casefold()


def sql_column_name(header: Any) -> str:
    folded = fold_label(header).replace(" ", "_")
    name = re.sub(r"[^a-z0-9_]+", "_", folded).strip("_")
    if not name:
        name = "col"
    if name[0].isdigit():
        name = "c_" + name
    name = name[:63]
    if not _IDENT.match(name):
        name = "col"
    return name


def code_text(value: Any, width: int) -> str:
    """Conserva ceros a la izquierda si el XLSX trae texto; rellena si Excel lo hizo número."""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, float):
        if value != value:
            return ""
        if value.is_integer():
            value = int(value)
        else:
            text = str(value).strip()
            return text.zfill(width) if text.isdigit() else text
    if isinstance(value, int):
        return str(value).zfill(width)
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    if text.isdigit():
        return text.zfill(width)
    return text


def cell_text(value: Any) -> Optional[str]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        if value != value:
            return None
        if value.is_integer():
            return str(int(value))
        text = format(value, "f").rstrip("0").rstrip(".")
        return text or None
    if isinstance(value, int):
        return str(value)
    text = str(value).strip()
    return text or None


def _unique_names(headers: Sequence[Any]) -> List[str]:
    out: List[str] = []
    seen: Dict[str, int] = {}
    for header in headers:
        base = sql_column_name(header)
        n = seen.get(base, 0) + 1
        seen[base] = n
        name = base if n == 1 else f"{base}_{n}"[:63]
        out.append(name)
    return out


def _first_index(names: Sequence[str], wanted: Iterable[str]) -> Optional[int]:
    pool = set(wanted)
    for i, name in enumerate(names):
        if name in pool:
            return i
    return None


def iter_locality_rows(
    headers: Sequence[Any],
    data_rows: Iterable[Sequence[Any]],
    *,
    cve_ent: str,
) -> Tuple[List[str], List[Dict[str, Optional[str]]], Dict[str, int]]:
    """
    Devuelve (columnas, filas de localidad, conteos).

    Quita «Total de la Entidad», «Total del Municipio» y MUN 000.
    También quita LOC 0000: en el ITER esa clave es el total, no una localidad.
    """
    cve = code_text(cve_ent, 2)
    if len(cve) != 2 or not cve.isdigit():
        raise ValueError(f"ITER_CVE_ENT:{cve_ent!r}")

    names = _unique_names(headers)
    idx_ent = _first_index(names, _ENT_HEADERS)
    idx_mun = _first_index(names, _MUN_HEADERS)
    idx_loc = _first_index(names, _LOC_HEADERS)
    idx_nom = _first_index(names, _NOM_LOC_HEADERS)
    idx_geo = _first_index(names, _GEO_HEADERS)
    if idx_nom is None or idx_mun is None or (idx_loc is None and idx_geo is None):
        raise ValueError(
            "ITER_HEADERS_MISSING: hacen falta NOM_LOC, MUN y LOC (o CVEGEO)"
        )

    columns: List[str] = []
    for name in names:
        if name not in columns:
            columns.append(name)
    for extra in ("cve_ent", "cve_mun", "cve_loc", "cvegeo"):
        if extra not in columns:
            columns.append(extra)

    stats = {
        "input_rows": 0,
        "kept": 0,
        "dropped_nom_loc": 0,
        "dropped_mun_000": 0,
        "dropped_loc_0000": 0,
        "dropped_other_ent": 0,
        "dropped_incomplete": 0,
    }
    out: List[Dict[str, Optional[str]]] = []

    for raw in data_rows:
        stats["input_rows"] += 1
        cells = list(raw) if raw is not None else []
        if len(cells) < len(names):
            cells.extend([None] * (len(names) - len(cells)))

        ent = code_text(cells[idx_ent], 2) if idx_ent is not None else ""
        mun = code_text(cells[idx_mun], 3) if idx_mun is not None else ""
        loc = code_text(cells[idx_loc], 4) if idx_loc is not None else ""
        geo = code_text(cells[idx_geo], 9) if idx_geo is not None else ""
        if (not ent or not mun or not loc) and len(geo) == 9 and geo.isdigit():
            ent = ent or geo[:2]
            mun = mun or geo[2:5]
            loc = loc or geo[5:9]

        nom = fold_label(cells[idx_nom] if idx_nom is not None else "")
        if nom in TOTAL_NOM_LOC:
            stats["dropped_nom_loc"] += 1
            continue
        if mun == "000":
            stats["dropped_mun_000"] += 1
            continue
        if loc == "0000":
            stats["dropped_loc_0000"] += 1
            continue
        if not ent or not mun or not loc:
            stats["dropped_incomplete"] += 1
            continue
        if ent != cve:
            stats["dropped_other_ent"] += 1
            continue

        built = f"{ent}{mun}{loc}"
        if len(built) == 9 and built.isdigit():
            geo = built

        row: Dict[str, Optional[str]] = {}
        for i, name in enumerate(names):
            if name in _ENT_HEADERS:
                row[name] = ent
            elif name in _MUN_HEADERS:
                row[name] = mun
            elif name in _LOC_HEADERS:
                row[name] = loc
            elif name in _GEO_HEADERS:
                row[name] = geo
            else:
                row[name] = cell_text(cells[i])
        row["cve_ent"] = ent
        row["cve_mun"] = mun
        row["cve_loc"] = loc
        row["cvegeo"] = geo
        out.append(row)
        stats["kept"] += 1

    return columns, out, stats
