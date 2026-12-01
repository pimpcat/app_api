"""CLUES XLSX → molde socio_unidades_medicas (conteo por cve_insadm / municipio)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from inegi_watcher.adapt import packages_root
from inegi_watcher.clues_adapt import _build_header_map, _norm_header, _pad
from inegi_watcher.indicator_unidades_medicas_fetch import latest_um_clues_xlsx_path
from inegi_watcher.profile import load_profile, save_profile
from inegi_watcher.sources.indicadores_unidades_medicas import (
    INS_ADM_TO_COLUMN,
    MOLD_COLUMNS,
    PACKAGE_PREFIX,
    TEMPLATE_ID,
)
from inegi_watcher.territory import require_territory

_MESES_ES = {
    1: "Ene",
    2: "Feb",
    3: "Mar",
    4: "Abr",
    5: "May",
    6: "Jun",
    7: "Jul",
    8: "Ago",
    9: "Sep",
    10: "Oct",
    11: "Nov",
    12: "Dic",
}
_MESES_LARGO = {
    1: "Enero",
    2: "Febrero",
    3: "Marzo",
    4: "Abril",
    5: "Mayo",
    6: "Junio",
    7: "Julio",
    8: "Agosto",
    9: "Septiembre",
    10: "Octubre",
    11: "Noviembre",
    12: "Diciembre",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def edition_label_from_yyyymm(edition: Optional[str]) -> Dict[str, str]:
    """202610 → {periodo:2026, label_corto:Oct 2026, label_largo:Octubre 2026}."""
    digits = re.sub(r"\D", "", str(edition or ""))
    if len(digits) >= 6:
        year = digits[:4]
        month = int(digits[4:6])
        if 1 <= month <= 12:
            return {
                "periodo": year,
                "yyyymm": digits[:6],
                "label_corto": f"{_MESES_ES[month]} {year}",
                "label_largo": f"{_MESES_LARGO[month]} {year}",
            }
    if len(digits) >= 4:
        year = digits[:4]
        return {
            "periodo": year,
            "yyyymm": digits[:4],
            "label_corto": year,
            "label_largo": year,
        }
    return {
        "periodo": "",
        "yyyymm": "",
        "label_corto": str(edition or "").strip() or "CLUES",
        "label_largo": str(edition or "").strip() or "CLUES",
    }


def _empty_counts() -> Dict[str, int]:
    return {col: 0 for col in INS_ADM_TO_COLUMN.values()}


def aggregate_unidades_medicas_from_xlsx(
    xlsx_path: Path,
    *,
    cve_ent: str,
    exclude_mov: Optional[Iterable[str]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Filtra entidad + excluye BAJA (mismo criterio que SHP CLUES) y cuenta
    establecimientos por municipio según CLAVE DE LA INS ADM.
    No exige coordenadas (el indicador tabular no las necesita).
    """
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("openpyxl requerido para Unidades médicas / CLUES") from exc

    ent = _pad(cve_ent, 2)
    exclude = {str(x).strip().upper() for x in (exclude_mov or ["BAJA"]) if x}

    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    try:
        headers = list(next(rows))
    except StopIteration:
        wb.close()
        return [], {"total_rows": 0, "kept": 0, "message": "XLSX vacío"}

    colmap = _build_header_map(headers)
    inv = {v: k for k, v in colmap.items()}
    idx_ent = inv.get("cve_ent")
    idx_mov = inv.get("ultmov")
    idx_mun = inv.get("cve_mun")
    idx_nom = inv.get("mun")
    idx_ins = inv.get("cve_insadm")

    # Fallbacks por encabezado normalizado (CLAVE DE LA INS ADM, etc.).
    if idx_ent is None:
        for i, h in enumerate(headers):
            if _norm_header(h) in (
                "clave_de_la_entidad",
                "clave_entidad",
                "cve_ent",
            ):
                idx_ent = i
                break
    if idx_mov is None:
        for i, h in enumerate(headers):
            if _norm_header(h) in ("ultimo_movimiento", "ultmov"):
                idx_mov = i
                break
    if idx_mun is None:
        for i, h in enumerate(headers):
            n = _norm_header(h)
            if n in ("clave_del_municipio", "clave_municipio", "cve_mun"):
                idx_mun = i
                break
    if idx_nom is None:
        for i, h in enumerate(headers):
            n = _norm_header(h)
            if n in ("nombre_del_municipio", "nombre_municipio", "municipio", "mun"):
                idx_nom = i
                break
    if idx_ins is None:
        for i, h in enumerate(headers):
            n = _norm_header(h)
            if n in (
                "clave_de_la_ins_adm",
                "clave_de_institucion_administradora",
                "clave_institucion_administradora",
                "cve_insadm",
            ) or ("ins" in n and "adm" in n and "clave" in n):
                idx_ins = i
                break

    stats: Dict[str, Any] = {
        "total_rows": 0,
        "ent_match": 0,
        "excluded_baja": 0,
        "kept": 0,
        "counted_in_buckets": 0,
        "other_insadm": 0,
        "missing_mun": 0,
        "by_ultmov": {},
        "by_insadm": {},
        "headers_mapped": {
            str(headers[i]): db for i, db in sorted(colmap.items())
        },
        "ins_adm_map": dict(INS_ADM_TO_COLUMN),
    }

    by_mun: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        stats["total_rows"] += 1
        if not row:
            continue
        row_ent = _pad(row[idx_ent] if idx_ent is not None and idx_ent < len(row) else "", 2)
        if row_ent != ent:
            continue
        stats["ent_match"] += 1

        mov = ""
        if idx_mov is not None and idx_mov < len(row):
            mov = str(row[idx_mov] or "").strip().upper()
        stats["by_ultmov"][mov or "(vacío)"] = (
            stats["by_ultmov"].get(mov or "(vacío)", 0) + 1
        )
        if mov and mov in exclude:
            stats["excluded_baja"] += 1
            continue

        cve_mun = _pad(
            row[idx_mun] if idx_mun is not None and idx_mun < len(row) else "", 3
        )
        if not cve_mun or cve_mun == "000":
            stats["missing_mun"] += 1
            continue

        nom = ""
        if idx_nom is not None and idx_nom < len(row):
            nom = str(row[idx_nom] or "").strip()

        ins = ""
        if idx_ins is not None and idx_ins < len(row):
            ins = str(row[idx_ins] or "").strip().upper()
        stats["by_insadm"][ins or "(vacío)"] = (
            stats["by_insadm"].get(ins or "(vacío)", 0) + 1
        )

        bucket = by_mun.get(cve_mun)
        if bucket is None:
            bucket = {
                "cve_mun": cve_mun,
                "nom_mun": nom,
                **_empty_counts(),
                "total": 0,
            }
            by_mun[cve_mun] = bucket
        elif nom and not bucket.get("nom_mun"):
            bucket["nom_mun"] = nom

        stats["kept"] += 1
        col = INS_ADM_TO_COLUMN.get(ins)
        if col:
            bucket[col] = int(bucket.get(col) or 0) + 1
            bucket["total"] = int(bucket.get("total") or 0) + 1
            stats["counted_in_buckets"] += 1
        else:
            stats["other_insadm"] += 1

    wb.close()

    out_rows = [
        by_mun[k]
        for k in sorted(by_mun.keys(), key=lambda x: int(x) if x.isdigit() else 0)
    ]
    stats["municipios"] = len(out_rows)
    stats["totals"] = {
        col: sum(int(r.get(col) or 0) for r in out_rows)
        for col in (*INS_ADM_TO_COLUMN.values(), "total")
    }
    return out_rows, stats


def _mold_data_row(r: Dict[str, Any]) -> List[Any]:
    cve = str(r.get("cve_mun") or "").strip()
    nom = str(r.get("nom_mun") or "").strip()
    # Nacional/Estatal: cve vacío (evita colisión 012=Ayutla); merge por nom_mun.
    if nom.lower() in ("nacional", "estatal"):
        cve_out = ""
    else:
        cve_out = cve.zfill(3) if cve else ""
    return [
        cve_out,
        nom,
        int(r.get("imss") or 0),
        int(r.get("issste") or 0),
        int(r.get("semar") or 0),
        int(r.get("imb") or 0),
        int(r.get("sesa") or 0),
        int(r.get("ssa") or 0),
        int(r.get("total") or 0),
    ]


def append_special_summary_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Añade Nacional (ceros) + Estatal (suma) al final, como moldes legacy."""
    out = [dict(r) for r in rows]
    totals = _empty_counts()
    totals["total"] = 0
    for r in out:
        for col in INS_ADM_TO_COLUMN.values():
            totals[col] = int(totals.get(col) or 0) + int(r.get(col) or 0)
        totals["total"] = int(totals.get("total") or 0) + int(r.get("total") or 0)
    out.append(
        {
            "cve_mun": "",
            "nom_mun": "Nacional",
            **{c: 0 for c in INS_ADM_TO_COLUMN.values()},
            "total": 0,
        }
    )
    out.append({"cve_mun": "", "nom_mun": "Estatal", **totals})
    return out


def write_molde_xlsx(rows: List[Dict[str, Any]]) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "molde"
    ws.append(list(MOLD_COLUMNS))
    for r in rows:
        ws.append(_mold_data_row(r))
    for cell in ws["A"][1:]:
        cell.number_format = "@"
        # No forzar zfill en filas especiales (cve vacío).
        val = str(cell.value or "").strip()
        if val.isdigit():
            cell.value = val.zfill(3)
        else:
            cell.value = val
    bio = BytesIO()
    wb.save(bio)
    return bio.getvalue()


def package_indicator_unidades_medicas(
    *,
    xlsx_path: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    profile = load_profile()
    terr = require_territory(profile)
    cve = terr["cve_ent"]

    path: Optional[Path] = (
        Path(xlsx_path) if xlsx_path else latest_um_clues_xlsx_path(profile)
    )
    if not path or not path.is_file():
        return {
            "ok": False,
            "status": "no_xlsx",
            "message": (
                "Sin XLSX CLUES en staging; olfatee/descargue el catálogo DGIS "
                "(mismo artefacto que la capa c_clues)."
            ),
        }

    ld = profile.get("last_download") if isinstance(profile.get("last_download"), dict) else {}
    lr = profile.get("last_run") if isinstance(profile.get("last_run"), dict) else {}
    latest = lr.get("latest") if isinstance(lr.get("latest"), dict) else {}
    # Si el perfil UM aún no tiene last_download, reusa metadatos del watcher espacial CLUES.
    clues_meta: Dict[str, Any] = {}
    try:
        from inegi_watcher.context import source_context
        from inegi_watcher.profile import load_profile as _load

        with source_context("clues"):
            cp = _load()
        cld = cp.get("last_download") if isinstance(cp.get("last_download"), dict) else {}
        clr = cp.get("last_run") if isinstance(cp.get("last_run"), dict) else {}
        clatest = clr.get("latest") if isinstance(clr.get("latest"), dict) else {}
        clues_meta = {**clatest, **cld}
    except Exception:  # noqa: BLE001
        clues_meta = {}

    m_edition = re.search(r"ESTABLECIMIENTO_SALUD_(\d{6})", path.name, re.I)
    edition = (
        str(ld.get("edition") or latest.get("edition") or clues_meta.get("edition") or "").strip()
        or (m_edition.group(1) if m_edition else None)
    )
    upc = str(
        ld.get("upc") or latest.get("upc") or clues_meta.get("upc") or path.stem
    ).strip()
    version_param = (
        ld.get("version_param")
        or latest.get("version_param")
        or clues_meta.get("version_param")
    )
    published_at = (
        ld.get("published_at")
        or latest.get("published_at")
        or latest.get("ultima_actualizacion")
        or latest.get("ultima_actualizacion_text")
        or clues_meta.get("published_at")
        or clues_meta.get("ultima_actualizacion")
        or clues_meta.get("ultima_actualizacion_text")
    )

    ed = edition_label_from_yyyymm(edition)
    # DGIS solo declara mes-año del corte; no hay día oficial. Fallback = label_largo.
    if not str(published_at or "").strip():
        published_at = ed.get("label_largo") or None
    else:
        published_at = str(published_at).strip()
    package_id = f"{PACKAGE_PREFIX}-{ed.get('yyyymm') or upc}"[:80]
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

    exclude = profile.get("exclude_ultimo_movimiento") or ["BAJA"]
    rows, stats = aggregate_unidades_medicas_from_xlsx(
        path, cve_ent=cve, exclude_mov=exclude
    )
    if not rows:
        return {
            "ok": False,
            "status": "no_rows",
            "message": "Sin municipios tras filtro cve_ent / BAJA.",
            "stats": stats,
        }

    mold_rows = append_special_summary_rows(rows)
    blob = write_molde_xlsx(mold_rows)
    pkg_dir.mkdir(parents=True, exist_ok=True)
    mold_path.write_bytes(blob)

    manifest = {
        "package_id": package_id,
        "kind": "indicator_unidades_medicas",
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "upc": upc,
        "version_param": version_param,
        "periodo": ed.get("periodo"),
        "label_corto": ed.get("label_corto"),
        "label_largo": ed.get("label_largo"),
        "published_at": published_at,
        "cve_ent": cve,
        "slug": terr.get("slug"),
        "rows": len(rows),
        "rows_with_special": len(mold_rows),
        "mold_file": mold_name,
        "totals": stats.get("totals"),
        "stats": {
            "ent_match": stats.get("ent_match"),
            "excluded_baja": stats.get("excluded_baja"),
            "kept": stats.get("kept"),
            "counted_in_buckets": stats.get("counted_in_buckets"),
            "other_insadm": stats.get("other_insadm"),
            "by_insadm": stats.get("by_insadm"),
        },
        "ins_adm_map": dict(INS_ADM_TO_COLUMN),
        "note": (
            "Conteo por CLAVE DE LA INS ADM → IMSS/ISSSTE/SEMAR/IMB/SESA/SSA; "
            "Total = suma de esas 6. Filtro cve_ent + exclude BAJA (mismo CLUES SHP). "
            "Filas finales: Nacional (ceros) + Estatal (sumatoria → Entidad Federativa)."
        ),
        "source_xlsx": str(path),
        "built_at": _utc_now_iso(),
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    profile = load_profile()
    profile["last_package"] = {
        "ran_at": _utc_now_iso(),
        "ok": True,
        "status": "packaged",
        "package_id": package_id,
        "template_id": TEMPLATE_ID,
        "edition": edition,
        "periodo": ed.get("periodo"),
        "rows": len(rows),
        "totals": stats.get("totals"),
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
            "totals": stats.get("totals"),
        },
        "message": (
            f"Molde {TEMPLATE_ID}: {len(rows)} municipios · "
            f"total unidades={stats.get('totals', {}).get('total')} "
            f"({ed.get('label_corto') or edition})."
        ),
        "manifest": manifest,
        "stats": stats,
    }
