"""CPV Educación 04 (entidad+EUM) + prev alfabetismo → moldes socio_analfabetismo."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.cpv_abbr import cve_ent_from_profile
from inegi_watcher.indicator_analfabetismo_fetch import latest_analfabetismo_paths
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_analfabetismo import (
    PACKAGE_PREFIX,
    TEMPLATE_ID,
    TEMPLATE_ID_NACIONAL,
)
from inegi_watcher.territory import require_territory

logger = logging.getLogger(__name__)

_FECHA_ELAB_RE = re.compile(
    r"Fecha\s+de\s+elaboraci[oó]n\s*:\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})",
    re.I,
)
_ENT_RE = re.compile(r"^(\d{2})\s+(.+)$")
_MUN_RE = re.compile(r"^(\d{3})\s+(.+)$")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pad2(v: Any) -> str:
    s = re.sub(r"\D", "", str(v or ""))
    return s.zfill(2)[-2:] if s else ""


def _pad3(v: Any) -> str:
    s = re.sub(r"\D", "", str(v or ""))
    return s.zfill(3)[-3:] if s else ""


def _round1(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return round(float(str(v).replace(",", ".")), 1)
    except (TypeError, ValueError):
        return None


def _tasa(analf: Any, pob: Any) -> Optional[float]:
    try:
        a = float(str(analf).replace(",", ""))
        p = float(str(pob).replace(",", ""))
    except (TypeError, ValueError):
        return None
    if p <= 0:
        return None
    return round((a / p) * 100.0, 1)


def _norm(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "").strip())


def _fold(v: Any) -> str:
    return (
        _norm(v)
        .casefold()
        .replace("á", "a")
        .replace("é", "e")
        .replace("í", "i")
        .replace("ó", "o")
        .replace("ú", "u")
        .replace("ñ", "n")
    )


def parse_fecha_elaboracion_xlsx(xlsx_path: Path, *, sheet_hints: Optional[Iterable[str]] = None) -> Optional[str]:
    try:
        from openpyxl import load_workbook

        wb = load_workbook(xlsx_path, read_only=True, data_only=True)
        sheet = None
        for h in [str(x).strip() for x in (sheet_hints or ["04"]) if str(x).strip()]:
            if h in wb.sheetnames:
                sheet = wb[h]
                break
        if sheet is None:
            sheet = wb[wb.sheetnames[0]]
        for row in sheet.iter_rows(min_row=1, max_row=8, max_col=4, values_only=True):
            for cell in row:
                if not cell:
                    continue
                m = _FECHA_ELAB_RE.search(str(cell))
                if m:
                    raw = m.group(1).replace("-", "/")
                    parts = raw.split("/")
                    if len(parts) == 3:
                        d, mo, y = parts
                        if len(y) == 2:
                            y = f"20{y}"
                        return f"{int(d):02d}/{int(mo):02d}/{y}"
                    return raw
        wb.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("fecha elaboración Educación analfabetismo: %s", exc)
    return None


def _pick_sheet(wb: Any, sheet_hints: Optional[Iterable[str]]) -> str:
    hints = [str(h).strip() for h in (sheet_hints or ["04"]) if str(h).strip()]
    for h in hints:
        for name in wb.sheetnames:
            if name.strip() == h or name.strip().startswith(h):
                return name
    # Fallback: hoja cuyo título mencione alfabetismo
    for name in wb.sheetnames:
        try:
            sh = wb[name]
            blob = " ".join(
                str(c or "")
                for row in sh.iter_rows(min_row=1, max_row=6, max_col=4, values_only=True)
                for c in row
            ).casefold()
            if "alfabet" in blob:
                return name
        except Exception:  # noqa: BLE001
            continue
    raise ValueError(f"SHEET_04_NOT_FOUND:{getattr(wb, 'sheetnames', None)}")


def _find_header_cols_openpyxl(rows: List[Tuple[Any, ...]]) -> Dict[str, int]:
    """Resuelve índices por etiqueta (agnóstico a letra de columna).

    Ignora celdas largas de título (p. ej. fila descriptiva) para no confundir
    «Población de 15… por municipio…» con la columna de población.
    """
    pob_idx: Optional[int] = None
    analf_idx: Optional[int] = None
    sexo_idx: Optional[int] = None
    grp_idx: Optional[int] = None
    mun_idx: Optional[int] = None
    ent_idx: Optional[int] = None

    for row in rows[:12]:
        for i, cell in enumerate(row):
            f = _fold(cell)
            if not f or len(f) > 64:
                continue
            if pob_idx is None and f.startswith("poblacion de 15"):
                pob_idx = i
            if analf_idx is None and f == "analfabeta":
                analf_idx = i
            if sexo_idx is None and f == "sexo":
                sexo_idx = i
            if grp_idx is None and f.startswith("grupos quinquenales"):
                grp_idx = i
            if mun_idx is None and f == "municipio":
                mun_idx = i
            if ent_idx is None and f.startswith("entidad federativa"):
                ent_idx = i

    if pob_idx is None or analf_idx is None:
        raise ValueError(
            f"HEADER_COLS_MISSING:pob={pob_idx} analf={analf_idx} sample={rows[:8]!r}"
        )
    return {
        "pob": pob_idx,
        "analf": analf_idx,
        "sexo": sexo_idx if sexo_idx is not None else 2,
        "grp": grp_idx if grp_idx is not None else 3,
        "mun": mun_idx if mun_idx is not None else 1,
        "ent": ent_idx if ent_idx is not None else 0,
    }


def extract_municipal_tasas_from_educacion(
    xlsx_path: Path,
    *,
    sheet_hints: Optional[Iterable[str]] = None,
    mun_total_label: str = "Total",
) -> Tuple[List[Dict[str, Any]], Optional[float], Dict[str, Any]]:
    """
    Hoja 04 entidad: Sexo=Total, Grupos=Total.
    Municipio 'Total' → tasa estatal; resto → municipios (cve en 3 dígitos).
    tasa = Analfabeta / Población 15+ * 100 (1 decimal).
    """
    from openpyxl import load_workbook

    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    sheet_name = _pick_sheet(wb, sheet_hints)
    sh = wb[sheet_name]
    header_rows = list(sh.iter_rows(min_row=1, max_row=12, max_col=16, values_only=True))
    cols = _find_header_cols_openpyxl(header_rows)

    rows_out: List[Dict[str, Any]] = []
    estatal: Optional[float] = None
    total_label = _fold(mun_total_label) or "total"

    for row in sh.iter_rows(min_row=1, max_col=max(cols.values()) + 1, values_only=True):
        sexo = _norm(row[cols["sexo"]] if len(row) > cols["sexo"] else None)
        grp = _norm(row[cols["grp"]] if len(row) > cols["grp"] else None)
        if sexo != "Total" or grp != "Total":
            continue
        mun_raw = _norm(row[cols["mun"]] if len(row) > cols["mun"] else None)
        if not mun_raw:
            continue
        pob = row[cols["pob"]] if len(row) > cols["pob"] else None
        analf = row[cols["analf"]] if len(row) > cols["analf"] else None
        tasa = _tasa(analf, pob)
        if _fold(mun_raw) == total_label:
            estatal = tasa
            continue
        m = _MUN_RE.match(mun_raw)
        if not m:
            # A veces solo código
            digits = _pad3(mun_raw)
            if not digits or digits == "000":
                continue
            rows_out.append(
                {
                    "cve_mun": digits,
                    "nom_mun": "",
                    "tasa_an_red": tasa,
                }
            )
            continue
        rows_out.append(
            {
                "cve_mun": m.group(1),
                "nom_mun": m.group(2).strip(),
                "tasa_an_red": tasa,
            }
        )

    wb.close()
    rows_out.sort(key=lambda r: int(r["cve_mun"]))
    stats = {
        "sheet": sheet_name,
        "municipalities": len(rows_out),
        "estatal_tasa": estatal,
        "cols": cols,
    }
    return rows_out, estatal, stats


def extract_nacional_tasas_from_eum(
    xlsx_path: Path,
    *,
    sheet_hints: Optional[Iterable[str]] = None,
) -> Tuple[List[Dict[str, Any]], Optional[float], Dict[str, Any]]:
    """
    Hoja 04 EUM: Sexo=Total, Grupos=Total.
    'Estados Unidos Mexicanos' → nacional; 'NN Nombre' → entidades.
    """
    from openpyxl import load_workbook

    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    sheet_name = _pick_sheet(wb, sheet_hints)
    sh = wb[sheet_name]
    header_rows = list(sh.iter_rows(min_row=1, max_row=12, max_col=16, values_only=True))
    cols = _find_header_cols_openpyxl(header_rows)
    # En EUM no hay municipio: sexo/grupos suelen ser col 1/2
    if cols.get("mun") == 1 and cols.get("sexo") == 2:
        # entidad workbook: ok
        pass
    # Reajustar si el header EUM puso sexo en col B (índice 1)
    # _find_header_cols ya lo detecta por etiqueta.

    rows_out: List[Dict[str, Any]] = []
    nacional: Optional[float] = None

    for row in sh.iter_rows(min_row=1, max_col=max(cols.values()) + 1, values_only=True):
        # EUM: Entidad | Sexo | Grupos | Pob | …
        sexo_i = cols["sexo"]
        grp_i = cols["grp"]
        # Si el libro EUM no tiene Municipio, Sexo suele estar en índice 1
        ent_raw = _norm(row[cols["ent"]] if len(row) > cols["ent"] else None)
        sexo = _norm(row[sexo_i] if len(row) > sexo_i else None)
        grp = _norm(row[grp_i] if len(row) > grp_i else None)
        if not ent_raw:
            continue
        if sexo != "Total" or grp != "Total":
            continue
        pob = row[cols["pob"]] if len(row) > cols["pob"] else None
        analf = row[cols["analf"]] if len(row) > cols["analf"] else None
        tasa = _tasa(analf, pob)
        if _fold(ent_raw) == "estados unidos mexicanos":
            nacional = tasa
            continue
        m = _ENT_RE.match(ent_raw)
        if not m:
            continue
        rows_out.append(
            {
                "ent": m.group(1),
                "nom_ent": m.group(2).strip(),
                "tasa_an2020": tasa,
            }
        )

    wb.close()
    rows_out.sort(key=lambda r: int(r["ent"]))
    stats = {
        "sheet": sheet_name,
        "entities": len(rows_out),
        "nacional_tasa": nacional,
        "cols": cols,
    }
    return rows_out, nacional, stats


def _find_header_cols_xlrd(sh: Any) -> Dict[str, int]:
    """2010 Basico: multi-fila; Total bajo Población / Analfabeta."""
    pob_parent: Optional[int] = None
    analf_parent: Optional[int] = None
    grp_idx: Optional[int] = None
    ent_idx: Optional[int] = None
    for r in range(min(12, sh.nrows)):
        for c in range(min(14, sh.ncols)):
            f = _fold(sh.cell_value(r, c))
            if not f or len(f) > 64:
                continue
            if pob_parent is None and f.startswith("poblacion de 15"):
                pob_parent = c
            if analf_parent is None and f == "analfabeta":
                analf_parent = c
            if grp_idx is None and f.startswith("grupos quinquenales"):
                grp_idx = c
            if ent_idx is None and f.startswith("entidad federativa"):
                ent_idx = c

    if pob_parent is None or analf_parent is None:
        raise ValueError(
            f"PREV_HEADER_MISSING:pob={pob_parent} analf={analf_parent}"
        )

    # Subcolumna Total: misma col del padre o la primera 'Total' bajo el bloque
    def _total_under(parent: int) -> int:
        for r in range(min(12, sh.nrows)):
            for c in range(parent, min(parent + 3, sh.ncols)):
                if _fold(sh.cell_value(r, c)) == "total":
                    # Prefer cells under the parent block
                    if c >= parent:
                        return c
        return parent

    return {
        "pob": _total_under(pob_parent),
        "analf": _total_under(analf_parent),
        "grp": grp_idx if grp_idx is not None else 1,
        "ent": ent_idx if ent_idx is not None else 0,
        "pob_parent": pob_parent,
        "analf_parent": analf_parent,
    }


def extract_prev_tasas_from_alfabetismo(
    path: Path,
) -> Tuple[List[Dict[str, Any]], Optional[float], Dict[str, Any]]:
    """Prev_latest XLS/XLSX: Grupos=Total; 32 ents + Estados Unidos Mexicanos."""
    data = path.read_bytes()
    if data[:2] == b"PK":
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        sh = wb[wb.sheetnames[0]]
        # Reusar lógica xl-like via values
        rows = list(sh.iter_rows(min_row=1, max_col=14, values_only=True))
        # Fake xlrd-like finder on tuples
        class _Fake:
            nrows = len(rows)
            ncols = 14

            def cell_value(self, r, c):
                if r >= len(rows) or c >= len(rows[r]):
                    return ""
                return rows[r][c]

        cols = _find_header_cols_xlrd(_Fake())
        rows_out: List[Dict[str, Any]] = []
        nacional: Optional[float] = None
        for row in rows:
            ent_raw = _norm(row[cols["ent"]] if len(row) > cols["ent"] else None)
            grp = _norm(row[cols["grp"]] if len(row) > cols["grp"] else None)
            if not ent_raw or grp != "Total":
                continue
            pob = row[cols["pob"]] if len(row) > cols["pob"] else None
            analf = row[cols["analf"]] if len(row) > cols["analf"] else None
            tasa = _tasa(analf, pob)
            if _fold(ent_raw) == "estados unidos mexicanos":
                nacional = tasa
                continue
            m = _ENT_RE.match(ent_raw)
            if not m:
                continue
            rows_out.append(
                {
                    "ent": m.group(1),
                    "nom_ent": m.group(2).strip(),
                    "tasa_an2010": tasa,
                }
            )
        sheet0 = wb.sheetnames[0]
        wb.close()
        rows_out.sort(key=lambda r: int(r["ent"]))
        return (
            rows_out,
            nacional,
            {
                "sheet": sheet0,
                "cols": cols,
                "entities": len(rows_out),
                "nacional_tasa": nacional,
            },
        )

    import xlrd

    book = xlrd.open_workbook(file_contents=data)
    sh = book.sheet_by_index(0)
    cols = _find_header_cols_xlrd(sh)
    rows_out = []
    nacional = None
    for r in range(sh.nrows):
        ent_raw = _norm(sh.cell_value(r, cols["ent"]))
        grp = _norm(sh.cell_value(r, cols["grp"]))
        if not ent_raw or grp != "Total":
            continue
        pob = sh.cell_value(r, cols["pob"])
        analf = sh.cell_value(r, cols["analf"])
        tasa = _tasa(analf, pob)
        if _fold(ent_raw) == "estados unidos mexicanos":
            nacional = tasa
            continue
        m = _ENT_RE.match(ent_raw)
        if not m:
            continue
        rows_out.append(
            {
                "ent": m.group(1),
                "nom_ent": m.group(2).strip(),
                "tasa_an2010": tasa,
            }
        )
    rows_out.sort(key=lambda r: int(r["ent"]))
    stats = {
        "sheet": book.sheet_names()[0],
        "cols": cols,
        "entities": len(rows_out),
        "nacional_tasa": nacional,
    }
    return rows_out, nacional, stats


def _load_mun_names(cve_ent: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        from data_refresh.template_columns import municipal_skeleton_rows

        rows, _special = municipal_skeleton_rows(cve_ent)
        for r in rows:
            mun = _pad3(r.get("cve_mun"))
            nom = str(r.get("nom_mun") or "").strip()
            if mun:
                out[mun] = nom
    except Exception as exc:  # noqa: BLE001
        logger.warning("skeleton municipal analfabetismo: %s", exc)
    return out


def build_municipal_rows(
    mun_rows: List[Dict[str, Any]],
    *,
    cve_ent: str,
    nacional_tasa: Optional[float],
    estatal_tasa: Optional[float],
) -> List[Dict[str, Any]]:
    names = _load_mun_names(cve_ent)
    by_mun = {r["cve_mun"]: r for r in mun_rows}
    mun_keys = set(names.keys()) | set(by_mun.keys())
    rows: List[Dict[str, Any]] = []
    for mun in sorted(mun_keys, key=lambda x: int(x)):
        src = by_mun.get(mun) or {}
        rows.append(
            {
                "cve_mun": mun,
                "nom_mun": names.get(mun) or src.get("nom_mun") or "",
                "tasa_an_red": src.get("tasa_an_red"),
            }
        )
    rows.append({"cve_mun": "", "nom_mun": "Nacional", "tasa_an_red": nacional_tasa})
    rows.append({"cve_mun": "", "nom_mun": "Estatal", "tasa_an_red": estatal_tasa})
    return rows


def build_nacional_rows(
    latest_rows: List[Dict[str, Any]],
    prev_rows: List[Dict[str, Any]],
    *,
    nacional_latest: Optional[float],
    nacional_prev: Optional[float],
) -> List[Dict[str, Any]]:
    prev_by = {r["ent"]: r for r in prev_rows}
    latest_by = {r["ent"]: r for r in latest_rows}
    ents = sorted(set(prev_by.keys()) | set(latest_by.keys()), key=lambda x: int(x))
    rows: List[Dict[str, Any]] = []
    for ent in ents:
        lat = latest_by.get(ent) or {}
        prv = prev_by.get(ent) or {}
        rows.append(
            {
                "ent": ent,
                "nom_ent": lat.get("nom_ent") or prv.get("nom_ent") or "",
                "tasa_an2010": prv.get("tasa_an2010"),
                "tasa_an2020": lat.get("tasa_an2020"),
            }
        )
    rows.append(
        {
            "ent": "",
            "nom_ent": "Nacional",
            "tasa_an2010": nacional_prev,
            "tasa_an2020": nacional_latest,
        }
    )
    return rows


def write_molde_municipal_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(["cve_mun", "nom_mun", "tasa_an_red"])
    for r in rows:
        ws.append(
            [str(r.get("cve_mun") or ""), r.get("nom_mun") or "", r.get("tasa_an_red")]
        )
    for cell in ws["A"][1:]:
        val = str(cell.value or "")
        if val.isdigit():
            cell.number_format = "@"
            cell.value = val.zfill(3)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def write_molde_nacional_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(["ent", "nom_ent", "tasa_an2010", "tasa_an2020"])
    for r in rows:
        ws.append(
            [
                str(r.get("ent") or ""),
                r.get("nom_ent") or "",
                r.get("tasa_an2010"),
                r.get("tasa_an2020"),
            ]
        )
    for cell in ws["A"][1:]:
        val = str(cell.value or "")
        if val.isdigit():
            cell.number_format = "@"
            cell.value = val.zfill(2)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_indicator_analfabetismo(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = cve_ent_from_profile(profile)
    paths = latest_analfabetismo_paths()
    ent_path = paths.get("educacion_entidad")
    eum_path = paths.get("educacion_eum")
    prev_path = paths.get("prev_alfabetismo")
    if not ent_path or not eum_path or not prev_path:
        return {
            "ok": False,
            "status": "inputs_missing",
            "message": (
                "Faltan Educación entidad/EUM o prev alfabetismo en staging "
                "(ejecute descarga)."
            ),
            "paths": {k: str(v) if v else None for k, v in paths.items()},
        }

    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    year = int(ld.get("latest_year") or ld.get("data_year") or 0)
    prev_year = int(ld.get("prev_year") or 0)
    if year < 1990:
        m = re.search(r"cpv(\d{4})", ent_path.name)
        year = int(m.group(1)) if m else 0
    if prev_year < 1990:
        m = re.search(r"cpv(\d{4})", prev_path.name)
        prev_year = int(m.group(1)) if m else 0
    if year < 1990 or prev_year < 1990:
        return {
            "ok": False,
            "status": "year_missing",
            "message": "No se pudo resolver latest/prev_latest CPV.",
        }

    published_at = parse_fecha_elaboracion_xlsx(
        eum_path, sheet_hints=profile.get("cpv_sheet_hints") or ["04"]
    )
    package_id = f"{PACKAGE_PREFIX}-{year}"[:80]
    pkg_dir = packages_root() / package_id
    mold_mun_name = f"molde_{TEMPLATE_ID}.xlsx"
    mold_nat_name = f"molde_{TEMPLATE_ID_NACIONAL}.xlsx"
    mold_mun_path = pkg_dir / mold_mun_name
    mold_nat_path = pkg_dir / mold_nat_name
    manifest_path = pkg_dir / "manifest.json"

    if (
        mold_mun_path.is_file()
        and mold_nat_path.is_file()
        and manifest_path.is_file()
        and not force
    ):
        return {
            "ok": True,
            "status": "package_already_present",
            "package_id": package_id,
            "package": {"package_id": package_id, "path": str(pkg_dir)},
            "message": f"Paquete {package_id} ya existe.",
        }

    sheet_hints = profile.get("cpv_sheet_hints") or ["04"]
    mun_rows, estatal_from_mun, mun_stats = extract_municipal_tasas_from_educacion(
        ent_path,
        sheet_hints=sheet_hints,
        mun_total_label=str(profile.get("cpv_mun_total_label") or "Total"),
    )
    if not mun_rows:
        return {
            "ok": False,
            "status": "municipal_empty",
            "message": "Educación entidad hoja 04 sin municipios Total/Total.",
            "stats": mun_stats,
        }

    nat_latest_rows, nacional_latest, eum_stats = extract_nacional_tasas_from_eum(
        eum_path, sheet_hints=sheet_hints
    )
    if len(nat_latest_rows) < 30:
        return {
            "ok": False,
            "status": "nacional_sparse",
            "message": f"Solo {len(nat_latest_rows)} entidades en EUM hoja 04 (se esperan 32).",
            "stats": eum_stats,
        }

    prev_rows, nacional_prev, prev_stats = extract_prev_tasas_from_alfabetismo(prev_path)
    if len(prev_rows) < 30:
        return {
            "ok": False,
            "status": "prev_sparse",
            "message": f"Solo {len(prev_rows)} entidades en prev alfabetismo.",
            "stats": prev_stats,
        }

    estatal_from_eum = next(
        (r.get("tasa_an2020") for r in nat_latest_rows if r.get("ent") == cve), None
    )
    estatal_tasa = estatal_from_mun if estatal_from_mun is not None else estatal_from_eum

    mun_out = build_municipal_rows(
        mun_rows,
        cve_ent=cve,
        nacional_tasa=nacional_latest,
        estatal_tasa=estatal_tasa,
    )
    nac_out = build_nacional_rows(
        nat_latest_rows,
        prev_rows,
        nacional_latest=nacional_latest,
        nacional_prev=nacional_prev,
    )

    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_mun_path.write_bytes(write_molde_municipal_xlsx(mun_out))
    mold_nat_path.write_bytes(write_molde_nacional_xlsx(nac_out))

    manifest = {
        "package_id": package_id,
        "kind": "indicator_analfabetismo",
        "template_id": TEMPLATE_ID,
        "template_id_nacional": TEMPLATE_ID_NACIONAL,
        "edition": f"{year}|{prev_year}",
        "data_year": year,
        "latest_year": year,
        "prev_year": prev_year,
        "upc": f"{year}|{prev_year}",
        "periodo": str(year),
        "published_at": published_at,
        "cve_ent": cve,
        "slug": terr.get("slug"),
        "rows_municipal": len(
            [r for r in mun_out if str(r.get("cve_mun") or "").isdigit()]
        ),
        "rows_nacional": len([r for r in nac_out if str(r.get("ent") or "").isdigit()]),
        "mold_file": mold_mun_name,
        "mold_file_nacional": mold_nat_name,
        "nacional_tasa_latest": nacional_latest,
        "nacional_tasa_prev": nacional_prev,
        "estatal_tasa": estatal_tasa,
        "educacion_entidad_path": str(ent_path),
        "educacion_eum_path": str(eum_path),
        "prev_alfabetismo_path": str(prev_path),
        "mun_stats": mun_stats,
        "eum_stats": eum_stats,
        "prev_stats": prev_stats,
        "note": (
            f"CPV latest={year}: Educación entidad+EUM hoja 04 (Total/Total) → "
            f"tasa_an_red / tasa_an{year}; prev_latest={prev_year} alfabetismo estatal → "
            f"tasa_an{prev_year}; valores a 1 decimal."
        ),
        "packaged_at": _utc_now_iso(),
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    result = {
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "package": {"package_id": package_id, "path": str(pkg_dir)},
        "template_id": TEMPLATE_ID,
        "template_id_nacional": TEMPLATE_ID_NACIONAL,
        "edition": f"{year}|{prev_year}",
        "data_year": year,
        "latest_year": year,
        "prev_year": prev_year,
        "published_at": published_at,
        "cve_ent": cve,
        "rows_municipal": manifest["rows_municipal"],
        "rows_nacional": manifest["rows_nacional"],
        "mold_path": str(mold_mun_path),
        "mold_path_nacional": str(mold_nat_path),
        "nacional_tasa_latest": nacional_latest,
        "nacional_tasa_prev": nacional_prev,
        "estatal_tasa": estatal_tasa,
        "message": (
            f"Paquete {package_id}: {manifest['rows_municipal']} mun + "
            f"{manifest['rows_nacional']} ents "
            f"(tasas {prev_year}/{year}, 1 dec)."
        ),
    }
    profile = load_profile()
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "template_id": TEMPLATE_ID,
        "template_id_nacional": TEMPLATE_ID_NACIONAL,
        "edition": f"{year}|{prev_year}",
        "periodo": str(year),
        "data_year": year,
        "latest_year": year,
        "prev_year": prev_year,
        "published_at": published_at,
        "rows_municipal": manifest["rows_municipal"],
        "rows_nacional": manifest["rows_nacional"],
        "mold_path": str(mold_mun_path),
        "mold_path_nacional": str(mold_nat_path),
    }
    save_profile(profile)
    return result
