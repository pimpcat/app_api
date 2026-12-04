"""CPV Características económicas hoja 04 → moldes eco_poblacion_ocupada (+ __nacional)."""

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
from inegi_watcher.indicator_poblacion_ocupada_fetch import latest_poblacion_ocupada_paths
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_poblacion_ocupada import (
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
MUN_METRIC_KEYS = (
    "ocupada",
    "sin_escol",
    "primaria",
    "secund",
    "med_sup",
    "superior",
    "no_esp",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "").strip())


def _fold(v: Any) -> str:
    s = (
        _norm(v)
        .casefold()
        .replace("á", "a")
        .replace("é", "e")
        .replace("í", "i")
        .replace("ó", "o")
        .replace("ú", "u")
        .replace("ñ", "n")
    )
    s = s.replace("²", "2").replace("³", "3").replace("⁴", "4")
    s = re.sub(r"\s+", " ", s)
    return s


def _escol_key(label: Any) -> Optional[str]:
    """Mapea etiqueta de escolaridad → clave molde (None = ignorar)."""
    f = _fold(label)
    if not f:
        return None
    # Quitar superíndices finales tipo "primaria2" / "educacion media superior3"
    f_ns = re.sub(r"[0-9]+$", "", f).strip()
    if f in ("total",) or f_ns == "total":
        return "ocupada"
    if "sin escolaridad" in f or f_ns == "sin escolaridad":
        return "sin_escol"
    if "primaria incompleta" in f or "primaria completa" in f:
        return "primaria"
    if f_ns.startswith("primaria") or f.startswith("primaria"):
        return "primaria"
    if "secundaria incompleta" in f or "secundaria completa" in f:
        return "secund"
    if "tecnicos o comerciales con primaria" in f:
        return "secund"
    if f_ns.startswith("secundaria") or f.startswith("secundaria"):
        return "secund"
    if "media superior" in f:
        return "med_sup"
    if "educacion superior" in f or f_ns == "superior":
        return "superior"
    if "no especificado" in f:
        return "no_esp"
    return None


def _to_int(v: Any) -> Optional[int]:
    if v is None or v == "":
        return None
    try:
        return int(round(float(str(v).replace(",", "").replace(" ", ""))))
    except (TypeError, ValueError):
        return None


def _empty_metrics() -> Dict[str, Optional[int]]:
    return {k: None for k in MUN_METRIC_KEYS}


def _add_metric(bucket: Dict[str, Optional[int]], key: str, val: Optional[int]) -> None:
    if val is None:
        return
    prev = bucket.get(key)
    if prev is None:
        bucket[key] = val
    else:
        bucket[key] = int(prev) + int(val)


def parse_fecha_elaboracion_xlsx(
    xlsx_path: Path, *, sheet_hints: Optional[Iterable[str]] = None
) -> Optional[str]:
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
        logger.warning("fecha elaboración economía ocupada: %s", exc)
    return None


def _pick_sheet(wb: Any, sheet_hints: Optional[Iterable[str]]) -> str:
    hints = [str(h).strip() for h in (sheet_hints or ["04"]) if str(h).strip()]
    for h in hints:
        for name in wb.sheetnames:
            if name.strip() == h or name.strip().startswith(h):
                return name
    for name in wb.sheetnames:
        try:
            sh = wb[name]
            blob = " ".join(
                str(c or "")
                for row in sh.iter_rows(min_row=1, max_row=6, max_col=4, values_only=True)
                for c in row
            ).casefold()
            if "escolaridad" in blob and "ocupaci" in blob:
                return name
        except Exception:  # noqa: BLE001
            continue
    raise ValueError(f"SHEET_04_NOT_FOUND:{getattr(wb, 'sheetnames', None)}")


def _find_header_cols_municipal(rows: List[Tuple[Any, ...]]) -> Dict[str, int]:
    ent_idx = mun_idx = sexo_idx = esc_idx = ocup_idx = None
    for row in rows[:14]:
        for i, cell in enumerate(row):
            f = _fold(cell)
            if not f or len(f) > 80:
                continue
            if ent_idx is None and f.startswith("entidad federativa"):
                ent_idx = i
            if mun_idx is None and f == "municipio":
                mun_idx = i
            if sexo_idx is None and f == "sexo":
                sexo_idx = i
            if esc_idx is None and f == "escolaridad":
                esc_idx = i
            if ocup_idx is None and f == "ocupada":
                ocup_idx = i
    # Defaults CDN 2020: A ent, B mun, C sexo, D escolaridad, G ocupada
    return {
        "ent": ent_idx if ent_idx is not None else 0,
        "mun": mun_idx if mun_idx is not None else 1,
        "sexo": sexo_idx if sexo_idx is not None else 2,
        "escol": esc_idx if esc_idx is not None else 3,
        "ocupada": ocup_idx if ocup_idx is not None else 6,
    }


def _find_header_cols_eum(rows: List[Tuple[Any, ...]]) -> Dict[str, int]:
    ent_idx = sexo_idx = esc_idx = ocup_idx = None
    for row in rows[:14]:
        for i, cell in enumerate(row):
            f = _fold(cell)
            if not f or len(f) > 80:
                continue
            if ent_idx is None and f.startswith("entidad federativa"):
                ent_idx = i
            if sexo_idx is None and f == "sexo":
                sexo_idx = i
            if esc_idx is None and f == "escolaridad":
                esc_idx = i
            if ocup_idx is None and f == "ocupada":
                ocup_idx = i
    # Defaults CDN 2020 EUM: A ent, B sexo, C escolaridad, F ocupada
    return {
        "ent": ent_idx if ent_idx is not None else 0,
        "sexo": sexo_idx if sexo_idx is not None else 1,
        "escol": esc_idx if esc_idx is not None else 2,
        "ocupada": ocup_idx if ocup_idx is not None else 5,
    }


def extract_municipal_ocupada(
    xlsx_path: Path,
    *,
    sheet_hints: Optional[Iterable[str]] = None,
    expected_cve_ent: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Optional[int]], Dict[str, Any]]:
    """
    Hoja 04 entidad: Sexo=Total; pivote escolaridad → métricas; col Ocupada.
    Municipio 'Total' → bucket estatal; resto → mun.
    """
    from openpyxl import load_workbook

    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    sheet_name = _pick_sheet(wb, sheet_hints)
    sh = wb[sheet_name]
    header_rows = list(sh.iter_rows(min_row=1, max_row=14, max_col=16, values_only=True))
    cols = _find_header_cols_municipal(header_rows)

    by_mun: Dict[str, Dict[str, Any]] = {}
    estatal = _empty_metrics()
    home = (expected_cve_ent or "").zfill(2) if expected_cve_ent else ""

    for row in sh.iter_rows(min_row=1, max_col=max(cols.values()) + 1, values_only=True):
        sexo = _norm(row[cols["sexo"]] if len(row) > cols["sexo"] else None)
        if sexo != "Total":
            continue
        escol_raw = row[cols["escol"]] if len(row) > cols["escol"] else None
        key = _escol_key(escol_raw)
        if key is None:
            continue
        ocup = _to_int(row[cols["ocupada"]] if len(row) > cols["ocupada"] else None)
        if ocup is None:
            continue

        ent_raw = _norm(row[cols["ent"]] if len(row) > cols["ent"] else None)
        mun_raw = _norm(row[cols["mun"]] if len(row) > cols["mun"] else None)
        if not mun_raw:
            continue

        ent_m = _ENT_RE.match(ent_raw) if ent_raw else None
        cve_ent = ent_m.group(1) if ent_m else (ent_raw[:2] if ent_raw[:2].isdigit() else "")
        if home and cve_ent and cve_ent != home:
            continue

        if _fold(mun_raw) == "total":
            _add_metric(estatal, key, ocup)
            continue

        mun_m = _MUN_RE.match(mun_raw)
        if mun_m:
            cve_mun = mun_m.group(1)
            nom_mun = mun_m.group(2).strip()
        else:
            digits = re.sub(r"\D", "", mun_raw)[:3]
            if not digits:
                continue
            cve_mun = digits.zfill(3)
            nom_mun = ""
        if cve_mun == "000":
            _add_metric(estatal, key, ocup)
            continue

        bucket = by_mun.get(cve_mun)
        if not bucket:
            bucket = {"cve_mun": cve_mun, "nom_mun": nom_mun, **_empty_metrics()}
            by_mun[cve_mun] = bucket
        elif nom_mun and not bucket.get("nom_mun"):
            bucket["nom_mun"] = nom_mun
        _add_metric(bucket, key, ocup)

    wb.close()
    rows = [by_mun[k] for k in sorted(by_mun.keys(), key=lambda x: int(x))]
    stats = {
        "sheet": sheet_name,
        "municipalities": len(rows),
        "estatal_ocupada": estatal.get("ocupada"),
        "cols": cols,
    }
    return rows, estatal, stats


def extract_nacional_pea_ocup(
    xlsx_path: Path,
    *,
    sheet_hints: Optional[Iterable[str]] = None,
) -> Tuple[List[Dict[str, Any]], Optional[int], Dict[str, Optional[int]], Dict[str, Any]]:
    """
    Hoja 04 EUM: Sexo=Total, Escolaridad=Total → pea_ocup por entidad + Nacional.
    También pivote escolaridad de «Estados Unidos Mexicanos» para fila Nacional municipal.
    """
    from openpyxl import load_workbook

    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    sheet_name = _pick_sheet(wb, sheet_hints)
    sh = wb[sheet_name]
    header_rows = list(sh.iter_rows(min_row=1, max_row=14, max_col=16, values_only=True))
    cols = _find_header_cols_eum(header_rows)

    by_ent: Dict[str, Dict[str, Any]] = {}
    nacional_pea: Optional[int] = None
    nacional_edu = _empty_metrics()

    for row in sh.iter_rows(min_row=1, max_col=max(cols.values()) + 1, values_only=True):
        sexo = _norm(row[cols["sexo"]] if len(row) > cols["sexo"] else None)
        if sexo != "Total":
            continue
        escol_raw = row[cols["escol"]] if len(row) > cols["escol"] else None
        key = _escol_key(escol_raw)
        if key is None:
            continue
        ocup = _to_int(row[cols["ocupada"]] if len(row) > cols["ocupada"] else None)
        if ocup is None:
            continue

        ent_raw = _norm(row[cols["ent"]] if len(row) > cols["ent"] else None)
        if not ent_raw:
            continue

        if _fold(ent_raw).startswith("estados unidos mexicanos"):
            if key == "ocupada":
                nacional_pea = ocup
            _add_metric(nacional_edu, key, ocup)
            continue

        ent_m = _ENT_RE.match(ent_raw)
        if not ent_m:
            continue
        cve = ent_m.group(1)
        nom = ent_m.group(2).strip()
        if key != "ocupada":
            continue
        by_ent[cve] = {"ent": cve, "nom_ent": nom, "pea_ocup": ocup}

    wb.close()
    rows = [by_ent[k] for k in sorted(by_ent.keys(), key=lambda x: int(x))]
    stats = {
        "sheet": sheet_name,
        "entities": len(rows),
        "nacional_pea_ocup": nacional_pea,
        "cols": cols,
    }
    return rows, nacional_pea, nacional_edu, stats


def _load_mun_names(cve_ent: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        from data_refresh.template_columns import municipal_skeleton_rows

        rows, _special = municipal_skeleton_rows(cve_ent)
        for r in rows:
            digits = re.sub(r"\D", "", str(r.get("cve_mun") or ""))
            mun = digits.zfill(3)[-3:] if digits else ""
            nom = str(r.get("nom_mun") or "").strip()
            if mun:
                out[mun] = nom
    except Exception as exc:  # noqa: BLE001
        logger.warning("skeleton municipal ocupada: %s", exc)
    return out


def build_municipal_rows(
    mun_rows: List[Dict[str, Any]],
    *,
    cve_ent: str,
    estatal: Dict[str, Optional[int]],
    nacional: Dict[str, Optional[int]],
) -> List[Dict[str, Any]]:
    names = _load_mun_names(cve_ent)
    by_mun = {str(r["cve_mun"]).zfill(3): r for r in mun_rows}
    mun_keys = set(names.keys()) | set(by_mun.keys())
    rows: List[Dict[str, Any]] = []
    for mun in sorted(mun_keys, key=lambda x: int(x)):
        src = by_mun.get(mun) or {}
        row = {"cve_mun": mun, "nom_mun": names.get(mun) or src.get("nom_mun") or ""}
        for k in MUN_METRIC_KEYS:
            row[k] = src.get(k)
        rows.append(row)
    nac = {"cve_mun": "", "nom_mun": "Nacional"}
    for k in MUN_METRIC_KEYS:
        nac[k] = nacional.get(k)
    rows.append(nac)
    est = {"cve_mun": "", "nom_mun": "Estatal"}
    for k in MUN_METRIC_KEYS:
        est[k] = estatal.get(k)
    rows.append(est)
    return rows


def build_nacional_rows(
    nat_rows: List[Dict[str, Any]], *, nacional_pea: Optional[int]
) -> List[Dict[str, Any]]:
    rows = [
        {
            "ent": r["ent"],
            "nom_ent": r.get("nom_ent") or "",
            "pea_ocup": r.get("pea_ocup"),
        }
        for r in sorted(nat_rows, key=lambda x: int(x["ent"]))
    ]
    rows.append({"ent": "", "nom_ent": "Nacional", "pea_ocup": nacional_pea})
    return rows


def write_molde_municipal_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    headers = ["cve_mun", "nom_mun", *MUN_METRIC_KEYS]
    ws.append(list(headers))
    for r in rows:
        ws.append([str(r.get("cve_mun") or ""), r.get("nom_mun") or "", *[r.get(k) for k in MUN_METRIC_KEYS]])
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
    ws.append(["ent", "nom_ent", "pea_ocup"])
    for r in rows:
        ws.append([str(r.get("ent") or ""), r.get("nom_ent") or "", r.get("pea_ocup")])
    for cell in ws["A"][1:]:
        val = str(cell.value or "")
        if val.isdigit():
            cell.number_format = "@"
            cell.value = val.zfill(2)
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_indicator_poblacion_ocupada(*, force: bool = False) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = cve_ent_from_profile(profile)
    paths = latest_poblacion_ocupada_paths()
    ent_path = paths.get("entidad")
    eum_path = paths.get("eum")
    if not ent_path or not eum_path:
        return {
            "ok": False,
            "status": "inputs_missing",
            "message": (
                "Faltan XLSX Características económicas entidad o EUM en staging "
                "(ejecute descarga)."
            ),
            "paths": {k: str(v) if v else None for k, v in paths.items()},
        }

    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    year = int(ld.get("data_year") or ld.get("edition") or 0)
    if year < 1990:
        m = re.search(r"cpv(\d{4})", ent_path.name)
        year = int(m.group(1)) if m else 0
    if year < 1990:
        return {"ok": False, "status": "year_missing", "message": "No se pudo resolver año CPV."}

    sheet_hints = profile.get("cpv_sheet_hints") or [profile.get("cpv_sheet_name") or "04"]
    published_at = parse_fecha_elaboracion_xlsx(ent_path, sheet_hints=sheet_hints)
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

    mun_raw, estatal, mun_stats = extract_municipal_ocupada(
        ent_path, sheet_hints=sheet_hints, expected_cve_ent=cve
    )
    if not mun_raw:
        return {
            "ok": False,
            "status": "municipal_empty",
            "message": "Hoja 04 entidad sin municipios (Sexo=Total).",
            "stats": mun_stats,
        }

    nat_rows, nacional_pea, nacional_edu, nat_stats = extract_nacional_pea_ocup(
        eum_path, sheet_hints=sheet_hints
    )
    if len(nat_rows) < 30:
        return {
            "ok": False,
            "status": "nacional_sparse",
            "message": f"Solo {len(nat_rows)} entidades en EUM hoja 04 (se esperan 32).",
            "stats": nat_stats,
        }

    mun_rows = build_municipal_rows(
        mun_raw, cve_ent=cve, estatal=estatal, nacional=nacional_edu
    )
    nac_rows = build_nacional_rows(nat_rows, nacional_pea=nacional_pea)

    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_mun_path.write_bytes(write_molde_municipal_xlsx(mun_rows))
    mold_nat_path.write_bytes(write_molde_nacional_xlsx(nac_rows))

    manifest = {
        "package_id": package_id,
        "kind": "indicator_poblacion_ocupada",
        "template_id": TEMPLATE_ID,
        "template_id_nacional": TEMPLATE_ID_NACIONAL,
        "edition": str(year),
        "data_year": year,
        "upc": str(year),
        "periodo": str(year),
        "published_at": published_at,
        "cve_ent": cve,
        "slug": terr.get("slug"),
        "rows_municipal": len([r for r in mun_rows if str(r.get("cve_mun") or "").isdigit()]),
        "rows_nacional": len([r for r in nac_rows if str(r.get("ent") or "").isdigit()]),
        "mold_file": mold_mun_name,
        "mold_file_nacional": mold_nat_name,
        "nacional_pea_ocup": nacional_pea,
        "estatal_ocupada": estatal.get("ocupada"),
        "entidad_path": str(ent_path),
        "eum_path": str(eum_path),
        "mun_stats": mun_stats,
        "nat_stats": nat_stats,
        "note": (
            f"CPV {year}: Características económicas hoja 04 entidad (mun×escolaridad) "
            f"+ EUM (pea_ocup entidades + Nacional); Sexo=Total; col Ocupada."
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
        "edition": str(year),
        "data_year": year,
        "published_at": published_at,
        "cve_ent": cve,
        "rows_municipal": manifest["rows_municipal"],
        "rows_nacional": manifest["rows_nacional"],
        "mold_path": str(mold_mun_path),
        "mold_path_nacional": str(mold_nat_path),
        "message": (
            f"Paquete {package_id}: {manifest['rows_municipal']} mun + "
            f"{manifest['rows_nacional']} ents (ocupada × escolaridad)."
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
        "edition": str(year),
        "periodo": str(year),
        "data_year": year,
        "published_at": published_at,
        "rows_municipal": manifest["rows_municipal"],
        "rows_nacional": manifest["rows_nacional"],
        "mold_path": str(mold_mun_path),
        "mold_path_nacional": str(mold_nat_path),
    }
    save_profile(profile)
    return result
