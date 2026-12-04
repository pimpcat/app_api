"""Receta CPV vivienda → molde viv_participacion_vivh.

Roles: latest / prev_latest / prev_prev_latest.
Columnas del molde: claves CORE (Indicators Studio) por rol
(principal = participación %, orden 2/3 = CAGR prev_prev→prev / prev→latest).
Fallback: part_por_vivh, creci_viv_pp_prev, creci_viv_prev_latest.
Denominador participación: fila Total oficial del tabulado latest.
"""

from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.cpv_abbr import abbr_2000, cve_ent_from_profile
from inegi_watcher.indicator_participacion_vivh_fetch import staging_cpv_vivh_dir
from inegi_watcher.indicator_poblacion_adapt import _pick_sheet, _read_workbook_sheets
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_participacion_vivh import (
    PACKAGE_PREFIX,
    TEMPLATE_ID,
)

logger = logging.getLogger(__name__)

_DEFAULT_METRIC_KEYS = (
    "part_por_vivh",
    "creci_viv_pp_prev",
    "creci_viv_prev_latest",
)


def _vivh_metric_keys() -> Tuple[str, str, str]:
    """Claves molde desde CORE/Studio; fallback a defaults estables."""
    try:
        from amigo.mold_maps import role_metric_keys

        keys = role_metric_keys(
            TEMPLATE_ID, defaults=_DEFAULT_METRIC_KEYS, min_roles=3
        )
        if len(keys) >= 3:
            return str(keys[0]), str(keys[1]), str(keys[2])
    except Exception as exc:  # noqa: BLE001
        logger.warning("vivh metric keys desde CORE falló (%s); usando defaults", exc)
    return _DEFAULT_METRIC_KEYS

_DIGITS = re.compile(r"(\d+)")
_TOTAL_RE = re.compile(r"^\s*total(\s+entidad)?\s*$", re.I)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm(s: Any) -> str:
    return " ".join(str(s or "").replace("\n", " ").split()).strip()


def _norm_key(s: Any) -> str:
    t = _norm(s).lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ü", "u")):
        t = t.replace(a, b)
    return t


def _period_years(profile: Dict[str, Any], key: str, default: float) -> float:
    raw = profile.get(key)
    try:
        val = float(raw if raw is not None else default)
    except (TypeError, ValueError):
        val = float(default)
    if not math.isfinite(val) or val <= 0:
        return float(default)
    return val


def _cagr_percent(p_new: Optional[int], p_old: Optional[int], years: float) -> Optional[float]:
    if p_new is None or p_old is None or p_old <= 0 or years <= 0:
        return None
    try:
        ratio = float(p_new) / float(p_old)
        if ratio <= 0:
            return None
        return round((ratio ** (1.0 / years) - 1.0) * 100.0, 1)
    except (OverflowError, ValueError, ZeroDivisionError):
        return None


def _part_porc(viv: Optional[int], total: int) -> Optional[float]:
    if viv is None or total <= 0:
        return None
    return round((float(viv) / float(total)) * 100.0, 1)


def _to_int(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        try:
            return int(round(float(val)))
        except (TypeError, ValueError):
            return None
    s = str(val).strip().replace(",", "").replace(" ", "")
    if not s:
        return None
    try:
        return int(round(float(s)))
    except (TypeError, ValueError):
        return None


def _cve_prefix(text: Any, n: int) -> Optional[str]:
    m = _DIGITS.search(str(text or ""))
    if not m:
        return None
    digits = m.group(1)
    if len(digits) < n:
        return digits.zfill(n)
    return digits[:n]


def _resolve_year_path(year: int, cve_ent: str) -> Path:
    root = staging_cpv_vivh_dir()
    for ext in (".xlsx", ".xls"):
        p = root / f"cpv{year}_vivienda_{cve_ent}{ext}"
        if p.is_file():
            return p
    raise FileNotFoundError(f"CPV_VIVH_FILE_MISSING:{year}:{cve_ent}")


def _find_header_row(rows: List[List[Any]], *needles: str) -> int:
    want = [_norm_key(n) for n in needles]
    for i, row in enumerate(rows[:40]):
        joined = " | ".join(_norm_key(c) for c in row if c is not None)
        if all(n in joined for n in want):
            return i
    return -1


def extract_viviendas_latest_2020ish(
    path: Path, profile: Dict[str, Any]
) -> Tuple[Dict[str, Dict[str, Any]], Optional[int]]:
    """Hoja 04: filtro col C = viviendas; D = viviendas particulares habitadas."""
    sheets = _read_workbook_sheets(path)
    hints = list(profile.get("cpv_sheet_hints") or ["04", "4"])
    title = str(profile.get("cpv_title_include") or "viviendas particulares habitadas")
    name, rows = _pick_sheet(sheets, hints=hints, title_include=title)
    logger.info("vivh latest sheet=%s rows=%s", name, len(rows))

    # Buscar filas de datos: col A ent, B mun, C desglose, D valor
    want_ent = cve_ent_from_profile(profile)
    out: Dict[str, Dict[str, Any]] = {}
    state_total: Optional[int] = None

    for row in rows:
        if not row or len(row) < 4:
            continue
        desglose = _norm_key(row[2] if len(row) > 2 else "")
        # Solo filas de "viviendas" (no ocupantes).
        if desglose != "viviendas":
            continue
        ent = _cve_prefix(row[0], 2)
        mun_cell = row[1] if len(row) > 1 else None
        mun_txt = _norm(mun_cell)
        val = _to_int(row[3] if len(row) > 3 else None)
        if val is None:
            continue
        if ent and ent != want_ent:
            continue
        if _TOTAL_RE.match(mun_txt) or _norm_key(mun_txt) in ("total", "total entidad"):
            state_total = val
            continue
        cve_mun = _cve_prefix(mun_cell, 3)
        if not cve_mun or cve_mun == "000":
            # a veces mun viene solo como nombre sin dígitos al inicio
            continue
        # limpiar nombre
        nom = re.sub(r"^\d+\s*", "", mun_txt).strip() or mun_txt
        out[cve_mun] = {"cve_mun": cve_mun, "nom_mun": nom, "viv_tot": val, "cve_ent": ent}

    if state_total is None and out:
        # fallback: no debería usarse (preferimos Total INEGI), pero evita crash
        state_total = sum(int(v["viv_tot"]) for v in out.values())
        logger.warning("vivh latest: sin fila Total; fallback suma mun=%s", state_total)
    return out, state_total


def extract_viviendas_2010(
    path: Path, profile: Dict[str, Any]
) -> Tuple[Dict[str, Dict[str, Any]], Optional[int]]:
    """2010: desglose (C) = viviendas; valor de viviendas en col típica D."""
    sheets = _read_workbook_sheets(path)
    hints = list(profile.get("cpv_sheet_hints_2010") or profile.get("cpv_sheet_hints") or ["04"])
    title = str(
        profile.get("cpv_title_include_2010")
        or "viviendas particulares habitadas y ocupantes por municipio"
    )
    name, rows = _pick_sheet(sheets, hints=hints, title_include=title)
    logger.info("vivh 2010 sheet=%s rows=%s", name, len(rows))

    want_ent = cve_ent_from_profile(profile)
    out: Dict[str, Dict[str, Any]] = {}
    state_total: Optional[int] = None

    for row in rows:
        if not row or len(row) < 4:
            continue
        desglose = _norm_key(row[2] if len(row) > 2 else "")
        if desglose and desglose != "viviendas":
            continue
        ent = _cve_prefix(row[0], 2)
        mun_cell = row[1] if len(row) > 1 else None
        mun_txt = _norm(mun_cell)
        val = _to_int(row[3] if len(row) > 3 else None)
        if val is None:
            continue
        if ent and ent != want_ent:
            continue
        if _TOTAL_RE.match(mun_txt) or "total" == _norm_key(mun_txt):
            state_total = val
            continue
        cve_mun = _cve_prefix(mun_cell, 3)
        if not cve_mun or cve_mun == "000":
            continue
        nom = re.sub(r"^\d+\s*", "", mun_txt).strip() or mun_txt
        out[cve_mun] = {"cve_mun": cve_mun, "nom_mun": nom, "viv_tot": val, "cve_ent": ent}

    if state_total is None and out:
        state_total = sum(int(v["viv_tot"]) for v in out.values())
    return out, state_total


def extract_viviendas_2000(
    path: Path, profile: Dict[str, Any]
) -> Tuple[Dict[str, Dict[str, Any]], Optional[int]]:
    """2000: hoja VIV3 (o título); C=total pisos, D=total paredes; valor viviendas."""
    sheets = _read_workbook_sheets(path)
    hints = list(profile.get("cpv_sheet_hints_2000") or ["VIV3"])
    abbr = abbr_2000(profile)
    y = 2000
    # Preferir nombre tipo CPyV2000_Gro_VIV3
    hints = [f"CPyV{y}_{abbr}_VIV3", *hints]
    title = str(
        profile.get("cpv_title_include_2000")
        or "viviendas particulares habitadas por municipio y material"
    )
    name, rows = _pick_sheet(sheets, hints=hints, title_include=title)
    logger.info("vivh 2000 sheet=%s rows=%s", name, len(rows))

    want_ent = cve_ent_from_profile(profile)
    out: Dict[str, Dict[str, Any]] = {}
    state_total: Optional[int] = None

    # Detectar columna de valor: tras filtros C/D = total, suele ser E o la primera numérica ancha
    for row in rows:
        if not row or len(row) < 5:
            continue
        pisos = _norm_key(row[2] if len(row) > 2 else "")
        paredes = _norm_key(row[3] if len(row) > 3 else "")
        if pisos and pisos != "total":
            continue
        if paredes and paredes != "total":
            continue
        ent = _cve_prefix(row[0], 2)
        mun_cell = row[1] if len(row) > 1 else None
        mun_txt = _norm(mun_cell)
        # valor: col E (index 4) preferente
        val = None
        for idx in (4, 5, 6, 3):
            if idx < len(row):
                val = _to_int(row[idx])
                if val is not None:
                    break
        if val is None:
            continue
        if ent and ent != want_ent:
            continue
        if _TOTAL_RE.match(mun_txt) or "total" in _norm_key(mun_txt):
            state_total = val
            continue
        cve_mun = _cve_prefix(mun_cell, 3)
        if not cve_mun or cve_mun == "000":
            continue
        nom = re.sub(r"^\d+\s*", "", mun_txt).strip() or mun_txt
        out[cve_mun] = {"cve_mun": cve_mun, "nom_mun": nom, "viv_tot": val, "cve_ent": ent}

    if state_total is None and out:
        state_total = sum(int(v["viv_tot"]) for v in out.values())
    return out, state_total


def _extract_for_year(
    path: Path, profile: Dict[str, Any], year: int
) -> Tuple[Dict[str, Dict[str, Any]], Optional[int]]:
    y = int(year)
    if y >= 2020:
        return extract_viviendas_latest_2020ish(path, profile)
    if y >= 2010:
        return extract_viviendas_2010(path, profile)
    return extract_viviendas_2000(path, profile)


def build_molde_rows(
    *,
    latest_map: Dict[str, Dict[str, Any]],
    prev_map: Dict[str, Dict[str, Any]],
    prev_prev_map: Dict[str, Dict[str, Any]],
    total_latest: int,
    total_prev: Optional[int],
    total_prev_prev: Optional[int],
    period_prev_prev_to_prev: float,
    period_prev_to_latest: float,
    metric_keys: Optional[Tuple[str, str, str]] = None,
) -> List[Dict[str, Any]]:
    k_part, k_cagr_old, k_cagr_new = metric_keys or _vivh_metric_keys()
    keys = sorted(
        set(latest_map) | set(prev_map) | set(prev_prev_map),
        key=lambda k: int(k),
    )
    rows: List[Dict[str, Any]] = []
    for cve in keys:
        a = latest_map.get(cve) or {}
        b = prev_map.get(cve) or {}
        c = prev_prev_map.get(cve) or {}
        viv_l = a.get("viv_tot")
        viv_p = b.get("viv_tot")
        viv_pp = c.get("viv_tot")
        rows.append(
            {
                "cve_mun": cve,
                "nom_mun": a.get("nom_mun") or b.get("nom_mun") or c.get("nom_mun") or "",
                k_part: _part_porc(
                    int(viv_l) if viv_l is not None else None, total_latest
                ),
                k_cagr_old: _cagr_percent(
                    int(viv_p) if viv_p is not None else None,
                    int(viv_pp) if viv_pp is not None else None,
                    period_prev_prev_to_prev,
                ),
                k_cagr_new: _cagr_percent(
                    int(viv_l) if viv_l is not None else None,
                    int(viv_p) if viv_p is not None else None,
                    period_prev_to_latest,
                ),
            }
        )

    # Fila Estatal (totales oficiales + participación 100%).
    rows.append(
        {
            "cve_mun": "",
            "nom_mun": "Estatal",
            k_part: 100.0 if total_latest > 0 else None,
            k_cagr_old: _cagr_percent(
                total_prev, total_prev_prev, period_prev_prev_to_prev
            ),
            k_cagr_new: _cagr_percent(
                total_latest, total_prev, period_prev_to_latest
            ),
        }
    )
    return rows


def write_molde_xlsx(
    rows: List[Dict[str, Any]],
    *,
    metric_keys: Optional[Tuple[str, str, str]] = None,
) -> bytes:
    from openpyxl import Workbook

    k_part, k_cagr_old, k_cagr_new = metric_keys or _vivh_metric_keys()
    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    headers = ["cve_mun", "nom_mun", k_part, k_cagr_old, k_cagr_new]
    ws.append(headers)
    for r in rows:
        cve = str(r.get("cve_mun") or "")
        ws.append(
            [
                cve,
                r.get("nom_mun") or "",
                r.get(k_part),
                r.get(k_cagr_old),
                r.get(k_cagr_new),
            ]
        )
    for i, cell in enumerate(ws["A"][1:], start=2):
        raw = str(cell.value or "")
        if raw:
            cell.number_format = "@"
            cell.value = raw.zfill(3)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_indicator_participacion_vivh(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    cve = cve_ent_from_profile(profile)
    last_dl = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    edition = str(last_dl.get("edition") or "").strip()
    if not edition or edition.count("|") < 2:
        files = sorted(staging_cpv_vivh_dir().glob(f"cpv*_vivienda_{cve}.*"))
        years: List[int] = []
        for f in files:
            m = re.search(r"cpv(\d{4})_", f.name)
            if m:
                years.append(int(m.group(1)))
        years = sorted(set(years), reverse=True)
        if len(years) < 3:
            return {
                "ok": False,
                "status": "missing_downloads",
                "message": (
                    "Faltan tabulados CPV vivienda en staging (latest+prev+prev_prev)."
                ),
            }
        edition = f"{years[0]}|{years[1]}|{years[2]}"

    parts = edition.split("|")
    ly, py, ppy = int(parts[0]), int(parts[1]), int(parts[2])
    latest_path = _resolve_year_path(ly, cve)
    prev_path = _resolve_year_path(py, cve)
    prev_prev_path = _resolve_year_path(ppy, cve)

    years_older = _period_years(profile, "period_years_prev_prev_to_prev", 10.3233)
    years_newer = _period_years(profile, "period_years_prev_to_latest", 9.7589)

    package_id = f"{PACKAGE_PREFIX}-{edition.replace('|', '-')}"
    pkg_dir = packages_root() / package_id
    mold_name = f"molde_{TEMPLATE_ID}.xlsx"
    mold_path = pkg_dir / mold_name
    manifest_path = pkg_dir / "manifest.json"

    if mold_path.is_file() and manifest_path.is_file() and not force:
        return {
            "ok": True,
            "status": "package_already_present",
            "package_id": package_id,
            "package": {"package_id": package_id, "path": str(pkg_dir)},
            "message": f"Paquete {package_id} ya existe.",
        }

    latest_map, tot_l = _extract_for_year(latest_path, profile, ly)
    prev_map, tot_p = _extract_for_year(prev_path, profile, py)
    prev_prev_map, tot_pp = _extract_for_year(prev_prev_path, profile, ppy)
    if not tot_l or tot_l <= 0:
        return {
            "ok": False,
            "status": "missing_state_total",
            "message": "No se obtuvo Total estatal de viviendas (latest).",
        }

    metric_keys = _vivh_metric_keys()
    k_part, k_cagr_old, k_cagr_new = metric_keys
    rows = build_molde_rows(
        latest_map=latest_map,
        prev_map=prev_map,
        prev_prev_map=prev_prev_map,
        total_latest=int(tot_l),
        total_prev=int(tot_p) if tot_p is not None else None,
        total_prev_prev=int(tot_pp) if tot_pp is not None else None,
        period_prev_prev_to_prev=years_older,
        period_prev_to_latest=years_newer,
        metric_keys=metric_keys,
    )
    blob = write_molde_xlsx(rows, metric_keys=metric_keys)

    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(blob)
    manifest = {
        "package_id": package_id,
        "kind": "indicator_participacion_vivh",
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "year_latest": ly,
        "year_prev": py,
        "year_prev_prev": ppy,
        "roles": {"latest": ly, "prev_latest": py, "prev_prev_latest": ppy},
        "metric_keys": {
            "part": k_part,
            "cagr_prev_prev_to_prev": k_cagr_old,
            "cagr_prev_to_latest": k_cagr_new,
        },
        "period_years_prev_prev_to_prev": years_older,
        "period_years_prev_to_latest": years_newer,
        "cve_ent": cve,
        "rows": len(rows),
        "state_totals": {
            "latest": tot_l,
            "prev": tot_p,
            "prev_prev": tot_pp,
        },
        "mold_file": mold_name,
        "note": (
            f"{k_part}=(viv_mun/Total_INEGI)*100 1 decimal; "
            f"{k_cagr_old}=CAGR(prev_prev→prev); "
            f"{k_cagr_new}=CAGR(prev→latest); fila Estatal incluida. "
            "Claves desde CORE/Indicators Studio (rol principal + orden)."
        ),
        "built_at": _utc_now_iso(),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    profile = load_profile()
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "rows": len(rows),
        "mold_path": str(mold_path),
    }
    save_profile(profile)

    return {
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "package": {
            "package_id": package_id,
            "path": str(pkg_dir),
            "mold_path": str(mold_path),
            "rows": len(rows),
            "edition": edition,
        },
        "message": f"Molde {TEMPLATE_ID}: {len(rows)} filas ({edition}).",
        "manifest": manifest,
    }
